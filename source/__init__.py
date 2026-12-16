"""Archivist: explicit local archives and independent recovery."""

__version__ = "2.5.0-rc.1"


def package_version(version: str) -> str:
    """Translate the project's numbered prereleases for Python distributions."""
    return version.replace("-alpha.", "a").replace("-beta.", "b").replace("-rc.", "rc")


__package_version__ = package_version(__version__)
FORMAT_VERSION = 1
