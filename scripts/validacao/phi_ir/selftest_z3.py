"""selftest_z3.py - confere a traducao bvx -> z3 (rode no WSL; precisa de z3)."""
import os, random, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bvx as B

def gen(rnd, w, depth, vars_):
    """arvore: ('c',w,v) | ('v',name,w) | (op, ...)"""
    if depth == 0 or rnd.random() < 0.15:
        if rnd.random() < 0.4:
            return ("c", w, rnd.choice([0, 1, B._m(w), rnd.getrandbits(w)]))
        cands = [v for v in vars_ if v[1] == w]
        if cands:
            n, ww = rnd.choice(cands)
            return ("v", n, ww)
        return ("c", w, rnd.getrandbits(w))
    k = rnd.choice(["bin", "bin", "bin", "ite", "ext", "concat", "zext", "sext", "cmp", "not"])
    if k == "bin":
        op = rnd.choice(list(B._BIN))
        return ("bin", op, gen(rnd, w, depth-1, vars_), gen(rnd, w, depth-1, vars_))
    if k == "ite":
        return ("ite", gen(rnd, 1, depth-1, vars_), gen(rnd, w, depth-1, vars_), gen(rnd, w, depth-1, vars_))
    if k == "ext":
        w2 = rnd.randint(w, w + 12)
        lo = rnd.randint(0, w2 - w)
        return ("ext", gen(rnd, w2, depth-1, vars_), lo + w - 1, lo)
    if k == "concat" and w >= 2:
        a = rnd.randint(1, w - 1)
        return ("concat", gen(rnd, w - a, depth-1, vars_), gen(rnd, a, depth-1, vars_))
    if k == "zext" and w >= 2:
        a = rnd.randint(1, w - 1)
        return ("zext", gen(rnd, a, depth-1, vars_), w)
    if k == "sext" and w >= 2:
        a = rnd.randint(1, w - 1)
        return ("sext", gen(rnd, a, depth-1, vars_), w)
    if k == "cmp" and w == 1:
        op = rnd.choice(list(B._CMP))
        ww = rnd.choice([1, 8, 16, 32])
        return ("cmp", op, gen(rnd, ww, depth-1, vars_), gen(rnd, ww, depth-1, vars_))
    if k == "not":
        return ("not", gen(rnd, w, depth-1, vars_))
    return ("c", w, rnd.getrandbits(w))

RAWBIN = lambda op, a, b: B.mk(op, a.w, (a, b))
def build(t, simp):
    k = t[0]
    if k == "c": return B.C(t[1], t[2])
    if k == "v": return B.V(t[1], t[2])
    if k == "bin":
        a, b = build(t[2], simp), build(t[3], simp)
        return B._BIN[t[1]](a, b) if simp else RAWBIN(t[1], a, b)
    if k == "ite":
        c, a, b = build(t[1], simp), build(t[2], simp), build(t[3], simp)
        return B.ite(c, a, b) if simp else B.mk("ite", a.w, (c, a, b))
    if k == "ext":
        a = build(t[1], simp)
        return B.ext(a, t[2], t[3]) if simp else B.mk("ext", t[2]-t[3]+1, (a,), t[3])
    if k == "concat":
        h, l = build(t[1], simp), build(t[2], simp)
        return B.concat(h, l) if simp else B.mk("concat", h.w+l.w, (h, l))
    if k in ("zext", "sext"):
        a = build(t[1], simp)
        f = B.zext if k == "zext" else B.sext
        return f(a, t[2]) if simp else B.mk(k, t[2], (a,))
    if k == "cmp":
        a, b = build(t[2], simp), build(t[3], simp)
        op = t[1]
        if simp: return B._CMP[op](a, b)
        # bruto: usar so primitivas
        if op in ("eq","ult","ule","slt","sle"): return B.mk(op, 1, (a, b))
        if op == "ne": return B.mk("xor", 1, (B.mk("eq", 1, (a, b)), B.C(1,1)))
        sw = {"ugt":"ult","uge":"ule","sgt":"slt","sge":"sle"}[op]
        return B.mk(sw, 1, (b, a))
    if k == "not":
        a = build(t[1], simp)
        return B.not_(a) if simp else B.mk("xor", a.w, (a, B.C(a.w, B._m(a.w))))
    raise ValueError(k)


def main():
    """confere a traducao E -> z3 contra o avaliador de bvx em expressoes aleatorias."""
    import z3
    rnd = random.Random(777)
    N = int(sys.argv[1]) if len(sys.argv) > 1 else 3000
    bad = 0
    for it in range(N):
        B.reset(); B._init_consts()
        vars_ = [("x", 8), ("y", 8), ("z", 16), ("p", 1), ("q", 1), ("u", 32)]
        w = rnd.choice([1, 8, 16, 32])
        t = gen(rnd, w, rnd.randint(1, 6), vars_)
        e = build(t, True)
        tr = B.Z3Translator()
        ze = tr.tr(e)
        for _ in range(4):
            env = {n: rnd.getrandbits(ww) for n, ww in vars_}
            want = B.evaluate(e, env)
            sub = [(tr.var(n, ww), z3.BitVecVal(v, ww)) for (n, ww), v in zip(vars_, [env[n] for n, _ in vars_])]
            got = z3.simplify(z3.substitute(ze, *sub))
            if not z3.is_bv_value(got) or got.as_long() != want:
                bad += 1
                print("DIVERGE", B.show(e, 4), env, want, got)
                break
        if bad > 3:
            break
    print("traducao z3: " + ("OK" if not bad else "FALHOU"), f"({N} expressoes, z3 {z3.get_version_string()})")

main()
