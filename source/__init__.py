"""Archivist: explicit local archives and independent recovery."""

FORMAT_VERSION = 1
_BUILD_NAMES = ("__commit__", "__package_version__", "__version__", "package_version")


def __getattr__(name):
    # A checkout needs Git to identify its build. A stop request must never
    # wait on repository I/O. The version module still freezes one identity.
    if name in _BUILD_NAMES:
        from . import _version

        return getattr(_version, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()).union(_BUILD_NAMES))
