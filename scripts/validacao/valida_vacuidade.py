#!/usr/bin/env python3
"""valida_vacuidade.py - reproduz, em CBMC e KLEE, a obrigacao de vacuidade das phi (base_vac.c do ESBMC).

base_vac.c: apos o havoc, assume(phi); assert(0,"vacuo"). A asserção e alcancavel se, e somente se, phi e satisfazivel.
Resultado FALSE = a asserção "vacuo" e alcancavel (phi nao e vazia; esperado). TRUE = inalcancavel (phi vazia).
Unica alteracao no harness: apos a asserção "vacuo" acrescenta-se assume(0), para que nada adiante influencie o veredito.
Controle: o mesmo harness com a phi trocada por 0, que deve dar TRUE (vacuidade detectada).
Saida: valida/vacuidade.csv. Somente leitura dos arquivos do MAFEC; reaproveita traduz/preprocessa de valida_phi.py."""
import argparse, collections, csv, os, re, subprocess, sys

AQUI = os.path.dirname(os.path.abspath(__file__))
RAIZ = os.path.abspath(os.path.join(AQUI, "..", ".."))
CMP = os.environ.get("CMP", os.path.expanduser("~/caicsc/compara"))
VAL = CMP + "/valida"
WD = VAL + "/phi"
KDIR = VAL + "/klee"
OUT = VAL + "/vacuidade.csv"
EQB = os.environ.get("EQB", os.path.expanduser("~/caicsc/equibench")) + "/lote_mafec400_v2/phi_oficial"
CBMC = os.environ.get("CBMC", "cbmc")
VAC = '__ESBMC_assert(0,"vacuo");'
CONTROLES = ["203A_claude_t1", "98A_claude_t1", "241B_claude_t1"]

fonte = open(AQUI + "/valida_phi.py", encoding="utf-8").read()
if "__name__" not in fonte or "__main__" not in fonte:
    sys.exit("valida_phi.py sem guarda __main__: abortei para nao executar a validacao ao importar")
sys.path.insert(0, AQUI)
import valida_phi as V


def prepara(texto, controle):
    if texto.count(VAC) != 1:
        return None
    t = texto.replace(VAC, VAC + " __ESBMC_assume(0);")
    if controle:
        t, n = re.subn(r"(__ESBMC_assume\()([^\n]+?)(\);\s*" + re.escape(VAC) + ")",
                       lambda m: m.group(1) + "0" + m.group(3), t, count=1)
        if n != 1:
            return None
    return t


def roda_cbmc(nome, texto):
    t, err = V.traduz(texto, "cbmc")
    if t is None:
        return "ERRO"
    src = "%s/%s_cbmc.c" % (WD, nome)
    dst = src + ".i"
    open(src, "w").write(t)
    ok, _ = V.preprocessa(src, dst)
    if not ok:
        return "ERRO"
    try:
        p = subprocess.run([CBMC, dst, "--unwind", "2000"], capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        return "TIMEOUT"
    m = re.search(r"vacuo:\s*(SUCCESS|FAILURE)", p.stdout)
    return {"FAILURE": "FALSE", "SUCCESS": "TRUE"}[m.group(1)] if m else "ERRO"


def roda_klee(nome, texto):
    t, err = V.traduz(texto, "sea")
    if t is None:
        return "ERRO"
    src = "%s/%s_sea.c" % (WD, nome)
    dst = src + ".i"
    open(src, "w").write(t)
    ok, _ = V.preprocessa(src, dst)
    if not ok:
        return "ERRO"
    try:
        p = subprocess.run(["./roda_klee.sh", nome], cwd=KDIR, capture_output=True, text=True, timeout=1000)
    except subprocess.TimeoutExpired:
        return "TIMEOUT"
    m = re.search(r"VEREDITO_KLEE=(\w+)", p.stdout)
    v = m.group(1) if m else "ERRO"
    return {"TRUE_CANDIDATO": "TRUE"}.get(v, v)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--so-controles", action="store_true")
    ap.add_argument("--modelo", default="claude")   # outro modelo: le valida_phi_<modelo>.csv e grava vacuidade_<modelo>.csv
    a = ap.parse_args()
    info = {}
    csv_in = RAIZ + "/results/equibench/valida_phi.csv" if a.modelo == "claude" else VAL + "/valida_phi_%s.csv" % a.modelo
    saida = OUT if a.modelo == "claude" else OUT.replace(".csv", "_%s.csv" % a.modelo)
    with open(csv_in, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["obrigacao"] == "step" and r["ferramenta"] == "cbmc":
                tag = "%s%s_%s_t%s" % (r["pair"], r["lado"], r["modelo"], r["tentativa"])
                info[tag] = (r["papel"], r["pair"], r["lado"], r["modelo"], r["tentativa"])
    controles = CONTROLES if a.modelo == "claude" else sorted(info)[:1]   # outro modelo: controle = primeira tag
    tarefas = [(t, True) for t in controles] + ([] if a.so_controles else [(t, False) for t in sorted(info)])
    cont = collections.Counter()
    ruins = []
    with open(saida, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["tag", "papel", "obrigacao", "ferramenta", "resultado", "esperado", "concorda"])
        for tag, ctl in tarefas:
            papel, p, l, m, t = info[tag]
            arq = "%s/phi_%s_%s/%s_t%s/base_vac.c" % (EQB, p, l, m, t)
            obr = "vac_ctl" if ctl else "vac"
            esp = "TRUE" if ctl else "FALSE"
            if not os.path.exists(arq):
                print("%-16s %-7s sem base_vac.c" % (tag, obr)); continue
            texto = prepara(open(arq, errors="replace").read(), ctl)
            nome = tag + ("_vacctl" if ctl else "_vac")
            for ferr, fn in (("cbmc", roda_cbmc), ("klee", roda_klee)):
                res = fn(nome, texto) if texto else "ERRO"
                ok = "sim" if res == esp else "NAO"
                w.writerow([tag, papel, obr, ferr, res, esp, ok]); f.flush()
                cont[(obr, ferr, res)] += 1
                if ok == "NAO":
                    ruins.append((tag, obr, ferr, res, esp))
                print("%-16s %-3s %-7s %-5s -> %-8s (esperado %s) %s" % (tag, papel, obr, ferr, res, esp, ok))
    print("\nRESUMO (obrigacao, ferramenta, resultado): contagem")
    for k in sorted(cont):
        print("  ", k, cont[k])
    print("fora do esperado:", ruins if ruins else "nenhum")


if __name__ == "__main__":
    main()
