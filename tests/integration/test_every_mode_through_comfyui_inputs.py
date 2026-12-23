"""Every mode, called with the widgets ComfyUI builds from INPUT_TYPES."""

import importlib
import math

import pytest
import torch

from mp_nodes._base import _WIDGET_TYPES, _schema_inputs, _type_name

PACKAGES = {
    "programming": "ProgrammingNode",
    "prompt": "PromptNode",
    "image_pro": "ImageProNode",
    "mask_latent": "MaskLatentNode",
    "io_workflow": "IOWorkflowNode",
    "convenience": "ConvenienceNode",
    "models_sampling": "ModelsSamplingNode",
}


def _node_classes():
    from mp_nodes._base import MegaPackNodeBase
    for package in PACKAGES:
        module = importlib.import_module(f"mp_nodes.{package}")
        for value in vars(module).values():
            if isinstance(value, type) and issubclass(value, MegaPackNodeBase) and value is not MegaPackNodeBase:
                yield value


NODES = list(_node_classes())
CASES = [(node, op) for node in NODES for op in node.REGISTRY.ops.values()]
SAMPLES = {
    "FLOAT": 0.25,
    "LIST": ["cat", "dog"],
    "DICT": {"k": 1},
    "MASK": torch.full((1, 4, 4), 0.5),
    "LATENT": {"samples": torch.ones((1, 4, 2, 2))},
}


def _comfy_inputs(node):
    """What the frontend sends when nothing is connected or changed."""
    return {name: definition[1].get("default") for name, definition in node.INPUT_TYPES()["optional"].items()
            if _type_name(definition) in _WIDGET_TYPES or _type_name(definition) == "COMBO"}


class _Prompt:
    """Stands in for ComfyUI's DynamicPrompt: one node with links on the given inputs."""

    def __init__(self, inputs, links):
        self.inputs = {**inputs, **{name: ["1", 0] for name in links}}

    def get_node(self, node_id):
        assert node_id == "7"
        return {"inputs": self.inputs}


def _node(name):
    return next(n for n in NODES if any(op == name for op in n.REGISTRY.ops))


def _run(mode, links=None, **changed):
    """Run a mode with `changed` widget values and `links` ({input: value that arrives})."""
    node = _node(mode)
    links = links or {}
    inputs = {**_comfy_inputs(node), **changed, **links}
    return node().process(mode=mode, theme="(use pack default)", _dynprompt=_Prompt(inputs, links), _node_id="7", **inputs)


# every (mode, input) that reads a widget of its own next to an older shared one
OWN_WIDGETS = [(op, name, key) for node, op in CASES for name, _ in _schema_inputs(op.input_schema)
               if (key := node._op_widgets()[1][op.op_id, name]) != name]
LINKED_VALUES = [False, True, 0, 1, 3, 150, 0.0, 0.05, 0.5, 5.0, "", "x", [], [1, 2], {}, {"k": 1},
                 math.nan, torch.ones(2), torch.ones(2).numpy()]
EDITED = {"INT": 7, "FLOAT": 0.75, "STRING": "typed"}
own_widgets = pytest.mark.parametrize("op, name, key", OWN_WIDGETS, ids=lambda v: getattr(v, "op_id", v))


@pytest.fixture
def received(monkeypatch):
    """Return a function that runs a mode and returns the inputs its operation got."""
    def run(op, links=None, **changed):
        seen = {}
        monkeypatch.setattr(op, "callable", lambda self, **kwargs: seen.update(kwargs) or ())
        monkeypatch.setattr(op, "output_indices", ())
        _run(op.op_id, links, **changed)
        return seen
    return run


def test_all_nodes_are_covered():
    assert len(NODES) == 7 and len(CASES) == 163


@pytest.mark.parametrize("node, op", CASES, ids=lambda v: getattr(v, "op_id", ""))
def test_every_input_has_a_widget_of_its_own_type(node, op):
    optional = node.INPUT_TYPES()["optional"]
    _, names = node._op_widgets()
    for name, definition in _schema_inputs(op.input_schema):
        assert _type_name(optional[names[op.op_id, name]]) == _type_name(definition)


@pytest.mark.parametrize("node, op", CASES, ids=lambda v: getattr(v, "op_id", ""))
def test_op_receives_what_was_entered(node, op, monkeypatch):
    seen = {}
    monkeypatch.setattr(op, "callable", lambda self, **kwargs: seen.update(kwargs) or ())
    monkeypatch.setattr(op, "output_indices", ())
    _, names = node._op_widgets()
    entered = {name: SAMPLES.get(_type_name(d), d[1].get("default") if len(d) > 1 else None)
               for name, d in _schema_inputs(op.input_schema)}
    node().process(mode=op.op_id, theme="x", **{**_comfy_inputs(node), **{names[op.op_id, k]: v for k, v in entered.items()}})
    assert seen.keys() == entered.keys()
    assert all(seen[k] is v or seen[k] == v for k, v in entered.items())


def test_new_widgets_come_after_every_widget_of_0_6():
    """Saved workflows store widget values by position."""
    for node in NODES:
        before = list(dict.fromkeys(name for schema in node.REGISTRY.schemas for name, _ in _schema_inputs(schema)))
        assert list(node.INPUT_TYPES()["optional"])[:len(before)] == before


def test_modes_that_used_to_get_the_wrong_type():
    assert _run("math_add", a_float=5.0, b_float=7.0)[2] == 12.0
    assert _run("bitwise_and", a_int=6, b_int=3)[1] == 2
    assert _run("string_concat", a_string="x", b_string="y")[0].replace(" ", "") == "xy"
    assert _run("switch_case", value_string="x", cases_json='{"x": "hit", "_": "miss"}')[0] == "hit"
    assert _run("list_length", data_list=[1, 2, 3])[1] == 3
    assert _run("dict_merge", a_dict={"x": 1}, b_dict={"y": 2})[5] == {"x": 1, "y": 2}
    assert _run("prompt_join_list", prompts_list=["cat", "dog"], separator=", ")[0] == "cat, dog"
    mask = torch.full((1, 4, 4), 0.5)
    combined = _run("mask_combine", a=mask, b_mask=mask * 2, combine_op="union")
    assert any(isinstance(v, torch.Tensor) and v.shape[-2:] == (4, 4) and v.max() == 1.0 for v in combined)


def _shown_default(op, key):
    return _node(op.op_id).INPUT_TYPES()["optional"][key][1].get("default")


def test_own_widgets_are_counted():
    assert len(OWN_WIDGETS) == 39 and len({op.op_id for op, _, _ in OWN_WIDGETS}) == 26


@own_widgets
def test_linked_shared_input(op, name, key, received):
    """An `any` output could be connected to an input of another type before 0.7.0."""
    for value in [_shown_default(op, key), _shown_default(op, name), *LINKED_VALUES]:
        assert received(op, {name: value})[name] is value


@own_widgets
def test_linked_own_input_wins(op, name, key, received):
    for value in [_shown_default(op, key), _shown_default(op, name), *LINKED_VALUES]:
        assert received(op, {key: value}, **{name: 0.75})[name] is value
        assert received(op, {key: value, name: 0.75})[name] is value


def test_edited_own_widget_wins(received):
    tested = 0
    for op, name, key in OWN_WIDGETS:
        own_type = _type_name(_node(op.op_id).INPUT_TYPES()["optional"][key])
        if own_type not in EDITED:  # a socket without a widget
            continue
        tested += 1
        for value in (True, 0, 0.5, "x"):
            assert received(op, {name: value}, **{key: EDITED[own_type]})[name] == EDITED[own_type]
            assert received(op, **{name: value, key: EDITED[own_type]})[name] == EDITED[own_type]
    assert tested == 28


@own_widgets
def test_untouched_inputs(op, name, key, received):
    seen = received(op)
    default = _shown_default(op, key)
    if default is None:
        assert name not in seen
    else:
        assert seen[name] == default and type(seen[name]) is type(default)


def test_links_are_found_without_the_hidden_inputs():
    def run(mode, **changed):
        node = _node(mode)
        return node().process(mode=mode, theme="x", **{**_comfy_inputs(node), **changed})

    assert run("math_add", a=5.0, b=7.0)[2] == 12.0
    assert run("list_length", data=[1, 2, 3])[1] == 3
    assert run("prompt_join_list", prompts=["cat", "dog"], separator=", ")[0] == "cat, dog"


def test_linked_values_give_the_result_of_0_6():
    assert _run("math_divide", {"a": 10, "b": 4})[2] == 2.5
    assert _run("math_lerp", {"a": 0, "b": 10})[2] == 5.0
    assert _run("math_multiply", {"b": True}, a_float=5.0)[2] == 5.0
    assert _run("string_concat", {"a": "done: ", "b": True})[0] == "done: True"
    assert _run("string_concat", {"a_string": torch.ones(2).int().numpy()})[0] == "[1 1]"
    assert _run("dict_set", {"value": 0.0}, data={}, key="k")[5] == {"k": 0.0}
    assert _run("dict_set", {"value_string": ""}, data={}, key="k", value=0.5)[5] == {"k": ""}
    assert _run("dict_merge", {"a": {"x": 1}})[5] == {"x": 1}


def test_unconnected_inputs_get_a_copy_of_the_default():
    node = _node("dict_merge")
    default = next(d[1]["default"] for n, d in _schema_inputs(node.REGISTRY.ops["dict_merge"].input_schema) if n == "b")
    _run("dict_merge")[5]["x"] = 1
    assert default == {}


@pytest.mark.parametrize("mode", ["noise_add", "film_grain"])
def test_saved_noise_amounts(mode):
    image = torch.full((1, 32, 32, 3), 0.5)
    assert torch.equal(_run(mode, amount=0, image=image)[0], image)
    assert torch.equal(_run(mode, amount=1, image=image)[0], _run(mode, amount_float=1.0, image=image)[0])
    assert torch.equal(_run(mode, amount=150, image=image)[0], _run(mode, image=image)[0])
    assert torch.equal(_run(mode, {"amount": 0}, image=image)[0], image)


def test_saved_numbers_of_text_inputs():
    assert _run("dict_set", data={}, key="k", value=5.0)[5] == {"k": 5.0}
    assert _run("dict_set", data={}, key="k", value=5.0, value_string="x")[5] == {"k": "x"}


def test_sharpen_threshold():
    image = torch.rand((1, 16, 16, 3), generator=torch.Generator().manual_seed(1))
    sharpened = _run("sharpen_unsharp", image=image)[0]
    # 0.6.0 always used 0, whatever the shared 0..1 widget said
    assert torch.equal(sharpened, _run("sharpen_unsharp", image=image, threshold=0.9, threshold_int=0)[0])
    raised = _run("sharpen_unsharp", image=image, threshold_int=200)[0]
    assert not torch.equal(sharpened, raised)
    assert torch.equal(raised, _run("sharpen_unsharp", {"threshold": 200}, image=image)[0])


def test_tooltips_name_the_modes():
    for node in NODES:
        optional = node.INPUT_TYPES()["optional"]
        for op, name, key in OWN_WIDGETS:
            if op.op_id not in node.REGISTRY.ops:
                continue
            assert op.op_id in optional[key][1]["tooltip"].removeprefix("Used by: ").split(", ")
            assert op.op_id not in optional[name][1]["tooltip"].removeprefix("Used by: ").split(", ")
            assert not any("tooltip" in d[1] for _, d in _schema_inputs(op.input_schema))
    assert "bool_and" in _node("math_add").INPUT_TYPES()["optional"]["a"][1]["tooltip"]


def test_leftover_shared_values_are_ignored():
    """True in the shared on/off widget belongs to a logic mode, not to Math Add."""
    assert _run("math_add", a=True, b=True)[2] == 0.0


def test_only_changing_modes_rerun():
    def reruns(mode, **inputs):
        value = _node(mode).IS_CHANGED(mode=mode, theme="x", **inputs)
        return isinstance(value, float) and math.isnan(value)

    assert reruns("counter_inc") and reruns("timer_elapsed") and reruns("watch_folder_next")
    assert reruns("seed_cycle", cycle_mode="random") and not reruns("seed_cycle", cycle_mode="fixed")
    assert reruns("filename_format", template="{time}.png") and not reruns("filename_format", template="{date}.png")
    # ComfyUI passes None for a linked input
    assert reruns("seed_cycle", cycle_mode=None) and reruns("filename_format", template=None)
    assert reruns("load_image_glob") and reruns("fs_glob")
    for mode in ("load_image_random_from_folder", "random_uniform", "wildcard_expand", "glitch_shift"):
        assert reruns(mode, seed=-1) and not reruns(mode, seed=5) and not reruns(mode, seed=None)
    assert not reruns("prompt_from_file", seed=-1)
    assert reruns("eval_expr", expr="rand() * 2") and reruns("eval_expr", expr="randint(9)")
    assert not any(reruns("eval_expr", expr=e) for e in ("1 + 1", "brand + 1", "random_seed", None))
    # these draw the same noise each time at -1
    assert not any(reruns(mode, seed=-1) for mode in ("noise_add", "film_grain", "latent_noise_inject"))
    # left out of an API prompt
    assert not reruns("seed_cycle") and not reruns("filename_format")
    assert not reruns("math_add") and not reruns("load_image_path")
    assert _node("math_add").IS_CHANGED(mode=None) == ""


def test_a_widget_value_left_out_of_a_prompt_is_not_filled_in():
    """Only list and dict sockets fall back to the declared default."""
    with pytest.raises(RuntimeError, match="key"):
        _node("aes_encrypt")().process(mode="aes_encrypt", theme="x", plaintext="x")
    assert _run("dict_merge", a={"x": 1})


def test_huge_power_is_rejected_quickly():
    assert _run("eval_expr", expr="2**64 > 0")
    with pytest.raises(RuntimeError, match="too large"):
        _run("eval_expr", expr="4000000**4000000 > 0")


def test_huge_product_is_rejected():
    assert _run("eval_expr", expr="3 * 4")[6] == 12 and _run("eval_expr", expr="'ab' * 2")[6] == "abab"
    with pytest.raises(RuntimeError, match="product is too large"):
        _run("eval_expr", expr="3**49000 * 3**49000 > 0")
    with pytest.raises(RuntimeError, match="something that long"):
        _run("eval_expr", expr="'ab' * 100000")


@pytest.mark.parametrize("mode", ["template_render", "prompt_template_render"])
def test_templates_reject_huge_numbers(mode):
    assert _run(mode, template="{{ 2 ** 10 }} {{ 3 * 4 }} {{ 'ab' * 2 }} {{ 1.5 * n }}", vars_json='{"n": 2}')[0] == "1024 12 abab 3.0"
    with pytest.raises(RuntimeError, match="power result is too large"):
        _run(mode, template="{{ 100000 ** 100000 > 0 }}")
    with pytest.raises(RuntimeError, match="product is too large"):
        _run(mode, template="{{ n ** 49000 * n ** 49000 > 0 }}", vars_json='{"n": 3}')
