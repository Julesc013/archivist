"""Local path selection. Tk runs on its own main thread outside HTTP workers."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

from .util import Problem, require

# No caller-supplied code, shell, initial network path or filename argument.
_PICK = """
import json
from tkinter import Tk, filedialog
window = Tk()
window.withdraw()
try:
    path = filedialog.askdirectory(parent=window, mustexist=True, title='Choose a folder for Archivist')
    print(json.dumps(path or None, ensure_ascii=True))
finally:
    window.destroy()
"""


def choose_folder():
    try:
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-c", _PICK],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=120,
            check=True,
        )
        path = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise Problem(
            "FOLDER_PICKER",
            "The desktop chooser is unavailable or timed out. Type or paste the folder path instead.",
        ) from exc
    require(
        path is None
        or isinstance(path, str)
        and Path(path).is_absolute()
        and not any(c in path for c in "\x00\r\n"),
        "FOLDER_PICKER",
        "The desktop returned an unusable path. Enter a directory manually.",
    )
    return path
