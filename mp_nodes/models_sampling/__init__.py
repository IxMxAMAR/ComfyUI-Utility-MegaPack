"""ModelsSamplingNode — model intel, resolution helpers, seed/sampler ops."""

from .._base import MegaPackNodeBase, OpRegistry

REGISTRY = OpRegistry()
op = REGISTRY.register

from .operations import (  # noqa: E402, F401
    model_intel,
    resolution,
    seed_sampling,
    model_resolution,
)


class ModelsSamplingNode(MegaPackNodeBase):
    REGISTRY = REGISTRY
    RETURN_TYPES = ("MODEL", "CLIP", "VAE", "STRING", "STRING", "INT", "INT", "FLOAT", "DICT")
    RETURN_NAMES = ("model", "clip", "vae", "name", "sampler", "seed", "dim", "cfg", "params")
