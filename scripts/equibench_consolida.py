"""Consolida (P6) as rodadas do estágio LLM de φ com o lote de 400 pares e mede a contribuição do LLM.

Três variantes de veredito por par, todas medidas contra a execução nativa do miter:
  base    MAFEC sem certificado de divergência: UNWIND/timeout/ERRO viram not_proven ou inconclusive (estados de UB brutos do lote)
  manual  o que o CSV do lote já tem (inclui a tabela MANUAL de φ, configs/equibench_div_certs.csv)
  llm     φ proposto pelos LLMs e certificado pelos portões G0-G3 + ESBMC (sem a tabela manual)
Pares fora do conjunto tratado pelo LLM mantêm o veredito do lote nas três variantes.

Saídas: <prefixo>_pares.csv (uma linha por par; colunas veredito/classe/tempo_s = variante llm, compatíveis com
equibench_compara.py --mafec-csv), <prefixo>_modelos.csv (por modelo) e o resumo no terminal.
Uso: python equibench_consolida.py --lote lote400_mafec_final.csv --rodadas lote_phi_1.csv lote_phi_2.csv ... \
         [--calls ~/.../llm/calls.jsonl] --saida mafec_llm
As rodadas devem vir em ordem cronológica. Totais de chamadas e tokens vêm do calls.jsonl quando informado (fonte única, sem
dupla contagem); sem ele, somam-se as colunas das rodadas, ignorando linhas idênticas repetidas por --retomar.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import equibench_batch as B  # noqa: E402
import equibench_compara as C  # noqa: E402

MODELOS = ("gemini", "claude", "openai")
CAMPOS = ("estado", "tentativas", "chamadas", "cache", "tok_in", "tok_out", "resultado", "etapa", "rejeicoes")


def _i(v) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return 0


def _z(v):
    return None if v in (None, "", "-") else v


def funde(rodadas: list[Path]) -> dict[tuple[int, str], dict]:
    """Um registro por (par, lado): resultado do modelo = certificou se alguma rodada certificou; chamadas e tokens somados."""
    out: dict[tuple[int, str], dict] = {}
    vistos: dict[tuple[int, str], set] = defaultdict(set)
    for p in rodadas:
        with p.open(encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                k = (int(r["pair"]), r["lado"])
                assinatura = tuple(r.get(f"{m}_{c}", "") for m in MODELOS for c in ("chamadas", "tok_in", "tok_out", "resultado")) + (r.get("tempo_s", ""),)
                novo = assinatura not in vistos[k]
                vistos[k].add(assinatura)
                a = out.setdefault(k, {"pair": k[0], "lado": k[1], "tempo_s": 0.0, "vencedor": "", "phi": ""})
                for c in ("arq", "estado_ub", "quente", "funcao", "rotulo", "motivo_triagem"):
                    if r.get(c, "") != "":
                        a[c] = r[c]
                if r.get("vencedor"):
                    a["vencedor"], a["phi"] = r["vencedor"], r.get("phi", "")
                if novo:
                    a["tempo_s"] += float(r.get("tempo_s") or 0)
                for m in MODELOS:
                    for c in ("chamadas", "cache", "tok_in", "tok_out"):
                        if novo:
                            a[f"{m}_{c}"] = a.get(f"{m}_{c}", 0) + _i(r.get(f"{m}_{c}"))
                        else:
                            a.setdefault(f"{m}_{c}", 0)
                    a[f"{m}_tentativas"] = max(a.get(f"{m}_tentativas", 0), _i(r.get(f"{m}_tentativas")))
                    res = r.get(f"{m}_resultado", "")
                    if res == "certificou" or (res and a.get(f"{m}_resultado") != "certificou"):
                        a[f"{m}_resultado"] = res
                    a.setdefault(f"{m}_resultado", "")
                    for c in ("estado", "etapa", "rejeicoes"):
                        if r.get(f"{m}_{c}", ""):
                            a[f"{m}_{c}"] = r[f"{m}_{c}"]
    return out


def estados_brutos(r: dict) -> dict[str, str]:
    return {X: B.estado_ub(_z(r.get(f"ub_{X.lower()}_z3")), _z(r.get(f"ub_{X.lower()}_bw")), r.get(f"ub_{X.lower()}_nat") or "erro") for X in "AB"}


def calls_por_modelo(calls: Path) -> dict[str, dict]:
    c: dict[str, dict] = defaultdict(lambda: {"reais": 0, "cache": 0, "tok_in": 0, "tok_out": 0, "modelo": ""})
    for ln in calls.open(encoding="utf-8"):
        if not ln.strip():
            continue
        d = json.loads(ln)
        if d.get("provider") == "fake":
            continue
        x = c[d["provider"]]
        x["modelo"] = d.get("model", "")
        if d.get("cached"):
            x["cache"] += 1
        else:
            x["reais"] += 1
            x["tok_in"] += _i(d.get("tokens_in"))
            x["tok_out"] += _i(d.get("tokens_out"))
    return dict(c)


def consolida(lote: Path, rodadas: list[Path], calls: Path | None, saida: str) -> None:
    base = {int(r["pair"]): r for r in csv.DictReader(lote.open(encoding="utf-8"))}
    reg = funde(rodadas)
    pares_llm = sorted({k[0] for k in reg})
    linhas = []
    for pid in sorted(base):
        r = base[pid]
        nat = r.get("nativo", "")
        v_man, c_man = r["veredito"], r.get("classe", "")
        v_base, c_base, v_llm, c_llm, quem = v_man, c_man, v_man, c_man, []
        ch = ci = ti = to = 0
        t_llm = 0.0
        if pid in pares_llm:
            est0 = estados_brutos(r)
            v_base, c_base, _ = B.compor_ub(est0["A"], est0["B"], None)
            est = dict(est0)
            for X in "AB":
                g = reg.get((pid, X))
                if not g:
                    continue
                t_llm += g["tempo_s"]
                for m in MODELOS:
                    ch += g.get(f"{m}_chamadas", 0)
                    ci += g.get(f"{m}_cache", 0)
                    ti += g.get(f"{m}_tok_in", 0)
                    to += g.get(f"{m}_tok_out", 0)
                if g["vencedor"]:
                    est[X] = "diverge"
                    quem.append(f"{X}:{g['vencedor']}")
            v_llm, c_llm, _ = B.compor_ub(est["A"], est["B"], None)
        linhas.append({
            "pair": pid, "rotulo": r.get("rotulo", ""), "nativo": nat, "no_conjunto_llm": int(pid in pares_llm),
            "veredito_base": v_base, "classe_base": c_base, "veredito_manual": v_man, "classe_manual": c_man,
            "veredito_llm": v_llm, "classe_llm": c_llm, "certificados_llm": " ".join(quem),
            "chamadas_reais": ch, "chamadas_cache": ci, "tok_in": ti, "tok_out": to, "tempo_llm_s": round(t_llm, 1),
            "veredito": v_llm, "classe": c_llm, "tempo_s": round(float(r.get("tempo_s") or 0) + t_llm, 1), "tempo_div_s": 0.0})
    campos = list(linhas[0])
    with Path(f"{saida}_pares.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=campos)
        w.writeheader()
        w.writerows(linhas)

    # por modelo
    tot = calls_por_modelo(calls) if calls and calls.exists() else None
    mods = []
    for m in MODELOS:
        rs = [g for g in reg.values() if g.get(f"{m}_chamadas") or g.get(f"{m}_cache") or g.get(f"{m}_resultado") == "certificou"]   # obteve resposta (um "rejeitado" também é gravado quando a tentativa falha por cota)
        sem_resp = [g for g in reg.values() if (g.get(f"{m}_estado") or g.get(f"{m}_resultado")) and g not in rs]            # só falhou: cota, 503 ou indisponível
        if not rs and not sem_resp and not (tot and m in tot):
            continue
        cert = [g for g in rs if g.get(f"{m}_resultado") == "certificou"]
        outros = [g for g in reg.values() if any(g.get(f"{o}_resultado") == "certificou" for o in MODELOS if o != m)]
        so_este = [g for g in cert if not any(g.get(f"{o}_resultado") == "certificou" for o in MODELOS if o != m)]
        reais = tot[m]["reais"] if tot and m in tot else sum(g.get(f"{m}_chamadas", 0) for g in rs)
        ti = tot[m]["tok_in"] if tot and m in tot else sum(g.get(f"{m}_tok_in", 0) for g in rs)
        to = tot[m]["tok_out"] if tot and m in tot else sum(g.get(f"{m}_tok_out", 0) for g in rs)
        mods.append({"modelo": m, "id_modelo": tot[m]["modelo"] if tot and m in tot else "", "programas_tentados": len(rs),
                     "programas_sem_resposta": len(sem_resp), "certificou": len(cert), "so_este_certificou": len(so_este), "chamadas_reais": reais,
                     "reutilizadas_do_cache": tot[m]["cache"] if tot and m in tot else "", "tok_in": ti, "tok_out": to,
                     "fonte_chamadas": "calls.jsonl" if tot and m in tot else "colunas das rodadas"})
    if mods:
        with Path(f"{saida}_modelos.csv").open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(mods[0]))
            w.writeheader()
            w.writerows(mods)

    # resumo
    prog = list(reg.values())
    quentes = [g for g in prog if str(g.get("quente")) == "1"]
    cert_prog = [g for g in prog if g["vencedor"]]
    print(f"programas no estágio LLM: {len(prog)} (em {len(pares_llm)} pares); com laço quente: {len(quentes)}; certificados: {len(cert_prog)}")
    print("\n== Por modelo (chamadas = respostas obtidas da API; falhas de cota não entram)")
    for x in mods:
        print(f"  {x['modelo']:<7} respondeu em {x['programas_tentados']:>3} programas (sem resposta por cota/indisponível: {x['programas_sem_resposta']}), certificou {x['certificou']:>3} (só ele: {x['so_este_certificou']}), "
              f"{x['chamadas_reais']} chamadas reais, tokens {x['tok_in']}/{x['tok_out']} [{x['fonte_chamadas']}]")
    uniao = len(cert_prog)
    print(f"  união dos modelos: {uniao} de {len(quentes)} programas com laço quente certificados")

    def painel(nome: str, ls: list[dict]) -> None:
        print(f"\n== {nome} ({len(ls)} pares)")
        print(f"{'variante':<9}{'acerto':>8}{'f.equiv':>9}{'f.dif':>7}{'indeciso':>10}{'sem ref.':>9}   veredito/classe")
        for v in ("base", "manual", "llm"):
            c = Counter(C.certo(l[f"veredito_{v}"], l["nativo"]) for l in ls)
            vc = Counter(f"{l[f'veredito_{v}']}{'/' + l[f'classe_{v}'] if l[f'classe_{v}'] else ''}" for l in ls)
            print(f"{v:<9}{c.get('acerto', 0):>8}{c.get('falsa_equiv', 0):>9}{c.get('falsa_dif', 0):>7}{c.get('indeciso', 0):>10}"
                  f"{c.get('sem_ref', 0):>9}   {dict(sorted(vc.items()))}")

    painel("Pares tratados pelo estágio LLM", [l for l in linhas if l["no_conjunto_llm"]])
    painel("Todos os pares", linhas)
    mud = [l for l in linhas if (l["veredito_base"], l["classe_base"]) != (l["veredito_llm"], l["classe_llm"])]
    print(f"\n== Pares cujo veredito mudou por causa do LLM (base -> llm): {len(mud)}")
    for l in mud:
        print(f"  par {l['pair']:>3}: {l['veredito_base']}{'/' + l['classe_base'] if l['classe_base'] else ''} -> "
              f"{l['veredito_llm']}{'/' + l['classe_llm'] if l['classe_llm'] else ''}  [{l['certificados_llm']}]  chamadas={l['chamadas_reais']}")
    dif = [l for l in linhas if l["no_conjunto_llm"] and (l["veredito_llm"], l["classe_llm"]) != (l["veredito_manual"], l["classe_manual"])]
    print(f"\n== Pares em que o LLM difere da tabela manual (llm vs manual): {len(dif)}")
    for l in dif:
        print(f"  par {l['pair']:>3}: manual={l['veredito_manual']}{'/' + l['classe_manual'] if l['classe_manual'] else ''}  "
              f"llm={l['veredito_llm']}{'/' + l['classe_llm'] if l['classe_llm'] else ''}  [{l['certificados_llm'] or 'sem certificado'}]")
    print(f"\nsaídas: {saida}_pares.csv" + (f", {saida}_modelos.csv" if mods else ""))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--lote", type=Path, required=True)
    ap.add_argument("--rodadas", type=Path, nargs="+", required=True)
    ap.add_argument("--calls", type=Path, default=None)
    ap.add_argument("--saida", default="mafec_llm")
    a = ap.parse_args()
    consolida(a.lote, a.rodadas, a.calls, a.saida)


if __name__ == "__main__":
    main()
