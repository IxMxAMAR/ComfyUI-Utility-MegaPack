"""IOWorkflowNode — filesystem, save-with-manifest, sweeps, monitors."""

from .._base import MegaPackNodeBase, OpRegistry

REGISTRY = OpRegistry()
op = REGISTRY.register
reserve = REGISTRY.reserve

from .operations import (  # noqa: E402, F401
    filesystem,
    workflow,
    system,
)


class IOWorkflowNode(MegaPackNodeBase):
    REGISTRY = REGISTRY
    RETURN_TYPES = ("STRING", "DICT", "IMAGE", "INT")
    RETURN_NAMES = ("text", "parsed", "image", "status_code")
