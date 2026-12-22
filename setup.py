"""Keep the source revision when a wheel or sdist leaves its checkout."""

from pathlib import Path
import runpy

from setuptools import setup
from setuptools.command.build_py import build_py
from setuptools.command.sdist import sdist

version_source = Path(__file__).resolve().parent / "source" / "_version.py"
identity = runpy.run_path(str(version_source))


def stamp(path):
    original = path.read_bytes()
    frozen = identity["freeze"](version_source.read_bytes(), identity["REVISION"])
    if frozen != original:
        # sdist can hard-link source files. Never write through a link.
        path.unlink()
        path.write_bytes(frozen)


class BuildPy(build_py):
    def run(self):
        super().run()
        if not self.dry_run and not getattr(self, "editable_mode", False):
            stamp(Path(self.build_lib) / "archivist" / "_version.py")


class SourceDistribution(sdist):
    def make_release_tree(self, base_dir, files):
        super().make_release_tree(base_dir, files)
        if not self.dry_run:
            stamp(Path(base_dir) / "source" / "_version.py")


# A reused PEP 517 process can cache the package imported by a dynamic
# attribute lookup. Use this invocation's identity for metadata and stamping.
setup(
    version=identity["__package_version__"],
    cmdclass={"build_py": BuildPy, "sdist": SourceDistribution},
)
