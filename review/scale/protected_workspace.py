"""Open and reopen a real workspace with modelled source-volume identities.

Use the target checkout and its tests on PYTHONPATH. All folders are temporary.
"""

from __future__ import annotations

import json
from pathlib import Path
import platform
import threading
import urllib.request
from contextlib import contextmanager
from unittest import mock

from approval_helpers import approved_call
from test_source_media_policy import SourceMediaPolicyTests

from archivist import __commit__, intent_files, source_media, source_media_native, workspace_access
from archivist.util import Problem, canonical
from archivist.web import make_server


@contextmanager
def local_service(control):
    server = make_server(None, 0, workspace=control)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def post(route, data):
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_port}/api/{route}",
            data=canonical(data),
            headers={
                "Content-Type": "application/json",
                "X-AP20-Token": server.session_token,
                "X-AP20-Workspace": server.tasks.workspace_generation,
            },
        )
        with urllib.request.urlopen(request, timeout=120) as response:
            return json.load(response)

    try:
        yield server, post
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
        server.tasks.close()
        workspace_access.revoke(control)


def exercise(fixture, count):
    roots = []
    for i in range(count):
        root = fixture.source_disk / ("volume-%05d-" % i + "é" * 64)
        root.mkdir()
        roots.append(str(root))

    def observed(path, *, device=False):
        identity = fixture.observe(path, device=device)
        path = Path(path)
        if fixture.source_disk in path.parents:
            volume = path.relative_to(fixture.source_disk).parts[0]
            identity.update(volume=volume, backing=["model:" + volume])
        return identity

    body = dict(path=str(fixture.control), protected_sources=roots)
    assert len(canonical(body)) > 65536
    saved = fixture.output / "operation.json"
    rounds = []
    with mock.patch.object(source_media_native, "observe", observed):
        for initial in (True, False):
            with local_service(fixture.control) as (server, post):
                review = post("workspace-review", body if initial else dict(path=body["path"]))
                assert [r["root"] for r in review["source_protection"]["assignments"]] == roots
                assert fixture.control.exists() != initial
                chosen = body if initial else dict(path=body["path"])
                opened = post("workspace", dict(chosen, approval=review["approval"]))
                assert opened["workspace"] == body["path"]
                policy = source_media.read(fixture.control)
                assert policy == review["source_protection"]
                app = server.tasks.app
                operation = post("describe", dict(action="status", arguments={}))["command"]
                intent = operation["decoded_intent"]
                assert operation["file_exportable"] and not operation["copyable"]
                assert intent["protected_sources"] == roots
                if initial:
                    result = approved_call(
                        app, "export_intent", dict(output=str(saved), intent=intent)
                    )
                    assert not result["execution_approved"]
                assert intent_files.read(saved) == intent
                target = Path(roots[-1]) / "unrelated"
                try:
                    source_media.require_targets([dict(path=str(target), role="staging")], policy)
                except Problem as rejected:
                    assert rejected.code == "SOURCE_MEDIA_PROTECTED"
                    assert rejected.detail["source"] == roots[-1] and not target.exists()
                else:
                    raise AssertionError("Last protected disk was accepted for staging")
                rounds.append(dict(initial=initial, revision=policy["revision"], last_refused=True))
    assert all(not list(Path(path).iterdir()) for path in roots)
    return dict(
        commit=__commit__,
        platform=platform.platform(),
        python=platform.python_version(),
        native_devices=False,
        directories=count,
        request_bytes=len(canonical(body)),
        policy_bytes=(fixture.control / source_media.FILENAME).stat().st_size,
        operation_bytes=saved.stat().st_size,
        rounds=rounds,
    )


if __name__ == "__main__":
    fixture = SourceMediaPolicyTests()
    fixture.setUp()
    try:
        report = exercise(fixture, 640)
    finally:
        fixture.tearDown()
    assert not fixture.root.exists()
    print(json.dumps(dict(report, cleanup=True)))
