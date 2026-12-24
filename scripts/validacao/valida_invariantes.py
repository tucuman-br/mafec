#!/usr/bin/env python3
"""Funil das propostas phi (G0..G3) a partir de equibench/lote_phi_oficial.csv.
Somente leitura; nao importa o MAFEC. Saida: valida/funil_rejeicoes.csv"""
import csv, re, os, collections

BASE = os.environ.get("MAFEC_WORKSPACE", os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")))
SRC = f"{BASE}/equibench/lote_phi_oficial.csv"
OUT = f"{BASE}/compara/valida/funil_rejeicoes.csv"
MODELOS = ("claude", "gemini", "openai")
SPLIT = re.compile(r"\s\|\s(?=G[0-3]:)")          # separa tentativas sem cortar o || dentro de phi
OBRIG = re.compile(r"(init|step|vacuidade)\s+(z3|bitwuzla)\s*:\s*(\S+)")
GATE = re.compile(r"gate:\s*(\w+)")

def itens(txt):
    return [s.strip() for s in SPLIT.split(txt) if s.strip()] if txt else []

def causa(seg):
    et = seg[:2]
    if et == "G3":
        m = OBRIG.findall(seg)
        if m:
            o, s, res = m[-1]
            return f"{o} {s}: {res}"
        return "G3 outro"
    if et == "G2":
        m = GATE.search(seg)
        return "gate: " + (m.group(1) if m else "outro")
    if et == "G1":
        return "compilacao"
    return "G0 " + seg[3:60]

rows = list(csv.DictReader(open(SRC, encoding="utf-8")))
saida, tab = [], {}
for m in MODELOS:
    R = collections.Counter()
    for r in rows:
        tent = int(r.get(f"{m}_tentativas") or 0)
        rej = itens(r.get(f"{m}_rejeicoes", ""))
        cert = r.get(f"{m}_resultado") == "certificou"
        if tent == 0 and not rej and not cert:
            R["programas sem proposta (sem laco quente ou sem cota)"] += 1
            continue
        R["programas com proposta"] += 1
        R["tentativas"] += tent
        R["propostas aceitas no G3 (certificadas)"] += int(cert)
        R["propostas rejeitadas (G0..G3)"] += len(rej)
        R["tentativas sem registro (falha da API)"] += tent - len(rej) - int(cert)
        et = [s[:2] for s in rej]
        for e in et:
            R[f"  rejeitadas em {e}"] += 1
        if "G3" in et:
            R["programas com >=1 proposta que passou o portao e o ESBMC recusou"] += 1
            R["    destes, certificados depois"] += int(cert)
            R["    destes, sem certificado"] += int(not cert)
        if cert and rej:
            R["certificados apos >=1 rejeicao (retroalimentacao)"] += 1
        for k, s in enumerate(rej, 1):
            saida.append({"pair": r["pair"], "lado": r["lado"], "modelo": m, "rejeicao_n": k,
                          "etapa": s[:2], "causa": causa(s), "programa_certificou": int(cert)})
    tab[m] = R

os.makedirs(os.path.dirname(OUT), exist_ok=True)
if saida:
    with open(OUT, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(saida[0].keys())); w.writeheader(); w.writerows(saida)
chaves = []
for m in MODELOS:
    for k in tab[m]:
        if k not in chaves:
            chaves.append(k)
print(f"{len(rows)} programas em {SRC}")
print(f"{'':<72}" + "".join(f"{m:>8}" for m in MODELOS))
for k in chaves:
    print(f"{k:<72}" + "".join(f"{tab[m].get(k, 0):>8}" for m in MODELOS))
print("\nCausas das rejeicoes G3 e G2 (claude + gemini):")
c = collections.Counter((x["etapa"], x["causa"]) for x in saida if x["etapa"] in ("G2", "G3"))
for (e, k), n in sorted(c.items()):
    print(f"  {e}  {k:<40}{n}")
print("\n->", OUT)
