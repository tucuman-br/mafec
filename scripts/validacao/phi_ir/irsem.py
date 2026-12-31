#!/usr/bin/env python3
"""irsem.py - semantica CONCRETA de LLVM IR (texto, clang -O0, ponteiros opacos).

Fase 1 do validador de phi por LLVM IR. Somente Python padrao (sem z3 e sem
importar o mafec). Serve para: (1) executar o programa original ate o rotulo da
phi (obrigacao INIT) e (2) validar o modelo de memoria e a semantica das
instrucoes contra a execucao nativa (teste diferencial, ver difftest_ir.py).

Modelo:
  * memoria = regioes de bytes (globais e pilha) em enderecos concretos, com
    folgas entre regioes; acesso fora de regiao = UB('oob');
  * inteiros guardados como naturais (0..2^w-1); sinal so na operacao;
  * UB detectado: estouro com nsw/nuw, divisao por zero, deslocamento >= largura,
    acesso fora dos limites, desreferencia nula;
  * externas suportadas: printf, strcmp, strlen, puts, putchar, memcpy/memset/
    memmove, exit, abort e intrinsecas llvm.memcpy/memset/memmove/lifetime/dbg/assume/expect.
Qualquer outra coisa levanta Unsupported (nunca decide em silencio).
"""
import bisect
import re
import sys

MASK64 = (1 << 64) - 1


class UB(Exception):
    def __init__(self, kind, detail=""):
        super().__init__(f"UB[{kind}] {detail}")
        self.kind, self.detail = kind, detail


class Unsupported(Exception):
    pass


class StepLimit(Exception):
    pass


class StopAtLabel(Exception):
    def __init__(self, func, label):
        super().__init__(f"{func}:{label}")
        self.func, self.label = func, label


class ProgramExit(Exception):
    def __init__(self, code):
        super().__init__(f"exit({code})")
        self.code = code


# ----------------------------------------------------------------- tokens ----
TOK = re.compile(
    r'''\s*(?:
      (?P<str>c"(?:[^"\\]|\\[0-9A-Fa-f]{2}|\\.)*")
     |(?P<loc>%(?:[-\w$.]+|"[^"]*"))
     |(?P<glo>@(?:[-\w$.]+|"[^"]*"))
     |(?P<num>-?(?:0x[0-9A-Fa-f]+|\d+))
     |(?P<wrd>[A-Za-z_][\w.$-]*)
     |(?P<pun>\.\.\.|[()\[\]{}<>,=*!#:])
    )''', re.X)


def tokenize(s):
    out, pos, n = [], 0, len(s)
    while pos < n:
        m = TOK.match(s, pos)
        if not m:
            if s[pos:].strip() == "":
                break
            raise Unsupported("token: " + s[pos:pos + 30])
        pos = m.end()
        k = m.lastgroup
        out.append((k, m.group(k)))
    return out


class Cur:
    def __init__(self, toks):
        self.t, self.i = toks, 0

    def peek(self, k=0):
        j = self.i + k
        return self.t[j] if j < len(self.t) else (None, None)

    def next(self):
        if self.i >= len(self.t):
            raise Unsupported("fim inesperado da linha")
        x = self.t[self.i]
        self.i += 1
        return x

    def eat(self, val):
        if self.peek()[1] == val:
            self.i += 1
            return True
        return False

    def expect(self, val):
        k, v = self.next()
        if v != val:
            raise Unsupported(f"esperado {val!r}, veio {v!r}")

    def done(self):
        return self.i >= len(self.t)


def unq(name):
    return name[1:-1] if name.startswith('"') else name


def strip_line(line):
    if 'c"' not in line:
        line = line.split(";")[0]
    line = re.split(r",\s*!", line)[0]
    return line.strip()


def decode_cstr(tok):
    body = tok[2:-1]
    out = bytearray()
    i = 0
    while i < len(body):
        if body[i] == "\\":
            out.append(int(body[i + 1:i + 3], 16))
            i += 3
        else:
            out.append(ord(body[i]))
            i += 1
    return bytes(out)


# ------------------------------------------------------------------ tipos ----
PTR = ("ptr",)
VOID = ("void",)


def mask(w):
    return (1 << w) - 1


def sgn(v, w):
    return v - (1 << w) if v >> (w - 1) else v


ATTR_SIMPLE = {"noundef", "signext", "zeroext", "nonnull", "noalias", "nocapture", "readonly",
               "writeonly", "readnone", "returned", "inreg", "nest", "immarg", "nofree", "noext",
               "dead_on_unwind", "dead_on_return", "nocallback",
               "writable", "noreturn", "nounwind", "noundef_", "swiftself", "swifterror"}
ATTR_PAREN = {"captures", "initializes", "nofpclass", "dereferenceable", "dereferenceable_or_null", "byval", "sret", "byref", "preallocated",
              "inalloca", "align", "range", "alignstack", "elementtype"}


def skip_attrs(c):
    while True:
        k, v = c.peek()
        if k != "wrd":
            return
        if v in ATTR_SIMPLE:
            c.next()
        elif v in ATTR_PAREN:
            c.next()
            if c.peek()[1] == "(":
                depth = 0
                while True:
                    _, t = c.next()
                    if t == "(":
                        depth += 1
                    elif t == ")":
                        depth -= 1
                        if depth == 0:
                            break
            elif v == "align":
                c.next()
        else:
            return


def parse_type(c):
    k, v = c.next()
    if k == "wrd":
        if v == "ptr":
            if c.peek()[1] == "addrspace":
                c.next(); c.expect("("); c.next(); c.expect(")")
            return PTR
        if v == "void":
            return VOID
        if re.fullmatch(r"i\d+", v):
            return ("i", int(v[1:]))
        raise Unsupported("tipo " + v)
    if k == "loc":
        return ("nm", unq(v[1:]))
    if v == "[":
        n = int(c.next()[1])
        c.expect("x")
        t = parse_type(c)
        c.expect("]")
        return ("arr", n, t)
    if v == "{":
        el = []
        while not c.eat("}"):
            el.append(parse_type(c))
            c.eat(",")
        return ("st", tuple(el), False)
    if v == "<":
        if c.eat("{"):
            el = []
            while not c.eat("}"):
                el.append(parse_type(c))
                c.eat(",")
            c.expect(">")
            return ("st", tuple(el), True)
        raise Unsupported("vetor")
    raise Unsupported("tipo " + str(v))


def parse_value(c):
    k, v = c.peek()
    if k == "loc":
        c.next()
        return ("loc", unq(v[1:]))
    if k == "glo":
        c.next()
        return ("glo", unq(v[1:]))
    if k == "num":
        c.next()
        return ("int", int(v, 0))
    if k == "str":
        c.next()
        return ("str", decode_cstr(v))
    if k == "wrd":
        if v in ("true", "false"):
            c.next()
            return ("int", 1 if v == "true" else 0)
        if v in ("null", "zeroinitializer", "undef", "poison"):
            c.next()
            return ("zero",)
        if v == "getelementptr":
            c.next()
            while c.peek()[1] in ("inbounds", "nuw", "nusw"):
                c.next()
            c.expect("(")
            t = parse_type(c)
            c.expect(",")
            parse_type(c)
            base = parse_value(c)
            idx = []
            while c.eat(","):
                it = parse_type(c)
                idx.append((it, parse_value(c)))
            c.expect(")")
            return ("cgep", t, base, idx)
        if v in ("inttoptr", "ptrtoint", "bitcast", "trunc", "zext", "sext", "addrspacecast"):
            c.next()
            c.expect("(")
            t1 = parse_type(c)
            val = parse_value(c)
            c.expect("to")
            t2 = parse_type(c)
            c.expect(")")
            return ("ccast", v, t1, val, t2)
        raise Unsupported("constante " + v)
    if v in ("{", "[", "<"):
        close = {"{": "}", "[": "]", "<": "}"}[v]
        c.next()
        if v == "<":
            c.expect("{")
        items = []
        while not c.eat(close):
            t = parse_type(c)
            items.append((t, parse_value(c)))
            c.eat(",")
        if v == "<":
            c.expect(">")
        return ("agg", items)
    raise Unsupported("valor " + str(v))


class Region:
    __slots__ = ("base", "size", "data", "name")

    def __init__(self, base, size, name):
        self.base, self.size, self.name = base, size, name
        self.data = bytearray(size)


class Block:
    def __init__(self, name):
        self.name = name
        self.phis = []     # (dest, w, [(operando, bloco_pred)])
        self.instrs = []


class Func:
    def __init__(self, name):
        self.name = name
        self.params = []   # nomes
        self.blocks = {}
        self.order = []
        self.entry = None
        self.vararg = False


# ----------------------------------------------------------------- modulo ----
class Module:
    def __init__(self, text):
        self.types = {}
        self.globals = {}      # nome -> Region
        self.gtypes = {}
        self.gconst = set()    # globais declaradas 'constant' no IR
        self.gep_addr_types = {}   # endereco constante -> tipo de origem de um GEP (tipo C real)
        self.fnaddr = {}       # nome -> endereco
        self.addr2fn = {}
        self.funcs = {}
        self.declared = set()
        self._sz = {}
        self._al = {}
        self._parse(text)

    # ---- layout ----
    def resolve(self, t):
        while t[0] == "nm":
            if t[1] not in self.types:
                raise Unsupported("tipo nomeado ausente " + t[1])
            t = self.types[t[1]]
        return t

    def alignof(self, t):
        t = self.resolve(t)
        k = t[0]
        if k == "i":
            sz = (t[1] + 7) // 8
            return 16 if t[1] > 64 else (1 if sz <= 1 else 2 if sz <= 2 else 4 if sz <= 4 else 8)
        if k == "ptr":
            return 8
        if k == "arr":
            return self.alignof(t[2])
        if k == "st":
            if t[2] or not t[1]:
                return 1
            return max(self.alignof(e) for e in t[1])
        raise Unsupported("alignof " + k)

    def allocsize(self, t):
        t = self.resolve(t)
        k = t[0]
        if k == "i":
            sz = (t[1] + 7) // 8
            a = self.alignof(t)
            return (sz + a - 1) // a * a
        if k == "ptr":
            return 8
        if k == "arr":
            return t[1] * self.allocsize(t[2])
        if k == "st":
            return self.stlayout(t)[1]
        raise Unsupported("sizeof " + k)

    def stlayout(self, t):
        key = t
        if key in self._sz:
            return self._sz[key]
        offs, off = [], 0
        packed = t[2]
        for e in t[1]:
            a = 1 if packed else self.alignof(e)
            off = (off + a - 1) // a * a
            offs.append(off)
            off += self.allocsize(e)
        a = self.alignof(t)
        size = (off + a - 1) // a * a
        self._sz[key] = (offs, size)
        return offs, size

    def ptr_fields(self, t, base=0, out=None):
        """offsets (bytes) de campos ponteiro dentro de um objeto do tipo t."""
        out = [] if out is None else out
        r = self.resolve(t)
        if r[0] == "ptr":
            out.append(base)
        elif r[0] == "arr":
            if self.resolve(r[2])[0] == "i":
                return out
            st = self.allocsize(r[2])
            for i in range(r[1]):
                self.ptr_fields(r[2], base + i * st, out)
        elif r[0] == "st":
            offs, _ = self.stlayout(r)
            for o, e in zip(offs, r[1]):
                self.ptr_fields(e, base + o, out)
        return out

    # ---- constantes ----
    def addr_of(self, name):
        if name in self.globals:
            return self.globals[name].base
        if name in self.fnaddr:
            return self.fnaddr[name]
        raise Unsupported("simbolo desconhecido @" + name)

    def ceval(self, node, w=64):
        k = node[0]
        if k == "int":
            return node[1] & mask(w)
        if k == "zero":
            return 0
        if k == "glo":
            return self.addr_of(node[1])
        if k == "cgep":
            _, t, base, idx = node
            addr = self.ceval(base, 64)
            if base[0] == "glo":
                self.gep_addr_types.setdefault(addr, t)
            return (addr + self.gep_offset(t, [(it, self.ceval(v, it[1] if it[0] == "i" else 64)) for it, v in idx])) & MASK64
        if k == "ccast":
            _, op, t1, val, t2 = node
            w1 = t1[1] if t1[0] == "i" else 64
            w2 = t2[1] if t2[0] == "i" else 64
            v = self.ceval(val, w1)
            if op == "sext":
                return sgn(v, w1) & mask(w2)
            return v & mask(w2)
        raise Unsupported("constante nao escalar " + k)

    def gep_offset(self, t, idx):
        """idx = [(tipo_indice, valor_natural)]: offset em bytes (valores ja constantes)."""
        total = 0
        cur = t
        for n, (it, v) in enumerate(idx):
            iw = it[1] if it[0] == "i" else 64
            sv = sgn(v, iw)
            if n == 0:
                total += sv * self.allocsize(cur)
                continue
            r = self.resolve(cur)
            if r[0] == "st":
                offs, _ = self.stlayout(r)
                total += offs[sv]
                cur = r[1][sv]
            elif r[0] == "arr":
                total += sv * self.allocsize(r[2])
                cur = r[2]
            else:
                raise Unsupported("gep em " + r[0])
        return total

    def emit(self, t, node, buf, off):
        r = self.resolve(t)
        k = node[0]
        if k in ("zero",):
            return
        if r[0] == "i":
            v = self.ceval(node, r[1])
            n = (r[1] + 7) // 8
            buf[off:off + n] = (v & mask(8 * n)).to_bytes(n, "little")
        elif r[0] == "ptr":
            buf[off:off + 8] = self.ceval(node, 64).to_bytes(8, "little")
        elif r[0] == "arr":
            if k == "str":
                b = node[1]
                buf[off:off + len(b)] = b
            else:
                st = self.allocsize(r[2])
                for i, (et, en) in enumerate(node[1]):
                    self.emit(et, en, buf, off + i * st)
        elif r[0] == "st":
            offs, _ = self.stlayout(r)
            for i, (et, en) in enumerate(node[1]):
                self.emit(et, en, buf, off + offs[i])
        else:
            raise Unsupported("emit " + r[0])

    # ---- parse do modulo ----
    def _parse(self, text):
        lines = text.split("\n")
        glob_pending, fbodies = [], []
        i = 0
        while i < len(lines):
            raw = lines[i]
            line = strip_line(raw)
            i += 1
            if not line:
                continue
            if line.startswith("%") and "= type" in line:
                c = Cur(tokenize(line))
                name = unq(c.next()[1][1:])
                c.expect("=")
                c.expect("type")
                if c.peek()[1] == "opaque":
                    self.types[name] = ("st", (), False)
                else:
                    self.types[name] = parse_type(c)
            elif line.startswith("@"):
                glob_pending.append(line)
            elif line.startswith("declare"):
                m = re.search(r"@([-\w$.]+)\(", line)
                if m:
                    self.declared.add(m.group(1))
            elif line.startswith("define"):
                m = re.search(r"@(" + r'[-\w$.]+|"[^"]*"' + r")\(", line)
                body = [line]
                while i < len(lines):
                    ln = lines[i]
                    i += 1
                    if ln.startswith("}"):
                        break
                    body.append(ln)
                fbodies.append((unq(m.group(1)), body))
        # globais: tipo + inicializador
        ginfo = []
        for line in glob_pending:
            c = Cur(tokenize(line))
            name = unq(c.next()[1][1:])
            if name.startswith("llvm."):
                continue
            c.expect("=")
            while c.peek()[1] not in ("global", "constant") and not c.done():
                c.next()
            if c.done():
                continue
            if c.next()[1] == "constant":
                self.gconst.add(name)
            t = parse_type(c)
            init = None
            if not c.done() and c.peek()[1] != ",":
                init = parse_value(c)
            ginfo.append((name, t, init, line))
        # enderecos
        addr = 0x10000
        for name, t, init, line in ginfo:
            size = max(self.allocsize(t), 1)
            al = max(self.alignof(t), 16)
            addr = (addr + al - 1) // al * al
            self.globals[name] = Region(addr, size, name)
            self.gtypes[name] = t
            addr += size + 32
        fa = 0x1000
        for name, _ in fbodies:
            self.fnaddr[name] = fa
            self.addr2fn[fa] = name
            fa += 16
        for name in self.declared:
            if name not in self.fnaddr:
                self.fnaddr[name] = fa
                self.addr2fn[fa] = name
                fa += 16
        for name, t, init, line in ginfo:
            if init is not None:
                self.emit(t, init, self.globals[name].data, 0)
        self.bases = sorted(r.base for r in self.globals.values())
        self.regs = sorted(self.globals.values(), key=lambda r: r.base)
        for name, body in fbodies:
            self.funcs[name] = self._parse_func(name, body)

    # ---- funcoes ----
    def opnd(self, node, w=64):
        if node[0] == "loc":
            return ("l", node[1])
        return ("c", self.ceval(node, w))

    def _parse_func(self, name, body):
        f = Func(name)
        head = Cur(tokenize(body[0].rstrip("{").strip()))
        while head.peek()[0] != "glo":
            head.next()
        head.next()
        head.expect("(")
        depth, seg = 1, []
        segs = []
        while depth:
            k, v = head.next()
            if v == "(":
                depth += 1
            elif v == ")":
                depth -= 1
                if depth == 0:
                    break
            if v == "," and depth == 1:
                segs.append(seg)
                seg = []
            else:
                seg.append((k, v))
        if seg:
            segs.append(seg)
        for s in segs:
            if s and s[0][1] == "...":
                f.vararg = True
                continue
            if s and s[-1][0] == "loc":
                f.params.append(unq(s[-1][1][1:]))
        cur = None
        lab = re.compile(r'^([-\w$.]+|"[^"]*"):')
        k = 1
        while k < len(body):
            raw = body[k]
            k += 1
            line = strip_line(raw)
            if not line:
                continue
            m = lab.match(line)
            if m and not line.startswith(("%", "@")) and "=" not in line.split(":")[0]:
                cur = Block(unq(m.group(1)))
                f.blocks[cur.name] = cur
                f.order.append(cur.name)
                if f.entry is None:
                    f.entry = cur.name
                continue
            if cur is None:
                cur = Block("%entry")
                f.blocks[cur.name] = cur
                f.order.append(cur.name)
                f.entry = cur.name
            if line.startswith("switch") or " switch " in line:
                while not line.rstrip().endswith("]"):
                    line += " " + strip_line(body[k])
                    k += 1
            self._parse_instr(f, cur, line)
        return f

    def _parse_instr(self, f, blk, line):
        c = Cur(tokenize(line))
        dest = None
        if c.peek()[0] == "loc" and c.peek(1)[1] == "=":
            dest = unq(c.next()[1][1:])
            c.next()
        k, op = c.next()
        while op in ("tail", "musttail", "notail"):
            k, op = c.next()
        I = blk.instrs
        if op == "alloca":
            c.eat("inalloca")
            t = parse_type(c)
            cnt = ("c", 1)
            align = None
            while c.eat(","):
                if c.peek()[1] == "align":
                    c.next()
                    align = int(c.next()[1])
                elif c.peek()[1] in ("addrspace",):
                    c.next(); c.expect("("); c.next(); c.expect(")")
                else:
                    ct = parse_type(c)
                    cnt = self.opnd(parse_value(c), ct[1] if ct[0] == "i" else 64)
            I.append(("alloca", dest, self.allocsize(t), align or self.alignof(t), cnt, t))
        elif op == "load":
            c.eat("atomic")
            vol = c.eat("volatile")
            t = parse_type(c)
            c.expect(",")
            parse_type(c)
            p = self.opnd(parse_value(c))
            r = self.resolve(t)
            if r[0] == "i":
                w, n = r[1], (r[1] + 7) // 8
            elif r[0] == "ptr":
                w, n = 64, 8
            else:
                raise Unsupported("load de agregado")
            I.append(("load", dest, p, w, n, vol))
        elif op == "store":
            c.eat("atomic")
            vol = c.eat("volatile")
            t = parse_type(c)
            r = self.resolve(t)
            if r[0] == "i":
                w, n = r[1], (r[1] + 7) // 8
            elif r[0] == "ptr":
                w, n = 64, 8
            else:
                raise Unsupported("store de agregado")
            v = self.opnd(parse_value(c), w)
            c.expect(",")
            parse_type(c)
            p = self.opnd(parse_value(c))
            I.append(("store", None, v, p, w, n, vol))
        elif op in ("add", "sub", "mul", "udiv", "sdiv", "urem", "srem", "shl", "lshr", "ashr",
                    "and", "or", "xor"):
            flags = set()
            while c.peek()[1] in ("nuw", "nsw", "exact", "disjoint"):
                flags.add(c.next()[1])
            t = parse_type(c)
            if t[0] != "i":
                raise Unsupported("binop em " + t[0])
            a = self.opnd(parse_value(c), t[1])
            c.expect(",")
            b = self.opnd(parse_value(c), t[1])
            I.append(("bin", dest, op, t[1], a, b, "nsw" in flags, "nuw" in flags))
        elif op == "icmp":
            while c.peek()[1] == "samesign":
                c.next()
            pred = c.next()[1]
            t = parse_type(c)
            w = t[1] if t[0] == "i" else 64
            a = self.opnd(parse_value(c), w)
            c.expect(",")
            b = self.opnd(parse_value(c), w)
            I.append(("icmp", dest, pred, w, a, b))
        elif op in ("zext", "sext", "trunc", "ptrtoint", "inttoptr", "bitcast", "addrspacecast"):
            while c.peek()[1] in ("nuw", "nsw"):
                c.next()
            t1 = parse_type(c)
            w1 = t1[1] if t1[0] == "i" else 64
            v = self.opnd(parse_value(c), w1)
            c.expect("to")
            t2 = parse_type(c)
            w2 = t2[1] if t2[0] == "i" else 64
            I.append(("cast", dest, op, w1, w2, v))
        elif op == "getelementptr":
            while c.peek()[1] in ("inbounds", "nuw", "nusw"):
                c.next()
            t = parse_type(c)
            c.expect(",")
            parse_type(c)
            base = self.opnd(parse_value(c))
            const_off, terms = 0, []
            cur = t
            n = 0
            while c.eat(","):
                it = parse_type(c)
                iw = it[1] if it[0] == "i" else 64
                node = parse_value(c)
                if n == 0:
                    stride = self.allocsize(cur)
                    kind = "scale"
                else:
                    r = self.resolve(cur)
                    if r[0] == "st":
                        if node[0] != "int":
                            raise Unsupported("indice de struct nao constante")
                        offs, _ = self.stlayout(r)
                        sv = sgn(node[1] & mask(iw), iw)
                        const_off += offs[sv]
                        cur = r[1][sv]
                        n += 1
                        continue
                    elif r[0] == "arr":
                        stride = self.allocsize(r[2])
                        cur = r[2]
                    else:
                        raise Unsupported("gep em " + r[0])
                o = self.opnd(node, iw)
                if o[0] == "c":
                    const_off += sgn(o[1], iw) * stride
                else:
                    terms.append((o, iw, stride))
                n += 1
            I.append(("gep", dest, base, const_off, tuple(terms), t))
            if base[0] == "c":
                self.gep_addr_types.setdefault(base[1], t)
        elif op == "select":
            ct = parse_type(c)
            cond = self.opnd(parse_value(c), 1)
            c.expect(",")
            t = parse_type(c)
            w = t[1] if t[0] == "i" else 64
            a = self.opnd(parse_value(c), w)
            c.expect(",")
            parse_type(c)
            b = self.opnd(parse_value(c), w)
            I.append(("select", dest, cond, a, b, w))
        elif op == "freeze":
            t = parse_type(c)
            w = t[1] if t[0] == "i" else 64
            I.append(("mov", dest, self.opnd(parse_value(c), w), w))
        elif op == "phi":
            t = parse_type(c)
            w = t[1] if t[0] == "i" else 64
            inc = []
            while c.eat("["):
                v = self.opnd(parse_value(c), w)
                c.expect(",")
                lab = unq(c.next()[1][1:])
                c.expect("]")
                inc.append((v, lab))
                c.eat(",")
            blk.phis.append((dest, w, inc))
        elif op == "br":
            if c.eat("label"):
                I.append(("br", unq(c.next()[1][1:])))
            else:
                parse_type(c)
                cond = self.opnd(parse_value(c), 1)
                c.expect(",")
                c.expect("label")
                a = unq(c.next()[1][1:])
                c.expect(",")
                c.expect("label")
                b = unq(c.next()[1][1:])
                I.append(("brc", cond, a, b))
        elif op == "switch":
            t = parse_type(c)
            w = t[1]
            v = self.opnd(parse_value(c), w)
            c.expect(",")
            c.expect("label")
            dflt = unq(c.next()[1][1:])
            c.expect("[")
            cases = {}
            while not c.eat("]"):
                parse_type(c)
                val = parse_value(c)
                c.expect(",")
                c.expect("label")
                cases[self.ceval(val, w)] = unq(c.next()[1][1:])
            I.append(("switch", v, w, cases, dflt))
        elif op == "ret":
            if c.peek()[1] == "void":
                I.append(("ret", None, 0))
            else:
                t = parse_type(c)
                w = t[1] if t[0] == "i" else 64
                I.append(("ret", self.opnd(parse_value(c), w), w))
        elif op == "unreachable":
            I.append(("unreachable",))
        elif op == "call":
            while c.peek()[1] in ("fast", "nnan", "ninf", "nsz", "arcp", "contract", "afn", "reassoc",
                                  "dso_local", "fastcc", "ccc"):
                c.next()
            skip_attrs(c)
            rt = parse_type(c)
            rw = None
            if rt[0] == "i":
                rw = rt[1]
            elif rt[0] == "ptr":
                rw = 64
            if c.peek()[1] == "(":     # tipo de funcao variadica
                depth = 0
                while True:
                    _, v = c.next()
                    if v == "(":
                        depth += 1
                    elif v == ")":
                        depth -= 1
                        if depth == 0:
                            break
            k2, v2 = c.next()
            callee = ("g", unq(v2[1:])) if k2 == "glo" else ("l", unq(v2[1:]))
            c.expect("(")
            args = []
            while not c.eat(")"):
                at = parse_type(c)
                skip_attrs(c)
                aw = at[1] if at[0] == "i" else 64
                args.append((self.opnd(parse_value(c), aw), aw))
                c.eat(",")
            I.append(("call", dest, callee, tuple(args), rw))
        else:
            raise Unsupported("instrucao " + op)


# ------------------------------------------------------------ interpretador --
class Machine:
    STACK_BASE = 0x40000000

    def __init__(self, mod, max_steps=50_000_000):
        self.m = mod
        self.regs = list(mod.regs)
        self.bases = list(mod.bases)
        self.sp = self.STACK_BASE
        self.steps = 0
        self.max_steps = max_steps
        self.stdout = []
        self.stop = None           # (funcao, rotulo)
        self.stop_state = None
        sys.setrecursionlimit(20000)

    # ---- memoria ----
    def locate(self, addr, n):
        if addr < 0x1000:
            raise UB("null", hex(addr))
        i = bisect.bisect_right(self.bases, addr) - 1
        if i < 0:
            raise UB("oob", hex(addr))
        r = self.regs[i]
        off = addr - r.base
        if off + n > r.size:
            raise UB("oob", f"{hex(addr)} +{n} em {r.name}")
        return r, off

    def read(self, addr, n):
        r, off = self.locate(addr, n)
        return bytes(r.data[off:off + n])

    def write(self, addr, b):
        r, off = self.locate(addr, len(b))
        r.data[off:off + len(b)] = b

    def alloc(self, size, align, name):
        al = max(align, 16)
        self.sp = (self.sp + al - 1) // al * al
        r = Region(self.sp, max(size, 1), name)
        self.regs.append(r)
        self.bases.append(r.base)
        self.sp += r.size + 32
        return r.base

    def cstr(self, addr):
        out = bytearray()
        while True:
            b = self.read(addr, 1)[0]
            if b == 0:
                return bytes(out)
            out.append(b)
            addr += 1

    # ---- execucao ----
    def call(self, name, args, entry_stop=True):
        m = self.m
        f = m.funcs.get(name)
        if f is None:
            return self.external(name, args)
        env = dict(zip(f.params, [a[0] for a in args]))
        nreg, sp0 = len(self.regs), self.sp
        try:
            return self.run(f, env)
        finally:
            del self.regs[nreg:]
            del self.bases[nreg:]
            self.sp = sp0

    def run(self, f, env):
        blocks = f.blocks
        bname = f.entry
        prev = None
        stop = self.stop
        while True:
            if stop and stop == (f.name, bname):
                # captura o estado ANTES de a pilha ser desfeita (para a camada simbolica)
                self.stop_state = {
                    "func": f.name, "block": bname, "prev": prev, "env": dict(env), "sp": self.sp,
                    "regions": [(r.base, r.size, r.name, bytes(r.data)) for r in self.regs]}
                raise StopAtLabel(f.name, bname)
            blk = blocks[bname]
            if blk.phis:
                vals = []
                for dest, w, inc in blk.phis:
                    for o, lab in inc:
                        if lab == prev:
                            vals.append((dest, o[1] if o[0] == "c" else env[o[1]]))
                            break
                    else:
                        raise Unsupported(f"phi sem entrada para {prev}")
                for d, v in vals:
                    env[d] = v
            nxt = None
            for ins in blk.instrs:
                self.steps += 1
                if self.steps > self.max_steps:
                    raise StepLimit()
                op = ins[0]
                if op == "load":
                    _, d, p, w, n, vol = ins
                    a = p[1] if p[0] == "c" else env[p[1]]
                    r, off = self.locate(a, n)
                    env[d] = int.from_bytes(r.data[off:off + n], "little") & ((1 << w) - 1)
                elif op == "store":
                    _, _, v, p, w, n, vol = ins
                    a = p[1] if p[0] == "c" else env[p[1]]
                    x = v[1] if v[0] == "c" else env[v[1]]
                    r, off = self.locate(a, n)
                    r.data[off:off + n] = (x & ((1 << (8 * n)) - 1)).to_bytes(n, "little")
                elif op == "bin":
                    _, d, o, w, a, b, nsw, nuw = ins
                    x = a[1] if a[0] == "c" else env[a[1]]
                    y = b[1] if b[0] == "c" else env[b[1]]
                    env[d] = self.binop(o, w, x, y, nsw, nuw)
                elif op == "icmp":
                    _, d, pr, w, a, b = ins
                    x = a[1] if a[0] == "c" else env[a[1]]
                    y = b[1] if b[0] == "c" else env[b[1]]
                    env[d] = self.icmp(pr, w, x, y)
                elif op == "cast":
                    _, d, o, w1, w2, v = ins
                    x = v[1] if v[0] == "c" else env[v[1]]
                    if o == "sext":
                        env[d] = sgn(x, w1) & ((1 << w2) - 1)
                    else:
                        env[d] = x & ((1 << w2) - 1)
                elif op == "gep":
                    _, d, base, co, terms = ins[:5]
                    a = (base[1] if base[0] == "c" else env[base[1]]) + co
                    for o, iw, stride in terms:
                        x = o[1] if o[0] == "c" else env[o[1]]
                        a += sgn(x, iw) * stride
                    env[d] = a & MASK64
                elif op == "brc":
                    _, cnd, a, b = ins
                    x = cnd[1] if cnd[0] == "c" else env[cnd[1]]
                    nxt = a if x & 1 else b
                    break
                elif op == "br":
                    nxt = ins[1]
                    break
                elif op == "call":
                    _, d, callee, args, rw = ins
                    av = [((a[1] if a[0] == "c" else env[a[1]]), w) for a, w in args]
                    if callee[0] == "g":
                        nm = callee[1]
                    else:
                        nm = self.m.addr2fn.get(env[callee[1]])
                        if nm is None:
                            raise UB("call", "ponteiro de funcao invalido")
                    rv = self.call(nm, av)
                    if d is not None:
                        env[d] = (rv or 0) & ((1 << (rw or 64)) - 1)
                elif op == "ret":
                    _, v, w = ins
                    if v is None:
                        return None
                    return (v[1] if v[0] == "c" else env[v[1]]) & ((1 << w) - 1)
                elif op == "select":
                    _, d, cnd, a, b = ins[:5]
                    x = cnd[1] if cnd[0] == "c" else env[cnd[1]]
                    s = a if x & 1 else b
                    env[d] = s[1] if s[0] == "c" else env[s[1]]
                elif op == "alloca":
                    _, d, size, al, cnt = ins[:5]
                    k = cnt[1] if cnt[0] == "c" else env[cnt[1]]
                    env[d] = self.alloc(size * k, al, f.name + ":" + d)
                elif op == "switch":
                    _, v, w, cases, dflt = ins
                    x = v[1] if v[0] == "c" else env[v[1]]
                    nxt = cases.get(x & ((1 << w) - 1), dflt)
                    break
                elif op == "mov":
                    s = ins[2]
                    env[ins[1]] = s[1] if s[0] == "c" else env[s[1]]
                elif op == "unreachable":
                    raise UB("unreachable")
                else:
                    raise Unsupported(op)
            if nxt is None:
                raise Unsupported("bloco sem terminador: " + bname)
            prev, bname = bname, nxt

    # ---- operacoes ----
    @staticmethod
    def binop(o, w, a, b, nsw, nuw):
        m = (1 << w) - 1
        if o == "add":
            if nsw:
                s = sgn(a, w) + sgn(b, w)
                if not -(1 << (w - 1)) <= s < (1 << (w - 1)):
                    raise UB("signed-overflow", "add")
            if nuw and a + b > m:
                raise UB("unsigned-overflow", "add")
            return (a + b) & m
        if o == "sub":
            if nsw:
                s = sgn(a, w) - sgn(b, w)
                if not -(1 << (w - 1)) <= s < (1 << (w - 1)):
                    raise UB("signed-overflow", "sub")
            if nuw and a < b:
                raise UB("unsigned-overflow", "sub")
            return (a - b) & m
        if o == "mul":
            if nsw:
                s = sgn(a, w) * sgn(b, w)
                if not -(1 << (w - 1)) <= s < (1 << (w - 1)):
                    raise UB("signed-overflow", "mul")
            if nuw and a * b > m:
                raise UB("unsigned-overflow", "mul")
            return (a * b) & m
        if o == "and":
            return a & b
        if o == "or":
            return a | b
        if o == "xor":
            return a ^ b
        if o in ("udiv", "urem"):
            if b == 0:
                raise UB("div-zero")
            return a // b if o == "udiv" else a % b
        if o in ("sdiv", "srem"):
            sa, sb = sgn(a, w), sgn(b, w)
            if sb == 0:
                raise UB("div-zero")
            if sa == -(1 << (w - 1)) and sb == -1:
                raise UB("signed-overflow", o)
            q = abs(sa) // abs(sb)
            if (sa < 0) != (sb < 0):
                q = -q
            return (q if o == "sdiv" else sa - sb * q) & m
        if o == "shl":
            if b >= w:
                raise UB("shift", f"shl {b}")
            r = (a << b) & m
            if nsw and sgn(r, w) >> b != sgn(a, w):
                raise UB("signed-overflow", "shl")
            if nuw and (r >> b) != a:
                raise UB("unsigned-overflow", "shl")
            return r
        if o == "lshr":
            if b >= w:
                raise UB("shift", f"lshr {b}")
            return a >> b
        if o == "ashr":
            if b >= w:
                raise UB("shift", f"ashr {b}")
            return (sgn(a, w) >> b) & m
        raise Unsupported(o)

    @staticmethod
    def icmp(p, w, a, b):
        if p == "eq":
            return int(a == b)
        if p == "ne":
            return int(a != b)
        if p == "ult":
            return int(a < b)
        if p == "ule":
            return int(a <= b)
        if p == "ugt":
            return int(a > b)
        if p == "uge":
            return int(a >= b)
        sa, sb = sgn(a, w), sgn(b, w)
        if p == "slt":
            return int(sa < sb)
        if p == "sle":
            return int(sa <= sb)
        if p == "sgt":
            return int(sa > sb)
        if p == "sge":
            return int(sa >= sb)
        raise Unsupported("icmp " + p)

    # ---- externas ----
    def external(self, name, args):
        v = [a[0] for a in args]
        if name == "printf":
            s = self.fmt(v[0], args[1:])
            self.stdout.append(s)
            return len(s)
        if name == "puts":
            self.stdout.append(self.cstr(v[0]).decode("latin1") + "\n")
            return 1
        if name == "putchar":
            self.stdout.append(chr(v[0] & 255))
            return v[0] & 255
        if name == "strcmp":
            a, b = self.cstr(v[0]), self.cstr(v[1])
            return (a > b) - (a < b) & 0xFFFFFFFF
        if name == "strlen":
            return len(self.cstr(v[0]))
        if name.startswith(("llvm.memcpy", "llvm.memmove")) or name in ("memcpy", "memmove"):
            n = v[2]
            if n:
                self.write(v[0], self.read(v[1], n))
            return v[0] if not name.startswith("llvm.") else None
        if name.startswith("llvm.memset") or name == "memset":
            n = v[2]
            if n:
                self.write(v[0], bytes([v[1] & 255]) * n)
            return v[0] if not name.startswith("llvm.") else None
        if name.startswith(("llvm.lifetime", "llvm.dbg", "llvm.assume", "llvm.donothing")):
            return None
        if name.startswith("llvm.expect"):
            return v[0]
        if name in ("fflush", "setvbuf"):
            return 0
        if name in ("__assert_fail", "__assert"):
            raise UB("assert", name)
        if name == "exit":
            raise ProgramExit(sgn(v[0] & 0xFFFFFFFF, 32))
        if name in ("abort", "llvm.trap"):
            raise UB("abort", name)
        raise Unsupported("funcao externa " + name)

    def fmt(self, fptr, rest):
        f = self.cstr(fptr).decode("latin1")
        out, i, ai = [], 0, 0
        while i < len(f):
            ch = f[i]
            if ch != "%":
                out.append(ch)
                i += 1
                continue
            j = i + 1
            if f[j] == "%":
                out.append("%")
                i = j + 1
                continue
            flags = ""
            while f[j] in "-+ #0":
                flags += f[j]
                j += 1
            width = ""
            while f[j].isdigit():
                width += f[j]
                j += 1
            prec = ""
            if f[j] == ".":
                j += 1
                while f[j].isdigit():
                    prec += f[j]
                    j += 1
                prec = "." + (prec or "0")
            lm = ""
            while f[j] in "hlLzjt":
                lm += f[j]
                j += 1
            cv = f[j]
            j += 1
            val, w = rest[ai]
            ai += 1
            big = "l" in lm or "z" in lm or "j" in lm or "t" in lm
            bits = 64 if big else 32
            spec = "%" + flags + width + prec
            if cv in "di":
                out.append((spec + "d") % sgn(val & mask(bits), bits))
            elif cv == "u":
                out.append((spec + "d") % (val & mask(bits)))
            elif cv in "xXo":
                out.append((spec + cv) % (val & mask(bits)))
            elif cv == "c":
                out.append((spec + "c") % chr(val & 255))
            elif cv == "s":
                out.append((spec + "s") % self.cstr(val).decode("latin1"))
            elif cv == "p":
                out.append("0x%x" % val)
            else:
                raise Unsupported("printf %" + cv)
            i = j
        return "".join(out)

    # ---- API ----
    def snapshot(self):
        """bytes de cada global do programa (exclui literais e simbolos internos)."""
        return {n: bytes(r.data) for n, r in self.m.globals.items()
                if not n.startswith(".") and "." not in n}

    def run_main(self, entry, argv0=b"prog\0"):
        f = self.m.funcs[entry]
        args = []
        if len(f.params) >= 1:
            args.append((1, 32))
        if len(f.params) >= 2:
            s = self.alloc(len(argv0), 1, "argv0")
            self.write(s, argv0)
            arr = self.alloc(16, 8, "argv")
            self.write(arr, s.to_bytes(8, "little") + (0).to_bytes(8, "little"))
            args.append((arr, 64))
        return self.call(entry, args)

    def find_label_func(self, label):
        for n, f in self.m.funcs.items():
            if label in f.blocks:
                return n
        return None


def load(path):
    with open(path, encoding="utf-8", errors="replace") as fh:
        return Module(fh.read())


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("ll")
    ap.add_argument("--entry", default="main")
    ap.add_argument("--label", default="")
    ap.add_argument("--max-steps", type=int, default=50_000_000)
    a = ap.parse_args()
    mod = load(a.ll)
    mc = Machine(mod, a.max_steps)
    if a.label:
        fn = mc.find_label_func(a.label)
        mc.stop = (fn, a.label)
    try:
        r = mc.run_main(a.entry)
        print("retorno:", r)
    except StopAtLabel as e:
        print("parou em", e.func, e.label)
    except UB as e:
        print(e)
    except ProgramExit as e:
        print(e)
    sys.stdout.write("".join(mc.stdout))
    print(f"passos: {mc.steps}")
