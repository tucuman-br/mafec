#!/usr/bin/env python3
"""consolida_validacao_phi.py - junta os resultados da revalidacao das phi e gera as tabelas do repositorio.

Entradas (em $CMP/valida): valida_phi.csv (CBMC, CPAchecker, UAutomizer, SeaHorn), klee/klee_step.csv (KLEE, STEP)
e init_nativo.csv (execucao nativa, INIT; entra como ferramenta "nativo").
Saidas (em results/equibench): valida_phi.csv (consolidado), valida_phi_step_comparativo.csv, valida_phi_resumo.txt.
Idempotente: as linhas de klee e nativo sao sempre regeneradas. Nao importa o MAFEC."""
import argparse, collections, csv, os, re, sys

CMP = os.environ.get("CMP", os.path.expanduser("~/caicsc/compara"))
VAL = CMP + "/valida"
RAIZ = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
RES = RAIZ + "/results/equibench"
CHAVE = ("pair", "lado", "modelo", "tentativa", "obrigacao", "ferramenta")
FER = ["cbmc", "seahorn", "cpachecker", "uautomizer", "klee"]
TAG = re.compile(r"^(\d+)([AB])_(\w+)_t(\d+)$")
_ap = argparse.ArgumentParser()
_ap.add_argument("--modelo", default="claude")   # outro modelo: entradas e saidas com sufixo _<modelo>
MODELO = _ap.parse_args().modelo
SUF = "" if MODELO == "claude" else "_" + MODELO


def le(p):
    with open(p, encoding="utf-8") as f:
        return list(csv.DictReader(f))


base = le(VAL + "/valida_phi" + SUF + ".csv")
campos = list(base[0].keys())
base = [r for r in base if r["ferramenta"] not in ("klee", "nativo")]
dd = {}
for r in base:
    dd[tuple(r[c] for c in CHAVE)] = r          # duplicatas: vale a ultima linha
base = list(dd.values())
erros = [r for r in base if r["resultado"] == "ERRO"]
if erros:
    print("ATENCAO: %d linhas com resultado ERRO no CSV de trabalho" % len(erros))

info = {}
for r in base:
    info[(r["pair"], r["lado"], r["modelo"], r["tentativa"], r["obrigacao"])] = r
sim = collections.Counter(r["concorda"] for r in base if r["resultado"] == r["esbmc"]).most_common(1)[0][0]
nao = collections.Counter(r["concorda"] for r in base
                          if r["resultado"] in ("TRUE", "FALSE") and r["resultado"] != r["esbmc"]).most_common(1)
nao = nao[0][0] if nao else "nao"


def nova(tag, obr, ferr, res, tempo):
    p, l, m, t = TAG.match(tag).groups()
    ref = info[(p, l, m, t, obr)]
    d = {c: "" for c in campos}
    d.update(pair=p, lado=l, modelo=m, tentativa=t, papel=ref["papel"], obrigacao=obr, esbmc=ref["esbmc"],
             ferramenta=ferr, resultado=res, tempo_s=tempo, concorda=sim if res == ref["esbmc"] else nao,
             phi_confere=ref["phi_confere"], harness=ref["harness"])
    return d


novas = []
for r in le(VAL + "/klee/klee_step" + SUF + ".csv"):
    novas.append(nova(r["tag"], "step", "klee", r["klee"], r["tempo_s"]))
mapa = {"INIT_VALE": "TRUE", "INIT_FALHA": "FALSE"}
for r in le(VAL + "/init_nativo" + SUF + ".csv"):
    novas.append(nova(r["tag"], "init", "nativo", mapa.get(r["resultado"], r["resultado"]), r["tempo_s"]))
rows = base + novas

with open(RES + "/valida_phi" + SUF + ".csv", "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, campos)
    w.writeheader()
    w.writerows(rows)

cont = collections.Counter((r["ferramenta"], r["obrigacao"]) for r in rows)
print("linhas por (ferramenta, obrigacao):")
for k in sorted(cont):
    print("  ", k, cont[k])

# comparativo STEP
step, meta = collections.defaultdict(dict), {}
for r in rows:
    if r["obrigacao"] == "step":
        tag = "%s%s_%s_t%s" % (r["pair"], r["lado"], r["modelo"], r["tentativa"])
        step[tag][r["ferramenta"]] = r["resultado"]
        meta[tag] = (r["papel"], r["esbmc"])
tags = sorted(meta, key=lambda t: (meta[t][0], t))
with open(RES + "/valida_phi_step_comparativo" + SUF + ".csv", "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(["harness", "papel", "esbmc"] + FER)
    for t in tags:
        w.writerow([t, meta[t][0], meta[t][1]] + [step[t].get(x, "") for x in FER])

# resumo
L = ["RESUMO DA REVALIDACAO DAS phi (tentativas do %s; %d harness STEP)" % (MODELO.capitalize(), len(tags)), ""]
L.append("STEP por ferramenta (esperado = veredito do ESBMC)")
L.append("%-11s %9s %9s %12s %10s" % ("ferramenta", "concorda", "contradiz", "sem decisao", "nao rodou"))
contra = []
for x in FER:
    c = k = s = n = 0
    for t in tags:
        v = step[t].get(x)
        if v is None:
            n += 1
        elif v == meta[t][1]:
            c += 1
        elif v in ("TRUE", "FALSE"):
            k += 1
            contra.append((x, t, meta[t][0], meta[t][1], v))
        else:
            s += 1
    L.append("%-11s %9d %9d %12d %10d" % (x, c, k, s, n))
L += ["", "Contradicoes com o ESBMC no STEP: " + (str(contra) if contra else "nenhuma"), ""]
L.append("SeaHorn: todas as obrigacoes (papel, obrigacao -> resultados)")
for papel in ("POS", "NEG"):
    for obr in ("init", "step"):
        c = collections.Counter(r["resultado"] for r in rows
                                if r["ferramenta"] == "seahorn" and r["papel"] == papel and r["obrigacao"] == obr)
        L.append("  %s %-4s %s" % (papel, obr, dict(sorted(c.items()))))
c = collections.Counter(r["resultado"] for r in rows if r["ferramenta"] == "nativo")
L += ["", "INIT por execucao nativa (TRUE = a asserção da phi valeu no estado inicial): " + str(dict(c))]
txt = "\n".join(L) + "\n"
with open(RES + "/valida_phi_resumo" + SUF + ".txt", "w", encoding="utf-8") as f:
    f.write(txt)
print()
print(txt)
