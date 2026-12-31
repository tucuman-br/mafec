#!/usr/bin/env python3
"""inv_ir.py - validador interno das obrigacoes de invariante do MAFEC (modo FUNCAO).

Entrada: os programas C sem laco que o loopproof gera (obl_INIT.c, obl_STEP.c, obl_TERM.c), com
__ESBMC_assume / __ESBMC_assert / __VERIFIER_nondet_*. Os MESMOS programas que o ESBMC recebe sao
compilados para LLVM IR (clang -O0), executados simbolicamente (symx, de uma so vez, sem laco) e
decididos pelo z3. Saida por obrigacao: VALIDA | INVALIDA (+ contraexemplo) | NAO_DECIDIDO.

Regra de seguranca (igual ao GV): so INVALIDA pode rejeitar; erro, timeout, construcao fora do
subconjunto ou premissas insatisfazeis => NAO_DECIDIDO. VALIDA nao certifica nada (o ESBMC continua
decidindo). Nao importa o mafec.

Uso avulso: python3 inv_ir.py obl_INIT.c obl_STEP.c obl_TERM.c [--ub-falha ...] [--timeout-ms N]
"""
import argparse
import json
import os
import re
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import bvx as B                      # noqa: E402
import symx                          # noqa: E402
from irsem import Module, Unsupported  # noqa: E402
from phi_ir import compile_ir        # noqa: E402

IN_PREFIX = "mafec_in_"
# UB que reprova uma obrigacao (o STEP exige "o corpo nao tem UB"); unsigned-overflow nao e UB em C.
UB_FALHA = ("oob", "null", "div-zero", "shift", "call", "unreachable", "signed-overflow")

NONDET = {"char": ("char", True), "uchar": ("unsigned char", False), "short": ("short", True),
          "ushort": ("unsigned short", False), "int": ("int", True), "uint": ("unsigned int", False),
          "long": ("long", True), "ulong": ("unsigned long", False)}

_RE_ASSERT = re.compile(r'^(\s*)__ESBMC_assert\((.*),\s*"([A-Za-z0-9_]+)"\)\s*;\s*$')
_RE_ASSUME = re.compile(r'^(\s*)__ESBMC_assume\((.*)\)\s*;\s*$')
_RE_ND = re.compile(r'(\b[A-Za-z_]\w*)(\s*=\s*(?:\([^()]*\))?\s*)__VERIFIER_nondet_(\w+)\(\)')


class Fora(Exception):
    """construcao fora do subconjunto tratado => NAO_DECIDIDO"""


def prepara(src):
    """reescreve os primitivos do ESBMC em chamadas com nome proprio (sem ler strings no IR).
    -> (c_novo, ids {n: mensagem}, nds {nome_da_funcao: (variavel, tipo_c, com_sinal)})"""
    ids, nds, out, protos = {}, {}, [], []
    for ln in src.splitlines():
        if re.match(r"\s*extern\s+.*(__ESBMC_|__VERIFIER_nondet_)", ln):
            continue                      # declaracoes originais dos primitivos: substituidas pelas proprias
        m = _RE_ASSERT.match(ln)
        if m:
            ids[len(ids)] = m.group(3)
            out.append(f"{m.group(1)}__ob_assert(({m.group(2)}), {len(ids) - 1});")
            continue
        m = _RE_ASSUME.match(ln)
        if m:
            out.append(f"{m.group(1)}__ob_assume(({m.group(2)}));")
            continue

        def nd(mm):
            var, sep, kind = mm.group(1), mm.group(2), mm.group(3)
            if kind not in NONDET:
                raise Fora("nondet nao suportado: " + kind)
            ty, sg = NONDET[kind]
            fn = f"__ob_nd_{len(nds)}"
            nds[fn] = (var, ty, sg)
            protos.append(f"extern {ty} {fn}(void);")
            return f"{var}{sep}{fn}()"
        ln2 = _RE_ND.sub(nd, ln)
        if "__VERIFIER_nondet_" in ln2 or "__ESBMC_" in ln2:
            raise Fora("uso de primitivo fora do padrao: " + ln.strip()[:80])
        out.append(ln2)
    pre = ["extern void __ob_assert(_Bool, int);", "extern void __ob_assume(_Bool);"] + protos
    return "\n".join(pre + out) + "\n", ids, nds


class ObEngine(symx.Engine):
    def __init__(self, mod, ids, nds, **kw):
        super().__init__(mod, **kw)
        self.ids, self.nds = ids, nds
        self.sp = 0x10000
        self.asserts = []                 # (mensagem, condicao de violacao)
        self.fresh = {}                   # nome da variavel simbolica -> (nome legivel, largura, com_sinal)

    def do_call(self, fr, st, ins):
        _, d, callee, args, rw = ins
        nm = callee[1] if callee[0] == "g" else None
        if nm in self.nds:
            var, ty, sg = self.nds[nm]
            w = rw or 32
            v = B.V(nm, w)
            self.fresh[nm] = (var[len(IN_PREFIX):] if var.startswith(IN_PREFIX) else var, w, sg)
            if d is not None:
                st.env[d] = v
            return
        if nm in ("__ob_assume", "__ob_assert"):
            c, w = self.val(st, args[0][0], args[0][1]), args[0][1]
            if w != 1:
                c = B.ne(c, B.C(w, 0))
            if nm == "__ob_assume":
                self.assumes.append(B.or_(B.not_(st.guard), c))
            else:
                k = self.val(st, args[1][0], args[1][1])
                if k.op != "c":
                    raise symx.Undecided("id de assert simbolico")
                self.asserts.append((self.ids[k.v], B.and_(st.guard, B.not_(c))))
            return
        return super().do_call(fr, st, ins)


def _sg(v, w):
    return v - (1 << w) if v >> (w - 1) else v


def contra_de(model, fresh):
    """{variavel legivel: valor com sinal}; havoc repetido da mesma variavel => ultimo valor."""
    out = {}
    for nm in sorted(fresh, key=lambda s: int(s.rsplit("_", 1)[1])):
        if nm in model:
            nome, w, sg = fresh[nm]
            out[nome] = _sg(model[nm], w) if sg else model[nm]
    return out


def valida_obrigacao(src, solver, cflags=(), ub_falha=UB_FALHA, cc="clang", verbose=False):
    t0 = time.time()
    out = {"veredito": "NAO_DECIDIDO", "motivo": "", "contra": {}, "falhas": [], "avisos": [], "tempo": 0}
    try:
        c2, ids, nds = prepara(src)
        with tempfile.TemporaryDirectory() as td:
            ll = compile_ir(c2, list(cflags), td, cc)
        mod = Module(ll)
        if "main" not in mod.funcs:
            raise Fora("sem main")
        eng = ObEngine(mod, ids, nds, solver=solver)
        eng.run_func(mod.funcs["main"], [], symx.St(), 0)
        A = B.and_all(eng.assumes)
        s0, _ = solver.solve([A])
        if s0 == "unsat":
            out["motivo"] = "premissas insatisfazeis (vacuo): nao ha o que validar"
            out["avisos"].append("vacuo")
        elif s0 == "unknown":
            out["motivo"] = "solver desconhecido nas premissas"
        else:
            cats = {}
            for k, c, _ in eng.viols:                     # UB primeiro: e a causa; o assert falho e consequencia
                cats.setdefault("ub:" + k, []).append(c)
            for msg, c in eng.asserts:
                cats.setdefault("assert:" + msg, []).append(c)
            res, falha, unk = {}, None, []
            for nome, cs in cats.items():
                e = B.or_all(cs)
                if e.op == "c" and e.v == 0:
                    res[nome] = "ok"
                    continue
                stt, mdl = solver.solve([A, e])
                res[nome] = {"sat": "VIOLADA", "unsat": "ok", "unknown": "desconhecido"}[stt]
                reprova = nome.startswith("assert:") or nome[3:] in ub_falha
                if stt == "sat":
                    if reprova:
                        out["falhas"].append(nome)
                        if falha is None:
                            falha = (nome, mdl)
                    else:
                        out["avisos"].append(nome)
                elif stt == "unknown" and reprova:
                    unk.append(nome)
            out["detalhe"] = res
            if falha:
                out["veredito"] = "INVALIDA"
                out["motivo"] = falha[0]
                out["contra"] = contra_de(falha[1], eng.fresh)
            elif unk:
                out["motivo"] = "solver desconhecido: " + ",".join(unk)
            else:
                out["veredito"], out["motivo"] = "VALIDA", "sem violacao"
    except (symx.Undecided, Unsupported, Fora) as e:
        out["motivo"] = f"{type(e).__name__}: {e}"
    except (ValueError, RuntimeError, KeyError) as e:
        out["motivo"] = f"{type(e).__name__}: {e}"
    out["tempo"] = round(time.time() - t0, 2)
    return out


def valida_tres(fontes, solver, **kw):
    """fontes: {'INIT': c, 'STEP': c, 'TERM': c} -> {nome: resultado} + 'geral'.
    geral: INVALIDA se alguma for INVALIDA; VALIDA se todas VALIDA; senao NAO_DECIDIDO."""
    r = {n: valida_obrigacao(s, solver, **kw) for n, s in fontes.items()}
    vs = {x["veredito"] for x in r.values()}
    geral = "INVALIDA" if "INVALIDA" in vs else "VALIDA" if vs == {"VALIDA"} else "NAO_DECIDIDO"
    r["geral"] = geral
    return r


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("arquivos", nargs="+", help="obl_INIT.c obl_STEP.c obl_TERM.c (o nome do arquivo define a obrigacao)")
    ap.add_argument("--timeout-ms", type=int, default=120000)
    ap.add_argument("--ub-falha", default=",".join(UB_FALHA))
    ap.add_argument("--solver", default="z3", choices=["z3", "brute"])
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    import phi_ir
    solver = phi_ir.Z3Solver(timeout_ms=a.timeout_ms) if a.solver == "z3" else phi_ir.BruteSolver()
    fontes = {}
    for p in a.arquivos:
        n = re.search(r"obl_([A-Z]+)", os.path.basename(p))
        fontes[n.group(1) if n else os.path.basename(p)] = open(p, encoding="utf-8").read()
    r = valida_tres(fontes, solver, ub_falha=tuple(x for x in a.ub_falha.split(",") if x))
    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=1))
    else:
        for n, x in r.items():
            if n == "geral":
                continue
            print(f"{n}: {x['veredito']} ({x['motivo']}) {x['contra'] or ''} [{x['tempo']}s]")
        print("geral:", r["geral"])


if __name__ == "__main__":
    main()
