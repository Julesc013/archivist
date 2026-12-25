"""Pure native argv recipes shared by explanation and the execution adapters.

No executable discovery, filesystem query or process launch occurs here.
Descriptor/temporary-path examples are deliberately non-runnable recipes.
"""

from __future__ import annotations


def zstd_encode(executable, level, threads=1):
    if type(level) is int and level > 19:
        # Avoid multiplying the ultra levels' working set by worker count.
        return [
            str(executable),
            "-q",
            "--ultra",
            "-" + str(level),
            "--single-thread",
            "--check",
            "-c",
        ]
    parallel = "--single-thread" if threads == 1 else "-T" + str(threads)
    return [str(executable), "-q", "-" + str(level), parallel, "--check", "-c"]


def zstd_decode(executable):
    from .recovery import decoder_arguments

    return decoder_arguments(executable)


def version(executable, *, es=False):
    return [str(executable), "-version" if es else "--version"]


def everything_prefix(executable, instance):
    return [str(executable)] + (["-instance", instance] if instance else [])


def everything_export(executable, root, target, instance="1.5a"):
    args = [
        str(executable),
        "-n",
        "4294967295",
        "-size-format",
        "1",
        "-date-format",
        "2",
        "-timeout",
        "60000",
        "-no-highlight",
        "-header",
        "-no-footer",
        "-no-pause",
        "-size",
        "-attributes",
        "-date-created",
        "-date-modified",
        "-export-efu",
        str(target),
    ]
    if instance:
        args.extend(["-instance", instance])
    return args + ["-path", str(root)]


def everything_query(executable, instance, root, timeout):
    return everything_prefix(executable, instance) + [
        "-timeout",
        str(int(timeout * 1000)),
        "-n",
        "1",
        "-no-pause",
        "-no-highlight",
        "-path",
        str(root),
    ]


def device_observation(executable, tool, device, tape=False, device_type=None):
    if tool == "smartctl":
        args = [str(executable), "--json", "--info", "--log=tapedevstat" if tape else "--health"]
        if device_type:
            args.extend(["--device", device_type])
        return args + ["--", device]
    if tool == "sg_logs":
        return [
            str(executable),
            "--readonly",
            "--page=0x14" if tape else "--page=0x2f",
            "--maxlen=65532",
            "--",
            device,
        ]
    raise ValueError("Unknown native device observation recipe")


def par2_create(executable, percent, artifact, manifest, extra=()):
    return [
        str(executable),
        "create",
        "-q",
        "-q",
        "-m256",
        "-t2",
        "-T1",
        "-b2000",
        "-r" + str(percent),
        "-n1",
        "--",
        "recovery.par2",
        str(artifact),
        str(manifest),
    ] + list(extra)


def par2_verify(executable):
    return [str(executable), "verify", "-q", "-q", "-m256", "-t2", "-T1", "--", "recovery.par2"]


def filesystem_query(executable, path):
    return [str(executable), "--json", "--target", str(path), "--output", "FSTYPE,UUID,OPTIONS"]


def subvolume_query(executable, path, *, nested=False):
    return (
        [str(executable), "subvolume", "list", "-o", "--", str(path)]
        if nested
        else [str(executable), "subvolume", "show", "--", str(path)]
    )


def snapshot_create(executable, source, target):
    return [str(executable), "subvolume", "snapshot", "-r", "--", str(source), str(target)]


def planned(action, arguments):
    """Bounded conditional recipes; executable identities resolve during review/run."""
    base = action[10:] if action.startswith("preflight_") else action
    a, rows = arguments, []

    def add(title, argv, condition, routing):
        rows.append(
            {
                "kind": "native",
                "title": title,
                "argv": argv,
                "condition": condition,
                "copyable": False,
                "reason": "Review-only recipe; executable identity, owned paths and descriptors are resolved and checked at execution.",
                "routing": routing,
            }
        )

    if base in ("archive_open", "archive_verify", "archive_restore") and a.get("format") != "zip":
        add(
            "Zstandard TAR input",
            zstd_decode("<resolved zstd>"),
            "Only when a Zstandard wrapper is detected.",
            "Checked archive input to bounded decoded pipe. Listing and checking each decode the entire stream.",
        )
    if action != "preflight_sample" and base in ("build", "staging_build", "sample"):
        add(
            "Zstandard encoding",
            zstd_encode("<resolved zstd>", "<selected level>"),
            "Zstandard levels 1–19 when only one thread is useful. Sampling includes levels 1, 3 and 6 and the planned Zstandard level.",
            "Owned input pipe to owned archive output or bounded sample memory; stderr uses approved scratch.",
        )
        add(
            "Parallel Zstandard encoding",
            zstd_encode("<resolved zstd>", "<selected level>", "<workers>"),
            "Levels 1–19 when input length, CPU availability and current memory allow multiple workers.",
            "Owned input pipe to owned output. The exact worker count is chosen at execution.",
        )
        add(
            "Zstandard readback",
            zstd_decode("<resolved zstd>"),
            "Only Zstandard objects requiring decode/readback.",
            "Read-only input descriptor to bounded decoded pipe; stderr uses approved scratch.",
        )
        add(
            "Zstandard ultra encoding",
            zstd_encode("<resolved zstd>", 22),
            "Levels 20–22 only. The selected level replaces the example maximum.",
            "Single encoding thread with additional memory. Stderr uses approved scratch.",
        )
        if base != "sample":
            add(
                "Optional PAR2 generation",
                par2_create(
                    "<resolved par2>",
                    a.get("parity_percent", "<selected percent>"),
                    "<artifact filename>",
                    "<manifest filename>",
                    ("<native stream object when present>",),
                ),
                "Only when parity is explicitly enabled; selected package's owned partial directory is cwd.",
                "Create sidecars only in that approved package directory.",
            )
            add(
                "Optional PAR2 verification",
                par2_verify("<resolved par2>"),
                "After PAR2 generation, if enabled.",
                "Read generated sidecars; bounded output capture.",
            )
    if base in (
        "verify",
        "copy",
        "batch_copy",
        "restore",
        "collection_restore",
        "replica_verify",
        "rebind_build",
        "catalogue_adopt",
        "calibrate",
        "transport_read",
    ):
        add(
            "Conditional Zstandard decoder",
            zstd_decode("<resolved zstd>"),
            "Only if selected archive receipts declare Zstandard content.",
            "Read-only archive descriptor to bounded decoded pipe; scratch explicitly assigned.",
        )
    if (action == "scan" and a.get("backend") == "everything") or base == "settings_check":
        exe, instance = a.get("es") or "<resolved es.exe>", a.get("instance", "1.5a")
        root = a.get("root") or "<selected source root>"
        timeout = a.get("timeout")
        timeout = 5 if timeout is None else min(timeout, 5)
        add(
            "Everything client version",
            version(exe, es=True),
            "Explicit Everything readiness or indexed scan on Windows.",
            "Bounded stdout/stderr capture; no source payload read.",
        )
        add(
            "Everything service version",
            everything_prefix(exe, instance) + ["-get-everything-version"],
            "After the client capability check.",
            "IPC observation; does not certify coverage or freshness.",
        )
        add(
            "Bounded indexed query",
            everything_query(exe, instance, root, timeout),
            "If a source root is selected for readiness.",
            "At most one indexed result; bounded capture.",
        )
        if base == "scan":
            add(
                "Everything inventory export",
                everything_export(exe, root, "<owned scratch export.efu>", instance),
                "After successful explicit indexed-provider checks.",
                "Write EFU only to selected approved scratch, then import evidence.",
            )
    if base == "drive_health":
        tool = a.get("tool", "smartctl")
        if tool in ("smartctl", "sg_logs"):
            add(
                "Device-tool version",
                version("<resolved " + tool + ">"),
                "Before the explicit device query.",
                "Bounded output; no device query by this version command.",
            )
            add(
                "Explicit device observation",
                device_observation(
                    "<resolved " + tool + ">",
                    tool,
                    a.get("device", "<selected device>"),
                    a.get("tape", False),
                    a.get("device_type"),
                ),
                "Only after the tool/version and named-device checks pass.",
                "Device observation may wake hardware; no TapeAlert/self-test/format command.",
            )
    if base in ("snapshot_create", "snapshot_remove"):
        path = a.get("source") or "<recorded source or owned snapshot>"
        add(
            "Btrfs filesystem identity",
            filesystem_query("<resolved findmnt>", path),
            "Native Btrfs review only.",
            "Bounded JSON observation; no mount/remount.",
        )
        add(
            "Btrfs subvolume identity",
            subvolume_query("<resolved btrfs>", path),
            "Native Btrfs review and checked execution.",
            "Bounded identity observation.",
        )
        add(
            "Nested-subvolume check",
            subvolume_query("<resolved btrfs>", path, nested=True),
            "Before accepting the supported single-subvolume scope.",
            "Bounded observation; nested subvolumes refuse.",
        )
        if base == "snapshot_create" and not action.startswith("preflight_"):
            add(
                "Create read-only derived snapshot",
                snapshot_create("<resolved btrfs>", path, "<owned new snapshot child>"),
                "Only after current approval and source-media policy checks.",
                "Changes containing filesystem metadata; strict protected source media refuses.",
            )
        if base == "snapshot_remove":
            rows.append(
                {
                    "kind": "internal",
                    "title": "Owned snapshot deletion through native ioctl",
                    "argv": None,
                    "condition": "Only exact verified ownership and separate removal approval; strict source-media policy applies.",
                    "copyable": False,
                    "reason": "The implementation uses a checked native descriptor API, not a shell deletion command.",
                }
            )
    if base in ("tape_inspect", "tape_write", "tape_capture"):
        rows.append(
            {
                "kind": "internal",
                "title": "Linux tape descriptor and ioctl operations",
                "argv": None,
                "copyable": False,
                "condition": "Experimental native Linux adapter only; explicit device, media and operation checks.",
                "reason": "No mt/dd shell command runs. Read, write, filemark, reservation and motion effects follow the native adapter's reviewed state.",
            }
        )
    if action.startswith("preflight_"):
        for row in rows:
            observes_snapshot = (
                base in ("snapshot_create", "snapshot_remove") and row["kind"] == "native"
            )
            row["phase"] = "review observation" if observes_snapshot else "subsequent execution"
            if not observes_snapshot:
                row["condition"] = (
                    "Shown for the subsequent operation after its own approval; this preflight does not execute this recipe. "
                    + row["condition"]
                )
    return rows
