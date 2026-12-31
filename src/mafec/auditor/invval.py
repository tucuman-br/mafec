"""Adaptador do validador interno de invariantes (modo função): roda `inv_ir.py` em SUBPROCESSO.

O MAFEC não importa z3 nem o validador: um erro, travamento ou a falta do z3 nunca derruba a rodada.
Regra de segurança (a mesma do portão GV): só `INVALIDA` pode reprovar; timeout, erro, saída ilegível,
premissas vácuas ou construção fora do subconjunto => `NAO_DECIDIDO` (nunca veta).

Contrato: `validar(arq, ...)` recebe o caminho de um `obl_{INIT|STEP|TERM}.c` e devolve
  {veredito: VALIDA|INVALIDA|NAO_DECIDIDO, motivo: str, contra: dict[str,int], tempo: float}
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "scripts" / "validacao" / "phi_ir" / "inv_ir.py"
VEREDITOS = ("VALIDA", "INVALIDA", "NAO_DECIDIDO")


def padrao_python() -> str:
    """python com z3: $MAFEC_VALIDADOR_PY, senão o .venv do repositório, senão o do próprio processo."""
    env = os.environ.get("MAFEC_VALIDADOR_PY")
    if env:
        return env
    venv = ROOT / ".venv" / "bin" / "python"
    return str(venv) if venv.exists() else sys.executable


def contra_texto(contra: dict) -> str:
    return ", ".join(f"{k}={v}" for k, v in contra.items())


def _nd(motivo: str, t0: float) -> dict:
    return {"veredito": "NAO_DECIDIDO", "motivo": motivo, "contra": {}, "tempo": round(time.monotonic() - t0, 2)}


def validar(arq: Path, python: str = "", script: Path | None = None, timeout_s: int = 60) -> dict:
    t0 = time.monotonic()
    arq = Path(arq)
    m = re.search(r"obl_([A-Z]+)", arq.name)
    if not m:
        return _nd(f"nome de arquivo inesperado: {arq.name}", t0)
    nome = m.group(1)
    py, sc = python or padrao_python(), Path(script) if script else SCRIPT
    if not sc.exists():
        return _nd(f"validador ausente: {sc}", t0)
    try:
        cp = subprocess.run([py, "-I", str(sc), "--json", str(arq)], capture_output=True, text=True,
                            timeout=timeout_s, cwd=str(arq.parent))
    except subprocess.TimeoutExpired:
        return _nd(f"timeout do validador ({timeout_s}s)", t0)
    except OSError as e:
        return _nd(f"não executou o validador: {e}", t0)
    if cp.returncode != 0:
        return _nd("validador falhou: " + (cp.stderr.strip().splitlines() or ["sem mensagem"])[-1][:160], t0)
    try:
        r = json.loads(cp.stdout)[nome]
        v = r["veredito"]
        if v not in VEREDITOS:
            raise ValueError(v)
        contra = {str(k): int(x) for k, x in dict(r.get("contra") or {}).items()}
        return {"veredito": v, "motivo": str(r.get("motivo", ""))[:200], "contra": contra,
                "tempo": round(time.monotonic() - t0, 2)}
    except (ValueError, KeyError, TypeError):
        return _nd("saída do validador ilegível", t0)
