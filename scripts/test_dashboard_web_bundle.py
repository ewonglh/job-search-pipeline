#!/usr/bin/env python3
"""Ensure the committed Vite entrypoint only references present bundle files."""
import re
from pathlib import Path


def test_bundle_index_references_existing_files():
    root = Path(__file__).with_name("dashboard_web").resolve()
    index = root / "index.html"
    assert index.is_file(), "dashboard_web/index.html is missing; build web first"
    markup = index.read_text(encoding="utf-8")
    assets = re.findall(
        r"(?:src|href)=[\"'](/jobs/assets/[^\"']+)[\"']", markup)
    assert assets, "Vite index has no /jobs/assets references"
    for url in assets:
        relative = url.removeprefix("/jobs/")
        candidate = (root / relative).resolve(strict=True)
        assert root in candidate.parents
        assert candidate.is_file(), "bundle reference is missing: {}".format(url)


if __name__ == "__main__":
    test_bundle_index_references_existing_files()
    print("  ok  test_bundle_index_references_existing_files")
