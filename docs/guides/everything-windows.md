# Windows acquisition with Everything

Filesystem traversal is the default on Windows, Linux and macOS. Everything is
disabled until an explicit per-job or workspace default selects it. This is an
intentional change from 2.2's Windows default. Ordinary traversal needs no ES:

```powershell
py -3 archivist.py --workspace .\evidence scan C:\Data --backend filesystem
```

Everything acquisition needs both a running usable Everything instance and the
separate ES command-line client. Finding `es.exe` alone does not establish IPC
connectivity, index contents, access rights or current source availability.
The tested 2.1 integration is the portable Everything 1.5 instance and pinned ES
client described in [qualification](qualification.md); other instances and host
configurations need their own observation.

## Set up and inspect

Obtain Everything/ES from [voidtools](https://www.voidtools.com/) under their own
terms, or use the explicit developer downloader for a disposable qualification
run. Start the intended instance and make sure its index includes the source
root. Archivist does not install a service, request administrator indexing or
silently configure an existing user's instance.

Run `py -3 archivist.py doctor`. For a named instance and explicitly selected ES
executable, inspect readiness and then request an indexed scan:

```powershell
py -3 archivist.py --workspace .\evidence settings check everything --root C:\Data --es C:\Tools\es.exe --instance EXPECTED_INSTANCE_NAME
py -3 archivist.py --workspace .\evidence scan C:\Data --backend everything --es C:\Tools\es.exe --instance EXPECTED_INSTANCE_NAME
```

Replace the paths and instance placeholder with the intended values. The shipped
instance default is `1.5a`; an instance name is not inferred from the product's
version string. The GUI exposes the same ES path, instance and backend choices.
The [official ES documentation](https://www.voidtools.com/support/everything/command_line_interface/)
describes its instance/export interface.

## Failure and freshness

Required mode reports missing ES, failed/unavailable IPC, timeout or invalid
export data. It does not silently switch to filesystem traversal. Explicit
`auto` mode can report a fallback; use it only when that change of acquisition
basis is intended. Build still reopens the actual source and validates its
recorded identity, type, size and modification time. An index is an observation,
not a point-in-time filesystem snapshot or permission to read an offline source.
`--hash-files` adds source content evidence and the cost of reading file bytes
when using filesystem traversal; it is refused for index-only acquisition.

Readiness reports preserve unknowns. The ES adapter checks versions, instance IPC
and a bounded root query. It does not establish database-loaded state, indexed
field flags, source coverage, exclusions or freshness. An omitted new file cannot
be detected by rereading only files returned by an index. Choose a coverage policy:

- `--index-policy report` retains the limitation in indexed provenance (default
  after Everything was explicitly selected).
- `--index-policy require-complete` refuses this adapter's unproven coverage.
- `--index-policy reconcile` explicitly performs filesystem enumeration and
  records the requested provider and actual method. It can find index omissions.

The explicit `auto` backend permits filesystem fallback and records its reason.
These are acquisition policies; none creates a point-in-time filesystem snapshot.

Check the source path, running instance name, index scope and current-user access
when required acquisition fails. Do not interpret an empty/failed index as a
complete archive of a nonempty source. Inspect included/excluded/error counts
before planning, and use the explicit filesystem backend if that is the desired
acquisition method.

## Frozen export import

A previously saved EFU/CSV export can be imported without live Windows IPC:

```powershell
py -3 archivist.py --workspace .\evidence import-efu C:\Exports\inventory.efu --root C:\Data
```

Use the original absolute source root represented by the export. Import provides
inventory evidence, not file payloads, current availability or native Everything
qualification. Build needs a correctly bound accessible source and still performs
its change checks. The million-entry EFU benchmark exercises this metadata path;
it does not stand in for the separate live Everything integration test.
