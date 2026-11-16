"""Gerador determinístico de mutantes para o benchmark (sem LLM).

Cada mutante é um novo par: a.c = original de A; b.c = B com UMA troca de operador/constante.
O rótulo NÃO é presumido: vem da enumeração (`mafec truth-all`). Mutantes equivalentes à
origem aparecem como "equivalent" e são mantidos (são o caso difícil de falso positivo).
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from mafec.pairs import Pair

_SWAPS = [("<=", "<"), ("<", "<="), (">=", ">"), (">", ">="), ("==", "!="), ("!=", "=="),
          ("+", "-"), ("-", "+"), ("<<", ">>"), (">>", "<<"), ("&&", "||"), ("||", "&&")]
_TOKEN = re.compile(r"<<|>>|<=|>=|==|!=|&&|\|\||[+\-<>]|\b\d+\b")


def mutate_source(src: str) -> list[tuple[str, str]]:
    """Retorna [(descrição, código mutado)] com uma mutação por ocorrência."""
    out: list[tuple[str, str]] = []
    for m in _TOKEN.finditer(src):
        tok = m.group(0)
        repl: list[str] = []
        if tok.isdigit():
            n = int(tok)
            repl = [str(n + 1)] + ([str(n - 1)] if n > 0 else [])
        else:
            repl = [b for a, b in _SWAPS if a == tok]
        if tok in ("+", "-") and src[m.start() - 1:m.start()] in ("+", "-"):
            continue  # parte de ++ ou --
        if tok in ("+", "-") and src[m.end():m.end() + 1] in ("+", "-", "="):
            continue
        for r in repl:
            out.append((f"{tok!r}->{r!r} @{m.start()}", src[:m.start()] + r + src[m.end():]))
    seen, uniq = set(), []
    for d, s in out:
        if s != src and s not in seen:
            seen.add(s)
            uniq.append((d, s))
    return uniq


def write_mutants(pair: Pair, out_root: Path, limit: int = 12) -> list[Path]:
    meta = json.loads((pair.dir / "meta.json").read_text(encoding="utf-8"))
    made: list[Path] = []
    for i, (desc, mutated) in enumerate(mutate_source(pair.b_path.read_text(encoding="utf-8"))[:limit], 1):
        d = out_root / f"{pair.id}_m{i:02d}"
        d.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(pair.a_path, d / "a.c")
        (d / "b.c").write_text(mutated, encoding="utf-8")
        m = {k: v for k, v in meta.items() if k not in ("expected", "a8_expected", "notes")}
        m.update(id=d.name, basis="mutante de " + pair.id + "; rótulo por enumeração",
                 category=list(meta.get("category", [])) + ["mutante"], notes=f"mutação: {desc}")
        (d / "meta.json").write_text(json.dumps(m, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        made.append(d)
    return made
