"""Extrai de um log do ESBMC (contraexemplo do miter de programa inteiro) a PRIMEIRA escrita em csmith_sink_ em que
A e B diferem, e mostra a linha de código que a produziu em cada lado.

O miter registra cada escrita no sink em __eqb_logA / __eqb_logB, que atualizam o hash corrente (__eqb_hA / __eqb_hB).
O script lê, na ordem do traço, os valores sucessivos de cada hash e compara A com B posição a posição.

Uso: python equibench_cex.py miter_work/esbmc_10_base.log miter_work/miter_10_esbmc_base.c [--raw]
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ST = re.compile(r"^State (\d+) file (\S+) line (\d+) column (\d+) function (\S+) thread")
ASG = re.compile(r"^\s+(\S+?)\s*=\s*(\S+)")


def estados(log: str):
    cur = None
    for ln in log.splitlines():
        m = ST.match(ln)
        if m:
            if cur:
                yield cur
            cur = {"n": int(m.group(1)), "arq": m.group(2), "linha": int(m.group(3)), "col": int(m.group(4)),
                   "fn": m.group(5), "asg": [], "bruto": [ln]}
            continue
        if cur is not None:
            if ln.startswith("Violated property") or ln.startswith("VERIFICATION"):
                yield cur
                cur = None
                continue
            cur["bruto"].append(ln)
            a = ASG.match(ln)
            if a:
                cur["asg"].append((a.group(1), a.group(2)))
    if cur:
        yield cur


def valor(asg, nome):
    for k, v in asg:
        if k == nome or k.endswith("::" + nome) or k.endswith(nome):
            return v
    return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("log", type=Path)
    ap.add_argument("fonte", type=Path, help="o .c do miter usado no ESBMC (para mostrar a linha de origem)")
    ap.add_argument("--raw", action="store_true", help="imprime os estados brutos em torno do 1º desvio")
    a = ap.parse_args()
    est = list(estados(a.log.read_text(encoding="utf-8", errors="replace")))
    src = a.fonte.read_text(encoding="utf-8", errors="replace").splitlines()
    if not est:
        print("nenhum estado de contraexemplo no log", file=sys.stderr)
        sys.exit(2)
    seq = {"A": [], "B": []}          # (índice do estado, valor do hash, estado de origem)
    ultimo = None
    for i, s in enumerate(est):
        if s["fn"] in ("__eqb_logA", "__eqb_logB"):
            lado = s["fn"][-1]
            v = valor(s["asg"], f"__eqb_h{lado}")
            if v is not None:
                seq[lado].append((i, v, ultimo))
        elif not s["fn"].startswith("__eqb"):
            ultimo = s
    print(f"escritas no sink vistas no contraexemplo: A={len(seq['A'])} B={len(seq['B'])}")
    if not seq["A"] or not seq["B"]:
        print("não consegui ler os hashes; formato do traço diferente do esperado. Rode com --raw e cole a saída.")
        for s in est[:6]:
            print("\n".join(s["bruto"][:8]))
        sys.exit(1)
    k = next((j for j in range(min(len(seq["A"]), len(seq["B"]))) if seq["A"][j][1] != seq["B"][j][1]), None)
    if k is None:
        print("os hashes coincidem até a menor das sequências; a diferença é na CONTAGEM de escritas "
              f"(A={len(seq['A'])}, B={len(seq['B'])}).")
        k = min(len(seq["A"]), len(seq["B"]))
        lados = [("A", seq["A"][k - 1] if k else None), ("B", seq["B"][k - 1] if k else None)]
        print("(origem da última escrita em comum, e da primeira a mais, abaixo)")
        mais = "A" if len(seq["A"]) > len(seq["B"]) else "B"
        if len(seq[mais]) > k:
            lados.append((mais + " (extra)", seq[mais][k]))
    else:
        print(f"1ª escrita divergente: nº {k} (começando em 0)")
        lados = [("A", seq["A"][k]), ("B", seq["B"][k])]
    for nome, t in lados:
        if not t:
            continue
        i, v, o = t
        print(f"\n== lado {nome}: hash = {v}  (estado {est[i]['n']})")
        if o:
            print(f"   origem: função {o['fn']}, linha {o['linha']} do miter, estado {o['n']}")
            for L in range(max(1, o["linha"] - 1), min(len(src), o["linha"] + 1) + 1):
                print(f"   {L:5d} | {src[L-1][:260]}")
            print("   atribuições nesse estado:", ", ".join(f"{x}={y}" for x, y in o["asg"][:6]) or "(nenhuma)")
    if a.raw and k is not None and k < len(seq["A"]):
        print("\n--- estados brutos em torno do 1º desvio (lado A) ---")
        for s in est[max(0, seq["A"][k][0] - 3): seq["A"][k][0] + 2]:
            print("\n".join(s["bruto"][:10]))


if __name__ == "__main__":
    main()
