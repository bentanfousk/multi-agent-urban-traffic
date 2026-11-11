"""ExtendedCoordinator: the UT-04 coordinator loop with UT-05 hooks.

Same contract as `multi_agent.coordinator.SimulationCoordinator` (only component that talks to
TraCI; 1 s steps; decisions at t % 10 == 0; supervisor has the final say), plus:
- a `NetworkSpec` so the pedestrian network copy can be used without touching config/ or network/;
- logical lane aliases: agents, policies, messages and the frozen forecaster keep the UT-04 lane IDs
  (e.g. N1_to_J1_0) while SUMO's physical lane is N1_to_J1_1 on the sidewalk network;
- read-only ambulance perception in every mode (used for control only in mode "priority");
- the EXTEND command (setPhaseDuration) approved by `EmergencySafetySupervisor`;
- optional pedestrian monitor/supervisor rules and an `after_epoch` hook (RL).
"""

import csv
import json
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from multi_agent.agent import IntersectionAgent
from multi_agent.communication import CommunicationBroker
from multi_agent.coordinator import SimulationCoordinator, junction_of_lane, sha256_file, ut01_routes
from multi_agent.metrics import MetricsCollector
from multi_agent.perception import LaneReading, StepSnapshot, TlsReading, TraciPerception
from multi_agent.policies import HOLD, SWITCH, make_policy
from multi_agent.prediction import FrozenForecastAdapter
from multi_agent.safety import SignalView
from multi_agent.topology import PROJECT_ROOT, load_topology

import sumolib
import traci
import traci.constants as tc

from .config import COOPERATIVE_MODES, EMERGENCY_MODES
from .emergency import (EXTEND, AmbulanceSeen, EmergencyBroker, EmergencySafetySupervisor, PriorityPolicy,
                        compose_eta_messages)

REAL_WORLD_SETTINGS = PROJECT_ROOT / "src" / "ut05" / "launcher" / "ut05_real_world.settings.xml"
EMERGENCY_FIELDS = ["sim_time_s", "agent", "vehicle", "source", "lane", "group", "dist_m", "speed_mps",
                    "eta_s", "green_group", "green_elapsed_s", "remaining_green_s", "requested", "policy_reason",
                    "approved", "veto", "applied", "forecast_status", "fallback_reason"]


@dataclass
class NetworkSpec:
    name: str
    topology: dict
    alias: dict = field(default_factory=dict)      # logical lane -> physical lane
    net_file: Path | None = None                   # None = UT-01 network from config/simulation.sumocfg
    tls_file: Path | None = None
    crossings: dict = field(default_factory=dict)  # tls -> tuple of pedestrians.Crossing

    def physical(self, lane):
        return self.alias.get(lane, lane)


def base_network():
    return NetworkSpec("ut04_base", load_topology())


class AliasPerception(TraciPerception):
    """UT-04 perception on physical lanes, readings returned under logical lane IDs."""

    def __init__(self, conn, spec):
        super().__init__(conn, spec.topology)
        self.spec = spec
        self.physical = {lane: spec.physical(lane) for lane in self.lane_ids}

    def verify_and_subscribe(self, topology):
        found = sorted(self.conn.trafficlight.getIDList())
        if found != self.tls_ids:
            raise RuntimeError(f"TraCI traffic lights {found} != topology {self.tls_ids}")
        for j in self.tls_ids:
            # Crossing links are controlled from walking areas (':J1_w0_0'); vehicles only here.
            controlled = {x for x in self.conn.trafficlight.getControlledLanes(j) if not x.startswith(":")}
            mapped = {self.physical[lane.lane_id] for lane in topology[j].lanes}
            if controlled != mapped:
                raise RuntimeError(f"{j}: TraCI controlled lanes {sorted(controlled)} != mapping {sorted(mapped)}")
            self.conn.trafficlight.subscribe(j, [tc.TL_CURRENT_PHASE, tc.TL_CURRENT_PROGRAM,
                                                 tc.TL_RED_YELLOW_GREEN_STATE, tc.TL_SPENT_DURATION,
                                                 tc.TL_NEXT_SWITCH])
        for lane in self.lane_ids:
            self.conn.lane.subscribe(self.physical[lane], [tc.LAST_STEP_VEHICLE_ID_LIST,
                                                           tc.LAST_STEP_VEHICLE_NUMBER,
                                                           tc.LAST_STEP_VEHICLE_HALTING_NUMBER,
                                                           tc.LAST_STEP_MEAN_SPEED])

    def read(self):
        if all(self.physical[lane] == lane for lane in self.lane_ids):
            return super().read()
        t = int(round(self.conn.simulation.getTime()))
        lanes_raw = self.conn.lane.getAllSubscriptionResults()
        tls_raw = self.conn.trafficlight.getAllSubscriptionResults()
        lanes = {}
        for lane in self.lane_ids:
            r = lanes_raw[self.physical[lane]]
            lanes[lane] = LaneReading(tuple(r[tc.LAST_STEP_VEHICLE_ID_LIST]), r[tc.LAST_STEP_VEHICLE_NUMBER],
                                      r[tc.LAST_STEP_VEHICLE_HALTING_NUMBER], r[tc.LAST_STEP_MEAN_SPEED])
        tls = {j: TlsReading(r[tc.TL_CURRENT_PHASE], r[tc.TL_CURRENT_PROGRAM], r[tc.TL_RED_YELLOW_GREEN_STATE],
                             r[tc.TL_SPENT_DURATION], r[tc.TL_NEXT_SWITCH])
               for j, r in ((j, tls_raw[j]) for j in self.tls_ids)}
        collisions = tuple((c.lane, c.collider, c.victim) for c in self.conn.simulation.getCollisions())
        return StepSnapshot(t, lanes, tls, collisions, tuple(self.conn.simulation.getStartingTeleportIDList()),
                            len(self.conn.simulation.getEmergencyStoppingVehiclesIDList()))


def make_ut05_policy(config):
    if config.mode == "priority":
        return PriorityPolicy(config)
    if config.mode == "full_rules":
        from .full_rules import FullRulesPolicy
        return FullRulesPolicy(config)
    if config.mode in ("ped_coop", "ped_reactive"):
        from .pedestrians import make_ped_policy
        return make_ped_policy(config)
    if config.mode == "rl":
        raise ValueError("mode 'rl' needs an explicit policy_factory")
    return make_policy(config)


class ExtendedCoordinator(SimulationCoordinator):
    def __init__(self, config, scenario, seed, route_files, output_dir, end_s=None, gui=False, gui_delay_ms=100,
                 log_every_s=300, verbose=False, adapter=None, echo=print, network=None, policy_factory=None,
                 supervisor_cls=None, ped_monitor=None, demo=None):
        self.network = network or base_network()
        self.topology = self.network.topology
        self.config = config.validate(self.topology)
        self.scenario, self.seed = scenario, seed
        self.route_files = [Path(p) for p in (route_files if isinstance(route_files, (list, tuple))
                                              else [route_files])]
        self.route_file = self.route_files[0]
        self.run_dir = Path(output_dir)
        scenario_cfg = ut01_routes.load_scenario(scenario)
        if end_s is not None:
            scenario_cfg = dict(scenario_cfg, simulation=dict(scenario_cfg["simulation"], end_s=end_s))
        self.scenario_cfg = scenario_cfg
        self.gui, self.gui_delay_ms = gui, gui_delay_ms
        self.log_every_s, self.verbose, self.echo = log_every_s, verbose, echo
        forecast_modes = ("predictive", "cooperative", "priority", "ped_coop", "full_rules")
        use_forecast = config.mode in forecast_modes or config.shadow_forecast
        if use_forecast and adapter is None:
            adapter = FrozenForecastAdapter.from_package(config.saturation_queue_veh)
        self.adapter = adapter if use_forecast else None
        factory = policy_factory or make_ut05_policy
        self.agents = {j: IntersectionAgent(inter, factory(config), self.adapter, config)
                       for j, inter in sorted(self.topology.items())}
        self.supervisor = (supervisor_cls or EmergencySafetySupervisor)(self.topology, config)
        neighbors = {j: i.neighbors for j, i in self.topology.items()}
        self.broker = CommunicationBroker(neighbors, config.decision_interval_s)
        self.eta_broker = EmergencyBroker(neighbors, config.decision_interval_s)
        self.ped_monitor = ped_monitor
        # GUI-only presentation options (never used in experiments): show_from_s, track, focus, screenshots
        self.demo = {"show_from_s": 0, "track": True, "focus": None, "screenshot_at": (), "screenshot_dir": None,
                     "highlight_m": 30.0, **(demo or {})}
        self._tracked = None
        self.commands_sent = 0
        self.extensions_sent = 0
        self._vclass = {}
        self.lane_length = {lane.lane_id: lane.length_m for inter in self.topology.values() for lane in inter.lanes}
        self.lane_owner = {lane.lane_id: (j, lane.group) for j, inter in self.topology.items()
                           for lane in inter.lanes}
        self.ambulance_epochs = 0
        self.cuts_with_peds_on_crossing = 0   # applied SWITCH while a person was on a crossing of that green

    # ---------------------------------------------------------------- SUMO process
    def sumo_command(self, port):
        cmd = SimulationCoordinator.sumo_command(self, port)
        cmd[cmd.index("-r") + 1] = ",".join(str(p) for p in self.route_files)
        if self.network.net_file is not None:
            cmd += ["-n", str(self.network.net_file), "-a", str(self.network.tls_file)]
        if self.gui:   # pacing is done client-side so the demo can fast-forward to show_from_s
            cmd[cmd.index("--delay") + 1] = "0"
            d = self.demo
            if d.get("keep_open") and "--quit-on-end" in cmd:
                cmd.remove("--quit-on-end")          # window stays open after the end so people can look around
            if d.get("real_world"):
                cmd += ["-g", str(REAL_WORLD_SETTINGS)]
            if d.get("window_pos"):
                cmd += ["--window-pos", d["window_pos"]]
            if d.get("window_size"):
                cmd += ["--window-size", d["window_size"]]
        return cmd

    # ---------------------------------------------------------------- GUI presentation (demo only)
    def gui_start(self, conn, first=True):
        """DRAWING ONLY: view scheme, camera and labels. None of this changes vehicles, persons, signals or results."""
        view = traci.gui.DEFAULT_VIEW
        if first and self.demo.get("real_world"):
            for scheme in ("ut05 real world", "real world"):
                try:
                    conn.gui.setSchema(view, scheme)
                    self.demo["scheme_applied"] = scheme
                    break
                except traci.exceptions.TraCIException:
                    continue
        if first and self.demo.get("label"):
            try:   # on-map mode label (sumo-gui has no window-title option); a POI is drawing only
                x0, y0 = self.demo.get("label_xy") or (-250, 560)
                conn.poi.add(self.demo["label"], x0, y0, (255, 255, 255, 255), poiType="label", layer=100,
                             width=4, height=4)
                for j in self.topology:      # copies next to each junction, visible in zoomed/tracking views
                    x, y = conn.junction.getPosition(j)
                    conn.poi.add(f"{self.demo['label']}  [{j}]", x - 45, y + 35, (255, 255, 255, 255),
                                 poiType="label", layer=100, width=1, height=1)
                self.demo["label_applied"] = True
            except traci.exceptions.TraCIException as exc:
                self.demo["label_applied"] = f"failed: {exc}"
        focus = self.demo["focus"]
        if self.demo.get("bounds"):
            conn.gui.setBoundary(view, *self.demo["bounds"])
        elif focus:
            x, y = conn.junction.getPosition(focus)
            conn.gui.setBoundary(view, x - 60, y - 45, x + 60, y + 45)
        else:
            conn.gui.setBoundary(view, -320, -320, 620, 620)

    def gui_step(self, conn, t):
        """Bright-red ambulances with a large highlight ring (visual only), optional tracking, pacing, screenshots."""
        view = traci.gui.DEFAULT_VIEW
        for vid in conn.simulation.getDepartedIDList():
            if self.is_ambulance(conn, vid):
                conn.vehicle.setShapeClass(vid, "passenger")   # 'emergency' shape is drawn white; drawing only
                conn.vehicle.setColor(vid, (255, 0, 0, 255))
                conn.vehicle.highlight(vid, (255, 0, 0, 170), self.demo["highlight_m"], -1, -1, 0)
                if self.demo["track"] and self._tracked is None:
                    conn.gui.trackVehicle(view, vid)
                    conn.gui.setZoom(view, 500)
                    self._tracked = vid
        if self._tracked is not None and self._tracked in conn.simulation.getArrivedIDList():
            self._tracked = None
            conn.gui.trackVehicle(view, "")
            self.gui_start(conn, first=False)
        if t == self.demo["show_from_s"] and self._tracked is None:
            self.gui_start(conn, first=False)     # re-apply the camera once fast-forward ends (window may have resized)
        if t in self.demo["screenshot_at"] and self.demo["screenshot_dir"]:
            Path(self.demo["screenshot_dir"]).mkdir(parents=True, exist_ok=True)
            conn.gui.screenshot(view, str(Path(self.demo["screenshot_dir"]) / f"t{t:05d}.png"))
        if t >= self.demo["show_from_s"] and self.gui_delay_ms:
            time.sleep(self.gui_delay_ms / 1000.0)

    # ---------------------------------------------------------------- perception helpers
    def is_ambulance(self, conn, vid):
        if vid not in self._vclass:
            self._vclass[vid] = conn.vehicle.getVehicleClass(vid) == "emergency"
        return self._vclass[vid]

    def perceive_ambulances(self, conn, snap):
        """{tls: [AmbulanceSeen]} for ambulances on each junction's own incoming lanes."""
        seen = {j: [] for j in self.topology}
        for lane, r in snap.lanes.items():
            for vid in r.vehicle_ids:
                if not self.is_ambulance(conn, vid):
                    continue
                j, group = self.lane_owner[lane]
                dist = self.lane_length[lane] - conn.vehicle.getLanePosition(vid)
                route, idx = conn.vehicle.getRoute(vid), conn.vehicle.getRouteIndex(vid)
                next_tls = next_lane = next_len = None
                if 0 <= idx < len(route) - 1:
                    nxt = route[idx + 1]
                    to_node = nxt.split("_to_")[-1]
                    if to_node in self.topology:
                        next_tls, next_lane = to_node, f"{nxt}_0"   # logical lane ID
                        next_len = self.lane_length.get(next_lane)
                seen[j].append(AmbulanceSeen(vid, lane, group, round(dist, 1), round(conn.vehicle.getSpeed(vid), 2),
                                             next_tls, next_lane, next_len))
        return seen

    def emergency_truth(self, seen):
        """Coordinator ground truth for the supervisor: groups that an ambulance needs, per junction."""
        need = {j: set() for j in self.topology}
        for j, items in seen.items():
            for a in items:
                need[j].add(a.group)
                eta = a.eta_next_s()
                if a.next_tls and eta is not None and eta <= self.config.eta_horizon_s:
                    need[a.next_tls].add(self.lane_owner[a.next_lane][1])
        return need

    # ---------------------------------------------------------------- main loop
    def run(self):
        self.run_dir.mkdir(parents=True, exist_ok=True)
        sim = self.scenario_cfg["simulation"]
        begin, end = sim["begin_s"], sim["end_s"]
        interval = self.config.decision_interval_s
        lane_ids = sorted(lane.lane_id for inter in self.topology.values() for lane in inter.lanes)
        metrics = MetricsCollector(self.run_dir, lane_ids)
        self.emergency_file = open(self.run_dir / "emergency_events.csv", "w", newline="", encoding="utf-8")
        self.emergency_log = csv.DictWriter(self.emergency_file, EMERGENCY_FIELDS)
        self.emergency_log.writeheader()
        port = sumolib.miscutils.getFreeSocketPort()
        cmd = self.sumo_command(port)
        label = f"ut05_{self.config.mode}_{self.scenario}_{self.seed}_{port}"
        wall0 = time.perf_counter()
        error = None
        t = begin
        with open(self.run_dir / "sumo_stdout.txt", "w") as out, open(self.run_dir / "sumo_stderr.txt", "w") as err:
            proc = subprocess.Popen(cmd, stdout=out, stderr=err)
            conn = None
            try:
                traci.init(port, label=label, proc=proc)
                conn = traci.getConnection(label)
                self.conn = conn
                sumo_version = conn.getVersion()[1]
                perception = AliasPerception(conn, self.network)
                perception.verify_and_subscribe(self.topology)
                if self.gui:
                    self.gui_start(conn)
                if self.ped_monitor is not None:
                    self.ped_monitor.start(conn, self.run_dir)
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
                                if self.ped_monitor is not None and hasattr(self.ped_monitor, "on_green_end"):
                                    self.ped_monitor.on_green_end(
                                        conn, t, j, self.topology[j].phases[phase[j]].group,
                                        "AGENT" if commanded else "PROGRAM")
                            phase[j], phase_start[j] = r.phase, t - 1
                        views[j] = SignalView(t, r.phase, r.state, r.program, r.spent_s, r.next_switch_s,
                                              phase_start[j])
                        self.supervisor.verify(j, views[j])
                    for lane, collider, victim in snap.collisions:
                        if (lane, collider, victim) in seen_collisions:
                            continue
                        seen_collisions.add((lane, collider, victim))
                        j = junction_of_lane(lane, self.topology)
                        self.supervisor.report_collision(j, t)
                        metrics.incident("collision", t, {"lane": lane, "junction": j,
                                                          "collider": collider, "victim": victim})
                    for vid in snap.teleports_started:
                        metrics.incident("teleport_start", t, {"vehicle": vid})
                    if self.ped_monitor is not None:
                        self.ped_monitor.on_step(conn, t)
                    if self.gui:
                        self.gui_step(conn, t)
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
                if self.gui and self.demo.get("keep_open"):
                    proc.wait()          # demo: the window stays open until the presenter closes it (or Stop)
                try:
                    proc.wait(timeout=120)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                metrics.close()
                self.emergency_file.close()
                if self.ped_monitor is not None:
                    self.ped_monitor.close()
        wall = time.perf_counter() - wall0
        c = metrics.counts
        epochs = c["agent_epochs"]
        extra = {
            "scenario": self.scenario, "seed": self.seed, "network": self.network.name, "end_s": end,
            "end_time_reached_s": t,
            "completed": error is None and t >= end and proc.returncode == 0, "error": error,
            "route_files": [str(p.resolve().relative_to(PROJECT_ROOT)) if p.resolve().is_relative_to(PROJECT_ROOT)
                            else str(p) for p in self.route_files],
            "route_sha256": "+".join(sha256_file(p) for p in self.route_files),
            "phase_commands_sent": self.commands_sent, "emergency_extensions_sent": self.extensions_sent,
            "ambulance_agent_epochs": self.ambulance_epochs,
            "supervisor_vetoes": dict(self.supervisor.vetoes),
            "supervisor_verification_failures": self.supervisor.failures,
            "agents_in_fallback_at_end": [j for j, m in self.supervisor.mode.items() if m != "ADAPTIVE"],
            "messages": dict(self.broker.stats), "eta_messages": dict(self.eta_broker.stats),
            "fallback_pct_all_modes": round(100.0 * c["fallback"] / epochs, 2) if epochs else None,
            "wall_clock_s": round(wall, 2), **metadata_extra,
        }
        if self.ped_monitor is not None:
            extra["pedestrian_monitor"] = self.ped_monitor.summary()
            extra["cuts_with_peds_on_crossing"] = self.cuts_with_peds_on_crossing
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
        coop = self.config.mode in COOPERATIVE_MODES
        priority = self.config.mode in EMERGENCY_MODES
        seen = self.perceive_ambulances(conn, snap)
        truth = self.emergency_truth(seen)
        ped = self.ped_monitor.epoch(conn, t, views) if self.ped_monitor is not None else None
        self._seen, self._ped = seen, ped        # kept for after_epoch hooks (RL v2 reward)
        lines = []
        for j, agent in self.agents.items():
            view = views[j]
            messages = self.broker.deliver(j, t) if coop else ()
            eta_msgs = self.eta_broker.deliver(j, t) if priority else ()
            ctx = {"t": t, "remaining_green_s": view.next_switch_s - t, "ambulances": seen[j] if priority else (),
                   "eta_messages": eta_msgs, "view": view, "ped": ped.get(j) if ped else None}
            agent.policy.context = ctx
            self.supervisor.emergency_groups[j] = truth[j] if priority else set()
            if ped is not None and hasattr(self.supervisor, "ped_context"):
                self.supervisor.ped_context[j] = ped.get(j)
            decision = agent.decide(t, view, messages)
            verdict = self.supervisor.review(j, decision.requested, view)
            applied = HOLD
            if verdict.approved == SWITCH:
                self._apply(conn, j, verdict.command_phase, t)
                applied = SWITCH
            elif verdict.approved == EXTEND:
                conn.trafficlight.setPhaseDuration(j, self.config.decision_interval_s)
                self.supervisor.record_extension(j, t)
                self.extensions_sent += 1
                applied = EXTEND
            if ped is not None and applied == SWITCH and ped[j]["on_crossing"][decision.green_group] > 0:
                self.cuts_with_peds_on_crossing += 1
            metrics.decision(decision, verdict, applied)
            self.after_decision(j, t, decision, verdict, applied)
            relevant = list(seen[j]) + [m for m in eta_msgs]
            if relevant or truth[j]:
                self.ambulance_epochs += 1
            for a in relevant:
                is_msg = not isinstance(a, AmbulanceSeen)
                lane = a.arrival_lane if is_msg else a.lane
                self.emergency_log.writerow({
                    "sim_time_s": t, "agent": j, "vehicle": a.vehicle, "source": "eta_msg" if is_msg else "local",
                    "lane": lane, "group": self.lane_owner[lane][1], "dist_m": None if is_msg else a.dist_m,
                    "speed_mps": None if is_msg else a.speed_mps,
                    "eta_s": round(a.eta_s - (t - a.sim_time_s), 1) if is_msg else round(a.eta_here_s, 1),
                    "green_group": decision.green_group, "green_elapsed_s": decision.green_elapsed_s,
                    "remaining_green_s": view.next_switch_s - t, "requested": decision.requested,
                    "policy_reason": decision.policy_reason, "approved": verdict.approved, "veto": verdict.veto,
                    "applied": applied, "forecast_status": decision.forecast_status,
                    "fallback_reason": decision.fallback_reason})
            if self.log_every_s and (t % self.log_every_s == 0 or (self.verbose and applied != HOLD)
                                     or (self.verbose and relevant)):
                lines.append(self.format_line(decision, verdict, applied))
        if coop:
            for j, agent in self.agents.items():
                self.broker.publish(agent.compose_messages(t, views[j].phase))
        if priority:
            for j in self.agents:
                self.eta_broker.publish(compose_eta_messages(j, t, seen[j]))
        self.after_epoch(conn, t, snap, views)
        for line in lines:
            self.echo(line)

    # ---------------------------------------------------------------- hooks (RL)
    def after_decision(self, j, t, decision, verdict, applied):
        commit = getattr(self.agents[j].policy, "commit", None)
        if commit is not None:          # RL: learn from the action the shield let through
            commit(applied)

    def after_epoch(self, conn, t, snap, views):
        pass
