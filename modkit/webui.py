"""bwa-mod-gui -- a local web UI over modkit.core.

Runs a stdlib HTTP server bound to localhost and shows the page in an app window
(modkit.appwindow), or in the browser where there is none. Long actions (init, build)
run as background jobs the page polls.

  python -m modkit.webui [--port 8765] [--browser | --no-browser]
"""

import os
import sys
import json
import uuid
import threading
import webbrowser
from urllib.parse import urlparse, parse_qs
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

for _cand in (
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bwakit"),
):
    if _cand not in sys.path and os.path.isdir(_cand):
        sys.path.insert(0, _cand)
from modkit import appwindow  # noqa: E402
from modkit import core  # noqa: E402
from modkit import debuglog  # noqa: E402

JOBS = {}  # job id -> {state, log, result, error}
# Host values this server answers to; anything else (another site's page, a DNS-rebound
# name) is refused, since the API can delete and overwrite folders. Set in serve().
ALLOWED_HOSTS = set()


def static_dir():
    return os.path.join(core.base_dir(), "modkit", "static")


def _start_job(fn):
    jid = uuid.uuid4().hex[:12]
    JOBS[jid] = {"state": "running", "log": [], "result": None, "error": None}

    def run():
        try:
            res = fn(lambda m: JOBS[jid]["log"].append(m))
            JOBS[jid].update(state="done", result=res)
        except BaseException as e:  # noqa: BLE001 - report ANY failure (incl. SystemExit) to the UI
            debuglog.record(f"web job {jid} failed")
            JOBS[jid].update(
                state="error",
                error=f"{e}\n(full traceback saved to {debuglog.PATH} -- send that file if you need help)",
            )

    threading.Thread(target=run, daemon=True).start()
    return jid


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # quiet
        pass

    def _trusted(self, post):
        """Only this page may call the API: the Host must be ours, an Origin (sent by
        browsers on cross-site requests) must be ours too, and a POST must be JSON, which a
        page elsewhere can't send here without a CORS preflight this server never grants."""
        if ALLOWED_HOSTS and self.headers.get("Host", "") not in ALLOWED_HOSTS:
            return False
        origin = self.headers.get("Origin")
        if origin and ALLOWED_HOSTS and urlparse(origin).netloc not in ALLOWED_HOSTS:
            return False
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        return not post or ctype == "application/json"

    def do_GET(self):
        if not self._trusted(post=False):
            return self._json(403, {"error": "forbidden"})
        try:
            self._get()
        except Exception as e:  # noqa: BLE001 - answer the page instead of dropping it
            debuglog.record("web GET %s failed" % self.path)
            self._json(500, {"error": str(e)})

    def do_POST(self):
        if not self._trusted(post=True):
            return self._json(403, {"error": "forbidden"})
        try:
            self._post()
        except Exception as e:  # noqa: BLE001
            debuglog.record("web POST %s failed" % self.path)
            self._json(500, {"error": str(e)})

    def _json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _html(self, code, body):
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    # ------------------------------------------------------------------ GET
    def _get(self):
        u = urlparse(self.path)
        p = u.path
        if p in ("/", "/index.html"):
            try:
                return self._html(
                    200, open(os.path.join(static_dir(), "index.html"), "rb").read()
                )
            except FileNotFoundError:
                return self._html(500, b"<h1>index.html missing</h1>")
        if p == "/api/status":
            ready = core.installs()
            games = {
                g: {
                    "label": label,
                    "configured": g in ready,
                    "choices": core.choices(g),
                    **{k: ready.get(g, {}).get(k) for k in
                       ("game_dir", "modded_dir", "template_sha256", "installed")},
                }
                for g, label in core.GAMES.items()
            }  # fmt: skip
            return self._json(200, {"active": core.current_title(), "games": games})
        if p == "/api/mods":
            game = parse_qs(u.query).get("game", [None])[0] or core.current_title()
            mods = [
                {
                    "id": m["id"],
                    "name": m["name"],
                    "description": m.get("description", "").strip(),
                    "kind": m["_kind"],
                    "apply_order": m.get("apply_order", 100),
                    "requires": m.get("requires", []),
                    "conflicts": m.get("conflicts", []),
                    "games": m.get("games", ["ba1"]),
                    "param_spec": m.get("param_spec", []),
                    "compat_note": m.get("compat_note", ""),
                }
                for m in core.catalog(game)
            ]
            return self._json(200, {"mods": mods, "game": game})
        if p == "/api/plan":
            ids = [x for x in parse_qs(u.query).get("ids", [""])[0].split(",") if x]
            return self._json(200, core.plan(ids, parse_qs(u.query).get("game", [None])[0]))
        if p.startswith("/api/job/"):
            j = JOBS.get(p.rsplit("/", 1)[-1])
            return (
                self._json(200, j) if j else self._json(404, {"error": "no such job"})
            )
        return self._json(404, {"error": "not found"})

    # ------------------------------------------------------------------ POST
    def _post(self):
        p = urlparse(self.path).path
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}") if n else {}
        except ValueError:
            return self._json(400, {"error": "request body is not JSON"})
        game = body.get("for") or None  # which game the page shows; "game" is init's folder
        if p == "/api/select":
            core.select_game(game)
            return self._json(200, {"active": game})
        if p == "/api/choices":
            core.save_choices(game, body.get("selected", []), body.get("overrides", {}))
            return self._json(200, {"saved": True})
        if p == "/api/init":
            jid = _start_job(
                lambda log: core.init_install(
                    body.get("game", ""),
                    body.get("modded") or None,
                    body.get("originals") or None,
                    bool(body.get("no_rename")),
                    bool(body.get("force")),
                    log=log,
                    expect=game,
                )
            )
            return self._json(200, {"job": jid})
        if p == "/api/build":
            ids = body.get("ids", [])
            ov = body.get("overrides", {})
            return self._json(
                200,
                {"job": _start_job(lambda log: core.build(ids, overrides=ov, log=log, game=game))},
            )
        if p == "/api/launch":
            try:
                return self._json(200, core.launch(game))
            except Exception as e:
                return self._json(400, {"error": str(e)})
        if p == "/api/restore":
            try:
                return self._json(200, core.restore(game))
            except Exception as e:
                return self._json(400, {"error": str(e)})
        return self._json(404, {"error": "not found"})


class Server(ThreadingHTTPServer):
    # On Windows this option lets a second copy take a port that is already in use.
    allow_reuse_address = os.name != "nt"


def _bind(host, port):
    srv = Server((host, port), Handler)
    port = srv.server_address[1]
    ALLOWED_HOSTS.update({"%s:%d" % (host, port), "localhost:%d" % port})
    return srv, "http://%s:%d/" % (host, port)


def _working():
    return any(j["state"] == "running" for j in list(JOBS.values()))


def _open_browser(url):
    try:
        webbrowser.open(url)
    except Exception:  # noqa: BLE001 - the address is printed as well
        pass


def serve(host="127.0.0.1", port=8765, open_browser=True, window=True):
    """Show the page in an app window until it is closed. Without one (`window` off, or none
    available) open it in the browser and serve until interrupted."""
    debuglog.install("web UI")
    try:
        srv, url = _bind(host, port)
        running = None
    except OSError:
        # Port busy: almost certainly another Mod Builder. A window gets a port of its own, as
        # the busy one may belong to an older version; core locks an install while it works on it.
        srv, running = None, "http://%s:%d/" % (host, port)
    if window:
        if srv is None:
            srv, url = _bind(host, 0)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        shown = appwindow.run(url, busy=_working)
        if shown or running:
            srv.shutdown()
            srv.server_close()
        if shown:
            return
    if running:
        # In the browser a second copy would just be left running, so show the first one. For
        # a deliberate second instance (e.g. a different game copy), pass --port.
        print(
            "Mod Builder already appears to be running at %s -- opening that.\n"
            "(If something else is using port %d, close it or pass --port.)"
            % (running, port)
        )
        if open_browser:
            _open_browser(running)
        return
    print("bwa-mod web UI -> %s   (Ctrl-C to stop)" % url)
    print("debug log: %s" % debuglog.PATH)
    if open_browser:
        _open_browser(url)
    try:
        if window:  # already being served
            threading.Event().wait()
        else:
            srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


def main(argv=None):
    import argparse

    ap = argparse.ArgumentParser(prog="bwa-mod-gui")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--browser", action="store_true", help="use the browser instead of an app window")
    ap.add_argument("--no-browser", action="store_true", help="only serve the page; open nothing")
    ap.add_argument("--check", action="store_true", help="check that nothing is missing, then exit")
    a = ap.parse_args(argv)
    if a.check:
        try:
            core.check_parts()
        except Exception:  # an uncaught one would wait behind an error box
            debuglog.record("the self-check failed")
            sys.exit(1)
        return
    serve(port=a.port, open_browser=not a.no_browser, window=not (a.browser or a.no_browser))


if __name__ == "__main__":
    main()
