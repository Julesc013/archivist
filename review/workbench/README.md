# Rehearse Archivist 3.0 Beta 1

[Read the decision](../../docs/plans/3.0/README.md) and [execution order](../../docs/plans/3.0/Delivery.md). These templates build design artifacts. They are outside the application and are intentionally not live runtime assets. Use this review revision on dev. The original application comparison point is 1d39483. The new release-name mapping is included in the current inventory. [Reuse rules](../../docs/plans/3.0/Foundation.md) explain how to build the production client. Do not open a template expecting a built page.

## Build and try

From the repository root, using Python 3.12 with normal assertions enabled, run

```sh
python3 review/workbench/build.py --out ../release-review
```

Open `Archivist-3.0-Workbench.html` in a modern browser. The four prefixed HTML files work independently with inline data. Extract `Archivist-3.0-Review.zip` and open `Start.html` for the guided route. Local use needs no web server. No connection to the application, actual host paths, device commands or real recovery. The only outbound links are references opened by the reader. The workbench uses a synthetic example and a short simulated timeline. Notes and changes are held in memory. Explicit Copy actions put text on the clipboard. The draft syntax is for review, not installed product help.

| File | What to try |
| --- | --- |
| Workbench | Change Documents to ZIP and Deflate. Move one subtree in Contents. Undo, redo, save, cancel a build, build again, copy, compare and restore. First use opens Sources directly. Try the theme button while editing, switch projects, then try the failure scenarios and keyboard shortcuts. |
| CLI | Compare proposed and current scan help. Switch a command to its predecessor. Browse the 10 steps. Change a recipe, shell and path. Print all help if needed. |
| Architecture | Select a subsystem, inspect a file's current imports, follow a work package into its parents and records, test 100 GB of available space at two different mean file sizes. |
| Formats-Media | Try GNU, USTAR at 8 GiB, ZIP64 and missing 7z. Compare M8 or LH writes with LA and PA. Try the optional simulated management adapter and a rate cap. |

The design shows representative files within aggregate example folders, simulated receipts, a demo picker and illustrative size estimates. The operation index is a coverage map. Some specialist actions are explanatory drill-downs. The design does not bind drives, parse a real external archive, implement the CLI, persist notes, or prove a tool supports a profile. Use the included controls to review the intended interaction. Send back the page, scenario, steps, observed outcome, expected outcome and priority. Keep mock UI state separate from executable settings.

## Reproduce the checks

```sh
python3 review/workbench/build.py
python3 review/workbench/check.py ../release-review
```

The first command checks routing, provider references and mappings against the actual parser, operations and source inventory. The second needs Playwright with a local Chromium and browser sandbox support. Use `--chromium /absolute/path/to/chromium` to select the executable. It exercises only generated local pages, including real buttons, cancellation and simulated job completion. It checks page width and reports script errors. A project dependency update or a passing product test is not implied. The review run used Linux, Python 3.12.16, Playwright 1.62.0 and Chromium 158.0.8127.0. Neither native accessibility technology nor actual desktop integration was exercised. The review uses development tools independently of product CI.

Use `--inventory` on the builder only to intentionally regenerate [ownership](../../docs/plans/3.0/ownership.csv) and [historical routing](../../docs/plans/3.0/historical-routing.csv). Review any diff against the source before publishing it. On a different application baseline re-audit the imported registry, labels, data and expected counts before citing the output.

The optional provider feasibility exercise uses a generated temporary directory and the exact tools described by [format_probe.py](format_probe.py) and [its recorded environment](../../docs/plans/3.0/format-trials.json). Use a disposable Linux development host with those tools already installed and run `python3 review/workbench/format_probe.py`. Compare names, entry counts, content and test outcomes. Compressed bytes or archive headers can vary by tool and time. Each recorded SHA-256 value is for that observed artifact only. The last trial tests count and length, without an archive digest. No real disk full scan, drive calibration or media write is part of this exercise.
