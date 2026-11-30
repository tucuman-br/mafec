"""A7: fuzzing diferencial (sem LLM, sem solver).

Executa A e B nativamente (clang ou gcc, UBSan em modo trap) sobre entradas ALEATÓRIAS uniformes do domínio
completo dos tipos, com semente fixa. Divergência de saída ou de UB -> NOT_EQUIVALENT (testemunha real).
Nenhuma divergência em N entradas -> EQUIVALENT, que é o que um fuzzer ingênuo afirmaria: é evidência, não
prova, e este baseline existe para medir a taxa de falsa equivalência dessa postura.
Diferente do pré-filtro do MAFEC, não há valores de borda, potências de 2 nem replay C2.
"""
from __future__ import annotations

import random

from mafec.auditor.c6_contract import type_bounds, with_domain
from mafec.baselines.common import BaselineResult, timed
from mafec.groundtruth.enumerate import TruthError, run_truth
from mafec.pairs import Pair
from mafec.types import Verdict

DEFAULT_BUDGET = 1 << 16
DEFAULT_SEED = 20260102


def random_ranges(pair: Pair, budget: int, seed: int) -> dict[str, list[tuple[int, int]]]:
    k = max(1, len(pair.spec.params))
    per = max(2, int(round(budget ** (1.0 / k))))
    rnd = random.Random(seed)
    out = {}
    for p in pair.spec.params:
        lo, hi = type_bounds(p.type)
        vals = sorted({rnd.randint(lo, hi) for _ in range(per)})
        out[p.name] = [(v, v) for v in vals]
    return out


def run(pair: Pair, cfg, clients=None, strip: bool = False, budget: int = DEFAULT_BUDGET,
        seed: int = DEFAULT_SEED) -> BaselineResult:
    def go() -> BaselineResult:
        rng = random_ranges(pair, budget, seed)
        syn = with_domain(pair, [], rng, "__a7")
        try:
            rec = run_truth(syn, cfg, persist=False, covers_domain=False, max_scan=max(budget * 2, 1 << 20))
        except TruthError as e:
            return BaselineResult("A7", Verdict.NOT_PROVEN, f"erro: {str(e)[:120]}")
        n = rec["scanned"]
        if rec["label"] == "not_equivalent":
            return BaselineResult("A7", Verdict.NOT_EQUIVALENT,
                                  "divergência: " + (rec["witnesses"] or [""])[0], 0,
                                  detail={"scanned": n, "witnesses": rec["witnesses"]})
        return BaselineResult("A7", Verdict.EQUIVALENT,
                              f"nenhuma divergência em {n} entradas aleatórias (evidência, não prova)", 0,
                              detail={"scanned": n, "claims_proof": False})
    return timed("A7", go)
