#!/usr/bin/env python3
"""survey_ir.py - levantamento (SOMENTE LEITURA) do LLVM IR de programas C.

Objetivo: dizer se o conjunto de instrucoes do IR dos programas/harness e pequeno
o bastante para um validador simbolico proprio (z3py) ser tratavel.

Nao importa o mafec. Nao le .env nem credenciais. Nao altera nenhum arquivo de entrada.
Escreve um CSV novo (recusa sobrescrever um existente, salvo --force).

Uso:
  python3 survey_ir.py ARQ.c [ARQ.c ...] [--out survey_ir.csv] [--cflags "..."] [--per-func]
"""
import argparse, collections, csv, glob, os, re, subprocess, sys, tempfile

# Instrucoes que um interpretador simbolico simples cobriria sem esforco especial.
SUPORTADAS = {
    "add", "sub", "mul", "udiv", "sdiv", "urem", "srem", "shl", "lshr", "ashr",
    "and", "or", "xor", "icmp", "select", "zext", "sext", "trunc", "freeze",
    "load", "store", "alloca", "getelementptr", "br", "ret", "phi", "switch",
    "unreachable", "call",
}
FLOAT = {"fadd", "fsub", "fmul", "fdiv", "frem", "fneg", "fcmp", "fptrunc", "fpext",
         "fptosi", "fptoui", "sitofp", "uitofp"}
OUTRAS_RARAS = {"ptrtoint", "inttoptr", "bitcast", "addrspacecast", "extractvalue",
                "insertvalue", "extractelement", "insertelement", "shufflevector",
                "atomicrmw", "cmpxchg", "fence", "invoke", "landingpad", "va_arg", "indirectbr"}

RE_DEFINE = re.compile(r"^define\b.*@([\w.\-$]+)\(")
RE_LABEL = re.compile(r"^[\w.\-$]+:")
RE_INSTR = re.compile(r"^\s*(?:%[\w.\-$\"]+\s*=\s*)?(?:(?:tail|musttail|notail)\s+)?([a-z_]+[0-9]*)\b(.*)$")
RE_CALLEE = re.compile(r"@([\w.\-$]+)\(")
RE_MAIN = re.compile(r"^main(_\w+)?$")          # main, main_A, main_B...
RE_INIT_LABEL = re.compile(r'^(\w+):\s*\{\s*__ESBMC_assert\(.*,\s*"init"\s*\)')
RE_LOOPHDR = re.compile(r"for function '([^']+)'")
RE_LOOPDEPTH = re.compile(r"Loop at depth (\d+)")
LIMITE_RAZOAVEL = 100000   # acima disso (ex.: INT_MAX) o laco conta como sem limite
RE_SCEV_FUNC = re.compile(r"Determining loop execution counts for: @([\w.\-$]+)")
RE_SCEV_BTC = re.compile(r"Loop %([\w.\-$]+): (?:<multiple exits> )?backedge-taken count is (.+)$")
RE_SCEV_MAX = re.compile(r"Loop %([\w.\-$]+): (?:<multiple exits> )?constant max backedge-taken count is (?:i\d+ )?(\d+)")
RE_SCEV_UNP = re.compile(r"Loop %([\w.\-$]+): (?:<multiple exits> )?Unpredictable backedge-taken count")


PRELUDIO = ("void __ESBMC_assert(_Bool, const char *);\n"
            "void __ESBMC_assume(_Bool);\n")


def compila(c_file, cflags, tmpdir):
    """Tenta (1) sem flags extras (harness que declara as proprias primitivas),
    (2) macros que anulam __ESBMC_assert/assume, (3) preludio com prototipos."""
    ll = os.path.join(tmpdir, os.path.basename(c_file) + ".ll")
    base = ["clang", "-O0", "-S", "-emit-llvm", "-fno-discard-value-names", "-w",
            "-Xclang", "-disable-O0-optnone"]
    tentativas = [
        [],  # harness autocontido: ele proprio declara __ESBMC_assert/assume (caso real)
        ["-D__ESBMC_assert(c,m)=((void)(c))", "-D__ESBMC_assume(c)=((void)(c))"],
        ["-include", os.path.join(tmpdir, "prelude.h")],
    ]
    with open(os.path.join(tmpdir, "prelude.h"), "w") as f:
        f.write(PRELUDIO)
    erro = []
    for extra in tentativas:
        r = subprocess.run(base + extra + cflags + ["-o", ll, c_file], capture_output=True, text=True)
        if r.returncode == 0:
            return ll, []
        ls = r.stderr.strip().splitlines()
        erro = [l for l in ls if "error" in l][:4] or ls[:3]
    return None, erro


def laços(ll):
    r = subprocess.run(["opt", "-passes=print<loops>", "-disable-output", ll],
                       capture_output=True, text=True)
    out = r.stderr + r.stdout
    por_func = collections.defaultdict(lambda: [0, 0])  # n_lacos, prof_max
    func = None
    for ln in out.splitlines():
        m = RE_LOOPHDR.search(ln)
        if m:
            func = m.group(1)
            continue
        m = RE_LOOPDEPTH.search(ln)
        if m and func:
            d = int(m.group(1))
            por_func[func][0] += 1
            por_func[func][1] = max(por_func[func][1], d)
    return por_func


def limites(ll):
    """Limite de iteracoes por laco via SCEV (mem2reg so neste levantamento).
    Devolve {funcao: {cabecalho: limite_max_int | None}}."""
    r = subprocess.run(["opt", "-passes=mem2reg,print<scalar-evolution>", "-disable-output", ll],
                       capture_output=True, text=True)
    por, f = collections.defaultdict(dict), None
    for ln in (r.stderr + r.stdout).splitlines():
        m = RE_SCEV_FUNC.search(ln)
        if m:
            f = m.group(1)
            continue
        if not f:
            continue
        m = RE_SCEV_MAX.search(ln)
        if m:
            v = int(m.group(2))
            por[f][m.group(1)] = v if v <= LIMITE_RAZOAVEL else None
            continue
        m = RE_SCEV_BTC.search(ln)
        if m:
            mm = re.match(r"(?:i\d+ )?(\d+)$", m.group(2).strip())
            if mm:
                v = int(mm.group(1))
                por[f][m.group(1)] = v if v <= LIMITE_RAZOAVEL else None
            else:
                por[f].setdefault(m.group(1), None)
            continue
        m = RE_SCEV_UNP.search(ln)
        if m:
            por[f].setdefault(m.group(1), None)
    return por


def le_funcoes(ll):
    """Devolve {func: {'ops': Counter, 'volatile': n, 'chamadas': Counter}} e o conjunto de definidas."""
    funcs, atual = {}, None
    with open(ll, encoding="utf-8", errors="replace") as f:
        for ln in f:
            if ln.startswith("define"):
                m = RE_DEFINE.match(ln)
                atual = m.group(1) if m else None
                if atual:
                    funcs[atual] = {"ops": collections.Counter(), "volatile": 0,
                                    "chamadas": collections.Counter(),
                                    "labels": set(), "br_cond": 0}
                continue
            if ln.startswith("}"):
                atual = None
                continue
            if atual is None or not ln.strip() or ln.lstrip().startswith((";", "!")):
                continue
            if RE_LABEL.match(ln):
                funcs[atual]["labels"].add(ln.split(":")[0])
                continue
            m = RE_INSTR.match(ln)
            if not m:
                continue
            op, resto = m.group(1), m.group(2)
            if re.fullmatch(r"i\d+", op):   # linhas de casos de um switch
                continue
            funcs[atual]["ops"][op] += 1
            if op in ("load", "store") and resto.lstrip().startswith("volatile"):
                funcs[atual]["volatile"] += 1
            if op == "br" and resto.lstrip().startswith("i1"):
                funcs[atual]["br_cond"] += 1
            if op == "call":
                c = RE_CALLEE.search(resto)
                if c:
                    funcs[atual]["chamadas"][c.group(1)] += 1
    return funcs


def fecho(funcs, raizes):
    vistos, pilha = set(), list(raizes)
    while pilha:
        f = pilha.pop()
        if f in vistos or f not in funcs:
            continue
        vistos.add(f)
        pilha.extend(funcs[f]["chamadas"].keys())
    return vistos


def auto_label(c_file):
    """Le o rotulo do laco no base_init.c de uma tentativa irma (somente leitura)."""
    d = os.path.dirname(os.path.abspath(c_file))
    for init in sorted(glob.glob(os.path.join(d, "*_t*", "base_init.c"))):
        with open(init, encoding="utf-8", errors="replace") as f:
            for ln in f:
                m = RE_INIT_LABEL.match(ln)
                if m:
                    return m.group(1)
    return None


def tem_recursao(funcs, alcance):
    cor = {}
    def dfs(f):
        cor[f] = 1
        for g in funcs[f]["chamadas"]:
            if g in alcance:
                if cor.get(g) == 1 or (g not in cor and dfs(g)):
                    return True
        cor[f] = 2
        return False
    return any(f not in cor and dfs(f) for f in alcance)


def classifica(op):
    if op in SUPORTADAS:
        return "ok"
    if op in FLOAT:
        return "float"
    if op in OUTRAS_RARAS:
        return "rara"
    return "outra"


def analisa(c_file, cflags, per_func, label=None, trip=False):
    with tempfile.TemporaryDirectory() as td:
        ll, erro = compila(c_file, cflags, td)
        if ll is None:
            return [{"arquivo": c_file, "status": "ERRO_COMPILA", "detalhe": " | ".join(erro)}]
        funcs = le_funcoes(ll)
        lc = laços(ll)
        # raizes: funcoes (exceto main) que contem laco
        raizes = [f for f in lc if f in funcs and not RE_MAIN.match(f)]
        achou_label = ""
        if label:
            donos = [f for f in funcs if label in funcs[f]["labels"]]
            if donos:
                raizes, achou_label = donos, ";".join(donos)
        alcance = fecho(funcs, raizes)
        ops, vol = collections.Counter(), 0
        ext = collections.Counter()
        for f in alcance:
            ops.update(funcs[f]["ops"])
            vol += funcs[f]["volatile"]
            for c, n in funcs[f]["chamadas"].items():
                if c not in funcs:
                    ext[c] += n
        com_lim = sem_lim = lim_max = 0
        cab = ""
        if trip:
            tr = limites(ll)
            for f in alcance:
                for h, mx in tr.get(f, {}).items():
                    if label and h == label:
                        cab = "SIM"
                        continue
                    if mx is None:
                        sem_lim += 1
                    else:
                        com_lim += 1
                        lim_max = max(lim_max, mx)
            if label and not cab:
                cab = "NAO"
        nao_ok = {op: n for op, n in ops.items() if classifica(op) != "ok"}
        intr = {c: n for c, n in ext.items() if c.startswith("llvm.")}
        nondet = sum(n for c, n in ext.items() if c.startswith("nondet"))
        prim = ("llvm.", "nondet", "__ESBMC_", "__VERIFIER_", "reach_error")
        outras_ext = {c: n for c, n in ext.items() if not c.startswith(prim)}
        linha = {
            "arquivo": c_file, "status": "OK",
            "label": label or "", "funcao_phi": achou_label,
            "label_e_cabecalho": cab, "lacos_com_limite": com_lim if trip else "",
            "lacos_sem_limite": sem_lim if trip else "", "limite_max": lim_max if trip else "",
            "instr_total": sum(ops.values()),
            "br_cond": sum(funcs[f]["br_cond"] for f in alcance),
            "recursao": "SIM" if tem_recursao(funcs, alcance) else "NAO",
            "funcs_definidas": len(funcs),
            "funcs_com_laco(sem main)": len(raizes),
            "funcs_no_alcance": len(alcance),
            "lacos_no_alcance": sum(lc[f][0] for f in alcance if f in lc),
            "prof_max_laco": max([lc[f][1] for f in alcance if f in lc] or [0]),
            "load": ops["load"], "store": ops["store"], "volatile": vol,
            "gep": ops["getelementptr"], "call": ops["call"],
            "switch": ops["switch"], "select": ops["select"],
            "chamadas_nondet": nondet,
            "intrinsecas": ";".join(f"{c}:{n}" for c, n in sorted(intr.items())),
            "externas_outras": ";".join(f"{c}:{n}" for c, n in sorted(outras_ext.items())),
            "nao_suportadas": ";".join(f"{o}:{n}({classifica(o)})" for o, n in sorted(nao_ok.items())),
            "so_suportadas": "SIM" if not nao_ok else "NAO",
            "detalhe": "",
        }
        linhas = [linha]
        if per_func:
            for f in sorted(raizes):
                linhas.append({"arquivo": c_file, "status": "FUNC", "detalhe": f,
                               "lacos_no_alcance": lc[f][0], "prof_max_laco": lc[f][1],
                               "call": funcs[f]["ops"]["call"], "load": funcs[f]["ops"]["load"],
                               "store": funcs[f]["ops"]["store"], "volatile": funcs[f]["volatile"]})
        return linhas


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("arquivos", nargs="+")
    ap.add_argument("--out", default="survey_ir.csv")
    ap.add_argument("--cflags", default="", help="flags extras do clang, entre aspas")
    ap.add_argument("--per-func", action="store_true")
    ap.add_argument("--trip", action="store_true",
                    help="estima o limite de iteracoes dos lacos internos (SCEV, com mem2reg so aqui)")
    ap.add_argument("--label", default="", help="rotulo do laco (restringe a funcao que o contem)")
    ap.add_argument("--auto-label", action="store_true",
                    help="le o rotulo de <dir>/*_t*/base_init.c (linha 'lbl_N: { __ESBMC_assert(..,\"init\")')")
    ap.add_argument("--force", action="store_true", help="permite sobrescrever o CSV de saida")
    a = ap.parse_args()
    if os.path.exists(a.out) and not a.force:
        sys.exit(f"{a.out} ja existe; escolha outro --out (nao sobrescrevo dados).")
    cflags = a.cflags.split() if a.cflags else []
    todas = []
    for c in a.arquivos:
        lab = a.label or (auto_label(c) if a.auto_label else None)
        todas.extend(analisa(c, cflags, a.per_func, lab, a.trip))
    campos = ["arquivo", "status", "detalhe", "label", "funcao_phi", "instr_total", "br_cond",
              "recursao", "label_e_cabecalho", "lacos_com_limite", "lacos_sem_limite", "limite_max",
              "funcs_definidas", "funcs_com_laco(sem main)",
              "funcs_no_alcance", "lacos_no_alcance", "prof_max_laco", "load", "store",
              "volatile", "gep", "call", "switch", "select", "chamadas_nondet",
              "intrinsecas", "externas_outras", "nao_suportadas", "so_suportadas"]
    with open(a.out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=campos, extrasaction="ignore")
        w.writeheader()
        w.writerows(todas)
    principais = [l for l in todas if l["status"] in ("OK", "ERRO_COMPILA")]
    ok = [l for l in principais if l["status"] == "OK"]
    print(f"arquivos: {len(principais)}  compilaram: {len(ok)}  erro de compilacao: {len(principais) - len(ok)}")
    print(f"so instrucoes suportadas: {sum(1 for l in ok if l['so_suportadas'] == 'SIM')} de {len(ok)}")
    agg = collections.Counter()
    for l in ok:
        for item in l["nao_suportadas"].split(";"):
            if item:
                agg[item.split(":")[0]] += 1
    if agg:
        print("instrucoes nao suportadas (arquivos que as usam):", dict(agg.most_common()))
    if a.label or a.auto_label:
        achou = [l for l in ok if l.get("funcao_phi")]
        print(f"rotulo localizado no IR: {len(achou)} de {len(ok)}")
    if ok:
        it = sorted(l["instr_total"] for l in ok)
        print(f"instrucoes no alcance: mediana {it[len(it)//2]}, maximo {it[-1]}")
        print("com recursao:", sum(1 for l in ok if l["recursao"] == "SIM"))
    if a.trip:
        print("rotulo e cabecalho de laco no IR:", sum(1 for l in ok if l["label_e_cabecalho"] == "SIM"))
        print("com algum laco interno SEM limite constante:", sum(1 for l in ok if l["lacos_sem_limite"] not in ("", 0)))
        print("maior limite de iteracoes encontrado:", max([l["limite_max"] or 0 for l in ok] or [0]))
    print("com laco interno (prof>=2):", sum(1 for l in ok if l["prof_max_laco"] >= 2))
    print("com volatile:", sum(1 for l in ok if l["volatile"] > 0))
    print("com chamadas externas alem de nondet/llvm:", sum(1 for l in ok if l["externas_outras"]))
    for l in principais:
        if l["status"] == "ERRO_COMPILA":
            print(f"ERRO_COMPILA {l['arquivo']}: {l['detalhe'][:700]}")
    print(f"CSV: {a.out}")


if __name__ == "__main__":
    main()
