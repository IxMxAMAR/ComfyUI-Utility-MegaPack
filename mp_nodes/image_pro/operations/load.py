"""Image loaders: path, glob, random-from-folder, last-saved."""

import json
import os
import random

from PIL import Image, ExifTags

from ...io_workflow.operations.filesystem import _confined_glob, _path_is_confined, _require_confined
from ...shared.conversions import pil_to_tensor

from .. import op

_IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp", ".bmp")


def _load_pil_with_metadata(path: str) -> tuple:
    img = Image.open(path)
    img.load()
    width, height = img.size
    exif = {}
    try:
        raw = img.getexif()
        if raw:
            for k, v in raw.items():
                tag = ExifTags.TAGS.get(k, str(k))
                if isinstance(v, (str, int, float)):
                    exif[tag] = v
    except Exception:
        pass
    metadata = json.dumps({"path": os.path.basename(path), "format": img.format, "mode": img.mode, "exif": exif})
    return img, width, height, metadata


def _list_images(folder: str) -> list[str]:
    if not folder:
        raise NotADirectoryError(f"folder not found: {folder!r}")
    folder = _require_confined(folder)
    if not os.path.isdir(folder):
        raise NotADirectoryError(f"folder not found: {folder!r}")
    candidates = [
        p for p in (os.path.join(folder, f) for f in os.listdir(folder))
        if p.lower().endswith(_IMAGE_EXTENSIONS) and _path_is_confined(p)
    ]
    if not candidates:
        raise FileNotFoundError(f"no images in folder: {folder!r}")
    return candidates


@op(
    op_id="load_image_path",
    display_name="Load Image (path)",
    category="Loaders",
    input_schema={"required": {"path": ("STRING", {"default": ""})}},
    output_indices=(0, 2, 3, 4),
    description="Load an image from ComfyUI's input, output or temp folder (relative paths start in input). Outputs: image, width, height, metadata_json.",
)
def load_image_path(self, path):
    if not path:
        raise FileNotFoundError(f"image not found: {path!r}")
    path = _require_confined(path)
    if not os.path.isfile(path):
        raise FileNotFoundError(f"image not found: {path!r}")
    img, w, h, meta = _load_pil_with_metadata(path)
    return (pil_to_tensor(img.convert("RGB")), w, h, meta)


@op(
    op_id="load_image_glob",
    display_name="Load Image (glob, last)",
    category="Loaders",
    input_schema={"required": {
        "pattern": ("STRING", {"default": "*.png"}),
    }},
    output_indices=(0, 2, 3, 4),
    rerun=True,
    description="Load the most recent file matching a glob pattern inside ComfyUI's input, output or temp folder (relative patterns start in input).",
)
def load_image_glob(self, pattern):
    matches = sorted(_confined_glob(pattern), key=os.path.getmtime, reverse=True)
    if not matches:
        raise FileNotFoundError(f"no files match pattern: {pattern!r}")
    img, w, h, meta = _load_pil_with_metadata(matches[0])
    return (pil_to_tensor(img.convert("RGB")), w, h, meta)


@op(
    op_id="load_image_random_from_folder",
    display_name="Load Image (random from folder)",
    category="Loaders",
    input_schema={"required": {
        "folder": ("STRING", {"default": ""}),
        "seed": ("INT", {"default": -1, "min": -1, "max": 0xFFFFFFFF}),
    }},
    output_indices=(0, 2, 3, 4),
    rerun=lambda inputs: inputs.get("seed") == -1,
    description="Pick a random image from the folder. seed = -1 means non-deterministic.",
)
def load_image_random_from_folder(self, folder, seed=-1):
    candidates = _list_images(folder)
    rng = random.Random() if seed == -1 else random.Random(seed)
    chosen = rng.choice(candidates)
    img, w, h, meta = _load_pil_with_metadata(chosen)
    return (pil_to_tensor(img.convert("RGB")), w, h, meta)


@op(
    op_id="load_image_last_saved",
    display_name="Load Image (last saved in folder)",
    category="Loaders",
    input_schema={"required": {"folder": ("STRING", {"default": ""})}},
    output_indices=(0, 2, 3, 4),
    rerun=True,
    description="Load the most recently modified image in the folder.",
)
def load_image_last_saved(self, folder):
    candidates = _list_images(folder)
    chosen = max(candidates, key=os.path.getmtime)
    img, w, h, meta = _load_pil_with_metadata(chosen)
    return (pil_to_tensor(img.convert("RGB")), w, h, meta)


@op(
    op_id="load_image_sequence_nth",
    display_name="Load Image (Nth in sequence)",
    category="Loaders",
    input_schema={"required": {
        "folder": ("STRING", {"default": ""}),
        "index": ("INT", {"default": 0, "min": 0, "max": 100000}),
    }},
    output_indices=(0, 2, 3, 4),
    description="Load the Nth alphabetically-sorted image in the folder. Modulo wrap-around.",
)
def load_image_sequence_nth(self, folder, index=0):
    candidates = sorted(_list_images(folder))
    chosen = candidates[index % len(candidates)]
    img, w, h, meta = _load_pil_with_metadata(chosen)
    return (pil_to_tensor(img.convert("RGB")), w, h, meta)
