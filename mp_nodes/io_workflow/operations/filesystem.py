"""Filesystem and path operations."""

import glob as _glob
import os
import re
import shutil

from .. import op


try:
    import folder_paths  # type: ignore
except ImportError:
    folder_paths = None

_OUTSIDE_MSG = "Utility-MegaPack: path must be inside ComfyUI's input, output or temp folder"
_GLOB_CHARS = re.compile(r"[*?\[]")


def _comfy_dirs() -> dict[str, str]:
    if folder_paths is not None:
        return {
            "input": folder_paths.get_input_directory(),
            "output": folder_paths.get_output_directory(),
            "temp": folder_paths.get_temp_directory(),
        }
    # Fallback for non-ComfyUI environments (tests, doc gen)
    return {name: os.path.abspath(name) for name in ("input", "output", "temp")}


def _confined_roots(extra_roots=()) -> list[str]:
    roots = [*_comfy_dirs().values(), *extra_roots]
    return [os.path.realpath(r) for r in roots if r]


def _confined_real(target: str, base: str = "input", extra_roots=()) -> str | None:
    """Resolve `target` (relative paths are anchored to the `base` folder) and
    return its real path if it lies inside a root, else None."""
    drive, tail = os.path.splitdrive(target)
    if drive and not tail.startswith(("/", "\\")):
        return None  # drive-relative ("C:name") is ambiguous, never resolve it
    # Lexical pre-check: realpath opens a handle on Windows, so a UNC path
    # outside the roots would contact its host before containment is known.
    joined = os.path.abspath(os.path.join(_comfy_dirs()[base], target))
    lexical_roots = [os.path.abspath(r) for r in [*_comfy_dirs().values(), *extra_roots] if r]
    if not _under_any(joined, [*lexical_roots, *_confined_roots(extra_roots)]):
        return None
    real = os.path.realpath(joined)
    return real if _under_any(real, _confined_roots(extra_roots)) else None


def _under_any(path: str, roots: list[str]) -> bool:
    # normcase handles Windows case-insensitive paths and forward/back slashes.
    norm = os.path.normcase(path)
    for root in roots:
        norm_root = os.path.normcase(root)
        try:
            if os.path.commonpath([norm, norm_root]) == norm_root:
                return True
        except ValueError:
            continue
    return False


def _path_is_confined(target: str, base: str = "input", extra_roots=()) -> bool:
    return _confined_real(target, base, extra_roots) is not None


def _require_confined(path: str, base: str = "input", extra_roots=()) -> str:
    real = _confined_real(path, base, extra_roots)
    if real is None:
        raise ValueError(_OUTSIDE_MSG)
    return real


def _require_confined_entry(path: str, base: str = "input") -> str:
    """Confine the parent folder only, so the op acts on a link itself rather than its target."""
    joined = os.path.abspath(os.path.join(_comfy_dirs()[base], path))
    name = os.path.basename(joined)
    parent = _require_confined(os.path.dirname(joined), base)
    entry = os.path.join(parent, name)
    # a name such as "D:x" makes join drop the parent, so the entry must still sit in it
    if not name or os.path.normcase(os.path.dirname(entry)) != os.path.normcase(parent):
        raise ValueError(_OUTSIDE_MSG)
    return entry


def _confined_glob(pattern: str, base: str = "input", recursive: bool = False, extra_roots=()) -> list[str]:
    if not pattern:
        return []
    parts = re.split(r"[\\/]", pattern)
    if ".." in parts:
        raise ValueError(_OUTSIDE_MSG)
    fixed = []
    for part in parts:
        if _GLOB_CHARS.search(part):
            break
        fixed.append(part)
    prefix = "/".join(fixed) if fixed else "."
    _require_confined(prefix or "/", base, extra_roots)
    full = os.path.join(_glob.escape(_comfy_dirs()[base]), pattern)
    matches = _glob.glob(full, recursive=bool(recursive))
    return sorted(m for m in matches if _path_is_confined(m, base, extra_roots))


@op(
    op_id="fs_mkdir",
    display_name="FS Mkdir",
    category="Filesystem",
    input_schema={"required": {
        "path": ("STRING", {"default": ""}),
        "exist_ok": ("BOOLEAN", {"default": True}),
    }},
    output_indices=(0,),
    description="Create directory (recursive). Returns the created path.",
)
def fs_mkdir(self, path, exist_ok=True):
    if not path:
        raise ValueError("path is required")
    real = _require_confined(path)
    os.makedirs(real, exist_ok=bool(exist_ok))
    return (real,)


@op(
    op_id="fs_exists",
    display_name="FS Exists",
    category="Filesystem",
    input_schema={"required": {"path": ("STRING", {"default": ""})}},
    output_indices=(1,),
    rerun=True,
    description="Returns DICT with `is_file`, `is_dir`, `exists`, `size_bytes`.",
)
def fs_exists(self, path):
    info = {"path": path, "exists": False, "is_file": False, "is_dir": False, "size_bytes": 0}
    if not path:
        return (info,)
    real = _require_confined(path)
    if os.path.exists(real):
        info["exists"] = True
        info["is_file"] = os.path.isfile(real)
        info["is_dir"] = os.path.isdir(real)
        if info["is_file"]:
            info["size_bytes"] = os.path.getsize(real)
    return (info,)


@op(
    op_id="fs_glob",
    display_name="FS Glob",
    category="Filesystem",
    input_schema={"required": {
        "pattern": ("STRING", {"default": ""}),
        "recursive": ("BOOLEAN", {"default": False}),
    }},
    output_indices=(1,),
    rerun=True,
    description="Returns DICT with `matches` (list) and `count`. Relative patterns start in the input folder.",
)
def fs_glob(self, pattern, recursive=False):
    matches = _confined_glob(pattern, recursive=recursive)
    return ({"matches": matches, "count": len(matches)},)


@op(
    op_id="fs_copy",
    display_name="FS Copy",
    category="Filesystem",
    input_schema={"required": {
        "src": ("STRING", {"default": ""}),
        "dst": ("STRING", {"default": ""}),
        "overwrite": ("BOOLEAN", {"default": False}),
    }},
    output_indices=(0,),
)
def fs_copy(self, src, dst, overwrite=False):
    src = _require_confined(src)
    dst = _require_confined(dst)
    if not os.path.isfile(src):
        raise FileNotFoundError(f"source file not found: {src!r}")
    if os.path.exists(dst) and not overwrite:
        raise FileExistsError(f"destination exists and overwrite=False: {dst!r}")
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copy2(src, dst)
    return (dst,)


@op(
    op_id="fs_move",
    display_name="FS Move",
    category="Filesystem",
    input_schema={"required": {
        "src": ("STRING", {"default": ""}),
        "dst": ("STRING", {"default": ""}),
        "overwrite": ("BOOLEAN", {"default": False}),
    }},
    output_indices=(0,),
)
def fs_move(self, src, dst, overwrite=False):
    src = _require_confined_entry(src)
    dst = _require_confined_entry(dst)
    if not os.path.isfile(src):
        raise FileNotFoundError(f"source file not found: {src!r}")
    if os.path.lexists(dst) and not overwrite:
        raise FileExistsError(f"destination exists and overwrite=False: {dst!r}")
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.lexists(dst) and overwrite:
        os.remove(dst)  # a link at dst is replaced, never written through
    shutil.move(src, dst)
    return (dst,)


@op(
    op_id="fs_delete",
    display_name="FS Delete (file)",
    category="Filesystem",
    input_schema={"required": {
        "path": ("STRING", {"default": ""}),
        "missing_ok": ("BOOLEAN", {"default": False}),
    }},
    output_indices=(0,),
    description="Delete a file (not a directory). Use with care.",
)
def fs_delete(self, path, missing_ok=False):
    path = _require_confined_entry(path)
    if not os.path.lexists(path):
        if missing_ok:
            return (path,)
        raise FileNotFoundError(f"path not found: {path!r}")
    if os.path.isdir(path):
        raise IsADirectoryError(f"refusing to delete directory: {path!r} (use a dedicated tool)")
    os.remove(path)
    return (path,)


@op(
    op_id="path_join",
    display_name="Path Join",
    category="Filesystem",
    input_schema={"required": {
        "a": ("STRING", {"default": ""}),
        "b": ("STRING", {"default": ""}),
        "c": ("STRING", {"default": ""}),
    }},
    output_indices=(0,),
)
def path_join(self, a, b, c=""):
    parts = [p for p in (a, b, c) if p]
    return (os.path.join(*parts) if parts else "",)


@op(
    op_id="path_basename",
    display_name="Path Basename",
    category="Filesystem",
    input_schema={"required": {"path": ("STRING", {"default": ""})}},
    output_indices=(0,),
)
def path_basename(self, path):
    return (os.path.basename(path),)


@op(
    op_id="path_dirname",
    display_name="Path Dirname",
    category="Filesystem",
    input_schema={"required": {"path": ("STRING", {"default": ""})}},
    output_indices=(0,),
)
def path_dirname(self, path):
    return (os.path.dirname(path),)


_FILENAME_FORBIDDEN = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


@op(
    op_id="path_sanitize_filename",
    display_name="Sanitize Filename",
    category="Filesystem",
    input_schema={"required": {
        "filename": ("STRING", {"default": ""}),
        "replacement": ("STRING", {"default": "_"}),
    }},
    output_indices=(0,),
    description="Replace OS-forbidden filename chars (<>:\"/\\|?*, control chars).",
)
def path_sanitize_filename(self, filename, replacement="_"):
    return (_FILENAME_FORBIDDEN.sub(replacement, filename).strip(" .") or "untitled",)
