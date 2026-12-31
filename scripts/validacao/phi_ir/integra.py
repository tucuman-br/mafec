#!/usr/bin/env python3
"""integra.py - adaptador do validador interno de phi (phi_ir) para o fluxo de propostas do MAFEC
(portao GV, entre G1 e G2). Roda o validador em SUBPROCESSO (um erro, travamento ou falta de z3 nunca
derruba o lote; o MAFEC nao importa o z3 nem o validador) e devolve um dict:
  {veredito: VALIDA|INVALIDA|NAO_DECIDIDO, motivo, contra (legivel p/ a LLM), tempo, ...}
Regra de seguranca: so INVALIDA pode rejeitar; timeout, erro, falta de z3 ou limite => NAO_DECIDIDO (nunca veta).
Cada chamada grava <outdir>/validador.json (rastro para analise em modo sombra).
Uso avulso (teste): python3 integra.py <dir da tentativa> [--cflags "-I.. -I.."]"""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def legivel(contra: str) -> str:
    """'func_1_B:l_25@0=22; g_33_B@0=1' -> 'l_25=22, g_33=1' (nomes como aparecem na phi)."""
    out = []
    for it in (contra or "").split(";"):
        it = it.strip()
        if not it or "=" not in it:
            continue
        nome, val = it.rsplit("=", 1)
        nome = nome.split(":")[-1]
        m = re.fullmatch(r"(.+?)@(\d+)", nome)
        base, off = (m.group(1), int(m.group(2))) if m else (nome, 0)
        base = re.sub(r"_[AB]$", "", base)
        out.append(f"{base}={val}" if off == 0 else f"{base}[+{off} bytes]={val}")
    return ", ".join(out)


def fabrica(python=None, timeout=120, structs=False, extra=None):
    """-> validador(src, spec, inc, outdir) -> dict (a assinatura que certificar() espera)."""
    py = python or os.environ.get("MAFEC_VALIDADOR_PY") or sys.executable

    def validador(src, spec, inc, outdir):
        outdir = Path(outdir)
        outdir.mkdir(parents=True, exist_ok=True)
        arq = outdir / "validador_src.c"
        arq.write_text(src, encoding="utf-8")
        cmd = [py, str(HERE / "phi_ir.py"), f"--c={arq}", f"--label={spec.rotulo}", f"--phi={spec.phi}", "--json"]
        if inc:
            cmd.append("--cflags=" + " ".join(inc))
        if not structs:
            cmd.append("--no-structs")   # o harness so sorteia structs listadas em havoc_extra; aqui, como o harness
        cmd += list(extra or [])
        t0 = time.time()
        r = {"veredito": "NAO_DECIDIDO", "motivo": "", "contra": ""}
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
            linhas = [ln for ln in p.stdout.splitlines() if ln.startswith("PHI_IR_JSON ")]
            if linhas:
                r.update(json.loads(linhas[-1][len("PHI_IR_JSON "):]))
            else:
                cauda = (p.stderr or p.stdout).strip().splitlines()[-1:] or ["sem saida"]
                r["motivo"] = f"validador sem resultado (rc={p.returncode}): {cauda[0][:160]}"
        except subprocess.TimeoutExpired:
            r["motivo"] = f"timeout do validador ({timeout}s)"
        except Exception as e:  # nunca derruba o lote
            r["motivo"] = f"erro ao chamar o validador: {type(e).__name__}: {e}"[:200]
        if r.get("veredito") not in ("VALIDA", "INVALIDA", "NAO_DECIDIDO"):
            r["veredito"] = "NAO_DECIDIDO"
        r["contra_legivel"] = legivel(r.get("contra", ""))
        r["tempo"] = round(time.time() - t0, 2)
        r["rotulo"], r["phi"] = spec.rotulo, spec.phi
        try:
            (outdir / "validador.json").write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError:
            pass
        # texto para o detalhe/realimentacao (so usado quando rejeita)
        r["contra"] = r["contra_legivel"] or r.get("contra", "")
        return r
    return validador


if __name__ == "__main__":
    import argparse
    sys.path.insert(0, str(HERE))
    import phi_ir
    ap = argparse.ArgumentParser()
    ap.add_argument("tentativa")
    ap.add_argument("--cflags", default="")
    ap.add_argument("--timeout", type=int, default=120)
    a = ap.parse_args()
    base, lab, phi = phi_ir.read_attempt(a.tentativa)

    class S:  # imita o Spec do mafec_div
        rotulo, phi = lab, phi
    out = Path("/tmp") / ("integra_" + os.path.basename(os.path.dirname(a.tentativa.rstrip("/"))))
    r = fabrica(timeout=a.timeout)(Path(base).read_text(encoding="utf-8", errors="replace"), S, a.cflags.split(), out)
    print(json.dumps({k: r[k] for k in ("veredito", "motivo", "contra", "tempo")}, ensure_ascii=False))
