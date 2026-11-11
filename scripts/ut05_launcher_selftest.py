"""Self-test of the Urban Traffic Supervisor launcher through its HTTP API.

Launches every card in every view once in TEST mode (end = begin + 60 s, close at end, fast GUI, one
screenshot per window under results/ut05/launcher/screenshots/), waits for each to finish, and reports.
Start the server first:  python scripts/ut05_launcher.py --no-browser

Usage:  python scripts/ut05_launcher_selftest.py [--port 8050]
"""
import argparse, json, time, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def call(base, path, body=None):
    req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="GET" if body is None else "POST")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8050)
    a = ap.parse_args()
    base = f"http://127.0.0.1:{a.port}"
    cards = call(base, "/api/cards")["cards"]
    results = []
    for c in cards:
        if not c["launchable"]:
            ok = urllib.request.urlopen(base + c["figure"], timeout=30).status == 200
            results.append({"card": c["id"], "view": "figure", "ok": ok, "detail": c["figure"]})
            continue
        for view in ("agent", "side"):
            r = call(base, "/api/launch", {"card": c["id"], "view": view, "speed": "real", "test": True})
            if not r.get("ok"):
                results.append({"card": c["id"], "view": view, "ok": False, "detail": r.get("error")})
                continue
            t0 = time.time()
            while True:
                time.sleep(2)
                st = call(base, "/api/status")
                if not st["running"]:
                    break
                if time.time() - t0 > 600:
                    call(base, "/api/stop", {})
                    st = {"error": "timeout", "last": None}
                    break
            ok = not st.get("error") and (st.get("last") or {}).get("ok", False)
            results.append({"card": c["id"], "view": view, "ok": ok, "seconds": round(time.time() - t0),
                            "detail": st.get("error") or r["commands"]})
            print(json.dumps(results[-1])[:400], flush=True)
    shots = sorted(str(p.relative_to(ROOT)) for p in (ROOT / "results/ut05/launcher/screenshots").glob("card*/*.png"))
    out = {"results": results, "screenshots": shots}
    (ROOT / "results/ut05/launcher/selftest.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"{sum(r['ok'] for r in results)}/{len(results)} ok; {len(shots)} screenshots")


if __name__ == "__main__":
    main()
