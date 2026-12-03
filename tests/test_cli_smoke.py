"""Every CLI must at least resolve all its names.

A slice-based edit once deleted `load_manifest` and `save_manifest` from the
runner while `main()` went on calling them. The syntax check passed (a NameError
is a runtime error) and the unit tests passed (they exercise `crawl_chunk`, not
`main`), so nothing noticed until the module was actually run. These smoke tests
close that gap for all the entry points.
"""

import contextlib
import importlib
import io
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

ENTRY_POINTS = ["crom", "chunk", "sample", "crawlconfig", "runner", "zimlint", "report"]


@pytest.mark.parametrize("module_name", ENTRY_POINTS)
def test_cli_help_resolves_every_name(module_name):
    module = importlib.import_module(f"scpwiki.{module_name}")
    assert hasattr(module, "main"), f"{module_name} has no main()"
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer), pytest.raises(SystemExit) as exit_info:
        module.main(["--help"])
    assert exit_info.value.code == 0
    assert "usage:" in buffer.getvalue()


def test_module_level_names_used_by_runner_main_exist():
    """Names `main()` reaches for, which a NameError would only reveal at runtime."""
    from scpwiki import runner

    for name in (
        "load_manifest", "save_manifest", "chunk_archive_dir",
        "publish_chunk", "crawl_chunk", "find_incomplete_pages", "_log_files",
    ):
        assert callable(getattr(runner, name)), f"runner.{name} is missing"
