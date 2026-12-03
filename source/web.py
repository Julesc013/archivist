"""Small loopback-only GUI adapter. Exact static routes; same application operations."""

from __future__ import annotations
import json
import secrets
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from .application import Application, READ_ACTIONS
from .jobs import Coordinator
from .store import remember_workspace
from .util import Problem, canonical, require

STATIC = Path(__file__).with_name("static")
ASSETS = {
    "/": "index.html",
    "/bootstrap.js": "bootstrap.js",
    "/app.js": "app.js",
    "/app.css": "app.css",
}


# Kept as the transport-facing name for the established internal API.
Tasks = Coordinator


def make_server(app, port=8765):
    token = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        server_version = "Archivist"

        def log_message(self, *args):
            pass

        def valid_host(self):
            return self.headers.get("Host") in (
                f"127.0.0.1:{self.server.server_port}",
                f"localhost:{self.server.server_port}",
            )

        def reply(self, value, status=200):
            raw = canonical(value)
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.headers_common(len(raw))
            self.end_headers()
            self.wfile.write(raw)

        def headers_common(self, length):
            self.send_header("Content-Length", str(length))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
            )

        def auth(self, write=False):
            require(self.valid_host(), "HOST", "Unrecognised Host header")
            require(
                secrets.compare_digest(self.headers.get("X-AP20-Token", ""), token),
                "TOKEN",
                "Missing local session token",
            )
            origin = self.headers.get("Origin")
            require(
                origin is None
                or origin
                in (
                    f"http://127.0.0.1:{self.server.server_port}",
                    f"http://localhost:{self.server.server_port}",
                ),
                "ORIGIN",
                "Cross-origin requests are not accepted",
            )
            require(
                self.headers.get("Sec-Fetch-Site") not in ("cross-site",),
                "ORIGIN",
                "Cross-site requests are not accepted",
            )

        def do_GET(self):
            try:
                require(self.valid_host(), "HOST", "Unrecognised Host header")
                path = urllib.parse.urlsplit(self.path).path
                if path in ASSETS:
                    raw = (STATIC / ASSETS[path]).read_bytes()
                    if path == "/":
                        with tasks.lock:
                            raw = raw.replace(b"__SESSION_TOKEN__", token.encode()).replace(
                                b"__WORKSPACE_GENERATION__", tasks.workspace_generation.encode()
                            )
                    self.send_response(200)
                    self.send_header(
                        "Content-Type",
                        {
                            "/": "text/html; charset=utf-8",
                            "/app.js": "text/javascript; charset=utf-8",
                            "/bootstrap.js": "text/javascript; charset=utf-8",
                            "/app.css": "text/css; charset=utf-8",
                        }[path],
                    )
                    self.headers_common(len(raw))
                    self.end_headers()
                    self.wfile.write(raw)
                    return
                self.auth()
                generation = self.headers.get("X-AP20-Workspace", "")
                if path == "/api/tasks":
                    return self.reply(tasks.list(workspace_generation=generation))
                if path.startswith("/api/task/"):
                    value = tasks.list(path.rsplit("/", 1)[-1], workspace_generation=generation)
                    require(value, "TASK", "Task not found")
                    return self.reply(value[0])
                if path == "/api/read":
                    q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                    action = q.get("action", [""])[0]
                    require(action in READ_ACTIONS, "ACTION", "Unsupported read action")
                    raw = q.get("args", ["{}"])[0]
                    require(len(raw) <= 65536, "REQUEST_SIZE", "Read query is too large")
                    return self.reply(tasks.bound_app(generation).call(action, json.loads(raw)))
                return self.reply(
                    {"error": {"code": "NOT_FOUND", "message": "Route not found"}}, 404
                )
            except Exception as exc:
                self.error_response(exc)

        def do_POST(self):
            try:
                self.auth(True)
                require(
                    self.headers.get("Content-Type", "").split(";")[0] == "application/json",
                    "CONTENT_TYPE",
                    "JSON body required",
                )
                n = int(self.headers.get("Content-Length", "0"))
                require(
                    0 < n <= 1024 * 1024, "REQUEST_SIZE", "Request body must be 1 byte to 1 MiB"
                )
                body = json.loads(self.rfile.read(n))
                require(isinstance(body, dict), "BODY", "JSON object required")
                generation = self.headers.get("X-AP20-Workspace", "")
                if self.path == "/api/task":
                    extra = (
                        {"idempotency_key": body["idempotency_key"]}
                        if "idempotency_key" in body
                        else {}
                    )
                    return self.reply(
                        {
                            "task_id": tasks.submit(
                                body["action"],
                                body.get("args", {}),
                                generation,
                                **extra,
                            )
                        },
                        202,
                    )
                if self.path == "/api/cancel":
                    return self.reply(tasks.cancel(body["id"], workspace_generation=generation))
                if self.path == "/api/job-control":
                    return self.reply(tasks.control(body["id"], body["action"], generation))
                if self.path == "/api/preferences":
                    return self.reply(tasks.bound_app(generation).call("set_preferences", body))
                if self.path == "/api/workspace":
                    with tasks.lock:
                        tasks.require_workspace(generation)
                        require(
                            not tasks.busy(),
                            "BUSY",
                            "Finish or cancel current work before changing workspace",
                        )
                        candidate = Path(body["path"])
                        require(
                            (candidate / "workspace.sqlite").is_file(),
                            "WORKSPACE",
                            "Choose an existing supported workspace",
                        )
                        replacement = Application(candidate)
                        result = replacement.call("status")
                        next_generation = secrets.token_urlsafe(24)
                        result["workspace_generation"] = next_generation
                        # Publish only after every fallible preparation step succeeds.
                        tasks.switch_app(replacement, lambda: remember_workspace(candidate))
                        tasks.workspace_generation = next_generation
                    return self.reply(result)
                if self.path == "/api/stop":
                    with tasks.lock:
                        tasks.require_workspace(generation)
                        require(
                            not tasks.busy(),
                            "BUSY",
                            "Finish or cancel active work before stopping the service",
                        )
                        tasks.closed = True
                    try:
                        self.reply({"stopping": True})
                    finally:
                        # This ThreadingHTTPServer handler is not serve_forever's
                        # thread. A disconnected client must not cancel shutdown.
                        self.server.shutdown()
                    return
                self.reply({"error": {"code": "NOT_FOUND", "message": "Route not found"}}, 404)
            except Exception as exc:
                self.error_response(exc)

        def error_response(self, exc):
            problem = (
                exc.record()
                if isinstance(exc, Problem)
                else {"code": type(exc).__name__, "message": str(exc)}
            )
            self.reply(
                {"error": problem},
                403 if getattr(exc, "code", "") in ("TOKEN", "HOST", "ORIGIN") else 400,
            )

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    try:
        tasks = Tasks(app)
    except BaseException:
        server.server_close()
        raise
    server.daemon_threads = True
    server.tasks = tasks
    server.session_token = token
    return server


def serve(app, port=8765, open_browser=True):
    # Never silently attach to an older application or a different workspace.
    server = None
    for candidate in [port] if port == 0 else range(port, port + 10):
        try:
            server = make_server(app, candidate)
            break
        except OSError:
            if port == 0:
                raise
    require(server is not None, "PORT", "No free loopback port in the selected range")
    url = f"http://127.0.0.1:{server.server_port}/"
    print(
        "Archivist\nWorkspace: "
        + str(app.workspace)
        + "\nGUI: "
        + url
        + "\nKeep this process open. Ctrl+C stops it; the GUI also has File → Quit.",
        flush=True,
    )
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        server.tasks.close()
