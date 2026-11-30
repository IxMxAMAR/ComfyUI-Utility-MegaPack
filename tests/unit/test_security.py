"""Security regression tests for v0.3.0 fixes.

These guard the four Critical findings from the v0.3 audit:
  1. Jinja2 SSTI sandbox
  2. Home-dir removal from confined roots
  3. save_image_with_manifest path confinement
  4. SSRF block on HTTP nodes
"""
import os
import sys
import pytest

# Ensure the package directory is importable for the standalone test runner.
_HERE = os.path.dirname(os.path.abspath(__file__))
_PKG_ROOT = os.path.abspath(os.path.join(_HERE, "..", ".."))
if _PKG_ROOT not in sys.path:
    sys.path.insert(0, _PKG_ROOT)


# ---------------- Jinja2 SSTI sandbox ----------------

class TestJinjaSandbox:
    def test_text_template_render_blocks_class_walk(self):
        """The classic SSTI payload should NOT escape the sandbox."""
        from mp_nodes.programming.operations import text as text_ops
        from jinja2.exceptions import SecurityError

        payload = "{{ ''.__class__.__bases__[0].__subclasses__() }}"
        with pytest.raises((SecurityError, Exception)) as excinfo:
            text_ops._jinja_env.from_string(payload).render()
        # SecurityError is the specific class, but a generic UndefinedError /
        # TemplateError is also acceptable — what matters is that it raises.
        assert "SecurityError" in type(excinfo.value).__name__ \
            or "Security" in str(excinfo.value) \
            or "Undefined" in type(excinfo.value).__name__

    def test_prompt_template_render_blocks_class_walk(self):
        from mp_nodes.prompt.operations import prompt as prompt_ops
        from jinja2.exceptions import SecurityError

        payload = "{{ ''.__class__.__mro__[1].__subclasses__() }}"
        with pytest.raises((SecurityError, Exception)) as excinfo:
            prompt_ops._jinja.from_string(payload).render()
        assert "SecurityError" in type(excinfo.value).__name__ \
            or "Security" in str(excinfo.value) \
            or "Undefined" in type(excinfo.value).__name__

    def test_safe_templates_still_work(self):
        """Sandbox must not break legitimate templates."""
        from mp_nodes.programming.operations import text as text_ops
        result = text_ops._jinja_env.from_string(
            "Hello {{ name }}! Count: {{ items|length }}"
        ).render(name="world", items=[1, 2, 3])
        assert result == "Hello world! Count: 3"


# ---------------- Filesystem path confinement ----------------

class TestPathConfinement:
    def test_roots_are_comfy_folders_only(self, comfy_dirs):
        from mp_nodes.io_workflow.operations.filesystem import _confined_roots
        home = os.path.normcase(os.path.realpath(os.path.expanduser("~")))
        roots = [os.path.normcase(r) for r in _confined_roots()]
        assert home not in roots
        assert len(roots) == 3

    def test_ssh_key_path_rejected(self):
        from mp_nodes.io_workflow.operations.filesystem import _require_confined
        ssh_key = os.path.join(os.path.expanduser("~"), ".ssh", "id_rsa")
        with pytest.raises(ValueError, match="must be inside ComfyUI"):
            _require_confined(ssh_key)

    def test_traversal_via_dotdot_rejected(self, comfy_dirs):
        from mp_nodes.io_workflow.operations.filesystem import _require_confined
        traversal = os.path.join(comfy_dirs["output"], "..", "..", "etc", "passwd")
        with pytest.raises(ValueError, match="must be inside ComfyUI"):
            _require_confined(traversal)

    def test_returns_real_path(self, comfy_dirs):
        from mp_nodes.io_workflow.operations.filesystem import _require_confined
        real = _require_confined("sub/../a.txt")
        assert real == os.path.realpath(os.path.join(comfy_dirs["input"], "a.txt"))

    def test_output_base_anchors_relative_paths(self, comfy_dirs):
        from mp_nodes.io_workflow.operations.filesystem import _require_confined
        assert _require_confined("x.png", base="output") == os.path.realpath(os.path.join(comfy_dirs["output"], "x.png"))

    def test_extra_roots_extend_allow_list(self, tmp_path_factory):
        from mp_nodes.io_workflow.operations.filesystem import _path_is_confined
        extra = tmp_path_factory.mktemp("models")
        target = str(extra / "m.safetensors")
        assert not _path_is_confined(target)
        assert _path_is_confined(target, extra_roots=[str(extra)])

    def test_normcase_on_windows(self, comfy_dirs):
        if os.name != "nt":
            pytest.skip("Windows-only")
        from mp_nodes.io_workflow.operations.filesystem import _path_is_confined
        sample = os.path.join(comfy_dirs["input"], "subdir", "file.png")
        assert _path_is_confined(sample.swapcase()) is _path_is_confined(sample)

    def test_glob_pattern_cannot_escape(self, comfy_dirs):
        from mp_nodes.io_workflow.operations.filesystem import _confined_glob
        patterns = ["../*", "a/../../*", os.path.join(os.path.dirname(comfy_dirs["input"]), "*"), "/*"]
        if os.name == "nt":
            patterns.append("C:/*")  # an ordinary folder name on POSIX
        for pattern in patterns:
            with pytest.raises(ValueError, match="must be inside ComfyUI"):
                _confined_glob(pattern)

    def test_unc_path_rejected_before_realpath(self, comfy_dirs, monkeypatch):
        from mp_nodes.io_workflow.operations import filesystem

        realpath = filesystem.os.path.realpath

        def guarded(path, *a, **k):
            if "host" in str(path):
                raise AssertionError("realpath called on an unconfined path")
            return realpath(path, *a, **k)

        monkeypatch.setattr(filesystem.os.path, "realpath", guarded)
        uncs = ["//host/share/x"]
        if os.name == "nt":
            uncs += [r"\\host\share\x", r"\\?\UNC\host\share\x"]  # backslash is a filename character on POSIX
        for unc in uncs:
            with pytest.raises(ValueError, match="must be inside ComfyUI"):
                filesystem._require_confined(unc)
        with pytest.raises(ValueError, match="must be inside ComfyUI"):
            filesystem._confined_glob("//host/share/*")

    def test_unc_root_allows_paths_under_it(self, monkeypatch):
        from mp_nodes.io_workflow.operations import filesystem
        if os.name != "nt":
            pytest.skip("Windows-only")
        dirs = {"input": r"\\nas\comfy\input", "output": r"\\nas\comfy\output", "temp": r"\\nas\comfy\temp"}
        monkeypatch.setattr(filesystem, "_comfy_dirs", lambda: dirs)
        monkeypatch.setattr(filesystem.os.path, "realpath", lambda p, *a, **k: p)  # no share to resolve in tests
        assert filesystem._confined_real("x.png") == r"\\nas\comfy\input\x.png"
        assert filesystem._confined_real(r"\\other\share\x.png") is None

    def test_entry_with_a_drive_letter_name_stays_confined(self, comfy_dirs):
        from mp_nodes.io_workflow.operations import filesystem
        for bad in ("./D:important.docx", "sub/E:boot.ini", "./a:stream"):
            if os.name != "nt" and ":" in bad:
                continue  # ':' is an ordinary filename character on POSIX
            with pytest.raises(ValueError, match="must be inside ComfyUI"):
                filesystem._require_confined_entry(bad)
        entry = filesystem._require_confined_entry("ok.txt")
        assert os.path.normcase(os.path.dirname(entry)) == os.path.normcase(os.path.realpath(comfy_dirs["input"]))

    def test_delete_and_move_act_on_the_link_not_its_target(self, comfy_dirs, monkeypatch):
        from mp_nodes.io_workflow.operations import filesystem
        target = os.path.join(comfy_dirs["input"], "target.txt")
        link = os.path.join(comfy_dirs["input"], "link.txt")
        for p in (target, link):
            with open(p, "w") as f:
                f.write("x")
        realpath = filesystem.os.path.realpath

        def resolve(p, *a, **k):  # stand-in for a symlink: link.txt resolves to target.txt
            return realpath(target) if os.path.normcase(str(p)) == os.path.normcase(link) else realpath(p, *a, **k)

        monkeypatch.setattr(filesystem.os.path, "realpath", resolve)
        filesystem.fs_delete(None, link)
        assert not os.path.exists(link) and os.path.exists(target)
        with open(link, "w") as f:
            f.write("x")
        moved = os.path.join(comfy_dirs["input"], "moved.txt")
        filesystem.fs_move(None, link, moved)
        assert os.path.exists(moved) and os.path.exists(target) and not os.path.exists(link)

    def test_glob_empty_pattern_matches_nothing(self, comfy_dirs):
        from mp_nodes.io_workflow.operations.filesystem import _confined_glob
        assert _confined_glob("") == []

    def test_glob_matches_inside_roots(self, comfy_dirs):
        from mp_nodes.io_workflow.operations.filesystem import _confined_glob
        open(os.path.join(comfy_dirs["input"], "a.png"), "w").close()
        assert [os.path.basename(m) for m in _confined_glob("*.png")] == ["a.png"]


# ---------------- Op dispatch ----------------

class TestOpDispatch:
    def test_every_op_runs_with_all_node_widgets(self, tmp_path, monkeypatch):
        """ComfyUI sends every widget of a node; each op must only receive its own inputs."""
        monkeypatch.chdir(tmp_path)  # ops run with default values; keep any files they write here
        from mp_nodes.convenience import ConvenienceNode
        from mp_nodes.image_pro import ImageProNode
        from mp_nodes.io_workflow import IOWorkflowNode
        from mp_nodes.mask_latent import MaskLatentNode
        from mp_nodes.models_sampling import ModelsSamplingNode
        from mp_nodes.programming import ProgrammingNode
        from mp_nodes.prompt import PromptNode
        from mp_nodes.smoke import SmokeTestNode

        nodes = [SmokeTestNode, ProgrammingNode, PromptNode, ImageProNode, MaskLatentNode,
                 IOWorkflowNode, ConvenienceNode, ModelsSamplingNode]

        def default(spec):
            t, opts = spec[0], (spec[1] if len(spec) > 1 else {})
            if isinstance(t, list):
                return opts.get("default", t[0])
            return opts.get("default", {"INT": 0, "FLOAT": 0.0, "STRING": "", "BOOLEAN": False}.get(t))

        failures = []
        for cls in nodes:
            name = cls.__name__
            types = cls.INPUT_TYPES()
            widgets = {k: default(v) for k, v in types["optional"].items()
                       if isinstance(v[0], list) or v[0] in ("INT", "FLOAT", "STRING", "BOOLEAN")}
            for mode in types["required"]["mode"][0]:
                try:
                    cls().process(mode=mode, theme="(use pack default)", **widgets)
                except Exception as e:  # empty defaults may fail; extra arguments must not
                    if "unexpected keyword" in str(e):
                        failures.append(f"{name}/{mode}")
        assert not failures

    def test_removed_op_widgets_keep_their_slots(self):
        from mp_nodes.io_workflow import IOWorkflowNode
        names = list(IOWorkflowNode.INPUT_TYPES()["optional"])
        i = names.index("replacement")
        assert names[i + 1:i + 5] == ["url", "timeout_seconds", "headers_json", "body_json"]
        assert names.index("message") < names.index("label")
