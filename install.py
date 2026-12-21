#!/usr/bin/env python3
"""Manage a private Archivist installation from an extracted distribution."""

import runpy
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.dont_write_bytecode = True
    kit = Path(__file__).resolve().parent
    runpy.run_path(str(kit / "archivist.py"))
    from archivist.installation import main

    sys.exit(main(kit))
