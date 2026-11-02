"""SimulationCoordinator: the only component that advances SUMO time or talks to TraCI.

Per 1 s step:
  simulationStep -> read subscriptions -> track phase starts / green terminations ->
  verify last commands -> incident check -> agents.observe_step
Per 10 s decision epoch (t % 10 == 0, the UT-02/UT-03 sampling instants):
  agents.observe_sample -> each agent decides (previous-epoch messages) ->
  supervisor reviews -> approved SWITCH = setPhase(tls, its yellow) -> messages for t + 10

The SUMO command line is built by the accepted UT-01 runner
(`scripts/run_simulation.py::sumo_command`), so fixed mode runs SUMO exactly
as the baseline experiments did.
"""

import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

from .agent import IntersectionAgent
from .communication import CommunicationBroker
from .config import ControllerConfig
from .metrics import MetricsCollector
from .perception import TraciPerception
from .policies import HOLD, SWITCH, make_policy
from .prediction import FrozenForecastAdapter
from .safety import SignalSafetySupervisor, SignalView
from .topology import PROJECT_ROOT, load_topology

for p in (PROJECT_ROOT / "src", PROJECT_ROOT / "scripts", PROJECT_ROOT / "demand"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
from traffic_data.project import ut01_routes, ut01_runner  # noqa: E402

import sumolib  # noqa: E402
import traci  # noqa: E402


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def junction_of_lane(lane_id, topology):
    """TLS associated with a collision lane: ':J4_15_0' -> J4; 'X_to_J4_0' -> J4; else None."""
    if lane_id.startswith(":"):
        j = lane_id[1:].rsplit("_", 2)[0]
    else:
        j = lane_id.rsplit("_", 1)[0].split("_to_")[-1]
    return j if j in topology else None


class SimulationCoordinator:
    def __init__(self, config, scenario, seed, route_file, output_dir, end_s=None, gui=False,
                 gui_delay_ms=100, log_every_s=300, verbose=False, adapter=None, echo=print):
        self.topology = load_topology()
        self.config = config.validate(self.topology)
        self.scenario, self.seed = scenario, seed
        self.route_file = Path(route_file)
        self.run_dir = Path(output_dir)
        scenario_cfg = ut01_routes.load_scenario(scenario)
        if end_s is not None:
            scenario_cfg = dict(scenario_cfg, simulation=dict(scenario_cfg["simulation"], end_s=end_s))
        self.scenario_cfg = scenario_cfg
        self.gui, self.gui_delay_ms = gui, gui_delay_ms
        self.log_every_s, self.verbose, self.echo = log_every_s, verbose, echo
        use_forecast = config.mode in ("predictive", "cooperative") or config.shadow_forecast
        if use_forecast and adapter is None:
            adapter = FrozenForecastAdapter.from_package(config.saturation_queue_veh)
        self.adapter = adapter if use_forecast else None
        self.agents = {j: IntersectionAgent(inter, make_policy(config), self.adapter, config)
                       for j, inter in sorted(self.topology.items())}
        self.supervisor = SignalSafetySupervisor(self.topology, config)
        self.broker = CommunicationBroker({j: i.neighbors for j, i in self.topology.items()},
                                          config.decision_interval_s)
        self.commands_sent = 0

    # ---------------------------------------------------------------- SUMO process
    def sumo_command(self, port):
        cmd = ut01_runner.sumo_command(self.scenario_cfg, self.seed, self.route_file, self.run_dir, port)
        if self.gui:
            cmd[0] = sumolib.checkBinary("sumo-gui")
            cmd += ["--start", "--quit-on-end", "--delay", str(self.gui_delay_ms)]
        return cmd

    def _apply(self, conn, tls_id, phase, t):
        if self.config.mode == "fixed":
            raise RuntimeError("fixed-time mode must never send a phase command")
        conn.trafficlight.setPhase(tls_id, phase)
        self.supervisor.record_command(tls_id, t, phase)
        self.commands_sent += 1

    # ---------------------------------------------------------------- main loop
    def run(self):
        self.run_dir.mkdir(parents=True, exist_ok=True)
        sim = self.scenario_cfg["simulation"]
        begin, end = sim["begin_s"], sim["end_s"]
        interval = self.config.decision_interval_s
        lane_ids = sorted(lane.lane_id for inter in self.topology.values() for lane in inter.lanes)
        metrics = MetricsCollector(self.run_dir, lane_ids)
        port = sumolib.miscutils.getFreeSocketPort()
        cmd = self.sumo_command(port)
        label = f"ut04_{self.config.mode}_{self.scenario}_{self.seed}_{port}"
        wall0 = time.perf_counter()
        error = None
        t = begin
        with open(self.run_dir / "sumo_stdout.txt", "w") as out, open(self.run_dir / "sumo_stderr.txt", "w") as err:
            proc = subprocess.Popen(cmd, stdout=out, stderr=err)
            conn = None
            try:
                traci.init(port, label=label, proc=proc)
                conn = traci.getConnection(label)
                sumo_version = conn.getVersion()[1]
                perception = TraciPerception(conn, self.topology)
                perception.verify_and_subscribe(self.topology)
                phase = {j: conn.trafficlight.getPhase(j) for j in self.topology}
                phase_start = {j: begin for j in self.topology}
                seen_collisions = set()
                trace = open(self.run_dir / "phase_trace.csv", "w", encoding="utf-8")
                trace.write("sim_time_s," + ",".join(sorted(self.topology)) + "\n")
                while t < end:
                    conn.simulationStep()
                    snap = perception.read()
                    t = snap.time_s
                    trace.write(f"{t}," + ",".join(str(snap.tls[j].phase) for j in sorted(self.topology)) + "\n")
                    views = {}
                    for j, r in snap.tls.items():
                        if r.phase != phase[j]:
                            if phase[j] in self.topology[j].green_phases:
                                commanded = self.supervisor.commanded_at.get(j, (None,))[0] == t - 1
                                metrics.transition("AGENT" if commanded else "PROGRAM")
                            phase[j], phase_start[j] = r.phase, t - 1
                        views[j] = SignalView(t, r.phase, r.state, r.program, r.spent_s, r.next_switch_s,
                                              phase_start[j])
                        self.supervisor.verify(j, views[j])
                    for lane, collider, victim in snap.collisions:
                        if (lane, collider, victim) in seen_collisions:   # TraCI may report it on 2 steps
                            continue
                        seen_collisions.add((lane, collider, victim))
                        j = junction_of_lane(lane, self.topology)
                        self.supervisor.report_collision(j, t)
                        metrics.incident("collision", t, {"lane": lane, "junction": j,
                                                          "collider": collider, "victim": victim})
                    for vid in snap.teleports_started:
                        metrics.incident("teleport_start", t, {"vehicle": vid})
                    for j, agent in self.agents.items():
                        agent.observe_step(t, snap.lanes, snap.tls[j].state)
                    if t % interval == 0:
                        self._epoch(conn, t, snap, views, metrics)
                trace.close()
                metadata_extra = {"sumo_version": sumo_version}
            except (traci.exceptions.TraCIException, traci.exceptions.FatalTraCIError, ConnectionError,
                    RuntimeError) as exc:
                error = f"{type(exc).__name__}: {exc}"
                metadata_extra = {}
            finally:
                if conn is not None:
                    try:
                        conn.close()
                    except (traci.exceptions.FatalTraCIError, ConnectionError, OSError):
                        pass
                try:
                    proc.wait(timeout=120)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                metrics.close()
        wall = time.perf_counter() - wall0
        extra = {
            "scenario": self.scenario, "seed": self.seed, "end_s": end, "end_time_reached_s": t,
            "completed": error is None and t >= end and proc.returncode == 0, "error": error,
            "route_file": str(self.route_file.resolve().relative_to(PROJECT_ROOT)
                              if self.route_file.resolve().is_relative_to(PROJECT_ROOT) else self.route_file),
            "route_sha256": sha256_file(self.route_file), "phase_commands_sent": self.commands_sent,
            "supervisor_vetoes": dict(self.supervisor.vetoes),
            "supervisor_verification_failures": self.supervisor.failures,
            "agents_in_fallback_at_end": [j for j, m in self.supervisor.mode.items() if m != "ADAPTIVE"],
            "messages": dict(self.broker.stats), "wall_clock_s": round(wall, 2), **metadata_extra,
        }
        summary = metrics.summary(self.config.mode, extra) if extra["completed"] else {"mode": self.config.mode,
                                                                                         **extra}
        summary["config"] = self.config.as_dict()
        summary["sumo_command"] = [str(a) for a in cmd]
        (self.run_dir / "summary.json").write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
        return summary

    def _epoch(self, conn, t, snap, views, metrics):
        for agent in self.agents.values():
            agent.observe_sample(t, snap.lanes)
        metrics.sample(t, snap.lanes)
        coop = self.config.mode == "cooperative"
        lines = []
        for j, agent in self.agents.items():
            messages = self.broker.deliver(j, t) if coop else ()
            decision = agent.decide(t, views[j], messages)
            verdict = self.supervisor.review(j, decision.requested, views[j])
            applied = HOLD
            if verdict.approved == SWITCH:
                self._apply(conn, j, verdict.command_phase, t)
                applied = SWITCH
            metrics.decision(decision, verdict, applied)
            if self.log_every_s and (t % self.log_every_s == 0 or (self.verbose and applied == SWITCH)):
                lines.append(self.format_line(decision, verdict, applied))
        if coop:
            for j, agent in self.agents.items():
                self.broker.publish(agent.compose_messages(t, views[j].phase))
        for line in lines:
            self.echo(line)

    def format_line(self, d, verdict, applied):
        phase = self.topology[d.agent].phases[d.phase].name
        elapsed = f"{d.green_elapsed_s:>2}s" if d.green_elapsed_s is not None else " --"
        pred = (f"pred NS={d.predicted['NS']:5.1f} EW={d.predicted['EW']:5.1f}" if d.predicted
                else "pred     n/a          ")
        why = verdict.veto or d.policy_reason
        status = d.forecast_status + (f" -> fallback({d.fallback_reason})" if d.fallback_reason else "")
        return (f"[t={d.sim_time_s:>5}s] {d.agent} {phase:<10} green={elapsed} | queue NS={d.queue['NS']:>2} "
                f"EW={d.queue['EW']:>2} | {pred} | req={d.requested:<6} applied={applied:<6} ({why}) | {status}")


def default_config(mode, **overrides):
    return ControllerConfig(mode=mode, **overrides)
