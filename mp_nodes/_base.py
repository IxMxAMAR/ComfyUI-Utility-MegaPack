"""Base class, registry, and shared types for Utility-MegaPack nodes."""

import copy
from dataclasses import dataclass
from typing import Callable


class AnyType(str):
    """ComfyUI wildcard type.

    ComfyUI compares socket types with `!=`; returning False from `__ne__`
    makes this type compatible with anything. Standard pattern in the
    custom-node ecosystem.
    """

    def __ne__(self, other: object) -> bool:
        return False


ANY = AnyType("*")


@dataclass
class OpDef:
    """One registered operation on a node."""

    op_id: str
    display_name: str
    category: str
    callable: Callable
    input_schema: dict
    output_indices: tuple
    description: str = ""
    # True, or a function of the inputs, if the result changes between runs with the same inputs
    rerun: bool | Callable = False


class OpRegistry:
    """Per-node operation registry. Supports decorator-style registration."""

    def __init__(self) -> None:
        self.ops: dict[str, OpDef] = {}
        # widget schemas in registration order; the node's widget list (and saved
        # workflows' positional widget values) follow this order
        self.schemas: list[dict] = []

    def reserve(self, input_schema: dict) -> None:
        """Keep the widget slots of a removed op so saved workflows still load their values in place."""
        self.schemas.append(input_schema)

    def register(
        self,
        *,
        op_id: str,
        display_name: str,
        category: str,
        input_schema: dict,
        output_indices: tuple,
        description: str = "",
        rerun: bool | Callable = False,
    ) -> Callable[[Callable], Callable]:
        """Decorator that registers a function as an operation on this registry."""

        def decorator(fn: Callable) -> Callable:
            if op_id in self.ops:
                raise ValueError(
                    f"duplicate op_id '{op_id}' (already registered as '{self.ops[op_id].display_name}')"
                )
            # Reserved widget names — collide with `process(mode=..., theme=...)`
            # framework kwargs and surface as cryptic "multiple values for
            # argument 'mode'" runtime errors (Gemini review #8). Catch at
            # registration time so op authors get a clear failure mode.
            for section in ("required", "optional"):
                for reserved in ("mode", "theme"):
                    if reserved in input_schema.get(section, {}):
                        raise ValueError(
                            f"op '{op_id}': widget name '{reserved}' is reserved "
                            f"(collides with the framework's `mode`/`theme` kwargs). "
                            f"Pick a different widget name (e.g. '{reserved}_kind')."
                        )
            self.ops[op_id] = OpDef(
                op_id=op_id,
                display_name=display_name,
                category=category,
                callable=fn,
                input_schema=input_schema,
                output_indices=output_indices,
                description=description,
                rerun=rerun,
            )
            self.schemas.append(input_schema)
            return fn

        return decorator

    def categories(self) -> list[str]:
        return sorted({op.category for op in self.ops.values()})

    def ops_in(self, category: str) -> list[OpDef]:
        return [op for op in self.ops.values() if op.category == category]

    def all_op_ids(self) -> list[str]:
        return sorted(self.ops.keys())


class OutputNotProducedError(RuntimeError):
    """Raised when a workflow wires an opaque output (MODEL/CLIP/VAE) that the active mode does not produce."""

    def __init__(self, *, slot_name: str, op_id: str) -> None:
        self.slot_name = slot_name
        self.op_id = op_id
        super().__init__(
            f"Operation '{op_id}' does not produce a '{slot_name}' output — "
            f"disconnect that slot or pick a different mode."
        )


def _default_for_type(type_name: str, op_id: str):
    """Return a type-appropriate default for an unfilled output slot.

    Lazy-imports torch so this module can be imported in tooling environments
    where torch isn't installed (e.g. doc-generation pipelines).
    """
    if isinstance(type_name, AnyType):
        return None
    if type_name == "STRING":
        return ""
    if type_name == "INT":
        return 0
    if type_name == "FLOAT":
        return 0.0
    if type_name == "BOOLEAN":
        return False
    if type_name == "LIST":
        return []
    if type_name == "DICT":
        return {}
    if type_name in ("MODEL", "CLIP", "VAE"):
        # Opaque types — return None and let ComfyUI's runtime raise a clear error
        # at the wiring level if a downstream node tries to use None as a model.
        # We don't have visibility into which output sockets are wired at this
        # layer, so eager raising here would break valid workflows that produce
        # only the non-opaque outputs.
        return None
    if type_name == "IMAGE":
        import torch

        return torch.zeros((1, 1, 1, 3))
    if type_name == "MASK":
        import torch

        return torch.zeros((1, 1, 1))
    if type_name == "LATENT":
        # Empty dict, NOT a hardcoded 4-channel zero latent. Flux/SD3/etc.
        # use 16 channels, so the old default would cause cryptic shape
        # mismatches downstream (Gemini review #6). Downstream nodes that
        # need samples will raise a clear "missing 'samples'" error instead.
        return {}
    return None


def _pad_outputs(
    *,
    op_result: tuple,
    output_indices: tuple,
    return_types: tuple,
    op_id: str,
) -> tuple:
    """Pad an op's result tuple to the full RETURN_TYPES width.

    Filled slots come from `op_result` in the order given by `output_indices`.
    Unfilled slots get type-appropriate defaults from `_default_for_type`.
    Opaque types (MODEL/CLIP/VAE) pad to None — ComfyUI's runtime then surfaces
    a clear error at the wire level if a downstream node tries to use None.
    LATENT pads to {} for the same reason (avoid wrong-channel-count crashes).
    """
    for idx in output_indices:
        if idx >= len(return_types):
            raise ValueError(
                f"[{op_id}] output_indices={output_indices!r} is out of range "
                f"for RETURN_TYPES of length {len(return_types)}"
            )
    out = [None] * len(return_types)
    for idx, value in zip(output_indices, op_result):
        out[idx] = value
    filled = set(output_indices)
    for i, type_name in enumerate(return_types):
        if i not in filled:
            out[i] = _default_for_type(type_name, op_id=op_id)
    return tuple(out)


THEME_CHOICES: list[str] = [
    "(use pack default)",
    "(use ComfyUI default)",
    "cyberpunk",
    "minimalist",
    "glassmorphic",
    "retro_terminal",
    "default",
    "holographic",
    "paper_ink",
    "brutalist",
    "solarized_dark",
    "dracula",
    "high_contrast",
    # v0.2.0 additions
    "blueprint",
    "nord",
    "synthwave",
    "e_ink",
]


_WIDGET_TYPES = {"BOOLEAN": bool, "INT": int, "FLOAT": (int, float), "STRING": str}


def _schema_inputs(schema: dict) -> list:
    return [*schema.get("required", {}).items(), *schema.get("optional", {}).items()]


def _type_name(definition: tuple) -> str:
    return "COMBO" if isinstance(definition[0], (list, tuple)) else definition[0]


def _feeds_shared_input(op_inputs: dict, linked: set, name: str, own_name: str, own: tuple, shared: tuple) -> bool:
    """True if a workflow from before 0.7.0 still passes this input under its shared name."""
    if name not in op_inputs or own_name in linked:
        return False
    if _type_name(own) in _WIDGET_TYPES:
        if own_name not in op_inputs:
            return True
        if op_inputs[own_name] != own[1].get("default"):
            return False
    elif own_name in op_inputs:
        return False
    if name in linked:
        return True
    value, shared_type = op_inputs[name], _type_name(shared)
    # a value that is not of the shared widget's type came in through a link
    if not isinstance(value, _WIDGET_TYPES.get(shared_type, ())):
        return True
    types = (_type_name(own), shared_type)
    if types == ("FLOAT", "INT"):  # a noise amount of 0 or 1; the shared default 150 is out of range
        return own[1]["min"] <= value <= own[1]["max"]
    # numbers typed into a text input that used to show up as a number widget
    return types == ("STRING", "FLOAT") and value != shared[1].get("default")


class MegaPackNodeBase:
    """Shared base class for all Utility-MegaPack node classes.

    Subclasses must set:
      - REGISTRY: an OpRegistry instance
      - RETURN_TYPES: tuple of ComfyUI output type names
      - RETURN_NAMES: tuple of socket display names
    """

    REGISTRY: OpRegistry = None  # type: ignore[assignment]
    RETURN_TYPES: tuple = ()
    RETURN_NAMES: tuple = ()
    FUNCTION = "process"
    CATEGORY = "Utility-MegaPack"

    @classmethod
    def INPUT_TYPES(cls) -> dict:
        if cls.REGISTRY is None:
            raise RuntimeError(f"{cls.__name__}.REGISTRY is not set")

        op_ids = cls.REGISTRY.all_op_ids()
        if not op_ids:
            raise RuntimeError(f"{cls.__name__}.REGISTRY has no registered operations")

        required: dict = {"mode": (op_ids, {"default": op_ids[0]})}
        # Per-op widgets all live in optional; each op only receives its own (see process).
        optional, _ = cls._op_widgets()

        # Theme widget last in required.
        required["theme"] = (THEME_CHOICES, {"default": "(use pack default)"})

        # Lets process() see which inputs are linked. Not named "prompt": filename_format has that input.
        hidden = {"_dynprompt": "DYNPROMPT", "_node_id": "UNIQUE_ID"}
        return {"required": required, "optional": optional, "hidden": hidden}

    @classmethod
    def _op_widgets(cls) -> tuple:
        """Return (widgets, names): the node's widgets, and which one each (op_id, input) reads.

        Ops that use the same input name share a widget. An op that needs another type gets a
        widget of its own, named after that type and added last, so the positional widget values
        of saved workflows keep their place. The tooltips of both list the modes that read them.
        """
        widgets: dict = {}
        for schema in cls.REGISTRY.schemas:
            for name, definition in _schema_inputs(schema):
                widgets.setdefault(name, definition)
        names: dict = {}
        readers: dict = {}
        split = set()
        for op in cls.REGISTRY.ops.values():
            for name, definition in _schema_inputs(op.input_schema):
                own, shared = _type_name(definition), _type_name(widgets[name])
                key = name
                if own != shared:
                    key = f"{name}_{own.lower()}"
                    widgets.setdefault(key, definition)
                    split.update((name, key))
                names[op.op_id, name] = key
                readers.setdefault(key, []).append(op.op_id)
        for key in split & readers.keys():
            kind, options = widgets[key]
            widgets[key] = (kind, {**options, "tooltip": "Used by: " + ", ".join(readers[key])})
        return widgets, names

    @classmethod
    def IS_CHANGED(cls, mode=None, **op_inputs):
        op = cls.REGISTRY.ops.get(mode)
        rerun = op is not None and op.rerun
        if callable(rerun):
            rerun = rerun(op_inputs)
        return float("nan") if rerun else ""

    def process(self, *, mode: str, theme: str, _dynprompt=None, _node_id=None, **op_inputs) -> tuple:
        """Dispatch to the registered op identified by `mode`.

        `theme` is accepted for ComfyUI widget-binding but ignored on the Python side
        — themes are applied client-side by the JS theme engine.
        """
        op = self.REGISTRY.ops.get(mode)
        if op is None:
            raise RuntimeError(
                f"unknown mode '{mode}' on {type(self).__name__} "
                f"(registered: {self.REGISTRY.all_op_ids()})"
            )

        # ComfyUI sends every widget of the node; pass the op only the inputs it declares
        widgets, names = self._op_widgets()
        node_inputs = _dynprompt.get_node(_node_id)["inputs"] if _dynprompt is not None else {}
        linked = {name for name, value in node_inputs.items() if isinstance(value, list)}
        kwargs = {}
        for name, definition in _schema_inputs(op.input_schema):
            key = names[op.op_id, name]
            if key != name and _feeds_shared_input(op_inputs, linked, name, key, widgets[key], widgets[name]):
                key = name
            if key in op_inputs:
                kwargs[name] = op_inputs[key]
            elif _type_name(definition) not in (*_WIDGET_TYPES, "COMBO") and "default" in definition[1]:
                kwargs[name] = copy.copy(definition[1]["default"])
        try:
            op_result = op.callable(self, **kwargs)
        except OutputNotProducedError:
            raise
        except Exception as exc:
            raise RuntimeError(
                f"[{type(self).__name__}/{op.op_id}] {exc}"
            ) from exc

        return _pad_outputs(
            op_result=op_result,
            output_indices=op.output_indices,
            return_types=self.RETURN_TYPES,
            op_id=op.op_id,
        )
