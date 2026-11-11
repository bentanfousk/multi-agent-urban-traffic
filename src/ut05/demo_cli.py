"""Shared sumo-gui demo options for the UT-05 demo scripts and the launcher (presentation only).

Everything here is DRAWING / PACING only: view scheme, window placement, on-map label, screenshots, and how
fast the GUI plays. None of it changes vehicles, persons, signals or any measured result.
"""

import xml.etree.ElementTree as ET
from pathlib import Path

from multi_agent.topology import PROJECT_ROOT


def real_time_delay_ms(cfg=PROJECT_ROOT / "config" / "simulation.sumocfg"):
    """GUI delay for real time = step length x 1000 ms (step length read from the sumocfg, 1 s here)."""
    el = ET.parse(cfg).getroot().find("time/step-length")
    return int(float(el.get("value")) * 1000) if el is not None else 1000


def add_view_args(ap, gui_delay=True):
    if gui_delay:
        ap.add_argument("--gui-delay", type=int, default=real_time_delay_ms(),
                        help="ms per simulated second after --begin (default: real time)")
    ap.add_argument("--real-world", action="store_true", help="sumo-gui 'real world' scheme, large pedestrians")
    ap.add_argument("--window-pos", default=None, help="x,y of the sumo-gui window (side-by-side demos)")
    ap.add_argument("--window-size", default=None, help="w,h of the sumo-gui window")
    ap.add_argument("--label", default=None, help="text shown on the map (e.g. the mode name)")
    ap.add_argument("--screenshot-dir", default=None)
    ap.add_argument("--close-at-end", action="store_true",
                    help="close sumo-gui at --end (default: keep the window open to look around)")


def view_options(a, out_dir, **extra):
    return {"real_world": a.real_world, "window_pos": a.window_pos, "window_size": a.window_size,
            "label": a.label, "keep_open": not a.close_at_end,
            "screenshot_dir": Path(a.screenshot_dir) if a.screenshot_dir else Path(out_dir) / "screenshots", **extra}
