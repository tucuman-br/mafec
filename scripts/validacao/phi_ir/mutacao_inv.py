#!/usr/bin/env python3
"""mutacao_inv.py - concordancia do validador interno de invariantes (inv_ir) com o ESBMC, por MUTACAO.

Para cada par com laco: pega a invariante/variante MINERADAS (sem LLM, MinedClient), gera mutantes
(retirar um conjunto, +-1 numa constante, afrouxar um operador, trocar a variante) e, para CADA obrigacao
(INIT, STEP, TERM) de CADA mutante, roda o ESBMC (z3 + bitwuzla, como o loopproof) e o validador, em
separado (o loopproof para na primeira falha; aqui as tres obrigacoes sao comparadas sempre).

  concordam   : (VALIDA, proved) ou (INVALIDA, failed/ub)
  FALSO VETO  : INVALIDA com o ESBMC provando   <- o que nao pode acontecer
  lacuna      : VALIDA com o ESBMC reprovando    (o validador deixa o ESBMC decidir; aceitavel, mas e uma lacuna)
  indeterminado: NAO_DECIDIDO ou ESBMC unknown

Uso (raiz do repositorio, com o python do .venv):
  .venv/bin/python scripts/validacao/phi_ir/mutacao_inv.py --pairs pair_019,pair_020,pair_021,pair_022 \\
      --out-dir DIR [--max-mut 12] [--seed 1] [--timeout 30] [--dry] [--force]
Nunca sobrescreve: --out-dir deve ser novo (ou use --force).
"""
import argparse
import csv
import random
import re
import sys
import time
from collections import Counter
from pathlib import Path

LIT = re.compile(r"(?<![\w.])(\d+)(?![\w.])")


# ------------------------------------------------------------------ mutacao (funcoes puras, testaveis)
def muta_conjunto(c: str) -> list[tuple[str, str]]:
    """mutantes de UM conjunto (sintaxe do agente): +-1 em cada literal inteiro e afrouxamento de operador."""
    out = []
    for m in LIT.finditer(c):
        v = int(m.group(1))
        for d, tag in ((1, "+1"), (-1, "-1")):
            if v + d >= 0:
                out.append((f"const {v}{tag}", c[:m.start()] + str(v + d) + c[m.end():]))
    for a, b, tag in (("<=", "<", "<=->"), (">=", ">", ">=->"), ("==", "<=", "==-><="), ("<", "<=", "<-><=")):
        # primeira ocorrencia isolada do operador (nao confunde '<' com '<=' nem '==' com '<=')
        for mm in re.finditer(r"(?<![<>=!])" + re.escape(a) + r"(?![=])", c):
            out.append((f"op {tag}", c[:mm.start()] + b + c[mm.end():]))
            break
    return out


def variantes_v(v: str) -> list[tuple[str, str]]:
    return [("variante soma", f"({v}) + 1"), ("variante negada", f"-({v})"), ("variante constante", "0")]


def gera_mutantes(conj: list[str], var: str, rng: random.Random, max_mut: int):
    """-> [(id, descricao, invariante, variante)]; o 'base' (controle) vem sempre primeiro."""
    cand = []
    juntar = lambda cs: " && ".join(f"({x})" for x in cs)
    for j, c in enumerate(conj):
        if len(conj) > 1:
            cand.append((f"drop{j}", f"retira conjunto {j}: {c}", juntar(conj[:j] + conj[j + 1:]), var))
        for tag, mc in muta_conjunto(c):
            cand.append((f"c{j}_{tag.replace(' ', '')}", f"conjunto {j} ({c}): {tag}", juntar(conj[:j] + [mc] + conj[j + 1:]), var))
    for tag, mv in variantes_v(var):
        cand.append((tag.replace(" ", "_"), tag, juntar(conj), mv))
    rng.shuffle(cand)
    vistos, out = set(), []
    for ident, desc, inv, v in cand:
        if (inv, v) in vistos:
            continue
        vistos.add((inv, v))
        out.append((re.sub(r"\W+", "_", f"m{len(out):02d}_{ident}")[:60], desc, inv, v))
        if len(out) >= max_mut:
            break
    return [("base", "controle: invariante minerada", juntar(conj), var)] + out


def classifica(esbmc: str, val: str) -> str:
    if val == "NAO_DECIDIDO" or esbmc == "unknown":
        return "indeterminado"
    if val == "INVALIDA" and esbmc == "proved":
        return "FALSO VETO"
    if val == "VALIDA" and esbmc in ("failed", "ub"):
        return "lacuna"
    return "concordam"


# ------------------------------------------------------------------ execucao
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pairs", default="pair_019,pair_020,pair_021,pair_022")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--max-mut", type=int, default=12)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--timeout", type=int, default=30, help="s por obrigacao no ESBMC")
    ap.add_argument("--vtimeout", type=int, default=60, help="s por obrigacao no validador")
    ap.add_argument("--dry", action="store_true", help="so lista os mutantes (sem ESBMC nem validador)")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()

    from mafec.agents.invariants import ProposalError, allowed_names, to_c, validate_expr
    from mafec.auditor import invval
    from mafec.auditor import loopproof as LP
    from mafec.auditor.invgate import MinedClient, split_conjuncts
    from mafec.cli import _ensure_flags
    from mafec.config import ROOT, load_config
    from mafec.pairs import load_pair

    out = Path(a.out_dir)
    csv_path = out / "concordancia.csv"
    if csv_path.exists() and not a.force and not a.dry:
        sys.exit(f"{csv_path} ja existe (use outro --out-dir ou --force)")
    rows = []
    for pid in [p.strip() for p in a.pairs.split(",") if p.strip()]:
        cfg = load_config()
        _ensure_flags(cfg)
        cfg.loop_obligation_timeout_s = a.timeout
        work = out / pid
        work.mkdir(parents=True, exist_ok=True)
        pair = load_pair(ROOT / "benchmarks" / "pairs" / pid)
        side, info = LP._side_with_loop(pair, cfg, work)
        inv, var = MinedClient(cfg, info, pair.spec, work / "mined").propose()
        names = allowed_names(info)
        conj = split_conjuncts(inv, names)
        muts = gera_mutantes(conj, var, random.Random(f"{a.seed}-{pid}"), a.max_mut)
        print(f"=== {pid}: lado {side}; minerada: I = {inv} | V = {var}; {len(muts) - 1} mutantes + controle", flush=True)
        for mid, desc, minv, mvar in muts:
            try:
                inv_c, var_c = to_c(validate_expr(minv, names)), to_c(validate_expr(mvar, names))
            except ProposalError as e:
                print(f"  {mid}: descartado ({str(e)[:60]})")
                continue
            if a.dry:
                print(f"  {mid}: {desc}")
                continue
            for name in LP.OBLIGATIONS:
                d = work / mid
                d.mkdir(parents=True, exist_ok=True)
                f = d / f"obl_{name}.c"
                f.write_text(LP.obligation_source(info, pair.spec, name, inv_c, var_c), encoding="utf-8")
                t0 = time.monotonic()
                status, run, _sec = LP._prove(cfg, f, 2, name, f"{pid}_{mid}")
                te = time.monotonic() - t0
                esbmc = ("proved" if status.name == "UNSAT" else
                         ("failed" if "MAFEC_INV" in (run.violated_property or "") else "ub") if status.name == "SAT" else "unknown")
                v = invval.validar(f, timeout_s=a.vtimeout)
                cls = classifica(esbmc, v["veredito"])
                rows.append({"pair": pid, "mutante": mid, "descricao": desc, "obrigacao": name, "esbmc": esbmc,
                             "validador": v["veredito"], "motivo": v["motivo"], "classe": cls,
                             "t_esbmc": round(te, 2), "t_validador": v["tempo"]})
                print(f"  {mid:<34} {name:<5} esbmc={esbmc:<7} validador={v['veredito']:<13} {cls}", flush=True)
    if a.dry:
        return
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    c = Counter(r["classe"] for r in rows)
    print("\n=== resumo:", dict(c), f"de {len(rows)} comparacoes")
    veto = sum(r["validador"] == "INVALIDA" for r in rows)
    print(f"vetos do validador: {veto}; confirmados pelo ESBMC: {sum(r['validador'] == 'INVALIDA' and r['esbmc'] in ('failed', 'ub') for r in rows)}; "
          f"falsos vetos: {c['FALSO VETO']}")
    te, tv = sum(r["t_esbmc"] for r in rows), sum(r["t_validador"] for r in rows)
    print(f"tempo total: esbmc {te:.0f}s, validador {tv:.0f}s")
    print("csv:", csv_path)


if __name__ == "__main__":
    main()
