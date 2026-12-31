#!/usr/bin/env python3
"""phi_ir.py - validador interno de phi (nivel 3) sobre LLVM IR: INIT concreto + STEP simbolico.

Fluxo (somente leitura sobre o harness; nao importa o mafec):
  1. instrumenta a fonte original: no rotulo, `__phi_g = (int)((phi) != 0);`
     (a phi e compilada no MESMO ponto/escopo, pelo mesmo compilador: sinal e tipos corretos);
  2. clang -O0 -> IR; executa `main_X` concretamente ate a PRIMEIRA chegada ao bloco do rotulo (INIT);
     avalia a phi nesse estado (deve ser verdadeira);
  3. STEP: estado = o do INIT, com o havoc do harness (escalares globais, elementos de arrays comuns,
     params e locais nomeados; ponteiros e arrays volatile ficam fixos); assume phi; executa UMA
     iteracao do laco do rotulo (laços internos desenrolados, chamadas expandidas); obrigacoes:
       - preservacao: ao voltar ao rotulo, phi vale;
       - sem saida: nenhum caminho deixa o laco (retorno ou goto para fora);
       - UB: limites de memoria, nulo, divisao, deslocamento (estouro assinalado so e aviso);
  4. veredito de 3 estados: VALIDA | INVALIDA(+contraexemplo) | NAO_DECIDIDO(+motivo).
     Construcao nao suportada ou limite excedido NUNCA vira VALIDA.
"""
import argparse
import csv
import glob
import itertools
import os
import re
import subprocess
import sys
import tempfile
import threading
import time

import bvx as B
import symx
from irsem import Machine, Module, ProgramExit, StepLimit, StopAtLabel, UB, Unsupported

UB_FALHA = ("oob", "null", "div-zero", "shift", "call", "unreachable")
UB_AVISO = ("signed-overflow", "unsigned-overflow")


# ------------------------------------------------------------- compilacao ----
def sh(cmd, timeout=300):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def instrument(src, label, phi):
    pat = re.compile(r"(?m)^([ \t]*)(" + re.escape(label) + r")[ \t]*:")
    ms = list(pat.finditer(src))
    if len(ms) != 1:
        raise ValueError(f"rotulo {label}: {len(ms)} definicoes (esperava 1)")
    m = ms[0]
    ins = f"{m.group(1)}{label}: __phi_g = (int)(({phi}) != 0);"
    return "static int __phi_g;\n" + src[:m.start()] + ins + src[m.end():]


def compile_ir(src_text, cflags, workdir, cc="clang"):
    c = os.path.join(workdir, "phi_inst.c")
    ll = os.path.join(workdir, "phi_inst.ll")
    with open(c, "w", encoding="utf-8") as fh:
        fh.write(src_text)
    r = sh([cc, "-O0", "-S", "-emit-llvm", "-fno-discard-value-names", "-w", *cflags, "-o", ll, c])
    if r.returncode != 0:
        raise RuntimeError("clang falhou: " + "\n".join(r.stderr.splitlines()[:6]))
    with open(ll, encoding="utf-8", errors="replace") as fh:
        return fh.read()


# ---------------------------------------------------------------- solvers ----
class Z3Solver:
    def __init__(self, timeout_ms=120000, paranoid=True):
        self.tr = B.Z3Translator()
        self.timeout_ms = timeout_ms
        self.paranoid = paranoid
        self.calls = 0

    def solve(self, exprs, timeout=None):
        z3 = self.tr.z3
        s = z3.Solver()
        s.set(timeout=int(timeout or self.timeout_ms))
        for e in exprs:
            s.add(self.tr.holds(e))
        self.calls += 1
        r = s.check()
        if r == z3.sat:
            m = s.model()
            vs = {}
            for e in exprs:
                B.variables(e, vs)
            model = {}
            for n, w in vs.items():
                model[n] = m.eval(self.tr.var(n, w), model_completion=True).as_long()
            if self.paranoid:
                for e in exprs:
                    if B.evaluate(e, model) != 1:
                        raise AssertionError("modelo do z3 nao satisfaz a expressao (erro de traducao)")
            return "sat", model
        if r == z3.unsat:
            return "unsat", None
        return "unknown", str(s.reason_unknown())


class BruteSolver:
    """completo para poucos bits (somente testes no sandbox sem z3)."""

    def __init__(self, max_bits=22):
        self.max_bits = max_bits

    def solve(self, exprs, timeout=None):
        vs = {}
        for e in exprs:
            B.variables(e, vs)
        names = sorted(vs)
        bits = sum(vs[n] for n in names)
        if bits > self.max_bits:
            return "unknown", f"{bits} bits"
        for vals in itertools.product(*[range(1 << vs[n]) for n in names]):
            env = dict(zip(names, vals))
            memo = {}
            if all(B.evaluate(e, env, memo) == 1 for e in exprs):
                return "sat", env
        return "unsat", None


# ----------------------------------------------------------- validacao ----
def find_entry(mod):
    for n in mod.funcs:
        if re.fullmatch(r"main(_\w+)?", n):
            return n
    raise RuntimeError("sem main")


def validate(src_c, label, phi, cflags, solver, unwind=300, structs=True, consts=False,
             ub_falha=UB_FALHA, max_steps=50_000_000, verbose=False, cc="clang", exit_is_return=True):
    t0 = time.time()
    out = {"veredito": "NAO_DECIDIDO", "motivo": "", "init": "", "step": "", "contra": "",
           "blocos": 0, "iter_internas": 0, "nvars": 0, "avisos": ""}
    with open(src_c, encoding="utf-8", errors="replace") as fh:
        src = fh.read()
    try:
        inst = instrument(src, label, phi)
        with tempfile.TemporaryDirectory() as td:
            ll = compile_ir(inst, cflags, td, cc)
        mod = Module(ll)
        entry = find_entry(mod)
        mc = Machine(mod, max_steps)
        fn = mc.find_label_func(label)
        if fn is None:
            out["motivo"] = "rotulo ausente no IR"
            return out
        mc.stop = (fn, label)
        try:
            mc.run_main(entry)
            out["motivo"] = "rotulo nao alcancado na execucao concreta"
            out["init"] = "inalcancavel"
            return out
        except StopAtLabel:
            pass
        except (UB, ProgramExit, StepLimit) as e:
            out["motivo"] = f"INIT concreto: {e}"
            return out
        ss = mc.stop_state
        # --- INIT: phi no estado concreto
        e0 = symx.Engine(mod)
        st0 = e0.load_state(ss)
        v = e0.init_phi(ss["func"], label, st0, ss["prev"])
        if v.op != "c":
            out["motivo"] = "phi nao concreta no INIT"
            return out
        out["init"] = "ok" if v.v != 0 else "FALHA"
        if v.v == 0:
            out["veredito"], out["motivo"] = "INVALIDA", "init: phi falsa na primeira chegada"
            return out
        # --- STEP
        eng = symx.Engine(mod, solver=solver, unwind=unwind)
        eng.exit_is_return = exit_is_return
        st = eng.load_state(ss)
        vol = symx.volatile_objects(mod)
        cells, inv = symx.havoc_plan(mod, eng, ss["func"], vol, structs=structs, consts=consts)
        symx.apply_havoc(eng, st, cells)
        out["nvars"] = len(cells)
        out["inventario"] = inv
        out["cells"] = cells
        out["_ss"], out["_mod"] = ss, mod
        eng.run_iteration(ss["func"], label, st, ss["prev"])
        out["blocos"] = eng.blocks_run
        out["iter_internas"] = eng.stats.get("iter_interna", 0)
        A = B.and_all(eng.assumes)
        cats = {}
        cats["phi"] = B.or_all([B.and_(g, B.eq(x, B.C(x.w, 0))) for g, x in eng.phis])
        cats["saida"] = B.or_all([e.guard for e in eng.exits])
        aberta = B.or_all([e.guard for e in eng.open_exits])
        kinds = sorted({k for k, _, _ in eng.viols})
        for k in kinds:
            cats["ub:" + k] = B.or_all([c for kk, c, _ in eng.viols if kk == k])
        out["_eng"], out["_cats"], out["_A"] = eng, cats, A
        # vacuidade (sanidade: o estado do INIT satisfaz a phi, logo deve ser sat)
        s0, _ = solver.solve([A])
        if s0 == "unsat":
            out["veredito"], out["motivo"] = "INVALIDA", "vacuo: phi insatisfazivel"
            return out
        res = {}
        fail, unk = None, []
        for name in ["phi", "saida"] + ["ub:" + k for k in kinds]:
            e = cats[name]
            if e.op == "c" and e.v == 0:
                res[name] = "ok"
                continue
            stt, mdl = solver.solve([A, e])
            res[name] = {"sat": "VIOLADA", "unsat": "ok", "unknown": "desconhecido"}[stt]
            is_fail = name in ("phi", "saida") or name[3:] in ub_falha
            if stt == "sat":
                if is_fail and fail is None:
                    fail = (name, mdl)
                elif not is_fail:
                    out["avisos"] += f"{name} "
            elif stt == "unknown" and is_fail:
                unk.append(name)
        out["step"] = " ".join(f"{k}={v}" for k, v in res.items())
        out["_fail"] = fail
        if fail:
            out["veredito"] = "INVALIDA"
            out["motivo"] = "step: " + fail[0]
            out["contra"] = fmt_model(fail[1], cells)
        elif unk:
            out["veredito"] = "NAO_DECIDIDO"
            out["motivo"] = "solver desconhecido: " + ",".join(unk)
        elif not (aberta.op == "c" and aberta.v == 0) and solver.solve([A, aberta])[0] != "unsat":
            out["veredito"] = "NAO_DECIDIDO"
            out["motivo"] = "saida: o caminho que deixa o laco continua em laco externo/bloco ja percorrido"
        else:
            out["veredito"] = "VALIDA"
            out["motivo"] = "init ok; step ok"
    except (symx.Undecided, Unsupported, StepLimit) as e:
        out["veredito"], out["motivo"] = "NAO_DECIDIDO", f"{type(e).__name__}: {e}"
    except (ValueError, RuntimeError) as e:
        out["veredito"], out["motivo"] = "NAO_DECIDIDO", f"{type(e).__name__}: {e}"
    out["tempo"] = round(time.time() - t0, 2)
    return out


def fmt_model(model, cells):
    if not model:
        return ""
    names = {c[3] for c in cells}
    parts = [f"{n}={v}" for n, v in sorted(model.items()) if n in names]
    return "; ".join(parts)[:600]


# -------------------------------------------------------------------- CLI ----
INIT_RE = re.compile(r'^(\w+):\s*\{\s*__ESBMC_assert\((.*),\s*"init"\s*\)', re.M)


def read_attempt(d):
    """(c_original, rotulo, phi) de um diretorio de tentativa (.../phi_203_A/claude_t1)."""
    d = d.rstrip("/")
    base = os.path.join(os.path.dirname(d), "base.c")
    with open(os.path.join(d, "base_init.c"), encoding="utf-8", errors="replace") as fh:
        m = INIT_RE.search(fh.read())
    if not m:
        raise ValueError("base_init.c sem 'rotulo: { __ESBMC_assert(phi, \"init\")'")
    return base, m.group(1), m.group(2).strip()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("alvos", nargs="*", help="diretorios de tentativa (phi_N_X/modelo_tK) ou use --c/--label/--phi")
    ap.add_argument("--c", help="fonte C original")
    ap.add_argument("--label")
    ap.add_argument("--phi")
    ap.add_argument("--cflags", default="", help='ex.: --cflags="-I... -I..."')
    ap.add_argument("--solver", choices=["z3", "brute"], default="z3")
    ap.add_argument("--timeout-ms", type=int, default=120000)
    ap.add_argument("--unwind", type=int, default=300)
    ap.add_argument("--saida-laco", action="store_true", help="conta qualquer aresta que deixa o laco como saida (regra antiga)")
    ap.add_argument("--no-structs", action="store_true", help="nao tornar simbolicos campos de struct")
    ap.add_argument("--consts", action="store_true", help="tornar simbolicas as globais 'constant'")
    ap.add_argument("--ub-falha", default=",".join(UB_FALHA))
    ap.add_argument("--show-havoc", action="store_true", help="inventario do havoc (contagens)")
    ap.add_argument("--list-cells", action="store_true", help="lista os nomes das celulas simbolicas")
    ap.add_argument("--csv", help="grava resultados (nao sobrescreve sem --force)")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--json", action="store_true", help="imprime uma linha PHI_IR_JSON {...} por alvo (uso por integra.py)")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()
    cflags = a.cflags.split() if a.cflags else []
    jobs = []
    if a.c:
        jobs.append(("manual", a.c, a.label, a.phi))
    skipped = []
    for t in a.alvos:
        try:
            base, lab, phi = read_attempt(t)
        except (OSError, ValueError) as e:
            skipped.append((t, str(e)[:80]))
            continue
        jobs.append((t, base, lab, phi))
    if skipped:
        print(f"[aviso] {len(skipped)} alvo(s) sem harness INIT legivel (ignorados); ex.: {skipped[0][0]}")
    if not jobs:
        ap.error("nada a fazer")
    if a.csv and os.path.exists(a.csv) and not a.force:
        print(f"{a.csv} ja existe (use --force para sobrescrever)")
        return
    solver = Z3Solver(a.timeout_ms) if a.solver == "z3" else BruteSolver()
    rows = []
    for name, src, lab, phi in jobs:
        try:
            r = validate(src, lab, phi, cflags, solver, unwind=a.unwind, structs=not a.no_structs,
                         consts=a.consts, ub_falha=tuple(a.ub_falha.split(",")), verbose=a.verbose,
                         exit_is_return=not a.saida_laco)
        except Exception as e:  # erro interno: nunca vira veredito de validade
            import traceback
            traceback.print_exc()
            r = {"veredito": "ERRO_INTERNO", "motivo": f"{type(e).__name__}: {e}"[:300], "init": "", "step": "",
                 "contra": "", "blocos": 0, "nvars": 0, "avisos": ""}
        print(f"{r['veredito']:13s} {os.path.relpath(name) if name != 'manual' else name}  label={lab} "
              f"init={r['init']} vars={r['nvars']} blocos={r['blocos']} t={r.get('tempo', '?')}s  {r['motivo']}")
        if r.get("step"):
            print("   step:", r["step"], ("| avisos: " + r["avisos"]) if r["avisos"] else "")
        if r["contra"]:
            print("   contraexemplo:", r["contra"])
        if a.show_havoc and "inventario" in r:
            print("   havoc:", r["inventario"])
        if a.list_cells and "cells" in r:
            print("   celulas:", " ".join(c[3] for c in r["cells"]))
        rows.append([name, lab, phi, r["veredito"], r["motivo"], r["init"], r["step"], r["avisos"],
                     r["nvars"], r["blocos"], r.get("tempo", ""), r["contra"]])
        if a.json:
            import json as _json
            print("PHI_IR_JSON " + _json.dumps({k: r.get(k, "") for k in
                  ("veredito", "motivo", "init", "step", "contra", "avisos", "nvars", "blocos", "tempo")}))
    if a.csv:
        with open(a.csv, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["alvo", "rotulo", "phi", "veredito", "motivo", "init", "step", "avisos",
                        "vars", "blocos", "tempo_s", "contraexemplo"])
            w.writerows(rows)
        print("gravado:", a.csv)
    cnt = {}
    for r in rows:
        cnt[r[3]] = cnt.get(r[3], 0) + 1
    print("resumo:", cnt)


if __name__ == "__main__":
    for mb in (512, 256, 64):
        try:
            threading.stack_size(mb * 1024 * 1024)
            break
        except (ValueError, RuntimeError):
            continue
    t = threading.Thread(target=main)
    t.start()
    t.join()
