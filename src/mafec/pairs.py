"""Pares do benchmark: <raiz>/<id>/{a.c, b.c, meta.json}.

Campos de meta.json:
  function, return, params[{name,type}], domain[expr C], unwind (opcional)
  expected      rótulo de referência (verdade-terreno), confirmado por `mafec verify-labels`
  a8_expected   comportamento conhecido do A8 quando difere da verdade (ex.: UB nos dois)
  enum_ranges   {param: [lo, hi]} ou {param: [[lo, hi], ...]} (vários intervalos = amostrada) para a enumeração exaustiva (obrigatório para tipos de 32 bits ou mais)
  category      rótulos livres (ex.: ["ub_asymmetry", "shift"])
  loop_proof    true = o par exige invariante de laço (testado por `mafec bench-loops`)
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

from mafec.config import ROOT
from mafec.types import FuncSpec, Param

TRUTH_DIR = ROOT / "benchmarks" / "ground_truth"


@dataclass
class Pair:
    id: str
    dir: Path
    a_path: Path
    b_path: Path
    spec: FuncSpec
    expected: str | None
    unwind: int | None
    basis: str = ""
    notes: str = ""
    a8_expected: str | None = None
    enum_ranges: dict[str, list[tuple[int, int]]] = field(default_factory=dict)
    category: list[str] = field(default_factory=list)
    loop_proof: bool = False      # só fecha com invariante de laço (Etapa 5); fora do bench A8/audit comum

    @property
    def bench_expected(self) -> str | None:
        return self.a8_expected or self.expected

    @property
    def truth_path(self) -> Path:
        return TRUTH_DIR / f"{self.id}.json"

    def source_hash(self) -> str:
        meta = json.loads((self.dir / "meta.json").read_text(encoding="utf-8"))
        key = {k: meta.get(k) for k in ("function", "return", "params", "domain", "enum_ranges")}
        h = hashlib.sha256()
        h.update(self.a_path.read_bytes())
        h.update(self.b_path.read_bytes())
        h.update(json.dumps(key, sort_keys=True).encode())
        return h.hexdigest()[:16]


def _intervals(v) -> list[tuple[int, int]]:
    ivs = [v] if v and not isinstance(v[0], (list, tuple)) else v
    return [(int(a), int(b)) for a, b in ivs]


def load_pair(d: Path) -> Pair:
    d = Path(d)
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    spec = FuncSpec(name=meta["function"], ret=meta["return"],
                    params=tuple(Param(p["name"], p["type"]) for p in meta["params"]),
                    domain=tuple(meta.get("domain", [])))
    return Pair(id=meta.get("id", d.name), dir=d, a_path=d / "a.c", b_path=d / "b.c", spec=spec,
                expected=meta.get("expected"), unwind=meta.get("unwind"), basis=meta.get("basis", ""),
                notes=meta.get("notes", ""), a8_expected=meta.get("a8_expected"),
                enum_ranges={k: _intervals(v) for k, v in meta.get("enum_ranges", {}).items()},
                category=list(meta.get("category", [])), loop_proof=bool(meta.get("loop_proof", False)))


def list_pairs(root: Path) -> list[Pair]:
    return [load_pair(p.parent) for p in sorted(Path(root).glob("*/meta.json"))]
