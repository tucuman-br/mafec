#!/usr/bin/env python3
"""Reconfere a linha 'MAFEC sem LLM' (e a 'com LLM') contra a referencia nativa. So leitura.
Entradas: equibench/lote400_ub.csv (rodada sem LLM) e equibench/mafec_llm_oficial_pares.csv (veredito_base = sem LLM; veredito = com LLM).
Saida: tabela no terminal e compara/valida/reconfere_sem_llm_mudancas.csv (pares que mudaram de base para LLM)."""
import csv, os, statistics, collections, sys

BASE = os.environ.get("MAFEC_WORKSPACE", os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")))
EQB = f"{BASE}/equibench"
F_SEM = f"{EQB}/lote400_ub.csv"
F_LLM = f"{EQB}/mafec_llm_oficial_pares.csv"
OUT = f"{BASE}/compara/valida/reconfere_sem_llm_mudancas.csv"

def le(p):
    with open(p, encoding="utf-8") as f:
        return {r["pair"]: r for r in csv.DictReader(f)}

def mede(linhas, verd):
    """Acerto, FP (falso positivo), FN (falso negativo), SV (sem veredito, com referencia), sem referencia."""
    c = collections.Counter()
    for r in linhas:
        n, v = r["nativo"], verd(r)
        if n == "timeout":
            c["sem_ref"] += 1
        elif v == "equivalent":
            c["acerto" if n == "igual" else "FP"] += 1
        elif v == "not_equivalent":
            c["acerto" if n == "DIFERENTE" else "FN"] += 1
        else:
            c["SV"] += 1
    c["total"] = len(linhas)
    return c

def linha(nome, c):
    return f"{nome:<34}{c['total']:>6}{c['acerto']:>8}{c['FP']:>5}{c['FN']:>5}{c['SV']:>5}{c['sem_ref']:>9}"

def main():
    sem, llm = le(F_SEM), le(F_LLM)
    ids = sorted(set(sem) | set(llm))
    print(f"pares: sem LLM {len(sem)} | arquivo LLM {len(llm)} | uniao {len(ids)}")
    dif = collections.Counter()
    exemplos = collections.defaultdict(list)
    for p in ids:
        a, b = sem.get(p), llm.get(p)
        if a is None or b is None:
            dif["par_so_em_um_arquivo"] += 1; exemplos["par_so_em_um_arquivo"].append(p); continue
        for col_a, col_b, nome in (("rotulo", "rotulo", "rotulo"), ("nativo", "nativo", "nativo"),
                                   ("veredito", "veredito_base", "veredito x veredito_base"),
                                   ("classe", "classe_base", "classe x classe_base")):
            if a[col_a] != b[col_b]:
                dif[nome] += 1; exemplos[nome].append(p)
    print("\n[1] Consistencia entre lote400_ub.csv e mafec_llm_oficial_pares.csv (esperado: 0 diferencas)")
    if not dif:
        print("    OK: rotulo, nativo, veredito e classe coincidem em todos os pares")
    for k, n in dif.items():
        print(f"    DIFERE em {k}: {n} pares, ex.: {exemplos[k][:8]}")
    comuns = [p for p in ids if p in sem and p in llm]
    def sub(f): return [llm[p] for p in comuns if f(llm[p])]
    ex41 = lambda r: not (r["rotulo"] == "not_equivalent" and r["nativo"] == "igual")
    com_ref = lambda r: r["nativo"] != "timeout"
    n41 = sum(1 for p in comuns if not ex41(llm[p]))
    print(f"\n[2] Recontagem contra a referencia nativa (41 pares = rotulo not_equivalent e nativo igual; aqui: {n41})")
    print(f"{'':<34}{'pares':>6}{'acerto':>8}{'FP':>5}{'FN':>5}{'SV':>5}{'sem ref':>9}")
    conj = (("400 pares", lambda r: True), ("359 pares (sem os 41)", ex41),
            ("330 pares (sem os 41 e sem ref)", lambda r: ex41(r) and com_ref(r)),
            ("371 pares (so com ref)", com_ref))
    for nome, f in conj:
        s = sub(f)
        print(linha("sem LLM   " + nome, mede(s, lambda r: r["veredito_base"])))
        print(linha("com LLM   " + nome, mede(s, lambda r: r["veredito"])))
    mud = [(p, llm[p]) for p in comuns if llm[p]["veredito_base"] != llm[p]["veredito"]]
    trans = collections.Counter((r["veredito_base"], r["veredito"]) for _, r in mud)
    print(f"\n[3] Pares que mudaram de base para LLM: {len(mud)}")
    for (a, b), n in sorted(trans.items()):
        print(f"    {a:<14}-> {b:<15}{n}")
    ref = collections.Counter((r["nativo"]) for _, r in mud)
    print("    nativo desses pares:", dict(ref))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(["pair", "rotulo", "nativo", "base", "classe_base", "final", "classe_final", "certificados_llm"])
        for p, r in mud:
            w.writerow([p, r["rotulo"], r["nativo"], r["veredito_base"], r["classe_base"], r["veredito"], r["classe"], r["certificados_llm"]])
    print(f"    lista gravada em {OUT}")
    def tempos(rows, col):
        v = []
        for r in rows:
            try: v.append(float(r[col]))
            except (ValueError, KeyError): pass
        return v
    print("\n[4] Tempos (s)")
    for nome, rows, col in (("sem LLM  lote400_ub.tempo_s", list(sem.values()), "tempo_s"),
                            ("com LLM  mafec_llm.tempo_s", list(llm.values()), "tempo_s"),
                            ("com LLM  mafec_llm.tempo_llm_s", list(llm.values()), "tempo_llm_s"),
                            ("com LLM  mafec_llm.tempo_div_s", list(llm.values()), "tempo_div_s")):
        v = tempos(rows, col)
        if v:
            print(f"    {nome:<36}n={len(v):>3}  soma={sum(v):>9.1f}  mediana={statistics.median(v):>7.2f}  maximo={max(v):>8.1f}")
        else:
            print(f"    {nome:<36}sem valores numericos")
    print("\n[5] Indecisos com referencia nativa (sem LLM)")
    for p in comuns:
        r = llm[p]
        if r["nativo"] != "timeout" and r["veredito_base"] not in ("equivalent", "not_equivalent"):
            print(f"    par {p}: base={r['veredito_base']} nativo={r['nativo']} rotulo={r['rotulo']}")

if __name__ == "__main__":
    main()
