"""Small loopback-only GUI adapter. Exact static routes; same application operations."""

from __future__ import annotations
import json
import re
import secrets
import sqlite3
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import TCPServer
from pathlib import Path
from .application import Application, READ_ACTIONS
from . import forecast, settings, resources
from .folder_picker import choose_archive, choose_folder, storage_locations
from .jobs import Coordinator, control_options
from .store import default_workspace
from .util import Problem, aggregate_bytes, bytes_value, canonical, require

STATIC = Path(__file__).with_name("static")
ASSETS = {
    "/": "index.html",
    "/bootstrap.js": "bootstrap.js",
    "/app.js": "app.js",
    "/acquisition.js": "acquisition.js",
    "/app.css": "app.css",
}


MAX_BROWSER_INTEGER = (1 << 53) - 1


def desktop_values(value):
    """Keep exact integers in browser JSON without changing signed evidence."""
    if isinstance(value, dict):
        return {k: desktop_values(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [desktop_values(v) for v in value]
    if type(value) is int and abs(value) > MAX_BROWSER_INTEGER:
        return str(value)
    return value


def _node_id(value):
    if value is None:
        return None
    if (
        isinstance(value, str)
        and 1 <= len(value) <= 19
        and value.isascii()
        and value.isdecimal()
        and not value.startswith("0")
    ):
        value = int(value)
        require(value < 2**63, "NODE", "Node ID exceeds the catalogue range")
        return value
    require(
        type(value) is int and 0 < value <= MAX_BROWSER_INTEGER,
        "NODE",
        "Use decimal text for node IDs beyond the browser integer range",
    )
    return value


def _desktop_amount(amount):
    if amount is None or (type(amount) is int and 0 <= amount <= MAX_BROWSER_INTEGER):
        return amount
    require(
        isinstance(amount, str)
        and 0 < len(amount) <= 39
        and amount.isascii()
        and amount.isdecimal(),
        "CAPACITY",
        "Use exact decimal bytes for large amounts",
    )
    return aggregate_bytes(amount)


def _desktop_medium(row):
    """Only the four byte fields and an optional reserve percentage are numeric."""
    require(isinstance(row, dict), "MEDIA", "Expected a medium description")
    values = dict(row)
    for field in ("capacity", "max_file", "occupied", "reserve"):
        amount = row.get(field)
        if amount is None or (type(amount) is int and 0 <= amount <= MAX_BROWSER_INTEGER):
            continue
        if field == "reserve" and isinstance(amount, str) and amount.endswith("%"):
            # Round once to the nearest byte, including on ES2017 clients.
            raw = amount[:-1]
            cap = values.get("capacity")
            require(
                type(cap) is int and len(raw) <= 40 and re.fullmatch(r"[0-9]+(?:[.][0-9]+)?", raw),
                "CAPACITY",
                "Invalid media reserve percentage",
            )
            whole, _, fraction = raw.partition(".")
            numerator = int(whole + fraction)
            denominator = 100 * 10 ** len(fraction)
            require(numerator < denominator, "CAPACITY", "Reserve must be below 100 percent")
            reserve = (cap * numerator + denominator // 2) // denominator
            require(reserve < cap, "CAPACITY", "Reserve leaves no usable bytes")
            values[field] = reserve
        else:
            values[field] = _desktop_amount(amount)
    return values


def _job_expectations(body):
    values = control_options(body)
    number = values.get("expected_generation")
    if isinstance(number, str) and number.isascii() and number.isdecimal() and len(number) <= 19:
        values["expected_generation"] = int(number)
    elif type(number) is int:
        require(
            number <= MAX_BROWSER_INTEGER, "JOB_CONTROL", "Send large generations as decimal text"
        )
    return values


def desktop_arguments(action, args):
    # Decode only typed selection fields. Numeric-looking paths, member
    # names, digests and unrelated options must retain their original types.
    if not isinstance(args, dict):
        return args
    if action in ("settings_update", "preflight_settings_update") and isinstance(
        args.get("changes"), dict
    ):
        changes = {
            key: _desktop_amount(value)
            if key in settings.BY_KEY and settings.BY_KEY[key].unit == "bytes"
            else value
            for key, value in args["changes"].items()
        }
        return {**args, "changes": changes}
    if (
        action == "settings_resolve"
        and args.get("action") in ("scan", "plan", "preflight_scan", "preflight_plan")
        and "arguments" in args
    ):
        return {**args, "arguments": desktop_arguments(args["action"], args["arguments"])}
    if action in (
        "scan",
        "preflight_scan",
        "plan",
        "preflight_plan",
        "ram_plan",
        "export",
        "preflight_export",
    ):
        values = dict(args)
        if "workspace_reserve" in args and action in (
            "scan",
            "preflight_scan",
            "plan",
            "preflight_plan",
        ):
            values["workspace_reserve"] = _desktop_amount(args["workspace_reserve"])
        if action not in ("scan", "preflight_scan") and isinstance(args.get("policy"), dict):
            values["policy"] = {
                key: _desktop_amount(value) if key in settings.PLAN_BYTES else value
                for key, value in args["policy"].items()
            }
        return values
    if action in ("destination", "preflight_destination"):
        values = dict(args)
        for field in ("capacity", "max_file", "reserve"):
            if field in values:
                values[field] = _desktop_amount(values[field])
        return values
    if action == "staging_pool_save" and isinstance(args.get("members"), list):
        members = [
            {**item, "reserve": _desktop_amount(item["reserve"])}
            if isinstance(item, dict) and "reserve" in item
            else item
            for item in args["members"]
        ]
        return {**args, "members": members}
    if action in (
        "allocate",
        "collection_allocate",
        "freeze_allocation",
        "preflight_transport_write",
        "transport_write",
        "plan_review",
        "export_review",
        "preflight_export_review",
    ) and isinstance(args.get("media"), list):
        return {**args, "media": [_desktop_medium(m) for m in args["media"]]}
    if action in ("preflight_tape_capture", "tape_capture") and "max_bytes" in args:
        return {**args, "max_bytes": _desktop_amount(args["max_bytes"])}
    if action == "forecast":
        values = dict(args)
        for key in forecast.NUMBERS:
            value = args.get(key)
            if value is None:
                continue
            if type(value) is int and 0 <= value <= MAX_BROWSER_INTEGER:
                continue
            require(
                isinstance(value, str) and 0 < len(value) <= 40 and value.isascii(),
                "FORECAST_INPUT",
                "Use a whole number or decimal text for large amounts",
                field=key,
            )
            if key in ("logical_bytes", "archive_bytes"):
                values[key] = aggregate_bytes(value)
            elif key == "rate":
                values[key] = bytes_value(value)
            else:
                require(
                    value.isdecimal() and len(value) <= 19,
                    "FORECAST_INPUT",
                    "Enter a whole number",
                    field=key,
                )
                values[key] = int(value)
        return values
    if action == "browse" and "node_id" in args:
        return {**args, "node_id": _node_id(args["node_id"])}
    if action in ("revise", "preflight_revise") and isinstance(args.get("move"), dict):
        move = dict(args["move"])
        for key in ("node_ids", "keep_node_ids"):
            if isinstance(move.get(key), list):
                move[key] = [_node_id(n) for n in move[key]]
        return {**args, "move": move}
    return args


# Kept as the transport-facing name for the established internal API.
Tasks = Coordinator


class _LocalServer(ThreadingHTTPServer):
    def server_bind(self):
        # HTTPServer resolves the local hostname synchronously. The desktop
        # uses a fixed numeric loopback address, even on disconnected hosts.
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address


class PendingWorkspace:
    """In-memory startup state: no workspace locks, database or job journal."""

    def __init__(self, path, protected_sources=None, startup_notice=None):
        self.startup_notice = startup_notice
        self.protected_sources = None if protected_sources is None else list(protected_sources)
        self.workspace = Path(path) if path is not None else default_workspace()
        self.lock = threading.RLock()
        self.workspace_generation = secrets.token_urlsafe(24)
        self.closed = False
        self.app = None

    def checked_protection(self, provided=None):
        if self.protected_sources is not None:
            require(
                provided is None or provided == self.protected_sources,
                "SOURCE_MEDIA_STALE",
                "The launcher's explicit protected source roots cannot be replaced during startup",
            )
            return {"protected_sources": self.protected_sources}
        return {} if provided is None else {"protected_sources": provided}

    def require_workspace(self, generation):
        require(
            generation == self.workspace_generation,
            "WORKSPACE_CHANGED",
            "The workspace changed. Reload this page before submitting work; nothing was retried.",
        )

    def bound_app(self, generation):
        self.require_workspace(generation)
        require(
            False, "WORKSPACE_APPROVAL_REQUIRED", "Review and approve the control workspace first"
        )

    def list(self, *args, **kwargs):
        self.bound_app(kwargs.get("workspace_generation", ""))

    def submit(self, action, args, generation, **kwargs):
        self.bound_app(generation)

    def control(self, ident, action, generation):
        self.bound_app(generation)

    def cancel(self, ident, workspace_generation=None):
        self.bound_app(workspace_generation)

    def busy(self):
        return False

    def close(self):
        self.closed = True


def make_server(
    app=None,
    port=8765,
    *,
    workspace=None,
    protected_sources=None,
    startup_notice=None,
    auto_default=False,
):
    token = secrets.token_urlsafe(32)
    lifecycle_lock = threading.RLock()
    preference_writes = 0
    picker = threading.Lock()
    incoming = resources.Capacity()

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
            raw = canonical(desktop_values(value))
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.finish_reply(raw)

        def finish_reply(self, raw):
            self.headers_common(len(raw))
            try:
                self.end_headers()
                self.wfile.write(raw)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                # The tab closed during delivery. Never send a second response
                # or change the outcome of an operation that already ran.
                self.close_connection = True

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

        def workspace_review(self, generation, body):
            require(
                set(body) <= {"path", "protected_sources"},
                "ARGUMENTS",
                "Unknown workspace review fields",
            )
            with lifecycle_lock, tasks.lock:
                tasks.require_workspace(generation)
                require(not tasks.busy(), "BUSY", "Finish or cancel work before changing workspace")
                candidate = body.get(
                    "path", str(tasks.app.workspace if tasks.app else tasks.workspace)
                )
                require(
                    isinstance(candidate, str) and candidate and "\0" not in candidate,
                    "WORKSPACE",
                    "Choose a workspace directory",
                )
                protection = {}
                if "protected_sources" in body:
                    require(
                        isinstance(body["protected_sources"], list),
                        "ARGUMENTS",
                        "Choose an explicit list of protected source directories",
                    )
                    protection["protected_sources"] = body["protected_sources"]
                if tasks.app is None:
                    protection = tasks.checked_protection(protection.get("protected_sources"))
                return Application.review_workspace(candidate, **protection)

        def read_action(self, generation, body):
            action = body.get("action")
            require(
                isinstance(action, str) and action in READ_ACTIONS,
                "ACTION",
                "Unsupported read action",
            )
            require(
                set(body) <= {"action", "args"} and isinstance(body.get("args", {}), dict),
                "ARGUMENTS",
                "Expected a read action and an argument object",
            )
            args = desktop_arguments(action, body.get("args", {}))
            # A retained proposal changes the service lifetime. Only the job
            # coordinator can serialize it with workspace switch and quit.
            if action == "ram_plan":
                require(
                    not {"retain", "project", "recover_job"}.intersection(args),
                    "RAM_OPTIONS",
                    "Submit retained RAM work as a job",
                )
            return tasks.bound_app(generation).call(action, args)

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
                            "/acquisition.js": "text/javascript; charset=utf-8",
                            "/bootstrap.js": "text/javascript; charset=utf-8",
                            "/app.css": "text/css; charset=utf-8",
                        }[path],
                    )
                    self.finish_reply(raw)
                    return
                self.auth()
                generation = self.headers.get("X-AP20-Workspace", "")
                if path == "/api/session":
                    with lifecycle_lock, tasks.lock:
                        tasks.require_workspace(generation)
                        return self.reply(
                            {
                                "workspace_approved": tasks.app is not None,
                                "workspace": str(
                                    tasks.app.workspace if tasks.app else tasks.workspace
                                ),
                                "workspace_generation": tasks.workspace_generation,
                                **(
                                    {"startup_notice": tasks.startup_notice}
                                    if tasks.app is None and tasks.startup_notice
                                    else {}
                                ),
                                **(
                                    {"protected_sources": tasks.protected_sources}
                                    if tasks.app is None and tasks.protected_sources is not None
                                    else {}
                                ),
                            }
                        )
                if path == "/api/workspace-review":
                    q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                    body = {}
                    if "path" in q:
                        body["path"] = q["path"][0]
                    if "protected_sources" in q:
                        body["protected_sources"] = json.loads(q["protected_sources"][0])
                    return self.reply(self.workspace_review(generation, body))
                if path == "/api/tasks":
                    rows = tasks.list(workspace_generation=generation)
                    if self.headers.get("X-AP20-Desktop") == "1":
                        # Keep ordinary job-list clients unchanged. Check the binding
                        # again after the journal read, which can outlive a switch.
                        project = tasks.bound_app(generation).trials.status()
                        return self.reply({"tasks": rows, "ram": project})
                    return self.reply(rows)
                if path.startswith("/api/task/"):
                    value = tasks.list(path.rsplit("/", 1)[-1], workspace_generation=generation)
                    require(value, "TASK", "Task not found")
                    return self.reply(value[0])
                if path == "/api/read":
                    q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                    body = {
                        "action": q.get("action", [""])[0],
                        "args": json.loads(q.get("args", ["{}"])[0]),
                    }
                    return self.reply(self.read_action(generation, body))
                return self.reply(
                    {"error": {"code": "NOT_FOUND", "message": "Route not found"}}, 404
                )
            except Exception as exc:
                self.error_response(exc)

        def do_POST(self):
            with incoming.claim("requests") as request:
                self._post(request)

        def read_body(self, request, n):
            require(n > 0, "REQUEST_SIZE", "Request body is empty")
            self.connection.settimeout(10)
            if n <= resources.KIB:
                # Keep small stop requests independent of larger submissions.
                raw = self.rfile.read(n)
                self.auth(True)
                return raw
            try:
                self.auth(True)
                allowance = resources.window(fresh=True).queue
                require(
                    request.resize(n, allowance),
                    "REQUEST_SIZE",
                    "Request exceeds available memory. Wait for other requests or reduce the selection.",
                    requested=n,
                    allowance=allowance,
                )
            except Problem:
                # An unread body can abort the error response on Windows.
                # Drain ordinary rejected requests without buffering the body.
                if n <= resources.MIB:
                    while n:
                        block = self.rfile.read(min(n, 8192))
                        if not block:
                            break
                        n -= len(block)
                raise
            # Grow with received data, never preallocate a claimed length.
            raw = bytearray()
            chunk = resources.transfer_bytes()
            while len(raw) < n:
                block = self.rfile.read(min(n - len(raw), chunk))
                if not block:
                    break
                raw.extend(block)
            return raw

        def _post(self, request):
            nonlocal tasks, preference_writes
            try:
                n = int(self.headers.get("Content-Length", "0"))
                raw = self.read_body(request, n)
                require(len(raw) == n, "REQUEST_SIZE", "Incomplete request body")
                require(
                    self.headers.get("Content-Type", "").split(";")[0] == "application/json",
                    "CONTENT_TYPE",
                    "JSON body required",
                )
                body = json.loads(raw)
                del raw
                require(isinstance(body, dict), "BODY", "JSON object required")
                generation = self.headers.get("X-AP20-Workspace", "")
                if self.path == "/api/workspace-review":
                    return self.reply(self.workspace_review(generation, body))
                if self.path == "/api/read":
                    return self.reply(self.read_action(generation, body))
                if self.path == "/api/drives":
                    require(not body, "ARGUMENTS", "Drive suggestions take no arguments")
                    with lifecycle_lock, tasks.lock:
                        tasks.require_workspace(generation)
                    paths = storage_locations()
                    with lifecycle_lock, tasks.lock:
                        tasks.require_workspace(generation)
                        return self.reply({"locations": paths})
                if self.path in ("/api/choose-folder", "/api/choose-archive"):
                    require(not body, "ARGUMENTS", "The desktop chooser takes no arguments")
                    with lifecycle_lock, tasks.lock:
                        tasks.require_workspace(generation)
                    require(picker.acquire(False), "BUSY", "A folder chooser is already open")
                    try:
                        path = (
                            choose_archive()
                            if self.path == "/api/choose-archive"
                            else choose_folder()
                        )
                    finally:
                        picker.release()
                    # Never hold the workspace lock while waiting for a person.
                    with lifecycle_lock, tasks.lock:
                        tasks.require_workspace(generation)
                        return self.reply({"path": path})
                if self.path == "/api/describe":
                    # The pure path is available before workspace approval. It
                    # must never call Application.call, preflight or Tasks.submit.
                    with lifecycle_lock, tasks.lock:
                        tasks.require_workspace(generation)
                        require(
                            set(body) <= {"action", "arguments", "previous_digest", "draft"},
                            "ARGUMENTS",
                            "Unknown operation description fields",
                        )
                        options = {
                            "previous_digest": body.get("previous_digest"),
                            "draft": body.get("draft"),
                        }
                        if tasks.app is None:
                            result = Application.describe_unopened(
                                body.get("action"),
                                desktop_arguments(body.get("action"), body.get("arguments", {})),
                                workspace=str(tasks.workspace),
                                **options,
                            )
                        else:
                            result = tasks.app.describe_operation(
                                body.get("action"),
                                desktop_arguments(body.get("action"), body.get("arguments", {})),
                                **options,
                            )
                        return self.reply(result)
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
                                desktop_arguments(body["action"], body.get("args", {})),
                                generation,
                                **extra,
                            )
                        },
                        202,
                    )
                if self.path == "/api/cancel":
                    return self.reply(
                        tasks.cancel(
                            body["id"], workspace_generation=generation, **_job_expectations(body)
                        )
                    )
                if self.path == "/api/job-control":
                    return self.reply(
                        tasks.control(
                            body["id"], body["action"], generation, **_job_expectations(body)
                        )
                    )
                if self.path == "/api/preferences":
                    # Switching may proceed once this request has captured
                    # its original workspace. Shutdown must leave it time to finish.
                    with lifecycle_lock, tasks.lock:
                        owner = tasks.bound_app(generation)
                        require(not tasks.closed, "CLOSED", "The local service is stopping")
                        preference_writes += 1
                    try:
                        result = owner.call("set_preferences", body)
                    finally:
                        with lifecycle_lock:
                            preference_writes -= 1
                    return self.reply(result)
                if self.path == "/api/workspace":
                    with lifecycle_lock, tasks.lock:
                        tasks.require_workspace(generation)
                        require(
                            not tasks.busy(),
                            "BUSY",
                            "Finish or cancel current work before changing workspace",
                        )
                        candidate = Path(body["path"])
                        pending = tasks.app is None
                        if not pending:
                            require(
                                tasks.app.trials.status()["state"] == "empty",
                                "RAM_ACTIVE",
                                "Close the RAM project before opening another workspace",
                            )
                            require(
                                (candidate / "workspace.sqlite").is_file(),
                                "WORKSPACE",
                                "Choose an existing supported workspace",
                            )
                        next_generation = secrets.token_urlsafe(24)
                        protection = (
                            {"protected_sources": body["protected_sources"]}
                            if "protected_sources" in body
                            else {}
                        )
                        if pending:
                            protection = tasks.checked_protection(
                                protection.get("protected_sources")
                            )
                        replacement = Application(
                            candidate, workspace_approval=body.get("approval"), **protection
                        )
                        result = replacement.call("status")
                        result["workspace_generation"] = next_generation
                        # Preparing the next coordinator may fail. Keep the old
                        # binding until all preparation has completed successfully.
                        if pending:
                            replacement_tasks = Tasks(replacement)
                            replacement_tasks.workspace_generation = next_generation
                            tasks.close()
                            tasks = replacement_tasks
                            self.server.tasks = tasks
                        else:
                            tasks.switch_app(replacement)
                            tasks.workspace_generation = next_generation
                    return self.reply(result)
                if self.path == "/api/stop":
                    if tasks.app is not None:
                        tasks.wait_for_receipts(generation)
                    with lifecycle_lock, tasks.lock:
                        tasks.require_workspace(generation)
                        require(
                            not preference_writes and not tasks.busy(),
                            "BUSY",
                            "Finish or cancel active work before stopping the service",
                        )
                        if tasks.app is not None:
                            require(
                                tasks.app.trials.status()["state"] in ("empty", "saved"),
                                "RAM_ACTIVE",
                                "Open the RAM project and save or discard unsaved work before quitting",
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

    server = _LocalServer(("127.0.0.1", port), Handler)
    try:
        if auto_default:
            from .desktop import open_default_tasks
            from . import workspace_access

            try:
                tasks = open_default_tasks(workspace)
            except (Problem, OSError, sqlite3.Error, ValueError) as exc:
                workspace_access.revoke(workspace)
                tasks = PendingWorkspace(
                    workspace, protected_sources, "Automatic startup declined: " + str(exc)
                )
        else:
            tasks = (
                Tasks(app)
                if app is not None
                else PendingWorkspace(workspace, protected_sources, startup_notice)
            )
    except BaseException:
        server.server_close()
        raise
    server.daemon_threads = True
    server.tasks = tasks
    server.session_token = token
    return server


def serve(
    app=None,
    port=8765,
    open_browser=True,
    *,
    workspace=None,
    protected_sources=None,
    startup_notice=None,
    auto_default=False,
):
    # Never silently attach to an older application or a different workspace.
    server = None
    for candidate in [port] if port == 0 else range(port, port + 10):
        try:
            server = make_server(
                app,
                candidate,
                workspace=workspace,
                protected_sources=protected_sources,
                startup_notice=startup_notice,
                auto_default=auto_default,
            )
            break
        except OSError:
            if port == 0:
                raise
    require(server is not None, "PORT", "No free loopback port in the selected range")
    url = f"http://127.0.0.1:{server.server_port}/"
    print(
        "Archivist\nWorkspace: "
        + str(
            server.tasks.app.workspace if server.tasks.app is not None else server.tasks.workspace
        )
        + "\nGUI: "
        + url
        + (
            "\nReview and approve the control workspace in the browser before it is opened."
            if server.tasks.app is None
            else ""
        )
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
