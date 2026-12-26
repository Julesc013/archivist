"""Reviewed application operations over the explicit experimental Linux adapter."""

from __future__ import annotations
import hashlib
import json
from pathlib import Path

from . import destinations, linux_tape, storage_capabilities, transport_reader
from .progress import Progress
from .util import MAX_AGGREGATE, Problem, digest, no_links, require, root_identity


def _source(store, image, progress):
    root = no_links(Path(image))
    report = transport_reader.inspect_volume(root, progress=progress.recovery_callback())
    require(
        report["state"] == "READBACK_VERIFIED",
        "NATIVE_IMAGE",
        "Native writing requires a complete verified transport image",
    )
    # An arbitrary re-sealed transport image has not necessarily passed decoded
    # archive verification. Tie native writes to this workspace's successful
    # image creation or transport-read/content-verification event.
    # Any exact match suffices. Walk the rowid index backwards so the database
    # need not sort or spool historical result documents before the first check.
    event = None
    for row in store.db.execute(
        "SELECT id,kind,result FROM operations WHERE state='COMPLETE' "
        "AND kind IN ('transport_write','transport_read') ORDER BY rowid DESC"
    ):
        progress.check()
        value = json.loads(row["result"])
        volumes = (
            value.get("volumes", [])
            if row["kind"] == "transport_write"
            else [value.get("volume", {})]
        )
        for volume in volumes:
            if (
                volume.get("volume_id") == report["volume_id"]
                and volume.get("terminal_sha256") == report.get("terminal_sha256")
                and volume.get("bootstrap_sha256") == report["bootstrap_sha256"]
            ):
                event = row["id"]
                break
        if event:
            break
    require(
        event is not None,
        "NATIVE_CONTENT_EVIDENCE",
        "Create this image in this workspace or run transport-read to verify its recovered archive contents first; no matching verification event was found",
    )
    device = transport_reader.read_record(root / "DEVICE.json")
    count = len(report["groups"]) + 2
    marks = []
    for position in range(count):
        mark = transport_reader.read_record(root / "tape" / ("%06d.mark.json" % position))
        marks.append({"position": position, "bytes": mark["bytes"], "sha256": mark["sha256"]})
    return root, report, device, marks, event


def _check_opt_in(experimental, blank_medium=None):
    require(
        experimental is True,
        "NATIVE_OPT_IN",
        "Native tape control is experimental and requires explicit per-operation enablement",
    )
    if blank_medium is not None:
        require(
            blank_medium is True,
            "NATIVE_NEW_MEDIUM",
            "Explicitly designate a new empty medium; existing media are never overwritten or appended",
        )


def _selection(observed):
    return {
        "identity": linux_tape._identity_fields(observed),
        "status": {
            key: value
            for key, value in observed["status"].items()
            if key != "recovered_errors_since_query"
        },
        "encryption": observed["encryption"],
        "driver_options": observed["driver_options"],
        "position_lost_in_reset": observed["position_lost_in_reset"],
    }


def _image_budget(marker, field):
    """Native captures can omit the image writer's advisory budgets."""
    wide = field + "_decimal"
    if wide not in marker:
        return marker.get(field)
    text = marker[wide]
    require(
        field not in marker
        and isinstance(text, str)
        and 20 < len(text) <= len(str(MAX_AGGREGATE))
        and text.isascii()
        and text.isdecimal()
        and not text.startswith("0")
        and int(text) <= MAX_AGGREGATE,
        "NATIVE_IMAGE",
        "Invalid decimal image budget",
    )
    return int(text)


def preflight_write(
    store,
    image,
    device,
    expected_drive_serial,
    expected_medium_serial,
    blank_medium=False,
    experimental=False,
    progress=None,
):
    progress = progress or Progress()
    _check_opt_in(experimental, blank_medium)
    root, report, marker, files, event = _source(store, image, progress)
    capacity = _image_budget(marker, "capacity")
    reserve = _image_budget(marker, "reserve")
    progress.phase("Inspect native tape", None, "queries")
    with linux_tape.LinuxTape(device, check_cancel=progress.check) as session:
        observed = session.bind(expected_drive_serial, expected_medium_serial, writing=True)
    selection = {
        "image": str(root),
        "image_identity": root_identity(root),
        "volume_id": report["volume_id"],
        "terminal_sha256": report["terminal_sha256"],
        "files": files,
        "content_verification_event": event,
        "device": _selection(observed),
    }
    return {
        "operation": "tape_write",
        **selection,
        "approval": digest(selection),
        "required_bytes": sum(item["bytes"] for item in files),
        "configured_native_capacity": capacity,
        "configured_reserve": reserve,
        "blank_medium_proof": "After approval: position at logical EOD, require exact zero logical objects/filemarks, then verify rewind to BOT; no movement during preflight",
        "readback": "Separate sequential pass after synchronized volume closure; no automatic rewind after uncertain write",
        "staging_retained": True,
        "physical_tape_qualified": False,
        "experimental": True,
    }


def write(
    store,
    image,
    device,
    expected_drive_serial,
    expected_medium_serial,
    approval,
    blank_medium=False,
    experimental=False,
    progress=None,
):
    progress = progress or Progress()
    review = preflight_write(
        store,
        image,
        device,
        expected_drive_serial,
        expected_medium_serial,
        blank_medium,
        experimental,
        progress,
    )
    require(
        approval == review["approval"],
        "APPROVAL",
        "Native tape/source identity or state changed; review again",
        required=review["approval"],
    )
    with linux_tape.LinuxTape(device, writing=True, check_cancel=progress.check) as session:
        observed = session.bind(expected_drive_serial, expected_medium_serial, writing=True)
        require(
            _selection(observed) == review["device"],
            "NATIVE_CHANGED",
            "Tape attachment changed after preflight",
        )
        session.acquire()
        blank = session.prove_blank()
        acknowledged = []
        for item in review["files"]:
            progress.phase("Write native tape file", item["bytes"], "bytes")
            progress.set_overall(item["position"], len(review["files"]), "tape files")
            require(
                root_identity(Path(review["image"])) == review["image_identity"],
                "NATIVE_IMAGE_CHANGED",
                "Image attachment changed during native write",
            )
            source = no_links(Path(review["image"]) / "tape" / ("%06d.tar" % item["position"]))
            session.begin_file()
            sha, count = hashlib.sha256(), 0
            try:
                with source.open("rb") as stream:
                    while True:
                        progress.check()
                        data = stream.read(linux_tape.RECORD_BYTES)
                        if not data:
                            break
                        require(
                            len(data) % 512 == 0 and count + len(data) <= item["bytes"],
                            "NATIVE_IMAGE_CHANGED",
                            "Transport file framing changed during write",
                        )
                        amount = session.write_record(data)
                        require(
                            amount == len(data),
                            "NATIVE_UNCERTAIN",
                            "Short native write; do not append, rewind or rewrite this uncertain medium",
                            acknowledged_bytes=amount,
                        )
                        count += amount
                        sha.update(data)
                        progress.update(count)
                require(
                    count == item["bytes"] and sha.hexdigest() == item["sha256"],
                    "NATIVE_IMAGE_CHANGED",
                    "Source image changed; written tail remains uncertain",
                )
                progress.check()
                acknowledged.append(session.filemark(count, sha.hexdigest()))
            except BaseException:
                session.uncertain = True
                raise
        # Only a fully closed sequential write pass is eligible for repositioning.
        session.rewind()
        for item in review["files"]:
            progress.phase("Read back native tape", item["bytes"], "bytes")
            sha, count = hashlib.sha256(), 0
            session.recheck()
            while True:
                progress.check()
                data = session.read_record()
                if not data:
                    break
                count += len(data)
                require(
                    count <= item["bytes"],
                    "NATIVE_READBACK",
                    "Unexpected bytes beyond a native tape-file boundary",
                )
                sha.update(data)
                progress.update(count)
            require(
                count == item["bytes"] and sha.hexdigest() == item["sha256"],
                "NATIVE_READBACK",
                "Native filemark/length/checksum differs from the staged image",
            )
            after = session.status()
            require(
                after["file"] == item["position"] + 1 and after["block"] == 0,
                "NATIVE_POSITION",
                "Readback did not establish the expected filemark position",
            )
        extra = session.read_record()
        require(
            not extra,
            "NATIVE_READBACK",
            "Unexpected trailing native data after the terminal inventory",
        )
        require(
            session.status()["eod"],
            "NATIVE_READBACK",
            "End of recorded data was not established after the terminal file",
        )
        final = session.observe()
    return {
        "state": "NATIVE_TAPE_READBACK_VERIFIED",
        "volume_id": review["volume_id"],
        "terminal_sha256": review["terminal_sha256"],
        "content_verification_event": review["content_verification_event"],
        "native_observation": final,
        "files": acknowledged,
        "blank_medium_evidence": blank,
        "staging_retained": True,
        "unload_reload_verified": False,
        "physical_tape_qualified": False,
        "scope": "This native device session's written/readback bytes; no full-capacity, power-loss, retention or unloaded-media qualification is inferred",
    }


def preflight_capture(
    store,
    device,
    expected_drive_serial,
    expected_medium_serial,
    output,
    max_bytes,
    rewind=False,
    expected_volume=None,
    experimental=False,
    progress=None,
):
    progress = progress or Progress()
    _check_opt_in(experimental)
    require(
        type(rewind) is bool
        and type(max_bytes) is int
        and 10240 <= max_bytes <= linux_tape.MAX_CAPTURE_BYTES,
        "NATIVE_CAPTURE",
        "Use an explicit rewind choice and bounded byte limit",
    )
    if expected_volume is not None:
        transport_reader.identifier(expected_volume, 32)
    target = no_links(Path(output), missing_ok=True)
    require(
        target.parent.is_dir() and not target.exists(),
        "NATIVE_CAPTURE_OUTPUT",
        "Capture requires a NEW image directory under an existing parent",
    )
    destinations.destination_boundaries(store, target)
    storage = storage_capabilities.inspect_path(target.parent, "destination")
    require(
        storage["read_only"] is not True,
        "NATIVE_CAPTURE_READ_ONLY",
        "Capture destination is read-only",
    )
    required_bytes = linux_tape.capture_space_required(max_bytes)
    require(
        storage["free_bytes"] >= required_bytes,
        "NATIVE_CAPTURE_SPACE",
        "Capture bytes and bounded sidecars exceed observed destination free space",
        required_bytes=required_bytes,
    )
    # The current capture format stores complete tape files; no logical-object
    # splitting is silently substituted for a filesystem's maximum file length.
    require(
        storage["max_file_bytes"] is None
        or min(max_bytes, linux_tape.MAX_TAPE_FILE_BYTES) <= storage["max_file_bytes"],
        "NATIVE_CAPTURE_FILE_LIMIT",
        "Choose a capture bound within this filesystem's maximum object size",
    )
    progress.phase("Inspect native tape", None, "queries")
    with linux_tape.LinuxTape(device, check_cancel=progress.check) as session:
        observed = session.bind(
            expected_drive_serial, expected_medium_serial, require_bot=not rewind
        )
    selection = {
        "device": _selection(observed),
        "output": str(target),
        "output_parent_identity": root_identity(target.parent),
        "output_storage_binding": storage["binding"],
        "image_required_bytes": required_bytes,
        "max_bytes": max_bytes,
        "rewind": rewind,
        "expected_volume": expected_volume,
    }
    return {
        "operation": "tape_capture",
        **selection,
        "approval": digest(selection),
        "physical_tape_qualified": False,
        "experimental": True,
        "tape_data_write_requested": False,
        "position_changes": True,
    }


def capture(
    store,
    device,
    expected_drive_serial,
    expected_medium_serial,
    output,
    max_bytes,
    approval,
    rewind=False,
    expected_volume=None,
    experimental=False,
    progress=None,
):
    progress = progress or Progress()
    review = preflight_capture(
        store,
        device,
        expected_drive_serial,
        expected_medium_serial,
        output,
        max_bytes,
        rewind,
        expected_volume,
        experimental,
        progress,
    )
    require(
        approval == review["approval"],
        "APPROVAL",
        "Native attachment or capture destination changed; review again",
        required=review["approval"],
    )
    with linux_tape.LinuxTape(device, controls=True, check_cancel=progress.check) as session:
        observed = session.bind(
            expected_drive_serial, expected_medium_serial, require_bot=not rewind
        )
        require(
            _selection(observed) == review["device"],
            "NATIVE_CHANGED",
            "Tape attachment changed after preflight",
        )
        output_review = linux_tape.write_review(session, output, max_bytes, expected_volume)
        session.acquire()
        if rewind:
            session.rewind()
        require(
            root_identity(Path(output).parent) == review["output_parent_identity"],
            "NATIVE_CAPTURE_CHANGED",
            "Capture parent changed after device review",
        )
        result = linux_tape.capture(
            session,
            output,
            max_bytes,
            expected_volume,
            progress.recovery_callback(),
            write_approval=output_review["approval"],
        )
        final = session.observe()
    report = transport_reader.inspect_volume(
        output, expected_volume, progress=progress.recovery_callback()
    )
    return {
        "state": "NATIVE_CAPTURE_VERIFIED"
        if report["state"] == "READBACK_VERIFIED"
        else "NATIVE_CAPTURE_INCOMPLETE",
        "capture": result,
        "volume": report,
        "native_observation": final,
        "physical_tape_qualified": False,
        "decoded_archive_contents_verified": False,
        "next_step": "Use transport-read to extract and verify the ordinary archive groups",
    }


def call(action, store, progress, **arguments):
    """Map the shared service operations and retain structured native failures."""
    try:
        if action == "inspect":
            progress.phase("Inspect native tape", None, "queries")
            with linux_tape.LinuxTape(arguments["device"], check_cancel=progress.check) as session:
                return session.observe()
        operations = {
            "preflight_write": preflight_write,
            "write": write,
            "preflight_capture": preflight_capture,
            "capture": capture,
        }
        require(action in operations, "NATIVE_ACTION", "Unknown native tape operation")
        return operations[action](store, progress=progress, **arguments)
    except linux_tape.NativeTapeError as exc:
        detail = dict(exc.detail)
        if hasattr(exc, "native_cleanup_error"):
            detail["native_cleanup_error"] = exc.native_cleanup_error
        raise Problem("NATIVE_TAPE", str(exc), **detail) from exc
