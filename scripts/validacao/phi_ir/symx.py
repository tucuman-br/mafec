#!/usr/bin/env python3
"""symx.py - executor simbolico de UMA iteracao sobre LLVM IR (Fase 2).

Entrada: modulo (irsem.Module), estado concreto na primeira chegada ao rotulo
(irsem.Machine.stop_state) e a definicao de havoc. Saida: obrigacoes como
expressoes de bit-vector (bvx), a decidir por um solver (z3 ou forca bruta de teste).

Modelo (ver brainstorm-validador-phi-nivel3):
  * estado = guarda (condicao de caminho) + registradores SSA + memoria por bytes
    (regioes concretas); fusao de estados nos pontos de juncao via ITE (cada bloco
    e executado UMA vez por instancia de laco, sem explosao de caminhos);
  * lacos internos: desenrolamento dinamico (guarda concreta => exato); acima do
    limite com guarda ainda satisfazivel => Undecided (nunca valida em silencio);
  * UB: condicoes registradas a parte (oob, nulo, div0, deslocamento, estouro nsw/nuw);
  * o laco da phi e o laco natural do rotulo; a phi e computada no proprio IR (a fonte
    e instrumentada com `__phi_g = (phi)!=0;` no rotulo, ver phi_ir.py): o armazenamento
    em __phi_g e o gatilho: na 1a passada vira ASSUMPCAO, na volta vira OBRIGACAO.
Somente biblioteca padrao (+ bvx). Nao importa o mafec.
"""
import bisect
import math
import re
from collections import defaultdict

import bvx as B
from irsem import Unsupported, mask, sgn

RET = "%ret"
ZERO8 = B.C(8, 0)


class Undecided(Exception):
    """limite ou construcao nao suportada: o validador nao decide (nunca VALIDA)."""


class PhiHit(Exception):
    def __init__(self, val):
        super().__init__("phi")
        self.val = val


# ------------------------------------------------------------------- CFG ----
class CFG:
    def __init__(self, f):
        self.f = f
        self.succ = {}
        for n in f.order:
            blk = f.blocks[n]
            t = blk.instrs[-1] if blk.instrs else None
            if t is None:
                raise Unsupported("bloco vazio " + n)
            op = t[0]
            if op == "br":
                s = [t[1]]
            elif op == "brc":
                s = [t[2], t[3]]
            elif op == "switch":
                s = list(dict.fromkeys(list(t[3].values()) + [t[4]]))
            else:
                s = []
            self.succ[n] = s
        self.entry = f.entry
        # alcancaveis + RPO
        seen, order, stack = {self.entry}, [], [(self.entry, iter(self.succ[self.entry]))]
        while stack:
            n, it = stack[-1]
            for s in it:
                if s not in seen:
                    seen.add(s)
                    stack.append((s, iter(self.succ[s])))
                    break
            else:
                stack.pop()
                order.append(n)
        order.reverse()
        self.reach = seen
        self.rpo = order
        self.pred = defaultdict(list)
        for n in order:
            for s in self.succ[n]:
                self.pred[s].append(n)
        # dominadores
        idx = {n: i for i, n in enumerate(order)}
        idom = {self.entry: self.entry}

        def inter(a, b):
            while a != b:
                while idx[a] > idx[b]:
                    a = idom[a]
                while idx[b] > idx[a]:
                    b = idom[b]
            return a
        ch = True
        while ch:
            ch = False
            for n in order[1:]:
                ps = [p for p in self.pred[n] if p in idom]
                if not ps:
                    continue
                new = ps[0]
                for p in ps[1:]:
                    new = inter(new, p)
                if idom.get(n) != new:
                    idom[n] = new
                    ch = True
        self.idom = idom
        self._dom = {}
        # arestas de retorno e laços naturais
        self.back = set()
        for n in order:
            for s in self.succ[n]:
                if self.dominates(s, n):
                    self.back.add((n, s))
        # irredutivel: aresta de retrocesso (DFS) que nao e de retorno
        color, stack = {}, [(self.entry, iter(self.succ[self.entry]))]
        color[self.entry] = 1
        while stack:
            n, it = stack[-1]
            for s in it:
                if color.get(s) == 1 and (n, s) not in self.back:
                    raise Unsupported("CFG irredutivel em " + f.name)
                if s not in color:
                    color[s] = 1
                    stack.append((s, iter(self.succ[s])))
                    break
            else:
                color[n] = 2
                stack.pop()
        self.loops = {}
        for (t, h) in self.back:
            body = self.loops.setdefault(h, {h})
            work = [t]
            while work:
                x = work.pop()
                if x in body:
                    continue
                body.add(x)
                work.extend(self.pred[x])
        self._topo = {}

    def dominates(self, a, b):
        while True:
            if a == b:
                return True
            if b == self.entry:
                return False
            nb = self.idom.get(b)
            if nb is None or nb == b:
                return False
            b = nb

    def topo(self, header, body):
        key = header
        if key in self._topo:
            return self._topo[key]
        seen, order = {header}, []
        stack = [(header, iter(self.succ[header]))]
        while stack:
            n, it = stack[-1]
            for s in it:
                if s in body and s not in seen and (n, s) not in self.back:
                    seen.add(s)
                    stack.append((s, iter(self.succ[s])))
                    break
            else:
                stack.pop()
                order.append(n)
        order.reverse()
        self._topo[key] = order
        return order


# ------------------------------------------------------------ estado/arestas ----
class R:
    __slots__ = ("idx", "base", "size", "name")

    def __init__(self, idx, base, size, name):
        self.idx, self.base, self.size, self.name = idx, base, size, name


class St:
    __slots__ = ("guard", "env", "mem", "owned")

    def __init__(self):
        self.guard = B.TRUE
        self.env = {}
        self.mem = {}
        self.owned = set()

    def fork(self):
        n = St()
        n.guard = self.guard
        n.env = dict(self.env)
        n.mem = dict(self.mem)
        return n


class Edge:
    __slots__ = ("pred", "tgt", "guard", "st", "val")

    def __init__(self, pred, tgt, guard, st, val=None):
        self.pred, self.tgt, self.guard, self.st, self.val = pred, tgt, guard, st, val


def split_const(e):
    if e.op == "c":
        return e.v, None
    if e.op == "add" and e.a[1].op == "c":
        return e.a[1].v, e.a[0]
    return 0, e


def stride_of(e):
    """maior passo g tal que e e multiplo de g (1 se desconhecido)."""
    if e.op == "c":
        return e.v if e.v else 0
    if e.op == "mul" and e.a[1].op == "c":
        return e.a[1].v or 1
    if e.op == "shl" and e.a[1].op == "c" and e.a[1].v < 63:
        return 1 << e.a[1].v
    if e.op == "add":
        a, b = stride_of(e.a[0]), stride_of(e.a[1])
        if a == 0:
            return b
        if b == 0:
            return a
        return math.gcd(a, b)
    return 1


# ---------------------------------------------------------------- motor ----
class Engine:
    def __init__(self, mod, solver=None, unwind=300, symlim=4096, max_inline=40, max_blocks=3_000_000):
        self.mod = mod
        self.solver = solver
        self.unwind = unwind
        self.symlim = symlim
        self.max_inline = max_inline
        self.max_blocks = max_blocks
        self.blocks_run = 0
        self.regs, self.bases = [], []
        self.sp = 0
        self.cfgs = {}
        self.viols = []          # (tipo, cond E, descricao)
        self.assumes = []
        self.phis = []           # (guard, valor) obrigacoes de preservacao
        self.mode = None         # 'assume' | 'check' | 'init'
        self.phi_addr = None
        self.exits = []
        self.open_exits = []
        self.exit_is_return = True
        self.hooked = 0
        self.stats = defaultdict(int)

    # ---- carga do snapshot ----
    def load_state(self, ss):
        regs = sorted(ss["regions"], key=lambda r: r[0])
        st = St()
        for i, (base, size, name, data) in enumerate(regs):
            self.regs.append(R(i, base, size, name))
            self.bases.append(base)
            st.mem[i] = [B.C(8, b) for b in data]
            st.owned.add(i)
        self.sp = ss["sp"]
        # registradores vivos na entrada do rotulo: so os enderecos das allocas (clang -O0 guarda o
        # resto em memoria); qualquer outro registrador usado sem definicao vira Undecided.
        f = self.mod.funcs[ss["func"]]
        for blk in f.blocks.values():
            for ins in blk.instrs:
                if ins[0] == "alloca" and ins[1] in ss["env"]:
                    st.env[ins[1]] = B.C(64, ss["env"][ins[1]])
        if "__phi_g" in self.mod.globals:
            self.phi_addr = self.mod.globals["__phi_g"].base
        return st

    def region_named(self, name):
        best = None
        for r in self.regs:
            if r.name == name and (best is None or r.base > best.base):
                best = r
        return best

    # ---- UB ----
    def ub(self, kind, st, cond, info=""):
        if cond.op == "c" and cond.v == 0:
            return
        c = B.and_(st.guard, cond)
        if c.op == "c" and c.v == 0:
            return
        self.viols.append((kind, c, info))

    # ---- memoria ----
    def alloc_region(self, st, size, align, name):
        al = max(align, 16)
        self.sp = (self.sp + al - 1) // al * al
        size = max(size, 1)
        r = R(len(self.regs), self.sp, size, name)
        self.regs.append(r)
        self.bases.append(r.base)
        self.sp += size + 32
        st.mem[r.idx] = [ZERO8] * size
        st.owned.add(r.idx)
        return r

    def _wr(self, st, idx):
        if idx not in st.owned:
            st.mem[idx] = list(st.mem[idx])
            st.owned.add(idx)
        return st.mem[idx]

    def _find(self, c):
        i = bisect.bisect_right(self.bases, c) - 1
        return self.regs[i] if i >= 0 else None

    def _access(self, st, addr, n, what):
        """-> (r, offs) com offs = lista de (deslocamento concreto, condicao E) ou
        ('const', off). Registra UB de limites."""
        c, rest = split_const(addr)
        if rest is None:
            r = self._find(c)
            if c < 0x1000 or r is None:
                self.ub("null", st, B.TRUE, f"{what} em {hex(c)}")
                return None
            off = c - r.base
            if off + n > r.size or off < 0:
                self.ub("oob", st, B.TRUE, f"{what} {hex(c)}+{n} em {r.name}")
                return None
            return r, off, None
        r = self._find(c)
        if r is None or c < 0x1000 or c >= r.base + r.size + 1:
            try:
                vs = sorted(set(B.variables(rest)))[:6]
            except Exception:
                vs = []
            raise Undecided(f"{what} com ponteiro simbolico sem base (c={hex(c)}, celulas havoc na origem={vs}; expr={B.show(rest, 7)[:260]})")
        base_off = c - r.base
        offe = B.add(rest, B.C(64, base_off))
        if r.size < n:
            self.ub("oob", st, B.TRUE, f"{what} {r.name}")
            return None
        ok = B.ult(offe, B.C(64, r.size - n + 1))
        self.ub("oob", st, B.not_(ok), f"{what} indice simbolico em {r.name}")
        g = stride_of(rest)
        if g <= 0:
            g = 1
        k0 = base_off % g
        cands = list(range(k0, r.size - n + 1, g))
        if len(cands) > self.symlim:
            raise Undecided(f"{what} simbolico com {len(cands)} candidatos em {r.name}")
        return r, None, (offe, cands)

    def _addr_cases(self, addr, cap=256):
        """endereco = arvore de ITE/concat/extracoes sobre constantes -> {valor: condicao} (particao);
        None se depender de variavel livre ou exceder `cap` casos."""
        memo = {}

        def go(e):
            r = memo.get(e.id)
            if r is not None:
                return r
            if e.op == "c":
                out = {e.v: B.TRUE}
            elif e.op == "v":
                raise KeyError
            elif e.op == "ite":
                cc = e.a[0]
                out = {}
                for v, g in go(e.a[1]).items():
                    out[v] = B.and_(cc, g)
                ncc = B.not_(cc)
                for v, g in go(e.a[2]).items():
                    h = B.and_(ncc, g)
                    out[v] = h if v not in out else B.or_(out[v], h)
            else:
                kids = [go(x) for x in e.a]
                out = {}
                combos = [((), B.TRUE)]
                for k in kids:
                    combos = [(vs + (v,), B.and_(g0, g)) for vs, g0 in combos for v, g in k.items()
                              if not (B.and_(g0, g).op == "c" and B.and_(g0, g).v == 0)]
                    if len(combos) > cap * 4:
                        raise KeyError
                for vs, g in combos:
                    node = B.mk(e.op, e.w, tuple(B.C(x.w, v) for x, v in zip(e.a, vs)), e.v)
                    v = B.evaluate(node, {})
                    out[v] = g if v not in out else B.or_(out[v], g)
            out = {v: g for v, g in out.items() if not (g.op == "c" and g.v == 0)}
            if len(out) > cap:
                raise KeyError
            memo[e.id] = out
            return out
        try:
            return go(addr)
        except KeyError:
            return None

    def _by_cases(self, addr, what):
        c, rest = split_const(addr)
        if rest is None:
            return None
        r = self._find(c)
        if r is not None and 0x1000 <= c < r.base + r.size + 1:
            return None
        cs = self._addr_cases(addr)
        if cs is None:
            return None
        return cs

    def load(self, st, addr, w, n):
        cs = self._by_cases(addr, "load")
        if cs is not None:
            x = None
            saved = st.guard
            for v, g in reversed(list(cs.items())):
                st.guard = B.and_(saved, g)
                xv = self.load(st, B.C(64, v), w, n)
                st.guard = saved
                x = xv if x is None else B.ite(g, xv, x)
            return x if x is not None else B.C(w, 0)
        acc = self._access(st, addr, n, "load")
        if acc is None:
            return B.C(w, 0)
        r, off, sym = acc
        lst = st.mem[r.idx]
        if sym is None:
            x = B.concat_le(lst[off:off + n])
        else:
            offe, cands = sym
            x = None
            for k in reversed(cands):
                v = B.concat_le(lst[k:k + n])
                x = v if x is None else B.ite(B.eq(offe, B.C(64, k)), v, x)
            if x is None:
                return B.C(w, 0)
        return x if w == 8 * n else B.ext(x, w - 1, 0)

    def store(self, st, addr, val, n):
        cs = self._by_cases(addr, "store")
        if cs is not None:
            vv = val if val.w == 8 * n else B.zext(val, 8 * n)
            parts = [B.ext(vv, 8 * j + 7, 8 * j) for j in range(n)]
            saved = st.guard
            for v, g in cs.items():
                st.guard = B.and_(saved, g)
                acc = self._access(st, B.C(64, v), n, "store")
                st.guard = saved
                if acc is None:
                    continue
                r, off, _ = acc
                lst = self._wr(st, r.idx)
                for j in range(n):
                    lst[off + j] = B.ite(g, parts[j], lst[off + j])
            return
        acc = self._access(st, addr, n, "store")
        if acc is None:
            return
        r, off, sym = acc
        vv = val if val.w == 8 * n else B.zext(val, 8 * n)
        parts = [B.ext(vv, 8 * j + 7, 8 * j) for j in range(n)]
        lst = self._wr(st, r.idx)
        if sym is None:
            lst[off:off + n] = parts
            return
        offe, cands = sym
        old = list(lst)
        for k in cands:
            c = B.eq(offe, B.C(64, k))
            for j in range(n):
                lst[k + j] = B.ite(c, parts[j], lst[k + j])
        # (usa lst ja atualizado em cascata: correto porque as condicoes sao excludentes)

    def read_bytes(self, st, addr, n):
        c, rest = split_const(addr)
        if rest is not None:
            raise Undecided("memcpy com endereco simbolico")
        r = self._find(c)
        if r is None or c - r.base + n > r.size or c < r.base:
            self.ub("oob", st, B.TRUE, "memcpy/memset leitura")
            return [ZERO8] * n
        off = c - r.base
        return list(st.mem[r.idx][off:off + n])

    def write_bytes(self, st, addr, bs):
        c, rest = split_const(addr)
        if rest is not None:
            raise Undecided("memcpy com endereco simbolico")
        r = self._find(c)
        n = len(bs)
        if r is None or c - r.base + n > r.size or c < r.base:
            self.ub("oob", st, B.TRUE, "memcpy/memset escrita")
            return
        off = c - r.base
        self._wr(st, r.idx)[off:off + n] = bs

    # ---- valores ----
    def val(self, st, op, w):
        if op[0] == "c":
            return B.C(w, op[1])
        e = st.env.get(op[1])
        if e is None:
            raise Undecided("registrador sem valor: %" + op[1])
        if e.w != w:
            if e.w > w and e.op == "c":
                return B.C(w, e.v)
            raise Undecided(f"largura de %{op[1]}: {e.w} != {w}")
        return e

    # ---- fusao ----
    def merge(self, edges):
        if len(edges) == 1:
            st = edges[0].st.fork()
            st.guard = edges[0].guard
            return st
        gs = [e.guard for e in edges]
        st = St()
        st.guard = B.or_all(gs)
        e0 = edges[0].st.env
        for k, v in e0.items():
            vals = []
            for e in edges:
                x = e.st.env.get(k)
                if x is None:
                    break
                vals.append(x)
            else:
                if all(x is v for x in vals):
                    st.env[k] = v
                else:
                    r = vals[-1]
                    for g, x in zip(reversed(gs[:-1]), reversed(vals[:-1])):
                        r = B.ite(g, x, r)
                    st.env[k] = r
        idxs = []
        seen = set()
        for e in edges:
            for i in e.st.mem:
                if i not in seen:
                    seen.add(i)
                    idxs.append(i)
        for i in idxs:
            have = [(e.guard, e.st.mem[i]) for e in edges if i in e.st.mem]
            first = have[0][1]
            if len(have) == 1 or all(l is first for _, l in have):
                st.mem[i] = first
                continue
            n = len(first)
            out = []
            ls = [l for _, l in have]
            gg = [g for g, _ in have]
            for k in range(n):
                col = [l[k] for l in ls]
                c0 = col[0]
                if all(x is c0 for x in col):
                    out.append(c0)
                else:
                    r = col[-1]
                    for g, x in zip(reversed(gg[:-1]), reversed(col[:-1])):
                        r = B.ite(g, x, r)
                    out.append(r)
            st.mem[i] = out
            st.owned.add(i)
        return st

    # ---- blocos ----
    def cfg(self, f):
        c = self.cfgs.get(f.name)
        if c is None:
            c = self.cfgs[f.name] = CFG(f)
        return c

    def exec_block(self, fr, bname, edges):
        f, depth = fr
        blk = f.blocks[bname]
        self.blocks_run += 1
        if self.blocks_run > self.max_blocks:
            raise Undecided("limite de blocos executados")
        st = self.merge(edges)
        if blk.phis:
            newv = []
            for dest, w, inc in blk.phis:
                vals = []
                for e in edges:
                    for o, lab in inc:
                        if lab == e.pred:
                            vals.append(self.val(e.st, o, w))
                            break
                    else:
                        raise Undecided(f"phi de {bname} sem entrada de {e.pred}")
                if len(vals) == 1 or all(x is vals[0] for x in vals):
                    v = vals[0]
                else:
                    v = vals[-1]
                    for e, x in zip(reversed(edges[:-1]), reversed(vals[:-1])):
                        v = B.ite(e.guard, x, v)
                newv.append((dest, v))
            for d, v in newv:
                st.env[d] = v
        outs = []
        for ins in blk.instrs:
            op = ins[0]
            if op == "load":
                _, d, p, w, n, vol = ins
                st.env[d] = self.load(st, self.val(st, p, 64), w, n)
            elif op == "store":
                _, _, v, p, w, n, vol = ins
                a = self.val(st, p, 64)
                x = self.val(st, v, w)
                if self.phi_addr is not None and a.op == "c" and a.v == self.phi_addr:
                    if self.mode == "init":
                        raise PhiHit(x)
                    if self.mode == "assume":
                        self.assumes.append(B.ne(x, B.C(w, 0)))
                        self.hooked += 1
                    elif self.mode == "check":
                        self.phis.append((st.guard, x))
                        return []
                    continue
                self.store(st, a, x, n)
            elif op == "bin":
                _, d, o, w, a, b, nsw, nuw = ins
                x, y = self.val(st, a, w), self.val(st, b, w)
                st.env[d] = self.binop(st, o, w, x, y, nsw, nuw)
            elif op == "icmp":
                _, d, pr, w, a, b = ins
                x, y = self.val(st, a, w), self.val(st, b, w)
                st.env[d] = B._CMP[pr](x, y)
            elif op == "cast":
                _, d, o, w1, w2, v = ins
                x = self.val(st, v, w1)
                if o == "sext":
                    st.env[d] = B.sext(x, w2)
                elif w2 == w1:
                    st.env[d] = x
                elif w2 < w1:
                    st.env[d] = B.trunc(x, w2)
                else:
                    st.env[d] = B.zext(x, w2)
            elif op == "gep":
                _, d, base, co, terms = ins[:5]
                a = B.add(self.val(st, base, 64), B.C(64, co))
                for o, iw, stride in terms:
                    x = self.val(st, o, iw)
                    x = B.sext(x, 64) if iw < 64 else x
                    a = B.add(a, B.mul(x, B.C(64, stride)))
                st.env[d] = a
            elif op == "select":
                _, d, cnd, a, b, w = ins
                st.env[d] = B.ite(self.val(st, cnd, 1), self.val(st, a, w), self.val(st, b, w))
            elif op == "mov":
                st.env[ins[1]] = self.val(st, ins[2], ins[3])
            elif op == "alloca":
                _, d, size, al, cnt, t = ins
                if cnt[0] != "c":
                    raise Undecided("alloca com contagem variavel")
                r = self.alloc_region(st, size * cnt[1], al, f"{f.name}:{d}#{self.blocks_run}")
                st.env[d] = B.C(64, r.base)
            elif op == "call":
                self.do_call(fr, st, ins)
            elif op == "br":
                outs.append(Edge(bname, ins[1], st.guard, st))
                return outs
            elif op == "brc":
                _, cnd, a, b = ins
                c = self.val(st, cnd, 1)
                ga, gb = B.and_(st.guard, c), B.and_(st.guard, B.not_(c))
                if not (ga.op == "c" and ga.v == 0):
                    outs.append(Edge(bname, a, ga, st))
                if not (gb.op == "c" and gb.v == 0):
                    outs.append(Edge(bname, b, gb, st))
                return outs
            elif op == "switch":
                _, v, w, cases, dflt = ins
                x = self.val(st, v, w)
                per = defaultdict(list)
                anyc = []
                for cv, tg in cases.items():
                    c = B.eq(x, B.C(w, cv))
                    per[tg].append(c)
                    anyc.append(c)
                per[dflt].append(B.not_(B.or_all(anyc)))
                for tg, cs in per.items():
                    g = B.and_(st.guard, B.or_all(cs))
                    if not (g.op == "c" and g.v == 0):
                        outs.append(Edge(bname, tg, g, st))
                return outs
            elif op == "ret":
                _, v, w = ins
                rv = self.val(st, v, w) if v is not None else None
                outs.append(Edge(bname, RET, st.guard, st, rv))
                return outs
            elif op == "unreachable":
                self.ub("unreachable", st, B.TRUE, bname)
                return []
            else:
                raise Undecided("instrucao " + op)
        raise Undecided("bloco sem terminador " + bname)

    # ---- aritmetica com UB ----
    def binop(self, st, o, w, x, y, nsw, nuw):
        if o == "add":
            if nsw:
                s = B.add(B.sext(x, w + 1), B.sext(y, w + 1))
                self.ub("signed-overflow", st, B.ne(s, B.sext(B.trunc(s, w), w + 1)), "add")
            if nuw:
                self.ub("unsigned-overflow", st, B.ult(B.add(x, y), x), "add")
            return B.add(x, y)
        if o == "sub":
            if nsw:
                s = B.sub(B.sext(x, w + 1), B.sext(y, w + 1))
                self.ub("signed-overflow", st, B.ne(s, B.sext(B.trunc(s, w), w + 1)), "sub")
            if nuw:
                self.ub("unsigned-overflow", st, B.ult(x, y), "sub")
            return B.sub(x, y)
        if o == "mul":
            if nsw:
                s = B.mul(B.sext(x, 2 * w), B.sext(y, 2 * w))
                self.ub("signed-overflow", st, B.ne(s, B.sext(B.trunc(s, w), 2 * w)), "mul")
            if nuw:
                s = B.mul(B.zext(x, 2 * w), B.zext(y, 2 * w))
                self.ub("unsigned-overflow", st, B.ne(s, B.zext(B.trunc(s, w), 2 * w)), "mul")
            return B.mul(x, y)
        if o in ("and", "or", "xor"):
            return {"and": B.and_, "or": B.or_, "xor": B.xor}[o](x, y)
        if o in ("udiv", "urem"):
            self.ub("div-zero", st, B.eq(y, B.C(w, 0)), o)
            return (B.udiv if o == "udiv" else B.urem)(x, y)
        if o in ("sdiv", "srem"):
            self.ub("div-zero", st, B.eq(y, B.C(w, 0)), o)
            mn = B.C(w, 1 << (w - 1))
            self.ub("signed-overflow", st, B.and_(B.eq(x, mn), B.eq(y, B.C(w, mask(w)))), o)
            return (B.sdiv if o == "sdiv" else B.srem)(x, y)
        if o in ("shl", "lshr", "ashr"):
            self.ub("shift", st, B.uge(y, B.C(w, w)) if w > 1 else B.TRUE, o)
            r = {"shl": B.shl, "lshr": B.lshr, "ashr": B.ashr}[o](x, y)
            if o == "shl":
                if nsw:
                    self.ub("signed-overflow", st, B.ne(B.ashr(r, y), x), "shl")
                if nuw:
                    self.ub("unsigned-overflow", st, B.ne(B.lshr(r, y), x), "shl")
            return r
        raise Undecided("binop " + o)

    # ---- chamadas ----
    def do_call(self, fr, st, ins):
        f, depth = fr
        _, d, callee, args, rw = ins
        av = [(self.val(st, a, w), w) for a, w in args]
        if callee[0] == "g":
            nm = callee[1]
        else:
            pa = self.val(st, ("l", callee[1]), 64)
            if pa.op != "c":
                raise Undecided("chamada indireta simbolica")
            nm = self.mod.addr2fn.get(pa.v)
            if nm is None:
                self.ub("call", st, B.TRUE, "ponteiro de funcao invalido")
                return
        callee_f = self.mod.funcs.get(nm)
        if callee_f is not None:
            if depth >= self.max_inline:
                raise Undecided("profundidade de chamadas > %d (recursao?)" % self.max_inline)
            rv = self.run_func(callee_f, [a for a, _ in av], st, depth + 1)
            if d is not None:
                st.env[d] = rv if rv is not None else B.C(rw or 64, 0)
            return
        # externas
        v = [a for a, _ in av]
        if nm.startswith(("llvm.lifetime", "llvm.dbg", "llvm.assume", "llvm.donothing")):
            return
        if nm.startswith("llvm.expect"):
            if d is not None:
                st.env[d] = v[0]
            return
        if nm.startswith(("llvm.memcpy", "llvm.memmove")) or nm in ("memcpy", "memmove"):
            n = v[2]
            if n.op != "c":
                raise Undecided("memcpy com tamanho simbolico")
            if n.v:
                self.write_bytes(st, v[0], self.read_bytes(st, v[1], n.v))
            if d is not None:
                st.env[d] = v[0]
            return
        if nm.startswith("llvm.memset") or nm == "memset":
            n = v[2]
            if n.op != "c":
                raise Undecided("memset com tamanho simbolico")
            if n.v:
                b = B.trunc(v[1], 8) if v[1].w > 8 else v[1]
                self.write_bytes(st, v[0], [b] * n.v)
            if d is not None:
                st.env[d] = v[0]
            return
        raise Undecided("funcao externa " + nm)

    def run_func(self, f, args, st_in, depth):
        """executa f inline; devolve o valor de retorno e substitui a memoria/guarda de st_in."""
        cfg = self.cfg(f)
        if len(args) != len(f.params) and not f.vararg:
            raise Undecided(f"chamada de {f.name} com {len(args)} args (esperava {len(f.params)})")
        st = St()
        st.guard = st_in.guard
        st.mem = dict(st_in.mem)
        st.env = dict(zip(f.params, args))
        edge = Edge(None, f.entry, st.guard, st)
        fr = (f, depth)
        back, exits = self.exec_body(fr, cfg, cfg.entry, set(cfg.reach), cfg.rpo, [edge])
        rets = [e for e in exits if e.tgt == RET]
        if not rets:
            # nenhum caminho retorna (todos UB/unreachable): o chamador morre tambem
            st_in.guard = B.FALSE
            return None
        m = self.merge(rets)
        st_in.mem = m.mem
        st_in.owned = set()
        st_in.guard = m.guard
        if rets[0].val is None:
            return None
        v = rets[-1].val
        for e in reversed(rets[:-1]):
            v = B.ite(e.guard, e.val, v)
        return v

    # ---- regiao / laco ----
    def exec_body(self, fr, cfg, header, body, order, entry_edges):
        pend = defaultdict(list)
        pend[header] = list(entry_edges)
        back, exits, done = [], [], set()

        def dispatch(e):
            if e.guard.op == "c" and e.guard.v == 0:
                return
            t = e.tgt
            if t == RET or t not in body:
                exits.append(e)
            elif t == header:
                back.append(e)
            else:
                pend[t].append(e)

        for b in order:
            if b in done:
                continue
            edges = pend.pop(b, None)
            if not edges:
                continue
            if b != header and b in cfg.loops:
                for e in self.exec_loop(fr, cfg, b, edges):
                    dispatch(e)
                done.update(cfg.loops[b])
            else:
                for e in self.exec_block(fr, b, edges):
                    dispatch(e)
        return back, exits

    def exec_loop(self, fr, cfg, h, entry_edges):
        body = cfg.loops[h]
        order = cfg.topo(h, body)
        cur, exits, it = entry_edges, [], 0
        while True:
            it += 1
            back, ex = self.exec_body(fr, cfg, h, body, order, cur)
            exits.extend(ex)
            live = [e for e in back if not (e.guard.op == "c" and e.guard.v == 0)]
            if not live:
                break
            self.stats["iter_interna"] += 1
            if it >= self.unwind:
                if self.feasible([e.guard for e in live]):
                    raise Undecided(f"laco {h} excede o desenrolamento ({self.unwind})")
                break
            cur = live
        return exits

    def feasible(self, guards):
        """satisfazivel sob as assuncoes? (sem solver: assume que sim)."""
        g = B.or_all(guards)
        if g.op == "c":
            return bool(g.v)
        if self.solver is None:
            return True
        st, _ = self.solver.solve([B.and_all(self.assumes), g])
        return st != "unsat"

    # ---- raiz: uma iteracao a partir do rotulo ----
    def run_iteration(self, fname, label, st0, prev):
        f = self.mod.funcs[fname]
        cfg = self.cfg(f)
        if label not in cfg.loops:
            raise Unsupported("o rotulo nao e cabecalho de laco no IR")
        body = cfg.loops[label]
        order = cfg.topo(label, body)
        fr = (f, 0)
        self.mode = "assume"
        e0 = Edge(prev, label, B.TRUE, st0)
        back, exits = self.exec_body(fr, cfg, label, body, order, [e0])
        exits = [e for e in exits if not (e.guard.op == "c" and e.guard.v == 0)]
        self.open_exits = []
        if self.exit_is_return:
            # como no harness: sair do laco so conta como saida se o caminho chegar ao retorno da funcao
            rets = [e for e in exits if e.tgt == RET]
            outs = [e for e in exits if e.tgt != RET]
            if outs:
                r2, self.open_exits = self.continue_to_ret(fr, cfg, label, body, outs)
                rets += r2
            exits = rets
        self.exits = exits
        if self.hooked == 0:
            raise Undecided("gatilho da phi nao executado na 1a passada")
        # volta: avalia a phi nos estados que chegam ao rotulo
        self.mode = "check"
        self.back_states = [e for e in back if not (e.guard.op == "c" and e.guard.v == 0)]
        if self.back_states:
            self.exec_body(fr, cfg, label, body, order, self.back_states)
        return len(self.back_states)

    def continue_to_ret(self, fr, cfg, label, loop_body, outs):
        """segue os estados que deixaram o laco ate o retorno da funcao.
        -> (arestas que chegam ao retorno, arestas 'abertas' que voltam a um bloco ja percorrido
        ou a um laco que envolve o rotulo: nao decididas)."""
        idx = {b: i for i, b in enumerate(cfg.rpo)}
        pend = defaultdict(list)
        for e in outs:
            pend[e.tgt].append(e)
        rets, openx, done = [], [], set(loop_body)

        def dispatch(e, i):
            if e.guard.op == "c" and e.guard.v == 0:
                return
            t = e.tgt
            if t == RET:
                rets.append(e)
            elif t in done or idx.get(t, -1) <= i:
                openx.append(e)
            else:
                pend[t].append(e)

        for i, b in enumerate(cfg.rpo):
            if b in done:
                continue
            edges = pend.pop(b, None)
            if not edges:
                continue
            if b in cfg.loops and label in cfg.loops[b]:
                openx.extend(edges)
                continue
            if b in cfg.loops:
                outs2 = self.exec_loop(fr, cfg, b, edges)
                done.update(cfg.loops[b])
            else:
                outs2 = self.exec_block(fr, b, edges)
            for e in outs2:
                dispatch(e, i)
        for edges in pend.values():
            openx.extend(edges)
        return rets, openx

    def init_phi(self, fname, label, st0, prev):
        """phi concreta na primeira chegada (INIT): executa a avaliacao ate o gatilho."""
        f = self.mod.funcs[fname]
        cfg = self.cfg(f)
        order = cfg.rpo
        self.mode = "init"
        fr = (f, 0)
        body = set(cfg.reach)
        e0 = Edge(prev, label, B.TRUE, st0)
        # executa a partir do rotulo ate o gatilho (nao percorre o resto: PhiHit interrompe)
        pend = {label: [e0]}
        for b in order:
            if b not in pend:
                continue
            try:
                outs = self.exec_block(fr, b, pend.pop(b))
            except PhiHit as h:
                return h.val
            for e in outs:
                if e.guard.op == "c" and e.guard.v == 0:
                    continue
                pend.setdefault(e.tgt, []).append(e)
        raise Undecided("gatilho da phi nao alcancado no INIT")


# ------------------------------------------------------------- havoc ----
def volatile_objects(mod):
    """nomes de globais e allocas acessadas por load/store volatile (rastreando gep/cast/mov)."""
    vol = set()
    gaddr = {r.base: n for n, r in mod.globals.items()}
    for f in mod.funcs.values():
        defs = {}
        for blk in f.blocks.values():
            for ins in blk.instrs:
                if ins[0] in ("gep", "cast", "mov", "alloca", "load", "select") and ins[1] is not None:
                    defs[ins[1]] = ins
        for blk in f.blocks.values():
            for ins in blk.instrs:
                if ins[0] in ("load", "store") and ins[-1]:
                    p = ins[2] if ins[0] == "load" else ins[3]
                    steps = 0
                    while steps < 20:
                        steps += 1
                        if p[0] == "c":
                            # pode ser base + deslocamento constante: ache a regiao
                            for gn, r in mod.globals.items():
                                if r.base <= p[1] < r.base + r.size:
                                    vol.add(gn)
                                    break
                            break
                        d = defs.get(p[1])
                        if d is None:
                            break
                        if d[0] == "alloca":
                            vol.add(f"{f.name}:{d[1]}")
                            break
                        if d[0] == "gep":
                            p = d[2]
                        elif d[0] == "cast":
                            p = d[5]
                        elif d[0] == "mov":
                            p = d[2]
                        else:
                            break
    return vol


NAMED = re.compile(r"^[A-Za-z_][\w]*(\.addr)?$")


def havoc_plan(mod, eng, fname, vol, structs=True, consts=False):
    """lista de celulas (idx_regiao, deslocamento, largura, nome) a tornar simbolicas e inventario."""
    cells, inv = [], defaultdict(int)

    def walk(t, off, r, base_name, is_vol, label):
        t = mod.resolve(t)
        k = t[0]
        if k == "i":
            cells.append((r.idx, off, t[1], f"{base_name}@{off}"))
            inv[label + ("_vol" if is_vol else "")] += 1
        elif k == "ptr":
            inv["ponteiros_fixos"] += 1
        elif k == "arr":
            if is_vol:
                inv["array_volatile_fixo"] += 1
                return
            sz = mod.allocsize(t[2])
            for i in range(t[1]):
                walk(t[2], off + i * sz, r, base_name, is_vol, label)
        elif k == "st":
            if not structs:
                inv["struct_fixo"] += 1
                return
            offs, _ = mod.stlayout(t)
            for o, e in zip(offs, t[1]):
                walk(e, off + o, r, base_name, is_vol, label)

    for gname, g in mod.globals.items():
        if gname.startswith(".") or "." in gname or gname.startswith("__"):
            continue
        if gname in mod.gconst and not consts:
            inv["globais_constant_fixas"] += 1
            continue
        r = next((x for x in eng.regs if x.base == g.base), None)
        if r is None:
            continue
        gt = mod.gtypes[gname]
        # globais com inicializador viram um tipo literal 'packed' com bytes de enchimento;
        # o tipo C real aparece nos GEP que usam o endereco da global
        ut = mod.gep_addr_types.get(g.base)
        if ut is not None and ut != gt and mod.resolve(gt)[0] == "st":
            try:
                if mod.allocsize(ut) == g.size and mod.resolve(ut)[0] == "st":
                    gt = ut
            except Unsupported:
                pass
        walk(gt, 0, r, gname, gname in vol, "global")
    f = mod.funcs[fname]
    for blk in f.blocks.values():
        for ins in blk.instrs:
            if ins[0] == "alloca":
                d, t = ins[1], ins[5]
                if not NAMED.match(d) or d in ("retval",) or d.startswith(("tmp", "agg", "ref", "cleanup", "saved")):
                    inv["temporarios_ignorados"] += 1
                    continue
                r = eng.region_named(f"{fname}:{d}")
                if r is None:
                    continue
                walk(t, 0, r, f"{fname}:{d}", f"{fname}:{d}" in vol, "local")
    return cells, dict(inv)


def apply_havoc(eng, st, cells, assign=None):
    """troca os bytes das celulas por variaveis (ou constantes de `assign`, para teste)."""
    for idx, off, w, name in cells:
        n = (w + 7) // 8
        if assign is None:
            v = B.V(name, w)
        else:
            v = B.C(w, assign.get(name, 0))
        vv = v if w == 8 * n else B.zext(v, 8 * n)
        lst = eng._wr(st, idx)
        for j in range(n):
            lst[off + j] = B.ext(vv, 8 * j + 7, 8 * j)
