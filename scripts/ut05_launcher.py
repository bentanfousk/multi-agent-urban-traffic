"""Urban Traffic Supervisor: local demo launcher for the 6 UT-05 scenarios.

    python scripts/ut05_launcher.py            # http://127.0.0.1:8050, opens the browser
    python scripts/ut05_launcher.py --port 8060 --no-browser

Uses Flask if installed, otherwise Python's built-in http.server (same page, same API). Works offline: one
HTML page with plain CSS/JS (src/ut05/launcher/templates/index.html), no CDN. See docs/ut05/LAUNCHER.md.

API: GET /api/cards, GET /api/status, POST /api/launch {card, view: agent|side, speed: real|2x|5x[, test]},
     POST /api/stop, GET /figure/sweep.png
"""

import argparse
import json
import sys
import threading
import webbrowser
from pathlib import Path

sys.dont_write_bytecode = True
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from ut05.launcher.core import CARDS, SPEEDS, Launcher, ensure_sweep_figure  # noqa: E402

TEMPLATE = PROJECT_ROOT / "src" / "ut05" / "launcher" / "templates" / "index.html"
LAUNCHER = Launcher()


def api_cards():
    return {"cards": [{k: v for k, v in c.items() if k not in ("script", "args")} | {"launchable": "script" in c}
                      for c in CARDS], "speeds": list(SPEEDS)}


def api_launch(body):
    try:
        return LAUNCHER.launch(int(body.get("card")), body.get("view", "agent"), body.get("speed", "real"),
                               bool(body.get("test", False)))
    except Exception as exc:     # never show a stack trace on the page
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def run_flask(host, port):
    from flask import Flask, Response, jsonify, request, send_file
    app = Flask(__name__)

    @app.get("/")
    def index():
        return Response(TEMPLATE.read_text(encoding="utf-8"), mimetype="text/html")

    @app.get("/api/cards")
    def cards():
        return jsonify(api_cards())

    @app.get("/api/status")
    def status():
        return jsonify(LAUNCHER.status())

    @app.post("/api/launch")
    def launch():
        return jsonify(api_launch(request.get_json(force=True, silent=True) or {}))

    @app.post("/api/stop")
    def stop():
        return jsonify(LAUNCHER.stop())

    @app.get("/figure/sweep.png")
    def sweep():
        p = ensure_sweep_figure()
        return send_file(p, mimetype="image/png") if p else ("figure not available", 404)

    app.run(host=host, port=port, debug=False, use_reloader=False, threaded=True)


def run_stdlib(host, port):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class H(BaseHTTPRequestHandler):
        def _send(self, code, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else (json.dumps(body) if ctype == "application/json"
                                                         else body).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/":
                self._send(200, TEMPLATE.read_text(encoding="utf-8"), "text/html; charset=utf-8")
            elif self.path == "/api/cards":
                self._send(200, api_cards())
            elif self.path == "/api/status":
                self._send(200, LAUNCHER.status())
            elif self.path == "/figure/sweep.png":
                p = ensure_sweep_figure()
                self._send(200, p.read_bytes(), "image/png") if p else self._send(404, {"error": "no figure"})
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                body = {}
            if self.path == "/api/launch":
                self._send(200, api_launch(body))
            elif self.path == "/api/stop":
                self._send(200, LAUNCHER.stop())
            else:
                self._send(404, {"error": "not found"})

        def log_message(self, *args):
            pass

    ThreadingHTTPServer((host, port), H).serve_forever()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8050)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--stdlib", action="store_true", help="force the http.server fallback")
    a = ap.parse_args()
    ensure_sweep_figure()
    url = f"http://{a.host}:{a.port}"
    try:
        import flask  # noqa: F401
        use_flask = not a.stdlib
    except ImportError:
        use_flask = False
    print(f"Urban Traffic Supervisor on {url}  ({'Flask' if use_flask else 'http.server'})  Ctrl+C to quit")
    if not a.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        (run_flask if use_flask else run_stdlib)(a.host, a.port)
    except OSError as exc:
        print(f"Cannot start the server on port {a.port}: {exc}\nTry: python scripts/ut05_launcher.py --port 8060")
        return 1
    finally:
        LAUNCHER.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
