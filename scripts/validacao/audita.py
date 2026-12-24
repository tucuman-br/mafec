#!/usr/bin/env python3
"""Tabela de auditoria dos not_equivalent: junta os CSVs do MAFEC e os dos validadores externos.
Somente leitura dos CSVs; não importa nada do MAFEC."""
import csv, collections, os

BASE = os.environ.get("MAFEC_WORKSPACE", os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")))
EQB = f"{BASE}/equibench"
VAL = f"{BASE}/compara/valida"
# justificativas manuais (inspecao do codigo), registradas no Project
MANUAL = {
    "203": "inspecao: salto para tras `lbl_26: --l_23[0]; if (p_18) goto lbl_26;`, p_18 nao alterado; contador uint32 (periodo 2^32)",
    "219": "inspecao + gdb: laco lbl_156 com `if (g_48) goto`; g_48 nao mudou em 60 s; contador g_25 uint64 (periodo 2^64)",
}

def le(arq, ultima=True):
    d = {}
    if not os.path.exists(arq):
        return d
    for r in csv.DictReader(open(arq, encoding="utf-8")):
        d[r["pair"]] = r      # a linha mais recente de cada par prevalece
    return d

oficial = le(f"{EQB}/mafec_llm_oficial_pares.csv")
lote = le(f"{EQB}/lote400_ub.csv")
saida = le(f"{VAL}/valida_saida.csv")
ub = le(f"{VAL}/valida_ub.csv")
ciclo = le(f"{VAL}/valida_ciclo.csv")

linhas = []
for p, r in oficial.items():
    if r["veredito"] != "not_equivalent":
        continue
    motivo = lote.get(p, {}).get("motivo", "")
    s, u, c = saida.get(p, {}), ub.get(p, {}), ciclo.get(p, {})
    if r["nativo"] == "DIFERENTE":
        tipo = "UB" if "assimetria de UB" in motivo else "SAIDA"
        if tipo == "SAIDA":
            ok_s = s.get("conclusao", "").startswith("CONFIRMADO")
            ok_u = u.get("conclusao") == "LIMPOS"
            if ok_s and ok_u:
                res = "CONFIRMADO_EXTERNO"
            elif u.get("conclusao", "").startswith("UB"):
                res = "DIFERENCA_COM_UB_NAO_APONTADO_PELO_ESBMC" if "SUCCESSFUL" == lote.get(p, {}).get("ub_b_z3") else "DIFERENCA_COM_UB"
            elif not s:
                res = "NAO_VALIDADO"
            else:
                res = "SEM_CONFIRMACAO"
        else:
            res = "UB_CONFIRMADO_EXTERNO" if u.get("conclusao", "").startswith("UB") else "UB_NAO_CONFIRMADO"
    else:
        tipo = "DIVERGENCIA"
        if c.get("conclusao", "").startswith("CONFIRMADO"):
            res = "CONFIRMADO_EXTERNO"
        elif p in MANUAL:
            res = "JUSTIFICADO_POR_INSPECAO"
        else:
            res = "SEM_CONFIRMACAO"
    linhas.append({"pair": p, "tipo": tipo, "classe": r["classe"], "motivo_mafec": motivo[:70],
                   "saida_ext": s.get("conclusao", "")[:30], "ub_ext": u.get("conclusao", ""),
                   "ciclo_ext": c.get("conclusao", "")[:30], "resultado": res, "nota": MANUAL.get(p, "")})

linhas.sort(key=lambda x: int(x["pair"]))
out = f"{VAL}/auditoria_not_equivalent.csv"
with open(out, "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=list(linhas[0].keys())); w.writeheader(); w.writerows(linhas)
print("not_equivalent:", len(linhas), "->", out)
tab = collections.Counter((x["tipo"], x["resultado"]) for x in linhas)
for (t, r), n in sorted(tab.items()):
    print(f"  {t:<12} {r:<42} {n}")
