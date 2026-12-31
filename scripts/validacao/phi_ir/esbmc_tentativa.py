#!/usr/bin/env python3
"""esbmc_tentativa.py - roda o ESBMC (z3) em base_init.c e base_step.c de tentativas JA geradas, sem LLM.
Serve para conferir se uma recusa do validador (GV) tambem seria recusada pelo ESBMC.
Uso: python3 esbmc_tentativa.py <dir_tentativa> [<dir> ...] --cflags="$CF" [--unwind 200] [--timeout 600]
So le os arquivos da tentativa; nao escreve nada."""
import argparse, os, shlex, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import mutacao_phi as M

ap = argparse.ArgumentParser()
ap.add_argument("alvos", nargs="+")
ap.add_argument("--cflags", default="")
ap.add_argument("--unwind", type=int, default=200)
ap.add_argument("--timeout", type=int, default=600)
a = ap.parse_args()
inc = shlex.split(a.cflags)
for d in a.alvos:
    r, t = {}, {}
    for modo in ("init", "step"):
        arq = os.path.join(d, f"base_{modo}.c")
        t0 = time.time()
        r[modo] = M.esbmc(arq, a.unwind, inc, a.timeout) if os.path.exists(arq) else "SEM_ARQUIVO"
        t[modo] = time.time() - t0
    print(os.path.basename(os.path.dirname(d)) + "/" + os.path.basename(d), "| init:", r["init"], "| step:", r["step"],
          "| t_init=%.1f t_step=%.1f" % (t["init"], t["step"]), flush=True)
