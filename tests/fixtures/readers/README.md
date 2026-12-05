# Frozen trusted reader fixture

`RESTORE-v2.4.0.py.txt` is the unchanged `source/recovery.py` from published
Archivist v2.4.0, commit `447bf876cb7a5c3cd46f41d300a65316d3a0ba9a`.

- Bytes: 145475
- SHA-256: `4117e4903c1641ef0a182289295f37d356ff583c92dc8f487e537883699c5a07`

The 2.4.2 command-interface regression copies these trusted bytes into its own
disposable archive and executes actual verification and restoration. Its old
scratch interface is confined by the test's explicit temporary environment.
Production discovery never executes an archive-supplied reader. Do not reformat,
upgrade or reseal this source fixture to make a regression pass.
