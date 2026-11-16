"""Pares do benchmark: benchmarks/pairs/<id>/{a.c, b.c, meta.json}."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from mafec.types import FuncSpec, Param


@dataclass
class Pair:
    id: str
    dir: Path
    a_path: Path
    b_path: Path
    spec: FuncSpec
    expected: str | None      # "equivalent" | "not_equivalent" | None
    unwind: int | None
    basis: str = ""
    notes: str = ""


def load_pair(d: Path) -> Pair:
    d = Path(d)
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    spec = FuncSpec(
        name=meta["function"],
        ret=meta["return"],
        params=tuple(Param(p["name"], p["type"]) for p in meta["params"]),
        domain=tuple(meta.get("domain", [])),
    )
    return Pair(
        id=meta.get("id", d.name), dir=d, a_path=d / "a.c", b_path=d / "b.c",
        spec=spec, expected=meta.get("expected"), unwind=meta.get("unwind"),
        basis=meta.get("basis", ""), notes=meta.get("notes", ""),
    )


def list_pairs(root: Path) -> list[Pair]:
    return [load_pair(p.parent) for p in sorted(Path(root).glob("*/meta.json"))]
