import os, random, sys, threading
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import bvx as B, symx, phi_ir

HERE = os.path.dirname(os.path.abspath(__file__))
# (arquivo, rotulo, phi, veredito esperado, prefixo do motivo)
CASES = [
 ("p1.c", "lbl_1", "g_1 != 0", "VALIDA", ""),
 ("p2.c", "lbl_1", "g_1 != 0", "INVALIDA", "step: phi"),
 ("p3.c", "lbl_1", "g_1 > 0", "INVALIDA", "step: saida"),
 ("p4.c", "lbl_1", "g_2 < 64", "VALIDA", ""),
 ("p4.c", "lbl_1", "g_2 < 63", "INVALIDA", "step: phi"),
 ("p5.c", "lbl_1", "g_a[0] < 8", "VALIDA", ""),
 ("p6.c", "lbl_1", "g_k != 0", "INVALIDA", "step: ub:oob"),
 ("p6.c", "lbl_1", "g_k != 0 && g_k < 3", "VALIDA", ""),
 ("p7.c", "lbl_1", "g_1 < 10", "VALIDA", ""),
 ("p7.c", "lbl_1", "g_1 < 5", "INVALIDA", "step: phi"),
 ("p8.c", "lbl_1", "g_2 < 20", "INVALIDA", "step: saida"),
 ("p8.c", "lbl_1", "g_2 < 20 && (g_1 & 3) != 3", "VALIDA", ""),
 ("p9.c", "lbl_1", "g_s.a != 0", "VALIDA", ""),
 ("p10.c", "lbl_1", "g_v != 0 && g_va[0] != 0", "VALIDA", ""),
 ("p11.c", "lbl_1", "g_1 < 8", "VALIDA", ""),
 ("p13.c", "lbl_1", "g_2 >= 0", "INVALIDA", "step: ub:div-zero"),
 ("p13.c", "lbl_1", "g_1 != 0", "VALIDA", ""),
 ("p14.c", "lbl_1", "g_c < 100", "*", ""),
 ("p14.c", "lbl_1", "g_c < 5", "*", ""),
]

def t3(out, nsamples=150, seed=1):
    """concordancia simbolico x concreto: mesma maquina com havoc = constantes."""
    eng, cats, A = out["_eng"], out["_cats"], out["_A"]
    cells, ss, mod = out["cells"], out["_ss"], out["_mod"]
    rnd = random.Random(seed)
    vs = {}
    for e in [A] + list(cats.values()): B.variables(e, vs)
    chk = ndis = 0
    for _ in range(nsamples * 40):
        if chk >= nsamples: break
        asg = {}
        for idx, off, w, name in cells:
            asg[name] = rnd.choice([0, 1, 2, 3, 5, 7, 62, 63, 64, 99, 100, 255, rnd.getrandbits(w)]) & ((1 << w) - 1)
        if B.evaluate(A, asg) != 1:
            continue
        e2 = symx.Engine(mod)
        st = e2.load_state(ss)
        symx.apply_havoc(e2, st, cells, assign=asg)
        e2.run_iteration(ss["func"], ss["block"], st, ss["prev"])
        A2 = B.and_all(e2.assumes)
        assert A2.op == "c" and A2.v == 1, "assuncao concreta falsa"
        c2 = {"phi": B.or_all([B.and_(g, B.eq(x, B.C(x.w, 0))) for g, x in e2.phis]),
              "saida": B.or_all([e.guard for e in e2.exits])}
        for k in {k for k, _, _ in e2.viols}:
            c2["ub:" + k] = B.or_all([c for kk, c, _ in e2.viols if kk == k])
        for name in set(cats) | set(c2):
            s = B.evaluate(cats[name], asg) if name in cats else 0
            c = c2.get(name)
            assert c is None or c.op == "c", f"{name} nao e constante no modo concreto: {B.show(c)}"
            cv = c.v if c is not None else 0
            if s != cv:
                ndis += 1
                print("   DISCORDA", name, asg, "simb", s, "conc", cv)
        chk += 1
    return chk, ndis

def main():
    solver = phi_ir.Z3Solver(60000) if "--z3" in sys.argv else phi_ir.BruteSolver(24)
    cf = []
    bad = 0
    for fn, lab, phi, exp, pre in CASES:
        B.reset(); B._init_consts()
        out = phi_ir.validate(os.path.join(HERE, "progs", fn), lab, phi, cf, solver)
        ok = (exp == "*" or out["veredito"] == exp) and out["motivo"].startswith(pre)
        extra = ""
        if "_eng" in out and (out["veredito"] != "NAO_DECIDIDO" or exp == "*"):
            chk, nd = t3(out)
            extra = f" T3={chk}amostras/{nd}disc"
            if nd: ok = False
        print(("OK  " if ok else "FALHA"), fn, f'"{phi}"', "->", out["veredito"], out["motivo"], "|", out.get("step", ""), extra,
              "" if not out["contra"] else "cex: " + out["contra"][:90])
        bad += (not ok)
    print("falhas:", bad)

if __name__ == "__main__":
    threading.stack_size(512 * 1024 * 1024)
    t = threading.Thread(target=main); t.start(); t.join()
