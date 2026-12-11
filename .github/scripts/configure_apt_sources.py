"""Normalize only the apt sources of a disposable Ubuntu qualification runner."""

from pathlib import Path
import os
import re

AZURE = re.compile(r"https?://azure\.archive\.ubuntu\.com/ubuntu(?=/|\s|$)")
VENDOR = re.compile(r"https?://packages\.microsoft\.com(?=/|\s|$)", re.IGNORECASE)


def rewrite_source(original, name):
    """Keep signed Ubuntu feeds and unrelated lines; exclude the unused Microsoft feed.

    Apt still rejects any error from enabled repositories. This is source
    selection, not a signature, TLS, or test-admission exception.
    """
    updated = AZURE.sub("https://archive.ubuntu.com/ubuntu", original)
    if name == "apt-mirrors.txt":
        return updated
    if name.endswith(".sources"):
        parts = re.split(r"(\n[ \t]*\n)", updated)
        for index in range(0, len(parts), 2):
            stanza = parts[index]
            match = re.search(
                r"^URIs:[^\n]*(?:\n[ \t]+[^\n]*)*", stanza, re.MULTILINE | re.IGNORECASE
            )
            if not match:
                continue
            uris = match.group().split(":", 1)[1].split()
            kept = [uri for uri in uris if not VENDOR.match(uri)]
            if len(kept) == len(uris):
                continue
            if kept:
                parts[index] = (
                    stanza[: match.start()] + "URIs: " + " ".join(kept) + stanza[match.end() :]
                )
            elif re.search(r"^Enabled:", stanza, re.MULTILINE | re.IGNORECASE):
                parts[index] = re.sub(
                    r"^Enabled:[^\n]*", "Enabled: no", stanza, flags=re.MULTILINE | re.IGNORECASE
                )
            else:
                parts[index] = (
                    stanza.rstrip("\n") + "\nEnabled: no" + ("\n" if stanza.endswith("\n") else "")
                )
        return "".join(parts)
    return "".join(
        "# Archivist qualification: unused vendor feed disabled: " + line
        if re.match(r"^\s*deb(?:-src)?\s", line) and VENDOR.search(line)
        else line
        for line in updated.splitlines(keepends=True)
    )


def normalize_sources(apt):
    """Apply the production rewrite to one explicit apt directory.

    Tests use their own temporary directory. Only the guarded entry point
    below selects the runner's actual configuration.
    """
    apt = Path(apt)
    paths = [apt / "sources.list", apt / "apt-mirrors.txt"]
    paths.extend(sorted((apt / "sources.list.d").glob("*.list")))
    paths.extend(sorted((apt / "sources.list.d").glob("*.sources")))
    for path in paths:
        if not path.is_file():
            continue
        original = path.read_text(encoding="utf-8")
        updated = rewrite_source(original, path.name)
        if updated != original:
            path.write_text(updated, encoding="utf-8")
            print("Normalized qualification apt sources:", path)


def main():
    if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("RUNNER_OS") != "Linux":
        raise SystemExit("This helper requires a disposable Linux GitHub Actions runner.")
    normalize_sources(Path("/etc/apt"))


if __name__ == "__main__":
    main()
