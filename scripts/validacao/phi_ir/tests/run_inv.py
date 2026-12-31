#!/usr/bin/env python3
"""testes do inv_ir no sandbox (sem z3): BruteSolver (completo, poucos bits) e SampleSolver (so acha violacoes)."""
import os, random, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import bvx as B
import inv_ir as V
from phi_ir import BruteSolver

class SampleSolver:
    """nunca afirma unsat: procura modelo por amostragem com valores de borda."""
    def __init__(self, n=40000, seed=1): self.n, self.r = n, random.Random(seed)
    def solve(self, exprs, timeout=None):
        vs = {}
        for e in exprs: B.variables(e, vs)
        names = sorted(vs)
        def cand(w):
            m = (1 << w) - 1
            base = [0, 1, 2, 3, 10, m, m - 1, 1 << (w - 1), (1 << (w - 1)) - 1, (1 << (w - 2)) if w > 2 else 0, 46340, 46341]
            return [x & m for x in base]
        for _ in range(self.n):
            env = {nm: (self.r.choice(cand(vs[nm])) if self.r.random() < .6 else self.r.getrandbits(vs[nm])) for nm in names}
            memo = {}
            if all(B.evaluate(e, env, memo) == 1 for e in exprs): return "sat", env
        return "unknown", "amostragem"

def run(prefix, solver, kinds=("INIT", "STEP", "TERM")):
    src = {k: open(os.path.join(HERE, "inv", f"{prefix}_obl_{k}.c")).read() for k in kinds}
    return V.valida_tres(src, solver)

fails = 0
def check(nome, got, want):
    global fails
    ok = got == want
    fails += not ok
    print(("OK   " if ok else "FALHA"), nome, got if not ok else "")

b = BruteSolver(max_bits=16)
r = run("small_ok", b)
check("small_ok INIT/STEP/TERM VALIDA", (r["INIT"]["veredito"], r["STEP"]["veredito"], r["TERM"]["veredito"], r["geral"]), ("VALIDA",) * 4)
r = run("small_ruim", b)
check("small_ruim INIT INVALIDA", r["INIT"]["veredito"], "INVALIDA")
check("small_ruim geral INVALIDA", r["geral"], "INVALIDA")
print("   contra INIT:", r["INIT"]["contra"], r["INIT"]["motivo"], "| STEP:", r["STEP"]["veredito"], r["STEP"]["motivo"], r["STEP"]["contra"])
s = SampleSolver()
r = V.valida_obrigacao(open(os.path.join(HERE, "inv", "ub_obl_STEP.c")).read(), s)
check("ub: estouro de int em x+x", (r["veredito"], r["motivo"]), ("INVALIDA", "ub:signed-overflow"))
print("   contra:", r["contra"])
r = V.valida_obrigacao(open(os.path.join(HERE, "inv", "ub_obl_STEP.c")).read(), s, ub_falha=("oob",))
check("ub fora de ub_falha vira so aviso (nao reprova pelo overflow; o assert x>0 reprova)", r["veredito"], "INVALIDA")
r = run("pair020_fraca", s)
print("   pair_020 fraca:", {k: (v["veredito"], v["motivo"], v["contra"]) for k, v in r.items() if k != "geral"})
r = run("pair020_cheia", s)
print("   pair_020 cheia (sem z3 so detecta violacao):", {k: (v["veredito"], v["motivo"]) for k, v in r.items() if k != "geral"})
print("falhas:", fails)
sys.exit(1 if fails else 0)
