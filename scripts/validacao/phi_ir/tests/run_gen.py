import os, random, subprocess, sys, tempfile, threading, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))
import bvx as B, symx, phi_ir
from gen_prog import Gen, instrument_native

class NullSolver:
    def solve(self, exprs, timeout=None): return "unknown", "nulo"

class RandSolver:
    """acha 'sat' por amostragem (sound para sat; nunca diz unsat) - so para testar o replay no sandbox sem z3."""
    def __init__(self, n=4000, seed=5): self.n, self.rnd = n, random.Random(seed)
    def solve(self, exprs, timeout=None):
        vs = {}
        for e in exprs: B.variables(e, vs)
        for _ in range(self.n):
            env = {k: self.rnd.choice([0, 0, 1, 2, 3, 5, 7, 8, 100, 127, 200, 255, self.rnd.getrandbits(w)]) & ((1 << w) - 1) for k, w in vs.items()}
            memo = {}
            if all(B.evaluate(e, env, memo) == 1 for e in exprs): return "sat", env
        return "unknown", "sem modelo por amostragem"

def make_solver(kind):
    if kind == "z3": return phi_ir.Z3Solver(60000)
    if kind == "rand": return RandSolver()
    return NullSolver()

def one(seed, nsamples, wd, verbose, solver_kind='null'):
    g = Gen(seed)
    src = g.build()
    c = os.path.join(wd, f"g{seed}.c")
    open(c, "w").write(src)
    # phi: tenta ate achar uma verdadeira no INIT
    out = None
    for tr in range(12):
        phi = g.phi()
        B.reset(); B._init_consts()
        out = phi_ir.validate(c, "lbl_1", phi, [], NullSolver())
        if out["init"] == "ok" and "_eng" in out:
            if solver_kind != "null":
                B.reset(); B._init_consts()
                out = phi_ir.validate(c, "lbl_1", phi, [], make_solver(solver_kind))
            break
    else:
        return "skip", f"sem phi com INIT ok ({out['motivo'][:80] if out else ''})"
    nat = os.path.join(wd, f"n{seed}.c")
    open(nat, "w").write(instrument_native(src, phi))
    exe = os.path.join(wd, f"n{seed}")
    r = subprocess.run(["gcc", "-O0", "-w", "-fno-strict-aliasing", "-o", exe, nat], capture_output=True, text=True)
    if r.returncode: return "ERRO", "gcc: " + r.stderr[:200]
    eng, cats, A, cells = out["_eng"], out["_cats"], out["_A"], out["cells"]
    keys = g.keys
    rnd = random.Random(seed * 7 + 1)
    names = {c_[3]: c_ for c_ in cells}
    miss = [n for n in names if n not in g.mapping]
    if miss:
        # celulas sem lvalue C correspondente (enchimento de struct): irrelevantes para o replay
        pad = [n for n in miss if n.split("@")[0] in ("gs",)]
        if len(pad) != len(miss): return "ERRO", f"celulas sem mapeamento: {miss[:5]}"
        for n in miss: names.pop(n)
    done = bad = 0
    stats = {"PHI1": 0, "PHI0": 0, "EXIT": 0}
    for _ in range(nsamples * 60):
        if done >= nsamples: break
        asg = {}
        for k in keys:
            if k in names:
                w = names[k][2]
                asg[k] = rnd.choice([0, 0, 1, 2, 3, 5, 7, 8, 100, 127, 200, 255, rnd.getrandbits(w)]) & ((1 << w) - 1)
        if B.evaluate(A, asg) != 1: continue
        ev = {n: B.evaluate(e, asg) for n, e in cats.items()}
        ubs = [n for n, v in ev.items() if n.startswith("ub:") and v and n[3:] in phi_ir.UB_FALHA]
        args = [str(asg.get(k, 0)) for k in keys]
        res = subprocess.run([exe, *args], capture_output=True, text=True, timeout=20).stdout.strip()
        exp = "PHI 0" if ev.get("phi") else ("EXIT" if ev.get("saida") else "PHI 1")
        if ev.get("phi") and ev.get("saida"): exp = "AMBOS"
        stats[{"PHI 0": "PHI0", "EXIT": "EXIT", "PHI 1": "PHI1"}.get(exp, "EXIT")] += 1
        done += 1
        if res != exp or ubs:
            bad += 1
            if verbose or bad <= 2:
                print(f"   seed={seed} DISCORDA nativo={res!r} simbolico={exp!r} ub={ubs} phi={phi}")
    # replay nativo do contraexemplo do solver
    rep = ""
    if solver_kind != "null" and out.get("_fail"):
        name, mdl = out["_fail"]
        args = [str(mdl.get(k, 0)) for k in keys]
        res = subprocess.run([exe, *args], capture_output=True, text=True, timeout=20).stdout.strip()
        want = {"phi": "PHI 0", "saida": "EXIT"}.get(name)
        if want is None:
            rep = f" replay[{name}]=nao-comparavel({res})"
        elif res == want:
            rep = f" replay[{name}]=CONFIRMADO"
        else:
            bad += 1
            rep = f" replay[{name}]=NAO-CONFIRMADO(nativo={res})"
    elif solver_kind != "null":
        rep = f" veredito={out['veredito']}"
    return ("OK" if not bad else "FALHA"), f"amostras={done}{rep} discord={bad} {stats} blocos={out['blocos']} vars={out['nvars']} phi={phi}"

def main():
    a, b = int(sys.argv[1]), int(sys.argv[2])
    ns = int(sys.argv[3]) if len(sys.argv) > 3 else 25
    sk = sys.argv[4] if len(sys.argv) > 4 else "null"
    tot = {"OK": 0, "FALHA": 0, "ERRO": 0, "skip": 0}
    with tempfile.TemporaryDirectory() as wd:
        for seed in range(a, b):
            t0 = time.time()
            try:
                st, msg = one(seed, ns, wd, False, sk)
            except Exception as e:
                import traceback; traceback.print_exc()
                st, msg = "ERRO", repr(e)
            tot[st] += 1
            print(f"{st:5s} seed={seed} {time.time()-t0:.1f}s {msg}")
    print(tot)

if __name__ == "__main__":
    threading.stack_size(512 * 1024 * 1024)
    t = threading.Thread(target=main); t.start(); t.join()
