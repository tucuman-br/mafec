#!/usr/bin/env python3
"""compara_ativo_oficial.py - compara duas rodadas de mafec_phi.py (ex.: oficial x ativo3), por programa.
Mostra: certificados, discordancias de vencedor, tentativas por modelo, rejeicoes por etapa (G0,G1,GV,G2,G3) e tempo.
So le os dois CSVs; escreve apenas --saida (novo; recusa sobrescrever sem --force). Nao importa o mafec.
Uso: python3 compara_ativo_oficial.py --a lote_phi_oficial.csv --b lote_phi_ativo3.csv --saida comparacao_ativo3_oficial.csv"""
import argparse, csv, os, re, sys
from collections import Counter

MODELOS = ("claude", "gemini", "openai")
ETAPAS = ("G0", "G1", "GV", "G2", "G3")


def le(path):
    with open(path, newline="", encoding="utf-8") as fh:
        rd = csv.DictReader(fh)
        rows = list(rd)
        return rd.fieldnames or [], {(r["pair"], r["lado"]): r for r in rows}


def cert(r):
    return (r.get("vencedor") or "").strip() not in ("", "-")


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def etapas(r):
    c = Counter()
    for m in MODELOS:
        txt = (r.get(f"{m}_rejeicoes") or "").strip() or (r.get(f"{m}_etapa") or "")
        for e in re.findall(r"\bG[0-3V]\b", txt):
            c[e] += 1
    return c


def resumo(nome, rows, chaves):
    rs = [rows[k] for k in chaves]
    tent = {m: sum(int(num(r.get(f"{m}_tentativas"))) for r in rs) for m in MODELOS}
    et = Counter()
    for r in rs:
        et.update(etapas(r))
    print(f"[{nome}] programas={len(rs)} certificados={sum(cert(r) for r in rs)} "
          f"tempo_total_s={sum(num(r.get('tempo_s')) for r in rs):.0f}")
    print(f"        tentativas por modelo: {tent}")
    print(f"        rejeicoes por etapa  : " + ", ".join(f"{e}={et.get(e, 0)}" for e in ETAPAS))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--a", required=True, help="CSV de referencia (ex.: lote_phi_oficial.csv)")
    ap.add_argument("--b", required=True, help="CSV comparado (ex.: lote_phi_ativo3.csv)")
    ap.add_argument("--saida", required=True)
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    if os.path.exists(a.saida) and not a.force:
        sys.exit(f"{a.saida} ja existe (use --force ou outro nome)")
    ca, ra = le(a.a)
    cb, rb = le(a.b)
    comuns = sorted(set(ra) & set(rb), key=lambda k: (int(k[0]), k[1]))
    print(f"programas: A={len(ra)} B={len(rb)} em comum={len(comuns)}; so em A={len(set(ra)-set(rb))}; so em B={len(set(rb)-set(ra))}")
    falta = [c for c in ("vencedor", "tempo_s", "claude_tentativas", "claude_rejeicoes", "claude_etapa") if c not in ca or c not in cb]
    if falta:
        print("AVISO: colunas ausentes em algum CSV:", falta)
    resumo("A", ra, comuns)
    resumo("B", rb, comuns)
    ambos = [k for k in comuns if cert(ra[k]) and cert(rb[k])]
    ta = sum(num(ra[k].get("tempo_s")) for k in ambos)
    tb = sum(num(rb[k].get("tempo_s")) for k in ambos)
    print(f"programas certificados nos dois: {len(ambos)}; tempo A={ta:.0f}s B={tb:.0f}s (diferenca {ta-tb:+.0f}s)")
    dif = [k for k in comuns if cert(ra[k]) != cert(rb[k])]
    print(f"certificado em um e nao no outro: {len(dif)}")
    for k in dif:
        print("  ", k[0] + k[1], "| A:", ra[k].get("vencedor"), "| B:", rb[k].get("vencedor"))
    with open(a.saida, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["pair", "lado", "venc_A", "venc_B", "tempo_A", "tempo_B", "tent_A", "tent_B", "etapas_A", "etapas_B"])
        for k in comuns:
            f = lambda r: sum(int(num(r.get(f"{m}_tentativas"))) for m in MODELOS)
            g = lambda r: ";".join(f"{e}={n}" for e, n in sorted(etapas(r).items()))
            w.writerow([k[0], k[1], ra[k].get("vencedor"), rb[k].get("vencedor"), ra[k].get("tempo_s"), rb[k].get("tempo_s"),
                        f(ra[k]), f(rb[k]), g(ra[k]), g(rb[k])])
    print("detalhe por programa ->", a.saida)


if __name__ == "__main__":
    main()
