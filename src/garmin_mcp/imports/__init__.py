"""Data from other apps, read from their export files. No network calls.

Each source is described by a definition file, not code:

- built in: imports/definitions/<name>.toml
- your own: data/<name>/source.toml (also replaces a built-in one of the same name)

The export itself goes in data/<name>/. See csv_source.py for what a definition may say.
"""

from __future__ import annotations

import re
from pathlib import Path

from .base import FileSource, data_root
from .csv_source import CSVSource

BUILT_IN = Path(__file__).parent / "definitions"
DEFINITION = "source.toml"
NAME = re.compile(r"[a-z0-9_]+")
RESERVED = {"today", "live", "export", "import_problems"}  # keys get_data_overview already uses

_loaded: dict[str, tuple[tuple, CSVSource]] = {}


def definitions() -> dict[str, Path]:
    """name -> definition file. Your own replace built-in ones."""
    found = {p.stem: p for p in sorted(BUILT_IN.glob("*.toml"))}
    root = data_root()
    if root.is_dir():
        found |= {p.parent.name: p for p in sorted(root.glob(f"*/{DEFINITION}"))}
    return dict(sorted(found.items()))


def _build(name: str, path: Path) -> CSVSource:
    """The source, kept while its definition is unchanged. ValueError if it is broken."""
    if not NAME.fullmatch(name) or name in RESERVED:
        raise ValueError(f"{name!r} cannot be a source name: use a-z, 0-9 and _, "
                         f"and not {', '.join(sorted(RESERVED))}")
    key = (path, path.stat().st_mtime_ns, str(data_root()))
    cached = _loaded.get(name)
    if cached and cached[0] == key and cached[1].path == cached[1].file_path():
        return cached[1]  # same definition, same file: keep what it already parsed
    src = CSVSource(name, path, data_root() / name)
    _loaded[name] = (key, src)
    return src


def get(name: str) -> FileSource | None:
    """The source if it is defined and its file is there. ValueError if its definition is broken."""
    path = definitions().get(name)
    if path is None:
        return None
    src = _build(name, path)
    return src if src.path.is_file() else None


def _all() -> dict[str, FileSource | ValueError]:
    out: dict[str, FileSource | ValueError] = {}
    for name, path in definitions().items():
        try:
            out[name] = _build(name, path)
        except ValueError as e:
            out[name] = e
    return out


def names(kind: str | None = None) -> list[str]:
    """Defined sources with a working definition, optionally of one kind."""
    return [n for n, s in _all().items() if isinstance(s, FileSource) and kind in (None, s.kind)]


def available(kind: str | None = None) -> list[FileSource]:
    """Working sources whose file is there."""
    return [s for s in _all().values()
            if isinstance(s, FileSource) and kind in (None, s.kind) and s.path.is_file()]


def problems() -> dict[str, str]:
    """name -> why its definition can't be used."""
    return {n: str(s) for n, s in _all().items() if isinstance(s, ValueError)}


def where(name: str) -> str:
    src = _build(name, definitions()[name])
    env = src.d.get("env_var")
    hint = f" or set {env}" if env else ""
    return f"No {src.label} export at {src.path}. Put the file there{hint}."


__all__ = ["CSVSource", "FileSource", "available", "data_root", "definitions", "get", "names",
           "problems", "where"]
