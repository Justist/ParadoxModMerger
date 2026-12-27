"""Read mod descriptors and enumerate payload files without modifying any source."""

from __future__ import annotations

import contextlib
import hashlib
import os
from pathlib import Path, PurePosixPath
from typing import List, Tuple

from .cwparse import Block, parse, ParseError, Scalar
from .model import Mod, SourceFile


class BuildError(ValueError):
    """A problem that prevents analysis (bad input), as opposed to a mod conflict."""
SKIP_DIRS = frozenset({".git", ".hg", ".svn", ".cwtools", ".idea", ".vscode", ".vs",
                       "__pycache__", ".pytest_cache", ".venv", "node_modules", "__macosx"})
SKIP_FILES = frozenset({".ds_store", "thumbs.db", "desktop.ini"})
METADATA_FILES = frozenset({"descriptor.mod", "thumbnail.png"})  # replaced by generated metadata


def decode(data: bytes) -> Tuple[str, str]:
    """Decode script/localisation bytes; the original bytes are what gets copied."""
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig"), "utf-8-sig"
    for encoding in ("utf-8", "cp1252", "latin-1"):
        with contextlib.suppress(UnicodeDecodeError):
            return data.decode(encoding), encoding
    raise AssertionError("latin-1 decodes every byte")


def quote(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def safe_relative(value: str) -> str:
    value = value.replace("\\", "/").strip()
    path = PurePosixPath(value)
    if (not value or path.is_absolute() or ":" in value or "//" in value
            or any(part in (".", "..") for part in value.split("/"))):
        raise BuildError(f"Unsafe relative path: {value!r}")
    return path.as_posix()


def load_mod(source: Path, order: int) -> Mod:
    """Accept a mod directory or a launcher ``.mod`` file that points to one."""
    source = source.resolve()
    descriptor = source if source.is_file() else source / "descriptor.mod"
    try:
        block = (parse(decode(descriptor.read_bytes())[0], descriptor).root
                 if descriptor.is_file() else Block([], 0, 0))
    except ParseError as exc:
        raise BuildError(str(exc)) from exc
    if block.scalar("archive"):
        raise BuildError(f"{descriptor}: unpack archive mods before merging")
    root = source
    if source.is_file():
        root = _resolve_mod_path(block, descriptor)
    if not root.is_dir():
        raise BuildError(f"Not a mod directory: {root}")
    replace_paths, dependencies, tags = [], [], []
    for entry in block.entries:
        key = entry.key.text.casefold() if entry.key else ""
        if key == "replace_path" and isinstance(entry.value, Scalar):
            replace_paths.append(safe_relative(entry.value.text))
        elif isinstance(entry.value, Block) and key in ("dependencies", "tags"):
            names = [e.value.text for e in entry.value.entries
                     if e.key is None and isinstance(e.value, Scalar)]
            (dependencies if key == "dependencies" else tags).extend(names)
    return Mod(order, block.scalar("name") or root.name, root, tuple(replace_paths),
        tuple(dependencies), tuple(tags))


def _resolve_mod_path(block, descriptor):
    target = block.scalar("path")
    if block.scalar("archive") or target is None:
        raise BuildError(f"{descriptor}: needs a directory path=; unpack archive mods first")
    candidates = [Path(target).expanduser(), descriptor.parent / target,
                  descriptor.parent.parent / target]
    found = next((c.resolve() for c in candidates if c.is_dir()), None)
    if found is None:
        raise BuildError(f"{descriptor}: cannot resolve path={target!r}")
    return found


def scan(mod: Mod) -> Tuple[List[SourceFile], List[str]]:
    """Return payload files and the root-level files that were ignored.

    Game content always lives in sub-folders; descriptor, thumbnail, readme and
    similar root-level files are replaced by the generated mod's own metadata.
    """
    files: List[SourceFile] = []
    ignored: List[str] = []
    for directory, subdirs, names in os.walk(mod.path):
        base = Path(directory)
        for name in subdirs:
            if (base / name).is_symlink():
                raise BuildError(f"Symlinked directories are not supported: {base / name}")
        subdirs[:] = sorted((d for d in subdirs if d.casefold() not in SKIP_DIRS), key=str.casefold)
        for name in sorted(names, key=str.casefold):
            path = base / name
            relative = path.relative_to(mod.path)
            if name.casefold() in SKIP_FILES:
                continue
            if len(relative.parts) == 1:
                if name.casefold() not in METADATA_FILES and path.suffix.casefold() != ".mod":
                    ignored.append(name)
                continue
            if path.is_symlink():
                raise BuildError(f"Symlinks are not supported: {path}")
            files.append(SourceFile(safe_relative(relative.as_posix()), path, mod,
                path.stat().st_size))
    return files, ignored


def file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
