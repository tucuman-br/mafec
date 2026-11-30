"""Registro dos baselines: nome -> função (pair, cfg, clients) -> BaselineResult. A6 e A8 entram por adaptadores."""
from __future__ import annotations

import time

from mafec.baselines import a1_single_llm, a2_vote, a3_agents, a4_z3_free, a5_audit_refine, a7_fuzz
from mafec.baselines.common import BaselineResult
from mafec.types import Verdict

LLM_BASELINES = {"A1": a1_single_llm.run, "A2": a2_vote.run, "A3": a3_agents.run,
                 "A4": a4_z3_free.run, "A5": a5_audit_refine.run}
NAMES = ["A1", "A2", "A3", "A4", "A5", "A6", "A7", "A8"]


def run_a6(pair, cfg, clients, strip: bool = False) -> BaselineResult:
    from mafec import pipeline6
    t0 = time.monotonic()
    out = pipeline6.run_a6(pair.dir, cfg, clients, pair.spec.name, pair.id, conditional="never")
    r = out.result
    cl = r.confidence.value if r.confidence else "-"
    return BaselineResult("A6", r.verdict, f"classe {cl}: {r.reason}"[:300], 0, round(time.monotonic() - t0, 2),
                          {"confidence": cl})


def run_a8(pair, cfg, clients=None, strip: bool = False) -> BaselineResult:
    from mafec.baselines import a8_esbmc
    t0 = time.monotonic()
    from mafec.auditor.c6_contract import with_domain
    r = a8_esbmc.check_pair(with_domain(pair, []), cfg)    # domínio completo, como os demais (D34)
    return BaselineResult("A8", r.verdict, r.reason[:300], 0, round(time.monotonic() - t0, 2))


def get(name: str):
    n = name.upper()
    if n in LLM_BASELINES:
        return LLM_BASELINES[n]
    return {"A6": run_a6, "A7": a7_fuzz.run, "A8": run_a8}[n]


def needs_llm(name: str) -> bool:
    return name.upper() in LLM_BASELINES or name.upper() == "A6"
