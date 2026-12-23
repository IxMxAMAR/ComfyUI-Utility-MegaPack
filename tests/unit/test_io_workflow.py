"""Tests for IOWorkflowNode."""

import json
import os
from unittest.mock import patch, MagicMock

import pytest
import torch
from PIL import Image

from tests.conftest import link_dir

from mp_nodes.io_workflow import IOWorkflowNode


def run(mode, **kwargs):
    return IOWorkflowNode().process(mode=mode, theme="(use pack default)", **kwargs)


# -----------------------
# Filesystem
# -----------------------
class TestFilesystem:
    def test_mkdir(self, tmp_path):
        out = run("fs_mkdir", path=str(tmp_path / "newdir"))
        assert os.path.isdir(out[0])

    def test_exists_file(self, tmp_path):
        f = tmp_path / "x.txt"
        f.write_text("hi")
        info = run("fs_exists", path=str(f))[1]
        assert info["exists"] is True
        assert info["is_file"] is True
        assert info["size_bytes"] == 2

    def test_exists_missing(self):
        info = run("fs_exists", path="no/such/path")[1]
        assert info["exists"] is False

    def test_glob(self, tmp_path):
        for n in ("a.txt", "b.txt", "c.md"):
            (tmp_path / n).write_text("")
        info = run("fs_glob", pattern=str(tmp_path / "*.txt"))[1]
        assert info["count"] == 2

    def test_copy(self, tmp_path):
        src = tmp_path / "src.txt"
        src.write_text("hello")
        dst = tmp_path / "dst.txt"
        out = run("fs_copy", src=str(src), dst=str(dst), overwrite=False)[0]
        assert os.path.isfile(out)
        assert dst.read_text() == "hello"

    def test_copy_existing_no_overwrite_raises(self, tmp_path):
        src = tmp_path / "s.txt"
        src.write_text("x")
        dst = tmp_path / "d.txt"
        dst.write_text("y")
        with pytest.raises(RuntimeError, match="exists"):
            run("fs_copy", src=str(src), dst=str(dst), overwrite=False)

    def test_move(self, tmp_path):
        src = tmp_path / "src.txt"
        src.write_text("hi")
        dst = tmp_path / "dst.txt"
        run("fs_move", src=str(src), dst=str(dst), overwrite=False)
        assert not src.exists()
        assert dst.read_text() == "hi"

    def test_delete(self, tmp_path):
        f = tmp_path / "del.txt"
        f.write_text("x")
        run("fs_delete", path=str(f), missing_ok=False)
        assert not f.exists()

    def test_delete_dir_refuses(self, tmp_path):
        with pytest.raises(RuntimeError):
            run("fs_delete", path=str(tmp_path), missing_ok=False)

    def test_path_join(self):
        out = run("path_join", a="a", b="b", c="c.txt")[0]
        assert out == os.path.join("a", "b", "c.txt")

    def test_path_basename(self):
        assert run("path_basename", path="/foo/bar/baz.txt")[0] == "baz.txt"

    def test_path_dirname(self):
        assert run("path_dirname", path="/foo/bar/baz.txt")[0] == "/foo/bar"

    def test_sanitize_filename(self):
        assert run("path_sanitize_filename", filename='bad:name?<file>.txt', replacement="_")[0] == "bad_name__file_.txt"


class TestFilesystemConfinement:
    """File ops only accept paths inside ComfyUI's input, output or temp folders."""

    @pytest.fixture(autouse=True)
    def _outside(self, tmp_path_factory):
        self._outside = str(tmp_path_factory.mktemp("outside") / "should_fail")

    def test_mkdir_outside_rejected(self):
        with pytest.raises(RuntimeError, match="must be inside ComfyUI"):
            run("fs_mkdir", path=self._outside)
        assert not os.path.exists(self._outside)

    def test_delete_outside_rejected(self):
        with pytest.raises(RuntimeError, match="must be inside ComfyUI"):
            run("fs_delete", path=self._outside, missing_ok=True)

    def test_exists_outside_rejected(self):
        with pytest.raises(RuntimeError, match="must be inside ComfyUI"):
            run("fs_exists", path=self._outside)

    def test_copy_checked_before_existence(self, tmp_path):
        # An outside source must fail the same way whether or not it exists.
        with pytest.raises(RuntimeError, match="must be inside ComfyUI"):
            run("fs_copy", src=self._outside, dst=str(tmp_path / "d.txt"))

    def test_glob_absolute_outside_rejected(self):
        with pytest.raises(RuntimeError, match="must be inside ComfyUI"):
            run("fs_glob", pattern=os.path.join(os.path.dirname(self._outside), "*"))

    def test_glob_dotdot_rejected(self):
        with pytest.raises(RuntimeError, match="must be inside ComfyUI"):
            run("fs_glob", pattern="../*")
        with pytest.raises(RuntimeError, match="must be inside ComfyUI"):
            run("fs_glob", pattern="*/../../*")

    def test_glob_filters_symlink_escape(self, tmp_path):
        target = os.path.dirname(self._outside)
        open(os.path.join(target, "secret.txt"), "w").write("x")
        link = tmp_path / "link"
        link_dir(link, target)
        with pytest.raises(RuntimeError, match="must be inside ComfyUI"):
            run("fs_glob", pattern="link/*")
        found = run("fs_glob", pattern="**/*", recursive=True)[1]["matches"]
        assert not any(m.endswith("secret.txt") for m in found)

    def test_symlink_escape_rejected(self, tmp_path):
        target = os.path.dirname(self._outside)
        link = tmp_path / "link"
        link_dir(link, target)
        with pytest.raises(RuntimeError, match="must be inside ComfyUI"):
            run("fs_mkdir", path=str(link / "newdir"))

    def test_relative_path_starts_in_input(self, tmp_path):
        (tmp_path / "a.txt").write_text("hi")
        assert run("fs_exists", path="a.txt")[1]["exists"] is True

    def test_output_dir_accepted(self, comfy_dirs):
        out = run("fs_mkdir", path=os.path.join(comfy_dirs["output"], "sub"))
        assert os.path.isdir(out[0])

    def test_inside_allowed_root_succeeds(self, tmp_path):
        out = run("fs_mkdir", path=str(tmp_path / "subdir"))
        assert os.path.isdir(out[0])

    def test_arbitrary_paths_env_var_has_no_effect(self, monkeypatch):
        monkeypatch.setenv("UTILITY_MEGAPACK_ALLOW_ARBITRARY_PATHS", "1")
        with pytest.raises(RuntimeError, match="must be inside ComfyUI"):
            run("fs_mkdir", path=self._outside)

    def test_system_stats_disk_path_confined(self):
        with pytest.raises(RuntimeError, match="must be inside ComfyUI"):
            run("system_stats", disk_path=os.path.dirname(self._outside))

    def test_watch_folder_outside_rejected(self):
        with pytest.raises(RuntimeError, match="must be inside ComfyUI"):
            run("watch_folder_next", folder=os.path.dirname(self._outside))

    def test_save_image_with_manifest_outside_rejected(self):
        img = torch.zeros((1, 4, 4, 3))
        with pytest.raises(RuntimeError, match="must be inside ComfyUI"):
            run("save_image_with_manifest", image=img, output_dir=os.path.dirname(self._outside), filename="x.png")

    def test_save_image_relative_output_dir_uses_output_folder(self, comfy_dirs):
        img = torch.zeros((1, 4, 4, 3))
        out = run("save_image_with_manifest", image=img, output_dir="sub", filename="x.png")[0]
        assert os.path.isfile(out)
        assert os.path.realpath(out).startswith(os.path.realpath(comfy_dirs["output"]))


# -----------------------
# Network (mocked)
# -----------------------
class TestWorkflow:
    def test_filename_format(self):
        out = run("filename_format",
                  template="{seed}_{prompt_slug}.{ext}",
                  seed=42, prompt="A red car", extension="png")[0]
        assert out == "42_a-red-car.png"

    def test_save_image_with_manifest(self, tmp_path):
        img = torch.zeros((1, 4, 4, 3))
        path = run("save_image_with_manifest",
                   image=img, output_dir=str(tmp_path),
                   filename="test.png", manifest_json='{"seed": 7}')[0]
        assert os.path.isfile(path)
        sidecar = os.path.splitext(path)[0] + ".json"
        assert os.path.isfile(sidecar)
        manifest = json.loads(open(sidecar).read())
        assert manifest["seed"] == 7

    def test_notify_console_writes_to_stderr(self, capsys):
        run("notify_console", label="TEST", message="hello")
        captured = capsys.readouterr()
        assert "[TEST] hello" in captured.err

    def test_workflow_stop_when_true_raises(self):
        with pytest.raises(RuntimeError, match="bad"):
            run("workflow_stop", condition=True, message="bad")

    def test_workflow_stop_when_false_passes(self):
        out = run("workflow_stop", condition=False, message="not raised")[0]
        assert out == ""

    def test_workflow_assert_passes(self):
        assert run("workflow_assert", condition=True, message="ok")[0] == "ok"

    def test_workflow_assert_fails(self):
        with pytest.raises(RuntimeError, match="boom"):
            run("workflow_assert", condition=False, message="boom")

    def test_sweep_param(self):
        out = run("sweep_param", start=0.0, stop=1.0, step=0.25)[1]
        assert out["values"] == [0.0, 0.25, 0.5, 0.75, 1.0]
        assert out["count"] == 5

    def test_watch_folder_returns_newest(self, tmp_path):
        import time
        for i, name in enumerate(["a.png", "b.png"]):
            Image.new("RGB", (4, 4)).save(tmp_path / name)
            time.sleep(0.02)
        out = run("watch_folder_next", folder=str(tmp_path), wait_seconds=0.0)[0]
        assert out.endswith("b.png")

    def test_watch_folder_empty_returns_empty(self, tmp_path):
        out = run("watch_folder_next", folder=str(tmp_path), wait_seconds=0.0)[0]
        assert out == ""


# -----------------------
# System
# -----------------------
class TestSystem:
    def test_system_stats_returns_dict(self, tmp_path):
        info = run("system_stats", disk_path=str(tmp_path))[1]
        assert isinstance(info, dict)
        # Disk should always be reported on a real path
        assert "disk_total_gb" in info


class TestLimits:
    def test_sweep_stops_at_100000_values(self):
        assert run("sweep_param", start=0.0, stop=9.9999, step=0.0001)[1]["count"] == 100_000
        with pytest.raises(RuntimeError, match="more than 100000 values"):
            run("sweep_param", start=0.0, stop=11.0, step=0.0001)

    @pytest.mark.parametrize("wait, slept", [(float("inf"), 60.0), (float("nan"), 0.0), (-1.0, 0.0), (2.0, 2.0)])
    def test_watch_folder_waits_a_minute_at_most(self, tmp_path, monkeypatch, wait, slept):
        from mp_nodes.io_workflow.operations import workflow
        clock = MagicMock(now=0.0)

        def sleep(seconds):
            clock.now += seconds
            assert clock.now <= 61

        clock.sleep, clock.monotonic = sleep, lambda: clock.now
        monkeypatch.setattr(workflow, "time", clock)
        assert run("watch_folder_next", folder=str(tmp_path), wait_seconds=wait)[0] == ""
        assert clock.now == slept

    def test_zip_prefix_from_a_number(self, tmp_path):
        import zipfile
        path = run("save_images_zip", images=torch.zeros((1, 4, 4, 3)), output_path=str(tmp_path / "n.zip"), name_prefix=7)[0]
        with zipfile.ZipFile(path) as zf:
            assert "7_0000.png" in zf.namelist()
