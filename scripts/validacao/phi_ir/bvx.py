#!/usr/bin/env python3
"""bvx.py - expressoes de bit-vector (hash-consing + simplificacao), sem z3.

Camada de valores da Fase 2 do validador de phi por LLVM IR.
  * Todo valor e um bit-vector de largura fixa (booleanos = largura 1).
  * Semantica = SMT-LIB (QF_BV): divisao por zero, deslocamento >= largura etc.
    sao TOTAIS aqui; o comportamento indefinido do C e tratado a parte (o executor
    gera condicoes de UB), nunca por esta camada.
  * Construtores simplificam (constantes, identidades, fatias de concatenacao), o
    que mantem a memoria por bytes barata: gravar e reler uma palavra devolve a
    mesma expressao.
  * `evaluate` calcula uma expressao para uma atribuicao concreta (iterativo, sem
    recursao); serve de oraculo nos testes e para conferir modelos do solver.
Somente biblioteca padrao.
"""
import sys

sys.setrecursionlimit(1_000_000)

_tab = {}
_next = [0]


class E:
    __slots__ = ("op", "w", "a", "v", "id")

    def __repr__(self):
        return show(self, 3)


def reset():
    _tab.clear()
    _next[0] = 0


def mk(op, w, a=(), v=None):
    key = (op, w, tuple(x.id for x in a), v)
    e = _tab.get(key)
    if e is None:
        e = E()
        e.op, e.w, e.a, e.v = op, w, a, v
        e.id = _next[0]
        _next[0] += 1
        _tab[key] = e
    return e


def _m(w):
    return (1 << w) - 1


def _s(v, w):
    return v - (1 << w) if v >> (w - 1) else v


def C(w, v):
    return mk("c", w, (), v & _m(w))


def V(name, w):
    return mk("v", w, (), name)


TRUE = None
FALSE = None


def _init_consts():
    global TRUE, FALSE
    TRUE, FALSE = C(1, 1), C(1, 0)


_init_consts()


def is_c(e):
    return e.op == "c"


# ------------------------------------------------------------- aritmetica ----
def add(a, b):
    w = a.w
    if a.op == "c" and b.op == "c":
        return C(w, a.v + b.v)
    if a.op == "c":
        a, b = b, a
    if b.op == "c":
        if b.v == 0:
            return a
        if a.op == "add" and a.a[1].op == "c":
            return add(a.a[0], C(w, a.a[1].v + b.v))
    else:
        if a.op == "add" and a.a[1].op == "c":
            return add(add(a.a[0], b), a.a[1])
        if b.op == "add" and b.a[1].op == "c":
            return add(add(a, b.a[0]), b.a[1])
        if a.id > b.id:
            a, b = b, a
    return mk("add", w, (a, b))


def sub(a, b):
    w = a.w
    if a is b:
        return C(w, 0)
    if b.op == "c":
        return add(a, C(w, -b.v))
    if a.op == "c" and b.op == "c":
        return C(w, a.v - b.v)
    return mk("sub", w, (a, b))


def neg(a):
    return sub(C(a.w, 0), a)


def mul(a, b):
    w = a.w
    if a.op == "c" and b.op == "c":
        return C(w, a.v * b.v)
    if a.op == "c":
        a, b = b, a
    if b.op == "c":
        if b.v == 0:
            return b
        if b.v == 1:
            return a
    elif a.id > b.id:
        a, b = b, a
    return mk("mul", w, (a, b))


def and_(a, b):
    w = a.w
    if a.op == "c" and b.op == "c":
        return C(w, a.v & b.v)
    if a.op == "c":
        a, b = b, a
    if b.op == "c":
        if b.v == 0:
            return b
        if b.v == _m(w):
            return a
    elif a is b:
        return a
    elif a.id > b.id:
        a, b = b, a
    return mk("and", w, (a, b))


def or_(a, b):
    w = a.w
    if a.op == "c" and b.op == "c":
        return C(w, a.v | b.v)
    if a.op == "c":
        a, b = b, a
    if b.op == "c":
        if b.v == 0:
            return a
        if b.v == _m(w):
            return b
    elif a is b:
        return a
    elif a.id > b.id:
        a, b = b, a
    return mk("or", w, (a, b))


def xor(a, b):
    w = a.w
    if a.op == "c" and b.op == "c":
        return C(w, a.v ^ b.v)
    if a.op == "c":
        a, b = b, a
    if b.op == "c":
        if b.v == 0:
            return a
    elif a is b:
        return C(w, 0)
    elif a.id > b.id:
        a, b = b, a
    return mk("xor", w, (a, b))


def not_(a):
    if a.w == 1 and a.op == "xor" and a.a[1].op == "c" and a.a[1].v == 1:
        return a.a[0]
    return xor(a, C(a.w, _m(a.w)))


def shl(a, b):
    w = a.w
    if b.op == "c":
        if b.v == 0:
            return a
        if b.v >= w:
            return C(w, 0)
        if a.op == "c":
            return C(w, a.v << b.v)
    if a.op == "c" and a.v == 0:
        return a
    return mk("shl", w, (a, b))


def lshr(a, b):
    w = a.w
    if b.op == "c":
        if b.v == 0:
            return a
        if b.v >= w:
            return C(w, 0)
        if a.op == "c":
            return C(w, a.v >> b.v)
    if a.op == "c" and a.v == 0:
        return a
    return mk("lshr", w, (a, b))


def ashr(a, b):
    w = a.w
    if b.op == "c":
        if b.v == 0:
            return a
        if a.op == "c":
            return C(w, _s(a.v, w) >> min(b.v, w))
    if a.op == "c" and a.v == 0:
        return a
    return mk("ashr", w, (a, b))


def _udiv(x, y, w):
    return _m(w) if y == 0 else x // y


def _urem(x, y, w):
    return x if y == 0 else x % y


def _sdiv(x, y, w):
    sx, sy = _s(x, w), _s(y, w)
    if sy == 0:
        return 1 if sx < 0 else _m(w)
    q = abs(sx) // abs(sy)
    if (sx < 0) != (sy < 0):
        q = -q
    return q & _m(w)


def _srem(x, y, w):
    sx, sy = _s(x, w), _s(y, w)
    if sy == 0:
        return x
    q = abs(sx) // abs(sy)
    if (sx < 0) != (sy < 0):
        q = -q
    return (sx - sy * q) & _m(w)


def udiv(a, b):
    if a.op == "c" and b.op == "c":
        return C(a.w, _udiv(a.v, b.v, a.w))
    if b.op == "c" and b.v == 1:
        return a
    return mk("udiv", a.w, (a, b))


def urem(a, b):
    if a.op == "c" and b.op == "c":
        return C(a.w, _urem(a.v, b.v, a.w))
    if b.op == "c" and b.v == 1:
        return C(a.w, 0)
    return mk("urem", a.w, (a, b))


def sdiv(a, b):
    if a.op == "c" and b.op == "c":
        return C(a.w, _sdiv(a.v, b.v, a.w))
    if b.op == "c" and b.v == 1:
        return a
    return mk("sdiv", a.w, (a, b))


def srem(a, b):
    if a.op == "c" and b.op == "c":
        return C(a.w, _srem(a.v, b.v, a.w))
    if b.op == "c" and b.v == 1:
        return C(a.w, 0)
    return mk("srem", a.w, (a, b))


# --------------------------------------------------------- largura / fatias ----
def zext(a, w2):
    if a.w == w2:
        return a
    assert w2 > a.w
    if a.op == "c":
        return C(w2, a.v)
    if a.op == "zext":
        return mk("zext", w2, (a.a[0],))
    return mk("zext", w2, (a,))


def sext(a, w2):
    if a.w == w2:
        return a
    assert w2 > a.w
    if a.op == "c":
        return C(w2, _s(a.v, a.w))
    if a.op == "sext":
        return mk("sext", w2, (a.a[0],))
    return mk("sext", w2, (a,))


_LO_OPS = {"add", "sub", "mul", "and", "or", "xor"}


def ext(a, hi, lo):
    """bits hi..lo (inclusive) de a."""
    w = hi - lo + 1
    if lo == 0 and hi == a.w - 1:
        return a
    if a.op == "c":
        return C(w, a.v >> lo)
    if a.op == "ext":
        return ext(a.a[0], hi + a.v, lo + a.v)
    if a.op == "concat":
        wl = a.a[1].w
        if hi < wl:
            return ext(a.a[1], hi, lo)
        if lo >= wl:
            return ext(a.a[0], hi - wl, lo - wl)
    elif a.op in ("zext", "sext"):
        inner = a.a[0]
        if hi < inner.w:
            return ext(inner, hi, lo)
        if a.op == "zext" and lo >= inner.w:
            return C(w, 0)
    elif a.op == "ite":
        return ite(a.a[0], ext(a.a[1], hi, lo), ext(a.a[2], hi, lo))
    elif lo == 0 and a.op in _LO_OPS:
        return _BIN[a.op](ext(a.a[0], hi, 0), ext(a.a[1], hi, 0))
    return mk("ext", w, (a,), lo)


def trunc(a, w2):
    return ext(a, w2 - 1, 0)


def concat(hi, lo):
    """hi:lo (hi nos bits altos)."""
    if hi.op == "c" and lo.op == "c":
        return C(hi.w + lo.w, (hi.v << lo.w) | lo.v)
    if hi.op == "ext" and lo.op == "ext" and hi.a[0] is lo.a[0] and hi.v == lo.v + lo.w:
        return ext(hi.a[0], hi.v + hi.w - 1, lo.v)
    return mk("concat", hi.w + lo.w, (hi, lo))


def concat_le(parts):
    """bytes (ou fatias) em ordem little-endian -> um valor."""
    r = parts[0]
    for p in parts[1:]:
        r = concat(p, r)
    return r


# --------------------------------------------------------------- ite / cmp ----
def ite(c, a, b):
    assert c.w == 1 and a.w == b.w
    if c.op == "c":
        return a if c.v else b
    if a is b:
        return a
    if a.w == 1 and a.op == "c" and b.op == "c":
        return c if a.v == 1 else not_(c)
    return mk("ite", a.w, (c, a, b))


def eq(a, b):
    if a is b:
        return TRUE
    if a.op == "c" and b.op == "c":
        return C(1, int(a.v == b.v))
    if a.op == "c":
        a, b = b, a
    if b.op != "c" and a.id > b.id:
        a, b = b, a
    if a.w == 1 and b.op == "c":
        return a if b.v == 1 else not_(a)
    return mk("eq", 1, (a, b))


def ne(a, b):
    return not_(eq(a, b))


def ult(a, b):
    if a is b:
        return FALSE
    if a.op == "c" and b.op == "c":
        return C(1, int(a.v < b.v))
    if b.op == "c" and b.v == 0:
        return FALSE
    return mk("ult", 1, (a, b))


def ule(a, b):
    if a is b:
        return TRUE
    if a.op == "c" and b.op == "c":
        return C(1, int(a.v <= b.v))
    if a.op == "c" and a.v == 0:
        return TRUE
    return mk("ule", 1, (a, b))


def slt(a, b):
    if a is b:
        return FALSE
    if a.op == "c" and b.op == "c":
        return C(1, int(_s(a.v, a.w) < _s(b.v, b.w)))
    return mk("slt", 1, (a, b))


def sle(a, b):
    if a is b:
        return TRUE
    if a.op == "c" and b.op == "c":
        return C(1, int(_s(a.v, a.w) <= _s(b.v, b.w)))
    return mk("sle", 1, (a, b))


def ugt(a, b):
    return ult(b, a)


def uge(a, b):
    return ule(b, a)


def sgt(a, b):
    return slt(b, a)


def sge(a, b):
    return sle(b, a)


_BIN = {"add": add, "sub": sub, "mul": mul, "and": and_, "or": or_, "xor": xor,
        "shl": shl, "lshr": lshr, "ashr": ashr, "udiv": udiv, "urem": urem,
        "sdiv": sdiv, "srem": srem}
_CMP = {"eq": eq, "ne": ne, "ult": ult, "ule": ule, "ugt": ugt, "uge": uge,
        "slt": slt, "sle": sle, "sgt": sgt, "sge": sge}


def and_all(xs):
    r = TRUE
    for x in xs:
        r = and_(r, x)
    return r


def or_all(xs):
    r = FALSE
    for x in xs:
        r = or_(r, x)
    return r


# ----------------------------------------------------------- avaliacao ----
def _ev(e, ch, w):
    op = e.op
    if op == "add":
        return (ch[0] + ch[1]) & _m(w)
    if op == "sub":
        return (ch[0] - ch[1]) & _m(w)
    if op == "mul":
        return (ch[0] * ch[1]) & _m(w)
    if op == "and":
        return ch[0] & ch[1]
    if op == "or":
        return ch[0] | ch[1]
    if op == "xor":
        return ch[0] ^ ch[1]
    if op == "shl":
        return (ch[0] << ch[1]) & _m(w) if ch[1] < w else 0
    if op == "lshr":
        return ch[0] >> ch[1] if ch[1] < w else 0
    if op == "ashr":
        return (_s(ch[0], w) >> min(ch[1], w)) & _m(w)
    if op == "udiv":
        return _udiv(ch[0], ch[1], w)
    if op == "urem":
        return _urem(ch[0], ch[1], w)
    if op == "sdiv":
        return _sdiv(ch[0], ch[1], w)
    if op == "srem":
        return _srem(ch[0], ch[1], w)
    if op == "zext":
        return ch[0]
    if op == "sext":
        return _s(ch[0], e.a[0].w) & _m(w)
    if op == "ext":
        return (ch[0] >> e.v) & _m(w)
    if op == "concat":
        return (ch[0] << e.a[1].w) | ch[1]
    if op == "ite":
        return ch[1] if ch[0] else ch[2]
    if op == "eq":
        return int(ch[0] == ch[1])
    if op == "ult":
        return int(ch[0] < ch[1])
    if op == "ule":
        return int(ch[0] <= ch[1])
    if op == "slt":
        return int(_s(ch[0], e.a[0].w) < _s(ch[1], e.a[1].w))
    if op == "sle":
        return int(_s(ch[0], e.a[0].w) <= _s(ch[1], e.a[1].w))
    raise ValueError("op " + op)


def evaluate(root, env, memo=None):
    """valor natural de root sob env (nome -> natural). Variavel ausente = 0."""
    memo = {} if memo is None else memo
    stack = [root]
    while stack:
        e = stack[-1]
        if e.id in memo:
            stack.pop()
            continue
        if e.op == "c":
            memo[e.id] = e.v
            stack.pop()
            continue
        if e.op == "v":
            memo[e.id] = env.get(e.v, 0) & _m(e.w)
            stack.pop()
            continue
        pend = [x for x in e.a if x.id not in memo]
        if pend:
            stack.extend(pend)
            continue
        memo[e.id] = _ev(e, [memo[x.id] for x in e.a], e.w)
        stack.pop()
    return memo[root.id]


def variables(root, acc=None, seen=None):
    """{nome: largura} das variaveis em root."""
    acc = {} if acc is None else acc
    seen = set() if seen is None else seen
    stack = [root]
    while stack:
        e = stack.pop()
        if e.id in seen:
            continue
        seen.add(e.id)
        if e.op == "v":
            acc[e.v] = e.w
        stack.extend(e.a)
    return acc


def size(root):
    seen = set()
    stack = [root]
    while stack:
        e = stack.pop()
        if e.id in seen:
            continue
        seen.add(e.id)
        stack.extend(e.a)
    return len(seen)


def show(e, depth=4):
    if e.op == "c":
        return f"{e.v}:{e.w}"
    if e.op == "v":
        return f"{e.v}"
    if depth <= 0:
        return "..."
    if e.op == "ext":
        return f"{show(e.a[0], depth - 1)}[{e.v + e.w - 1}:{e.v}]"
    return f"({e.op} " + " ".join(show(x, depth - 1) for x in e.a) + ")"


# ------------------------------------------------------------- z3 (opcional) ----
class Z3Translator:
    """Traduz E -> z3 (BitVec). Memoizado entre consultas. Importa z3 so aqui."""

    def __init__(self):
        import z3
        self.z3 = z3
        self.memo = {}
        self.keep = {}
        self.vars = {}

    def var(self, name, w):
        v = self.vars.get((name, w))
        if v is None:
            v = self.z3.BitVec(name, w)
            self.vars[(name, w)] = v
        return v

    def tr(self, root):
        z3 = self.z3
        memo = self.memo
        stack = [root]
        while stack:
            e = stack[-1]
            if e.id in memo and self.keep[e.id] is e:
                stack.pop()
                continue
            if e.id in memo:          # entrada velha (id reaproveitado apos reset)
                del memo[e.id]
                self.keep.pop(e.id, None)
            if e.op == "c":
                memo[e.id] = z3.BitVecVal(e.v, e.w)
                self.keep[e.id] = e
                stack.pop()
                continue
            if e.op == "v":
                memo[e.id] = self.var(e.v, e.w)
                self.keep[e.id] = e
                stack.pop()
                continue
            pend = [x for x in e.a if not (x.id in memo and self.keep.get(x.id) is x)]
            if pend:
                stack.extend(pend)
                continue
            ch = [memo[x.id] for x in e.a]
            op, w = e.op, e.w
            one, zero = z3.BitVecVal(1, 1), z3.BitVecVal(0, 1)
            if op == "add":
                r = ch[0] + ch[1]
            elif op == "sub":
                r = ch[0] - ch[1]
            elif op == "mul":
                r = ch[0] * ch[1]
            elif op == "and":
                r = ch[0] & ch[1]
            elif op == "or":
                r = ch[0] | ch[1]
            elif op == "xor":
                r = ch[0] ^ ch[1]
            elif op == "shl":
                r = ch[0] << ch[1]
            elif op == "lshr":
                r = z3.LShR(ch[0], ch[1])
            elif op == "ashr":
                r = ch[0] >> ch[1]
            elif op == "udiv":
                r = z3.UDiv(ch[0], ch[1])
            elif op == "urem":
                r = z3.URem(ch[0], ch[1])
            elif op == "sdiv":
                r = ch[0] / ch[1]
            elif op == "srem":
                r = z3.SRem(ch[0], ch[1])
            elif op == "zext":
                r = z3.ZeroExt(w - e.a[0].w, ch[0])
            elif op == "sext":
                r = z3.SignExt(w - e.a[0].w, ch[0])
            elif op == "ext":
                r = z3.Extract(e.v + w - 1, e.v, ch[0])
            elif op == "concat":
                r = z3.Concat(ch[0], ch[1])
            elif op == "ite":
                r = z3.If(ch[0] == one, ch[1], ch[2])
            elif op == "eq":
                r = z3.If(ch[0] == ch[1], one, zero)
            elif op == "ult":
                r = z3.If(z3.ULT(ch[0], ch[1]), one, zero)
            elif op == "ule":
                r = z3.If(z3.ULE(ch[0], ch[1]), one, zero)
            elif op == "slt":
                r = z3.If(ch[0] < ch[1], one, zero)
            elif op == "sle":
                r = z3.If(ch[0] <= ch[1], one, zero)
            else:
                raise ValueError("op " + op)
            memo[e.id] = r
            self.keep[e.id] = e
            stack.pop()
        return memo[root.id]

    def holds(self, e):
        """formula booleana z3 para 'e (largura 1) vale 1'."""
        return self.tr(e) == self.z3.BitVecVal(1, 1)
