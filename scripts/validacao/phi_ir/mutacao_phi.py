#!/usr/bin/env python3
"""mutacao_phi.py - teste de mutacao da phi: validador interno (phi_ir) x ESBMC, nos mesmos mutantes.

Para cada tentativa certificada (alvos = diretorios .../phi_N_X/claude_tK), gera mutantes da phi
(descarta conjunto, inverte relacao, troca constante por +-1, phi=1, phi=0), reescreve os harness
base_init.c/base_step.c com a phi mutada (substituicao textual da phi exata) e compara:
  validador: VALIDA | INVALIDA | NAO_DECIDIDO
  ESBMC    : ACEITA (init e step SUCCESSFUL, z3) | REJEITA (alguma FAILED) | INCERTO (timeout/UNKNOWN) | SEM_ESBMC
Classes: CONCORDA | FALSO_VALIDA (validador aceita, ESBMC rejeita) | FALSO_INVALIDA (validador rejeita,
ESBMC aceita) | SEM_VEREDITO. So le os dados originais; escreve em --saida (nova). Nao importa o mafec.
"""
import argparse, csv, os, random, re, shlex, shutil, subprocess, sys, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import bvx as B
import phi_ir

FLAGS = ["--no-bounds-check", "--no-pointer-check", "--no-div-by-zero-check",
         "--overflow-check", "--ub-shift-check", "-D__EQB_VERIF__"]
REL = re.compile(r"(?<![<>=!\-])(<=|>=|==|!=|<|>)(?![<>=])")
FLIP = {"<=": "<", "<": "<=", ">=": ">", ">": ">=", "==": "!=", "!=": "=="}
NUM = re.compile(r"(?<![\w.])(\d+)([uUlL]*)(?![\w.])")


def strip_outer(s):
    s = s.strip()
    while s.startswith("(") and s.endswith(")"):
        d = 0
        for i, ch in enumerate(s):
            d += ch == "("
            d -= ch == ")"
            if d == 0 and i < len(s) - 1:
                return s
        s = s[1:-1].strip()
    return s


def split_top(s, op):
    out, d, cur, i = [], 0, "", 0
    while i < len(s):
        if s[i] in "([{":
            d += 1
        elif s[i] in ")]}":
            d -= 1
        if d == 0 and s.startswith(op, i):
            out.append(cur.strip())
            cur, i = "", i + len(op)
            continue
        cur += s[i]
        i += 1
    out.append(cur.strip())
    return out


def mutantes(phi):
    """[(operador, texto)] deterministico; phi sem parenteses externos."""
    p = strip_outer(phi)
    out = []
    conj = split_top(p, "&&")
    if len(conj) > 1:
        for i in range(len(conj)):
            out.append((f"drop_conj{i}", " && ".join(conj[:i] + conj[i + 1:])))
    disj = split_top(p, "||")
    if len(disj) > 1:
        for i in range(len(disj)):
            out.append((f"drop_disj{i}", " || ".join(disj[:i] + disj[i + 1:])))
    for k, m in enumerate(REL.finditer(p)):
        out.append((f"rel{k}", p[:m.start()] + FLIP[m.group(1)] + p[m.end():]))
    for k, m in enumerate(NUM.finditer(p)):
        v = int(m.group(1))
        for d in (1, -1):
            if v + d >= 0:
                out.append((f"const{k}{'+' if d > 0 else '-'}", p[:m.start(1)] + str(v + d) + p[m.end(1):]))
    out += [("true", "1"), ("false", "0")]
    seen, res = {p}, []
    for op, t in out:
        if t and t not in seen:
            seen.add(t)
            res.append((op, t))
    return res


def amostra(muts, n, rnd):
    fixos = [m for m in muts if m[0].startswith("drop") or m[0] in ("true", "false")]
    resto = [m for m in muts if m not in fixos]
    rnd.shuffle(resto)
    esc = fixos[:max(1, n // 2)] + resto
    return esc[:n]


def esbmc(arq, unwind, inc, timeout, solver="z3"):
    exe = shutil.which("esbmc")
    if not exe:
        return "SEM_ESBMC"
    cmd = [exe, arq, "--unwind", str(unwind), *FLAGS, *inc, "--bitwuzla" if solver == "bitwuzla" else "--z3"]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return "TIMEOUT"
    o = p.stdout + p.stderr
    if "VERIFICATION SUCCESSFUL" in o:
        return "SUCCESSFUL"
    if "VERIFICATION FAILED" in o:
        mm = re.findall(r"^\s*(alcancavel|init|step|vacuo|saida: fn retornou)\s*$", o, re.M)
        return "FAILED[%s]" % (mm[0] if mm else "?")
    return "UNKNOWN"


def reescreve(attempt, phi_txt, novo, outdir, modos=("init", "step")):
    """base_<modo>.c com a phi trocada; devolve {modo: caminho} ou levanta ValueError."""
    res = {}
    for modo in modos:
        txt = open(os.path.join(attempt, f"base_{modo}.c"), encoding="utf-8", errors="replace").read()
        n = txt.count(phi_txt)
        if n < (1 if modo in ("init", "gate") else 2):
            raise ValueError(f"phi aparece {n}x em base_{modo}.c")
        p = os.path.join(outdir, f"{modo}.c")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(txt.replace(phi_txt, novo))
        res[modo] = p
    return res


def classe(val, esb):
    if val == "NAO_DECIDIDO" or esb in ("INCERTO", "SEM_ESBMC"):
        return "SEM_VEREDITO"
    if val == "VALIDA":
        return "CONCORDA" if esb == "ACEITA" else "FALSO_VALIDA"
    return "CONCORDA" if esb == "REJEITA" else "FALSO_INVALIDA"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("alvos", nargs="+", help="diretorios de tentativa (.../phi_N_X/claude_tK)")
    ap.add_argument("--saida", required=True, help="CSV de resultados (novo; --resume continua um existente)")
    ap.add_argument("--work", default=None, help="pasta de trabalho dos harness mutados (default: <saida>.d)")
    ap.add_argument("--cflags", default="")
    ap.add_argument("--unwind", type=int, default=50, help="--unwind do ESBMC (o da tabela de phi, default 50)")
    ap.add_argument("--timeout", type=int, default=300, help="timeout por chamada do ESBMC (s)")
    ap.add_argument("--max-mut", type=int, default=6, help="mutantes por tentativa")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--dry", action="store_true", help="so lista os mutantes")
    ap.add_argument("--solver", default="z3", choices=["z3", "brute"], help="brute: so para testes sem z3")
    ap.add_argument("--timeout-ms", type=int, default=60000, help="timeout do z3 do validador")
    a = ap.parse_args()
    cflags = shlex.split(a.cflags)
    work = a.work or a.saida + ".d"
    feito = set()
    if os.path.exists(a.saida):
        if not a.resume and not a.dry:
            sys.exit(f"{a.saida} ja existe (use --resume para continuar, ou outro nome)")
        if a.resume:
            with open(a.saida, encoding="utf-8") as fh:
                feito = {(r["alvo"], r["mutante"]) for r in csv.DictReader(fh)}
    campos = ["alvo", "mutante", "operador", "phi_original", "phi_mutante", "validador", "validador_motivo",
              "esbmc_init", "esbmc_step", "esbmc", "classe", "t_validador_s", "t_esbmc_s"]
    solver = None if a.dry else (phi_ir.Z3Solver(a.timeout_ms) if a.solver == "z3" else phi_ir.BruteSolver(24))
    rnd = random.Random(a.seed)
    novo = not (a.resume and os.path.exists(a.saida))
    fh = None if a.dry else open(a.saida, "a" if a.resume else "w", newline="", encoding="utf-8")
    wr = csv.DictWriter(fh, campos) if fh else None
    if wr and novo:
        wr.writeheader()
    cont = {}
    for alvo in a.alvos:
        alvo = alvo.rstrip("/")
        try:
            base, lab, phi_txt = phi_ir.read_attempt(alvo)
        except (OSError, ValueError) as e:
            print(f"[aviso] {alvo}: {e}")
            continue
        muts = amostra(mutantes(phi_txt), a.max_mut, rnd)
        for k, (op, t) in enumerate(muts):
            mid = f"m{k}_{op}"
            if (alvo, mid) in feito:
                continue
            novo_txt = "(" + t + ")"
            if a.dry:
                print(f"{os.path.basename(os.path.dirname(alvo))}/{os.path.basename(alvo)} {mid}: {strip_outer(phi_txt)}  ==>  {t}")
                continue
            wd = os.path.join(work, os.path.basename(os.path.dirname(alvo)), os.path.basename(alvo), mid)
            os.makedirs(wd, exist_ok=True)
            t0 = time.time()
            B.reset(); B._init_consts()
            try:
                r = phi_ir.validate(base, lab, novo_txt, cflags, solver)
                val, mot = r["veredito"], r["motivo"]
            except Exception as e:
                val, mot = "ERRO_INTERNO", f"{type(e).__name__}: {e}"[:200]
            tv = time.time() - t0
            t1 = time.time()
            ei = es = ""
            try:
                arqs = reescreve(alvo, phi_txt, novo_txt, wd)
                ei = esbmc(arqs["init"], a.unwind, cflags, a.timeout)
                if ei == "SUCCESSFUL":
                    es = esbmc(arqs["step"], a.unwind, cflags, a.timeout)
                if ei == "SEM_ESBMC":
                    esb = "SEM_ESBMC"
                elif ei.startswith("FAILED") or es.startswith("FAILED"):
                    esb = "REJEITA"
                elif ei == "SUCCESSFUL" and es == "SUCCESSFUL":
                    esb = "ACEITA"
                else:
                    esb = "INCERTO"
            except ValueError as e:
                esb, ei = "INCERTO", f"harness: {e}"
            cl = classe(val, esb)
            cont[cl] = cont.get(cl, 0) + 1
            wr.writerow(dict(alvo=alvo, mutante=mid, operador=op, phi_original=strip_outer(phi_txt), phi_mutante=t,
                             validador=val, validador_motivo=mot, esbmc_init=ei, esbmc_step=es, esbmc=esb,
                             classe=cl, t_validador_s=round(tv, 2), t_esbmc_s=round(time.time() - t1, 1)))
            fh.flush()
            print(f"{cl:14s} {os.path.basename(os.path.dirname(alvo))}/{os.path.basename(alvo)} {mid}: "
                  f"validador={val} esbmc={esb} ({t[:60]})")
    if fh:
        fh.close()
        print("resumo:", cont)


if __name__ == "__main__":
    threading.stack_size(512 * 1024 * 1024)
    th = threading.Thread(target=main)
    th.start()
    th.join()
