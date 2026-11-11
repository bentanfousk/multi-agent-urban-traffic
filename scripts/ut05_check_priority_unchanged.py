"""UT-05 RL v2 item 5: after allowing EXTEND for rl/full_rules (and refactoring PriorityPolicy.decide), re-run
two stored priority runs and confirm summary.json (and decisions.csv) are identical to the stored ones.
Fields that are naturally run-specific are excluded: wall_clock_s, sumo_command (port and output paths).

Usage:  python scripts/ut05_check_priority_unchanged.py
"""
import hashlib, json, os, sys
from pathlib import Path

sys.dont_write_bytecode = True
os.environ.setdefault("LOKY_MAX_CPU_COUNT", str(os.cpu_count() or 1))
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
from run_ut05_emergency import run_one, sha256  # noqa: E402

EXCLUDE = {"wall_clock_s", "sumo_command"}
out_rows = []
for scen in ("medium", "high"):
    stored = ROOT / "results" / "ut05" / "emergency" / "full" / scen / "seed_50" / "priority"
    new = ROOT / "results" / "ut05" / "audit" / "priority_recheck" / scen / "seed_50"
    route = ROOT / "results" / "ut05" / "routes" / "emergency" / f"{scen}_seed50_amb.rou.xml"
    run_one("priority", scen, 50, route, sha256(route), new, None)
    a = json.loads((stored / "summary.json").read_text(encoding="utf-8"))
    b = json.loads((new / "summary.json").read_text(encoding="utf-8"))
    diff = sorted(k for k in set(a) | set(b) if k not in EXCLUDE and a.get(k) != b.get(k))
    same_dec = (hashlib.sha256((stored / "decisions.csv").read_bytes()).hexdigest()
                == hashlib.sha256((new / "decisions.csv").read_bytes()).hexdigest())
    out_rows.append({"scenario": scen, "seed": 50, "summary_identical": not diff, "differing_keys": diff,
                     "decisions_csv_identical": same_dec})
    print(out_rows[-1])
(ROOT / "results" / "ut05" / "audit" / "priority_recheck" / "check.json").write_text(json.dumps(out_rows, indent=2))
