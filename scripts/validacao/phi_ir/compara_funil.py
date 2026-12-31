#!/usr/bin/env python3
"""Compara o veredito do validador interno (CSV de phi_ir.py) com o ESBMC/portoes (funil_rejeicoes.csv).
Uso: python3 compara_funil.py phi_ir_fase2b.csv funil_rejeicoes.csv
Regra do ESBMC por tentativa: linha no funil = rejeitada (G2/G3); tentativa sem linha = certificada.
Somente le arquivos; nao altera nada."""
import csv, re, sys, collections

ours = {}
for r in csv.DictReader(open(sys.argv[1], encoding="utf-8")):
    m = re.search(r"phi_(\d+)_([AB])/(\w+)_t(\d+)\s*$", r["alvo"].rstrip("/"))
    if m:
        ours[(m[1], m[2], m[3], int(m[4]))] = r
ref = {}
for r in csv.DictReader(open(sys.argv[2], encoding="utf-8")):
    ref[(r["pair"], r["lado"], r["modelo"], int(r["rejeicao_n"]))] = r["etapa"]
tab = collections.Counter()
for k in sorted(ours, key=lambda k: (int(k[0]), k[1], k[3])):
    r = ours[k]
    esb = {"G2": "REJ_G2", "G3": "REJ_G3"}.get(ref.get(k), "CERT")
    v = r["veredito"]
    if v in ("NAO_DECIDIDO", "ERRO_INTERNO"):
        cls = "SEM_VEREDITO"
    elif (esb == "CERT") == (v == "VALIDA"):
        cls = "CONCORDA"
    else:
        cls = "DISCORDA"
    tab[(esb, v, cls)] += 1
    if cls != "CONCORDA":
        print(f"{cls:13s} phi_{k[0]}_{k[1]} t{k[3]} esbmc={esb} validador={v} {r['motivo'][:110]}")
print()
for (esb, v, cls), n in sorted(tab.items()):
    print(f"{n:3d}  esbmc={esb:7s} validador={v:13s} {cls}")
print("concordam:", sum(n for (e, v, c), n in tab.items() if c == "CONCORDA"), "de", len(ours))
