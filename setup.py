"""Metadata lives in pyproject.toml. This only keeps test modules out of wheels."""
from setuptools import setup
from setuptools.command.build_py import build_py


class BuildWithoutTests(build_py):
    def find_package_modules(self, package, package_dir):
        return [entry for entry in super().find_package_modules(package, package_dir)
                if not entry[1].startswith("test_")]


setup(cmdclass={"build_py": BuildWithoutTests})
