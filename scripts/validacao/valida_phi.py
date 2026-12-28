#!/usr/bin/env python3
"""valida_phi.py - piloto: segundo verificador para as obrigacoes INIT e STEP das phi propostas pela LLM.
Reaproveita os harness ja gerados (lote_mafec400_v2/phi/phi_<par>_<lado>/<modelo>_t<k>/*_init.c, *_step.c),
traduz as primitivas do ESBMC (so texto, em copia) e roda CPAchecker / UAutomizer / CBMC.
Somente leitura dos arquivos do MAFEC; nao importa o MAFEC. Saida: valida/valida_phi.csv (+ logs em valida/phi/)."""
import argparse, csv, os, random, re, shutil, signal, subprocess, sys, time, glob

BASE = os.environ.get("MAFEC_WORKSPACE", os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")))
EQB, CMP = f"{BASE}/equibench", f"{BASE}/compara"
VAL = f"{CMP}/valida"
PHI_DIR = f"{EQB}/lote_mafec400_v2/phi_oficial"
CSV_IN = f"{EQB}/lote_phi_oficial.csv"
CSV_OUT = f"{VAL}/valida_phi.csv"
INC = [f"{EQB}/csmith_rt/runtime", f"{EQB}/csmith_gen"]
PRP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "unreach.prp")
FLOATN = ["-D_Float128=long double", "-D_Float64x=long double", "-D_Float64=double", "-D_Float32x=double", "-D_Float32=float"]
ULT = os.path.join(os.environ.get("UAUTOMIZER_DIR", f"{CMP}/uautomizer/UAutomizer-linux"), "Ultimate.py")
SPLIT = re.compile(r"\s\|\s(?=G[0-3]:)")
TIPOS = {"long": "long", "ulong": "unsigned long", "int": "int", "uint": "unsigned int", "short": "short",
         "ushort": "unsigned short", "char": "char", "uchar": "unsigned char",
         "longlong": "long long", "ulonglong": "unsigned long long"}
DECL = re.compile(r"^[ \t]*extern[ \t]+(?:void[ \t]+__ESBMC_(?:assert|assume)[ \t]*\([^)]*\)|[\w \t\*]+\bnondet_\w+[ \t]*\(void\))[ \t]*;[ \t]*$", re.M)
COLS = ["pair", "lado", "modelo", "tentativa", "papel", "obrigacao", "esbmc", "ferramenta", "resultado",
        "tempo_s", "concorda", "phi_confere", "harness"]

SEA_IMAGE = os.environ.get("SEA_IMAGE", "seahorn-builder")
SEA_PREFIXO = ["sudo", "-n"] if os.environ.get("SEA_SUDO") == "1" else []

def limpa_sea(p):
    # o clang-14 do conteiner nao aceita __attribute__((__malloc__(fn, n))) dos cabecalhos novos do glibc
    t = open(p, encoding="utf-8", errors="replace").read()
    t = re.sub(r"__attribute__ ?\(\(__malloc__ ?\([^()]*\)\)\)", "", t)
    open(p, "w", encoding="utf-8").write(t)

def itens(txt):
    return [s.strip() for s in SPLIT.split(txt) if s.strip()] if txt else []

def traduz(texto, alvo):
    """Devolve (texto traduzido, erro). alvo: 'sv' (CPAchecker/UAutomizer) ou 'cbmc'."""
    nomes = set(re.findall(r"\bnondet_(\w+)\s*\(", texto))
    if not nomes <= set(TIPOS):
        return None, "nondet desconhecido: %s" % sorted(nomes - set(TIPOS))
    corpo = DECL.sub("", texto)
    outros = set(re.findall(r"__ESBMC_(\w+)", corpo)) - {"assert", "assume"}
    if outros:
        return None, "primitiva ESBMC desconhecida: %s" % sorted(outros)
    if alvo in ("sv", "sea"):
        corpo_re = "{ __VERIFIER_error(); }" if alvo == "sea" else "{ }"
        pre = ["extern void reach_error(void);", "extern void __VERIFIER_assume(int);", "void reach_error(void) %s" % corpo_re]
        if alvo == "sea":
            pre.insert(0, "extern void __VERIFIER_error(void);")
        for n in sorted(nomes):
            pre.append("extern %s __VERIFIER_nondet_%s(void);" % (TIPOS[n], n))
            pre.append("#define nondet_%s __VERIFIER_nondet_%s" % (n, n))
        pre += ["#define __ESBMC_assume(c) __VERIFIER_assume((c) ? 1 : 0)",
                "#define __ESBMC_assert(c, m) do { if (!(c)) reach_error(); } while (0)"]
    else:
        pre = ["#define __ESBMC_assume(c) __CPROVER_assume((c) ? 1 : 0)",
               "#define __ESBMC_assert(c, m) __CPROVER_assert((c) ? 1 : 0, m)"]
        pre += ["extern %s nondet_%s(void);" % (TIPOS[n], n) for n in sorted(nomes)]
    return "\n".join(pre) + "\n" + corpo, ""

def preprocessa(src, dst, extra=()):
    cmd = ["gcc", "-E", "-P", "-D__EQB_VERIF__", *FLOATN, *[f"-I{d}" for d in INC], *extra, src, "-o", dst]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode == 0 and src.endswith("_sea.c"):
        limpa_sea(dst)
    return r.returncode == 0, r.stderr[-300:]

def roda(cmd, timeout, cwd):
    t0 = time.time()
    p = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
    try:
        out, _ = p.communicate(timeout=timeout)
        return out, time.time() - t0, False
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        out, _ = p.communicate()
        return out or "", time.time() - t0, True

def classifica(ferr, out, estourou):
    if estourou:
        return "TIMEOUT"
    if ferr == "cpachecker":
        m = re.findall(r"Verification result:\s*(TRUE|FALSE|UNKNOWN)", out)
    elif ferr == "uautomizer":
        m = re.findall(r"(?m)^\s*(?:Result:\s*)?(TRUE|FALSE|UNKNOWN)\b", out)
    elif ferr == "seahorn":
        if "SEA_RC=124" in out:
            return "TIMEOUT"
        v = re.findall(r"(?m)^(unsat|sat|unknown)\s*$", out)
        if v and "no assertion was found" in out:
            return "VAZIO"
        m = [{"unsat": "TRUE", "sat": "FALSE", "unknown": "UNKNOWN"}[v[-1]]] if v else []
    else:
        m = ["TRUE"] if "VERIFICATION SUCCESSFUL" in out else ["FALSE"] if "VERIFICATION FAILED" in out else []
    return m[-1] if m else "ERRO"

def verifica(ferr, ifile, a, wd):
    if ferr == "cpachecker":
        cmd = [shutil.which("cpachecker") or "cpachecker", "--svcomp26", "--64", "--spec", PRP, "-heap", a.heap, ifile]
    elif ferr == "uautomizer":
        cmd = [sys.executable, ULT, "--spec", PRP, "--architecture", "64bit", "--file", ifile]
    elif ferr == "seahorn":
        pasta, nome = os.path.split(os.path.abspath(ifile))
        cmd = [*SEA_PREFIXO, "docker", "run", "--rm", "-v", pasta + ":/bench", SEA_IMAGE, "bash", "-lc",
               "timeout %d sea pf -m64 --bv-chc /bench/%s 2>&1; echo SEA_RC=$?" % (a.timeout, nome)]
    else:
        cmd = [shutil.which("cbmc") or "cbmc", ifile, "--64", "--unwind", str(a.unwind), "--unwinding-assertions"]
    out, t, est = roda(cmd, a.timeout + 30 if ferr == "seahorn" else a.timeout, wd)
    if ferr == "seahorn" and any(m in out for m in ("a password is required", "interactive authentication is required", "a terminal is required", "permission denied while trying to connect")):
        sys.exit("docker sem permissao ou sudo sem credencial: confira o grupo docker (as linhas feitas ficam no CSV)")
    return classifica(ferr, out, est), t, out

def seleciona(a):
    rows = list(csv.DictReader(open(CSV_IN, encoding="utf-8")))
    m = a.modelo
    pos, neg, avisos = [], [], []
    tot = {"POS": 0, "NEG": 0}
    alvos = {x.strip() for x in a.alvos.split(",") if x.strip()}
    for r in rows:
        if alvos and (r["pair"] + r["lado"]) not in alvos:
            continue
        tent = int(r.get(f"{m}_tentativas") or 0)
        rej = itens(r.get(f"{m}_rejeicoes", ""))
        cert = r.get(f"{m}_resultado") == "certificou"
        if tent != len(rej) + int(cert):
            if tent:
                avisos.append("par %s%s: tentativas (%d) != rejeicoes+aceita (%d); ignorado" % (r["pair"], r["lado"], tent, len(rej) + int(cert)))
            continue
        base = f"{PHI_DIR}/phi_{r['pair']}_{r['lado']}"
        if cert and r.get("vencedor") == m:
            tot["POS"] += 1
            d = f"{base}/{m}_t{tent}"
            if consistente(phi_esperado(r, "POS", ""), d):
                pos.append((r, d, tent, "POS"))
        for j, s_ in enumerate(rej, 1):
            if s_.startswith("G3"):
                tot["NEG"] += 1
                d = f"{base}/{m}_t{j}"
                if consistente(phi_esperado(r, "NEG", s_), d, truncavel=True):
                    neg.append((r, d, j, "NEG"))
    rng = random.Random(a.seed)
    esc = list(pos) if alvos else rng.sample(pos, min(a.pos, len(pos))) + rng.sample(neg, min(a.neg, len(neg)))
    return esc, avisos, (tot["POS"], len(pos)), (tot["NEG"], len(neg))

def achados(d):
    ini, ste = sorted(glob.glob(f"{d}/*_init.c")), sorted(glob.glob(f"{d}/*_step.c"))
    return (ini[0], ste[0]) if len(ini) == 1 and len(ste) == 1 else None

PHI_REJ = re.compile(r"\u03c6=(.*):\s*(?:init|step|vacuidade)\s+(?:z3|bitwuzla)\s*:", re.S)

def norm(t):
    return re.sub(r"\s+", "", t or "")

def phi_esperado(row, papel, item):
    """POS: phi aceita (coluna phi do CSV). NEG: phi gravada na propria rejeicao G3 (pode vir truncada)."""
    if papel == "POS":
        return row.get("phi") or ""
    m = PHI_REJ.search(item or "")
    return m.group(1) if m else ""

def consistente(esperado, d, truncavel=False):
    """A phi esperada (sem espacos) tem de aparecer inteira nos dois harness da pasta."""
    par = achados(d)
    e = norm(esperado)
    if not par or len(e) < 4:
        return False
    fim = "" if truncavel else r"(?![A-Za-z0-9_])"
    pad = re.compile(r"(?<![A-Za-z0-9_])" + re.escape(e) + fim)
    try:
        return all(pad.search(norm(open(p, encoding="utf-8", errors="replace").read())) for p in par)
    except OSError:
        return False

TESTE = {"TRUE": "extern void __ESBMC_assert(_Bool, const char*);\nextern void __ESBMC_assume(_Bool);\nextern long nondet_long(void);\n"
                  "int main(void){ long x = nondet_long(); __ESBMC_assume(x > 0); __ESBMC_assert(x > 0, \"t\"); return 0; }\n",
         "FALSE": "extern void __ESBMC_assert(_Bool, const char*);\nextern void __ESBMC_assume(_Bool);\nextern long nondet_long(void);\n"
                  "int main(void){ long x = nondet_long(); __ESBMC_assume(x >= 0); __ESBMC_assert(x > 0, \"t\"); return 0; }\n"}

def main():
    global CSV_OUT
    ap = argparse.ArgumentParser()
    ap.add_argument("--modelo", default="claude")
    ap.add_argument("--pos", type=int, default=3)
    ap.add_argument("--neg", type=int, default=3)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--alvos", default="", help="ex.: 203A,205B (so positivos desses pares/lados, todos)")
    ap.add_argument("--ferramentas", default="cpachecker,uautomizer")
    ap.add_argument("--timeout", type=int, default=120)
    ap.add_argument("--heap", default="2500M")
    ap.add_argument("--unwind", type=int, default=500)
    ap.add_argument("--teste", action="store_true", help="roda so os 2 harness de teste (TRUE e FALSE esperados)")
    ap.add_argument("--dry", action="store_true", help="seleciona, traduz e pre-processa; nao roda verificadores")
    a = ap.parse_args()
    if a.modelo != "claude":   # saida separada por modelo: nunca mistura com o conjunto do Claude
        CSV_OUT = CSV_OUT.replace(".csv", "_%s.csv" % a.modelo)
    ferrs = [f for f in a.ferramentas.split(",") if f]
    os.makedirs(f"{VAL}/phi", exist_ok=True)
    wd = f"{VAL}/phi"

    if a.teste:
        for esp, src in TESTE.items():
            for f in ferrs:
                alvo = {"cbmc": "cbmc", "seahorn": "sea"}.get(f, "sv")
                txt, err = traduz(src, alvo)
                p = f"{wd}/teste_{esp}_{alvo}.c"
                open(p, "w").write(txt)
                ok, e = preprocessa(p, p + ".i")
                if not ok:
                    print("preprocessamento falhou:", e); continue
                res, t, out = verifica(f, p + ".i", a, wd)
                print(f"{f:<11} esperado={esp:<5} obtido={res:<8} {t:5.1f}s {'OK' if res == esp else '<<< CONFERIR'}")
                if res != esp:
                    print("   ...", out.strip()[-400:].replace("\n", " | "))
        return

    esc, avisos, npos, nneg = seleciona(a)
    print(f"{a.modelo}: positivos com harness consistente {npos[1]} de {npos[0]}; negativos (G3) consistentes {nneg[1]} de {nneg[0]}; amostra: {len(esc)}")
    for s in avisos[:5]:
        print("aviso:", s)
    feitos = set()
    if os.path.exists(CSV_OUT):
        for r in csv.DictReader(open(CSV_OUT, encoding="utf-8")):
            feitos.add((r["pair"], r["lado"], r["modelo"], r["tentativa"], r["obrigacao"], r["ferramenta"]))
    novo = not os.path.exists(CSV_OUT)
    fh = open(CSV_OUT, "a", newline="", encoding="utf-8")
    w = csv.DictWriter(fh, fieldnames=COLS)
    if novo:
        w.writeheader()
    for row, d, k, papel in esc:
        par = achados(d)
        tag = f"{row['pair']}{row['lado']}_{a.modelo}_t{k}"
        if not par:
            print(f"{tag}: harness nao encontrado em {d}"); continue
        for obr, src in zip(("init", "step"), par):
            esperado = "TRUE" if (papel == "POS" or obr == "init") else "FALSE"
            conf = 1   # so entram harness cuja phi bate com o registro
            texto = open(src, encoding="utf-8", errors="replace").read()
            for f in ferrs:
                chave = (row["pair"], row["lado"], a.modelo, str(k), obr, f)
                if chave in feitos:
                    continue
                alvo = {"cbmc": "cbmc", "seahorn": "sea"}.get(f, "sv")
                tr, err = traduz(texto, alvo)
                if tr is None:
                    res, t = "TRADUCAO: " + err, 0.0
                else:
                    p = f"{wd}/{tag}_{obr}_{alvo}.c"
                    open(p, "w").write(tr)
                    ok, e = preprocessa(p, p + ".i")
                    if not ok:
                        res, t = "PREPROC: " + e.strip().splitlines()[-1][:80] if e.strip() else "PREPROC", 0.0
                    elif a.dry:
                        res, t = "DRY", 0.0
                    else:
                        res, t, out = verifica(f, p + ".i", a, wd)
                        open(f"{wd}/{tag}_{obr}_{f}.log", "w").write(out[-4000:])
                if not a.dry:
                  w.writerow({"pair": row["pair"], "lado": row["lado"], "modelo": a.modelo, "tentativa": k, "papel": papel,
                            "obrigacao": obr, "esbmc": esperado, "ferramenta": f, "resultado": res,
                            "tempo_s": round(t, 1), "concorda": int(res == esperado), "phi_confere": conf, "harness": os.path.basename(src)})
                  fh.flush()
                print(f"{tag:<18} {papel} {obr:<4} esbmc={esperado:<5} {f:<11} -> {res:<10} {t:6.1f}s  phi_confere={conf}")
    fh.close()

if __name__ == "__main__":
    main()
