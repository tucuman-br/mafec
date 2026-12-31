"""gen_prog.py - gerador de programas C ao estilo Csmith com um laco por rotulo (teste do STEP).

Cada programa tem: globais escalares/arrays/struct/volatile, funcao auxiliar, safe-math ao estilo
Csmith, func_1 com rotulo lbl_1 e `if (c) goto lbl_1;` no fim, mais um prologo de REPLAY nativo:
  if (__replay) { <atribui params/locais a partir de __rv[]>; goto lbl_1; }
O programa nativo imprime "PHI <0|1>" (phi ao voltar ao rotulo) ou "EXIT" (func_1 retornou).
Sem UB por construcao (safe-math, indices mascarados), sem ordem de avaliacao nao especificada
(chamadas so como comandos).
"""
import random

TYPES = [("uint8_t", 8), ("int8_t", 8), ("uint16_t", 16), ("int16_t", 16),
         ("uint32_t", 32), ("int32_t", 32), ("int64_t", 64)]

SAFE = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <limits.h>
static inline int32_t sf_add(int32_t a, int32_t b) { return ((a > 0 && b > INT_MAX - a) || (a < 0 && b < INT_MIN - a)) ? a : (a + b); }
static inline int32_t sf_sub(int32_t a, int32_t b) { return ((a < 0 && b > INT_MAX + a) || (a > 0 && b < INT_MIN + a)) ? a : (a - b); }
static inline int32_t sf_mul(int32_t a, int32_t b) { return (int32_t)((int64_t)a * (int64_t)b > INT_MAX || (int64_t)a * (int64_t)b < INT_MIN ? a : a * b); }
static inline int32_t sf_div(int32_t a, int32_t b) { return (b == 0 || (a == INT_MIN && b == -1)) ? a : (a / b); }
static inline int32_t sf_mod(int32_t a, int32_t b) { return (b == 0 || (a == INT_MIN && b == -1)) ? a : (a % b); }
static inline int32_t sf_lsh(int32_t a, int32_t b) { return (a < 0 || b < 0 || b >= 32 || a > (INT_MAX >> b)) ? a : (a << b); }
static inline int32_t sf_rsh(int32_t a, int32_t b) { return (a < 0 || b < 0 || b >= 32) ? a : (a >> b); }
"""


class Gen:
    def __init__(self, seed):
        self.r = random.Random(seed)
        r = self.r
        self.scal = []          # (nome, tipo, largura)
        for i in range(r.randint(3, 6)):
            t, w = r.choice(TYPES)
            self.scal.append((f"g_{i}", t, w))
        self.arrs = [("ga", "int32_t", 32, 4), ("gb", "uint8_t", 8, 8)]
        self.lscal = [("l_1", "int32_t", 32), ("l_2", "uint16_t", 16)]
        self.larr = [("l_3", "int32_t", 32, 4)]
        self.params = [("p_1", "int32_t", 32), ("p_2", "uint8_t", 8)]
        self.depth_loops = 0
        self.in_loop = 0
        self.mapping = {}       # chave de celula -> lvalue C

    # ---- expressoes (todas tipo int32_t, puras) ----
    def leaf(self):
        r = self.r
        k = r.random()
        if k < 0.2:
            return str(r.choice([0, 1, 2, 3, 5, 7, 8, 15, 31, 100, 127, 255, 1000, 65535, -1, -5, 2147483647]))
        pool = [f"((int32_t){n})" for n, _, _ in self.scal + self.lscal + self.params]
        pool += ["((int32_t)gs.a)", "((int32_t)gs.b)", "((int32_t)gs.c)", "((int32_t)gv)", "((int32_t)i)"]
        arr = [f"ga[({self.idx(3)})]", f"((int32_t)gb[({self.idx(7)})])", f"l_3[({self.idx(3)})]",
               f"((int32_t)gm[({self.idx(1)})][({self.idx(3)})])"]
        return r.choice(pool + arr)

    def idx(self, m):
        r = self.r
        if r.random() < 0.4:
            return str(r.randint(0, m))
        return f"({self.leaf_simple()} & {m})"

    def leaf_simple(self):
        n, _, _ = self.r.choice(self.scal + self.lscal + self.params)
        return f"(int32_t){n}"

    def expr(self, d=3):
        r = self.r
        if d == 0 or r.random() < 0.2:
            return self.leaf()
        k = r.choice(["add", "sub", "mul", "div", "mod", "lsh", "rsh", "and", "or", "xor", "cmp", "cmp",
                      "land", "lor", "not", "tern", "cast", "neg"])
        a = self.expr(d - 1)
        if k in ("add", "sub", "mul", "div", "mod"):
            return f"sf_{k}({a}, {self.expr(d - 1)})"
        if k in ("lsh", "rsh"):
            return f"sf_{k}({a}, ({self.expr(d - 1)}) & 15)"
        if k in ("and", "or", "xor"):
            return f"(({a}) {({'and': '&', 'or': '|', 'xor': '^'})[k]} ({self.expr(d - 1)}))"
        if k == "cmp":
            return f"(({a}) {r.choice(['==', '!=', '<', '<=', '>', '>='])} ({self.expr(d - 1)}))"
        if k == "land":
            return f"(({a}) && ({self.expr(d - 1)}))"
        if k == "lor":
            return f"(({a}) || ({self.expr(d - 1)}))"
        if k == "not":
            return f"(!({a}))"
        if k == "neg":
            return f"sf_sub(0, {a})"
        if k == "tern":
            return f"((({a}) != 0) ? ({self.expr(d - 1)}) : ({self.expr(d - 1)}))"
        t, w = r.choice(TYPES)
        return f"((int32_t)({t})({a}))"

    # ---- comandos ----
    def lval(self):
        r = self.r
        k = r.random()
        if k < 0.45:
            n, t, w = r.choice(self.scal + self.lscal + self.params)
            return n, t
        if k < 0.55:
            return "gs.a", "int32_t"
        if k < 0.6:
            return "gs.b", "uint8_t"
        if k < 0.65:
            return "gs.c", "int16_t"
        if k < 0.7:
            return "gv", "uint8_t"
        if k < 0.8:
            return f"ga[({self.idx(3)})]", "int32_t"
        if k < 0.88:
            return f"gb[({self.idx(7)})]", "uint8_t"
        if k < 0.94:
            return f"gm[({self.idx(1)})][({self.idx(3)})]", "int16_t"
        return f"l_3[({self.idx(3)})]", "int32_t"

    def stmt(self, d, ind):
        r = self.r
        pad = "    " * ind
        k = r.random()
        if d <= 0 or k < 0.45:
            lv, t = self.lval()
            return f"{pad}{lv} = ({t})({self.expr(3)});\n"
        if k < 0.60:
            s = f"{pad}if ({self.expr(2)}) {{\n{self.block(d - 1, ind + 1)}{pad}}}"
            if r.random() < 0.6:
                s += f" else {{\n{self.block(d - 1, ind + 1)}{pad}}}"
            return s + "\n"
        if k < 0.72 and self.depth_loops < 2:
            self.depth_loops += 1
            ctr = "gc" if self.depth_loops == 1 else "i"
            n = r.randint(1, 3)
            self.in_loop += 1
            body = self.block(d - 1, ind + 1)
            if r.random() < 0.4:
                body += f"{pad}    if ({self.expr(2)}) {r.choice(['break', 'continue'])};\n"
            self.in_loop -= 1
            self.depth_loops -= 1
            return f"{pad}for ({ctr} = 0; {ctr} < {n}; {ctr}++) {{\n{body}{pad}}}\n"
        if k < 0.80:
            cases = ""
            for c in range(r.randint(2, 3)):
                cases += f"{pad}case {c}:\n{self.block(d - 1, ind + 1)}{pad}    break;\n"
            return f"{pad}switch (({self.expr(2)}) & 3) {{\n{cases}{pad}default:\n{pad}    break;\n{pad}}}\n"
        if k < 0.88:
            lv, t = self.lval()
            return f"{pad}{lv} = ({t})func_2({self.expr(2)}, {self.expr(2)});\n"
        if k < 0.93:
            return f"{pad}if ({self.expr(2)}) goto lbl_1;\n"
        if k < 0.97:
            return f"{pad}if ({self.expr(2)}) return 0;\n"
        return f"{pad}if ({self.expr(2)}) {{ {self.lval()[0]} = 0; }}\n"

    def block(self, d, ind):
        return "".join(self.stmt(d, ind) for _ in range(self.r.randint(1, 3)))

    # ---- programa ----
    def build(self):
        r = self.r
        L = [SAFE]
        for n, t, w in self.scal:
            L.append(f"static {t} {n} = {r.choice([0, 1, 3, 7, 100, 200])};\n")
        L.append("static int32_t ga[4] = {1, 2, 3, 4};\nstatic uint8_t gb[8] = {1, 2, 3, 4, 5, 6, 7, 8};\n")
        L.append("static int16_t gm[2][4] = {{1, 2, 3, 4}, {5, 6, 7, 8}};\n")
        L.append("struct S { int32_t a; uint8_t b; int16_t c; };\nstatic struct S gs = {3, 4, 5};\n")
        L.append("static volatile uint8_t gv = 1;\nstatic int gc;\nstatic int __replay; static int __arr; static int64_t __rv[256];\n")
        L.append("static int32_t func_2(int32_t x, int32_t y) {\n    if (x > y) return sf_sub(x, y);\n    return sf_add(x, 1);\n}\n")
        body = self.block(3, 1)
        # funcao
        f = ["static int func_1(int32_t p_1, uint8_t p_2) {\n",
             "    int32_t l_1 = 3;\n    uint16_t l_2 = 9;\n    int32_t l_3[4] = {1, 2, 3, 4};\n    int i;\n"]
        keys, pro = [], []
        # mapeamento de celulas (nomes iguais aos do motor)
        def addm(key, lv):
            self.mapping[key] = lv
        for n, t, w in self.scal:
            addm(f"{n}@0", n)
        for i in range(4):
            addm(f"ga@{4 * i}", f"ga[{i}]")
        for i in range(8):
            addm(f"gb@{i}", f"gb[{i}]")
        for rr in range(2):
            for c in range(4):
                addm(f"gm@{2 * (rr * 4 + c)}", f"gm[{rr}][{c}]")
        addm("gs@0", "gs.a"); addm("gs@4", "gs.b"); addm("gs@6", "gs.c")
        addm("gv@0", "gv"); addm("gc@0", "gc")
        lm = {"func_1:l_1@0": "l_1", "func_1:l_2@0": "l_2", "func_1:i@0": "i",
              "func_1:p_1.addr@0": "p_1", "func_1:p_2.addr@0": "p_2"}
        for i in range(4):
            lm[f"func_1:l_3@{4 * i}"] = f"l_3[{i}]"
        self.local_map = lm
        self.mapping.update(lm)
        self.keys = sorted(self.mapping)
        for i, k in enumerate(self.keys):
            if k in lm:
                pro.append(f"{lm[k]} = ({self.ctype(k)})__rv[{i}];")
        f.append("    if (__replay) { " + " ".join(pro) + " goto lbl_1; }\n")
        f.append("lbl_1:\n    ;\n")
        f.append(body)
        f.append(f"    if ({self.expr(2)}) goto lbl_1;\n    return 0;\n}}\n")
        L.append("".join(f))
        # main nativo
        m = ["int main(int argc, char **argv) {\n    int k;\n    for (k = 1; k < argc && k <= 256; k++) __rv[k - 1] = (int64_t)strtoull(argv[k], 0, 10);\n"]
        for i, k in enumerate(self.keys):
            if k not in lm:
                m.append(f"    {self.mapping[k]} = ({self.ctype(k)})__rv[{i}];\n")
        m.append("    __replay = 1;\n    func_1(0, 0);\n    printf(\"EXIT\\n\");\n    return 0;\n}\n")
        L.append("".join(m))
        return "".join(L)

    def ctype(self, key):
        n = key.split("@")[0].split(":")[-1]
        base = n.replace(".addr", "")
        for nm, t, _ in self.scal + self.lscal + self.params:
            if nm == base:
                return t
        if base in ("ga", "l_3"):
            return "int32_t"
        if base == "gb":
            return "uint8_t"
        if base == "gm":
            return "int16_t"
        if key.startswith("gs@0"):
            return "int32_t"
        if key.startswith("gs@4"):
            return "uint8_t"
        if key.startswith("gs@6"):
            return "int16_t"
        if base in ("gv",):
            return "uint8_t"
        if base in ("gc", "i"):
            return "int"
        raise KeyError(key)

    def phi(self):
        r = self.r
        atoms = []
        for _ in range(r.randint(1, 3)):
            a = self.leaf_simple() if r.random() < 0.7 else self.leaf()
            op = r.choice(['==', '==', '!=', '<', '<=', '>', '>=', '==', '!='])
            atoms.append(f"({a} {op} {r.choice([0, 1, 3, 7, 100, 200, 255, -1])})")
        j = r.choice([" && ", " || "])
        return j.join(atoms)


def instrument_native(src, phi):
    """marca a 1a chegada e imprime a phi na 2a (volta ao rotulo)."""
    return src.replace("lbl_1:\n    ;\n", f"lbl_1:\n    if (__arr++) {{ printf(\"PHI %d\\n\", (int)(({phi}) != 0)); exit(0); }}\n")
