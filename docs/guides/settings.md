# Workspace settings

Settings are defaults for **new** work in the current workspace. They do not
rewrite existing observations, plans, queued arguments, approved operations or
recorded build options. Source protection, readback verification and no-replace
publication remain required constraints.

The precedence is built-in defaults, saved workspace overrides, then explicit
job options. An explicit `false`, zero or empty instance name is a real override.
Ordinary filesystem traversal is the built-in default on Windows, Linux and
macOS. Everything detection never changes that choice.

## CLI

```sh
python3 archivist.py --workspace /local/evidence settings show --json
python3 archivist.py --workspace /local/evidence settings schema --json
python3 archivist.py --workspace /local/evidence settings set defaults.scan.hash_files true
python3 archivist.py --workspace /local/evidence settings set defaults.plan.minimum 0 defaults.plan.target 100000000000 defaults.plan.maximum 200000000000
python3 archivist.py --workspace /local/evidence scan /source --no-hash-files
python3 archivist.py --workspace /local/evidence settings reset defaults.scan.hash_files
```

Each `settings set` accepts one or more key/value pairs and validates the whole
candidate before committing any field. Numeric and Boolean values use JSON
syntax. Strings such as `filesystem`, `gzip` and `system` can be entered plainly.
For scripted edits, read the current revision and pass `--revision NUMBER`; a
stale revision fails and leaves the newer settings intact. Without that option,
the CLI reads the current revision immediately before its atomic mutation.
`settings reset --all` clears all saved defaults; it does not remove sources or
archives. The schema lists implemented fields, units, bounds and applicability.

`--no-hash-files` and `--no-cross-mounts` can explicitly override saved true
defaults. A zero `--parity-percent` explicitly disables a saved parity choice.
Plan flags override only the fields supplied; the other policy fields come from
the same settings service used by the GUI. Build and preflight use the same frozen
effective options. Continue uses an existing build's recorded options.

## Everything remains optional

```sh
python3 archivist.py settings check everything --root /selected/source
```

The check does not save settings or enable indexing. Non-Windows hosts report
unsupported live IPC. A discovered executable or successful IPC query is not
proof of complete current coverage. See [Windows acquisition](everything-windows.md)
for explicit opt-in, named instances and coverage policies.

## GUI

Open **Settings** to inspect the current workspace, revision and field origins.
Edits stay in a draft until **Save settings**. **Cancel edits** restores the saved
values. A rejected or stale save retains the draft for review and never partially
changes the workspace. Refresh/reopen the page to review a newer revision before
saving again. Switching workspaces discards that workspace's draft and ignores
late responses from it.

On dev the sun or moon button switches the current session between light and
dark immediately. It leaves the draft, review and workspace revision alone.
A fresh session follows the operating system unless you explicitly saved a
workspace appearance. Use **Settings** to change that saved default.
Opening a screen does not save a navigation preference. Selecting a specific
scan or plan can still save that selection.

## Scoped GUI reset and per-plan overrides

**Reset saved defaults** previews one key, one group, or all saved overrides,
including each old value and built-in replacement. Save or cancel an unsaved
draft first. The reset binds the reviewed revision and uses the same atomic
`settings_reset` service as the CLI; a stale revision retains newer values.
Only selected overrides are removed. Queued jobs, plans and archives are unchanged.

The plan dialog exposes outer directory depth, whole-subtree and merge thresholds,
automatic text share and text-byte minimum under **Advanced grouping and
compression**. These are explicit options for the new immutable plan. Zero and
false remain meaningful values; editing them does not save workspace defaults.
The heuristic is described separately from measured compression or media capacity.
