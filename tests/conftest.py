import importlib.util
import os
import pathlib
import subprocess
import sys

import pytest

from mp_nodes.io_workflow.operations import filesystem as fs_mod


@pytest.fixture(autouse=True)
def comfy_dirs(tmp_path, monkeypatch):
    """Point ComfyUI's input/output/temp folders at a per-test tmp_path."""
    dirs = {
        "input": str(tmp_path),
        "output": str(tmp_path / "output"),
        "temp": str(tmp_path / "temp"),
    }
    monkeypatch.setattr(fs_mod, "_comfy_dirs", lambda: dirs)
    return dirs


def link_dir(link, target):
    """Create a directory symlink (a junction on Windows without symlink rights)."""
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)


@pytest.fixture(scope="module")
def pkg():
    """Load the pack root __init__.py the way ComfyUI does (as a package)."""
    root = pathlib.Path(__file__).resolve().parent.parent
    spec = importlib.util.spec_from_file_location("megapack_pkg", root / "__init__.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["megapack_pkg"] = mod
    try:
        spec.loader.exec_module(mod)
        yield mod
    finally:
        for name in [n for n in sys.modules if n == "megapack_pkg" or n.startswith("megapack_pkg.")]:
            del sys.modules[name]
