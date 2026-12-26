"""One verified build boundary for direct and multi-volume workflows."""

from __future__ import annotations

from . import analytics, artifact_locations, artifacts


def build(store, progress, **arguments):
    result = artifacts.build(store, progress=progress, **arguments)
    for field, action in (
        (
            "artifact_locations",
            lambda: artifact_locations.record_verified(
                store,
                result["path"],
                result["verified_package_ids"],
                progress,
                catalogue_sha256=result["catalogue_sha256"],
                binding=result["root_identity"],
            ),
        ),
        (
            "compression_measurements",
            lambda: analytics._record_verified_build(store, result, progress),
        ),
    ):
        try:
            result[field] = action()
        except Exception as exc:
            # Publication/readback already succeeded. Derived catalogue/advice
            # can be reconstructed explicitly; it cannot undo those durable bytes.
            warning = {"state": "UNAVAILABLE", "reason": str(exc)}
            for name in ("calibration_cleanup_error", "location_cleanup_error"):
                if hasattr(exc, name):
                    warning[name] = str(getattr(exc, name))
            result[field] = warning
            progress.event("WARN", field.upper() + "_UNAVAILABLE", **warning)
    return result
