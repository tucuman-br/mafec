"""Execução de SMT-LIB escrito por LLM (A4 e A5). O texto é DADO: só comandos de uma lista fixa passam
e nada é executado como código. O solver roda em subprocesso (sandbox quando configurado).

Usa o binário `z3`, se existir; senão o módulo Python `z3` (pacote z3-solver) em um subprocesso isolado.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

from mafec.replay import sandbox

ALLOWED = {"set-logic", "set-info", "declare-const", "declare-fun", "define-fun", "define-sort", "assert",
           "check-sat"}
MAX_BYTES = 60_000
_PY = ("import sys, z3\ns = z3.Solver()\ns.set('timeout', int(sys.argv[2]) * 1000)\n"
       "s.from_string(open(sys.argv[1]).read())\nprint(s.check())\n")


class SmtError(ValueError):
    pass


def top_level_forms(text: str) -> list[str]:
    forms, depth, start, i, n = [], 0, 0, 0, len(text)
    while i < n:
        ch = text[i]
        if ch == ";":
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch == '"':
            i += 1
            while i < n and not (text[i] == '"' and text[i + 1:i + 2] != '"'):
                i += 2 if text[i] == '"' else 1
        elif ch == "|":
            i += 1
            while i < n and text[i] != "|":
                i += 1
        elif ch == "(":
            if depth == 0:
                start = i
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                raise SmtError("parêntese sobrando")
            if depth == 0:
                forms.append(text[start:i + 1])
        elif depth == 0 and not ch.isspace():
            raise SmtError(f"texto fora de comando: {text[i:i + 20]!r}")
        i += 1
    if depth != 0:
        raise SmtError("parênteses desbalanceados")
    return forms


def validate_smt2(text: str) -> str:
    if len(text.encode()) > MAX_BYTES:
        raise SmtError("script grande demais")
    forms = top_level_forms(text)
    if not forms:
        raise SmtError("script vazio")
    heads = [f[1:].split(None, 1)[0].rstrip(")") if f[1:].strip() else "" for f in forms]
    bad = [h for h in heads if h not in ALLOWED]
    if bad:
        raise SmtError(f"comando não permitido: {bad[0]}")
    if heads.count("check-sat") != 1 or heads[-1] != "check-sat":
        raise SmtError("é preciso exatamente um (check-sat), no fim")
    return "\n".join(forms) + "\n"


def _extra_ro(exe: str) -> tuple[str, ...]:
    """O sandbox só enxerga /usr. Z3 instalado no venv (pip z3-solver) fica fora: libera o venv em SOMENTE LEITURA."""
    real = Path(exe).resolve()
    if str(real).startswith("/usr/") or str(Path(exe)).startswith("/usr/"):
        return ()
    pre = Path(sys.prefix).resolve()
    if pre != Path(sys.base_prefix).resolve() and (real == pre or pre in real.parents or Path(exe).parent == pre / "bin"):
        return (str(pre),)
    return (str(real.parent),)


def run_smt2(smt2: str, cfg, work: Path, timeout_s: int = 60) -> tuple[str, str]:
    """-> ('sat'|'unsat'|'unknown'|'error', detalhe)."""
    work.mkdir(parents=True, exist_ok=True)
    f = work / "formalization.smt2"
    f.write_text(smt2, encoding="utf-8")
    z3 = shutil.which("z3")
    cmd = [z3, "-smt2", f"-T:{timeout_s}", str(f)] if z3 else [sys.executable, "-I", "-c", _PY, str(f), str(timeout_s)]
    try:
        cp = subprocess.run(sandbox.wrap(cfg, cmd, work, extra_ro=_extra_ro(cmd[0])), capture_output=True, text=True,
                            timeout=timeout_s + 20, cwd=str(work), env={"PATH": "/usr/bin:/bin"})
    except subprocess.TimeoutExpired:
        return "unknown", "timeout"
    out = (cp.stdout.strip().splitlines() or [""])[0].strip()
    if out in ("sat", "unsat", "unknown"):
        return out, ""
    return "error", (cp.stdout + cp.stderr)[-300:]
