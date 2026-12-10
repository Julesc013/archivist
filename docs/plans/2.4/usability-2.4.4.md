# 2.4.4 — first-use usability correction

Decision: 10 December 2026 (AEDT). Baseline: published v2.4.3. Workshop report: Debian 13, Xfce/X11 dark desktop, Firefox, 1680 × 1050 display and an approximately 830 CSS-pixel-wide window. Startup had light panel text colors inherited by dark controls; the operator could not read or complete workspace approval. The CLI also printed an unwieldy workspace review and requested a new approval when launching the browser from an approved interactive session.

| Acceptance | Required behavior and evidence |
|---|---|
| UX244-01 Theme | Coherent system, explicit light and explicit dark appearance from the first screen; visible labels, inputs, placeholders, review details, inactive controls, links, notices and focus. Native browser tests measure rendered foreground/background contrast. |
| UX244-02 Window/layout | Reachable controls and readable text at narrow, short and desktop CSS viewports; no document-wide horizontal overflow; tables and long paths remain accessible; dialogs scroll without hiding their actions. Test actual native and fallback dialogs. CSS-pixel widths model constrained and zoomed windows; this is not physical DPI or OS client qualification. |
| UX244-03 Startup | Clear location → review → approval → scan sequence, separate protected originals and control storage, immediate status and errors. Editing invalidates approval. A rejected or unconfirmed response never replays writes. Theme selection alone creates no workspace. |
| UX244-04 First archive | Visible actions for source scan, review exclusions, plan, staging build/continuation, registered disk or LTFS copy, experimental raw transport, and verification/recovery. Never infer readiness from counts, estimates or stale registrations. Keep existing review, immutable selection, source-media protection and no-replace/readback gates. |
| UX244-05 Operations and reporting | Field help visible, exact evidence remains available; concise interactive CLI workspace review with explicit full record and distinct JSON behavior. Present verification results on the originating operation and durable Jobs, distinguish unknown/failed/waiting evidence, provide meaningful next actions. |
| UX244-06 Distribution | Single summary-first GitHub notes body, no repeated release title/download list or fixed-width prose wrapping; actual uploaded assets have stable display labels without changing filenames or digests. |
| UX244-07 Release | Focused regressions, complete exact-source software release gates and updated operator documentation. Actual workshop OS/client, filesystem mounts, tape drive and cartridge qualification remain separate. |

No new AP20/schema/public-command contract, no cross-host execution-file handoff (2.5.0), no implicit write approval, formatting, erase, retention or native tape qualification. Implement a compatible repair in small commits, record actual tests and failures, then publish only through the existing release admission workflow.
