"""A8: verificação formal convencional (ESBMC sobre o miter, sem LLM).

Regras (ver docs/decisions.md, D1 e D2). Equivalência com UB observável:
  1. UB é pesquisado em cada programa isolado, dentro do domínio D.
  2. UB em exatamente um dos programas        -> NOT_EQUIVALENT (assimetria de UB).
  3. UB nos dois programas                    -> NOT_PROVEN (exige consulta conjunta, Etapa 4).
  4. Sem UB em nenhum, compara as saídas:
        SAT   -> NOT_EQUIVALENT (candidato; a reprodução por execução vem na Etapa 2)
        UNSAT -> EQUIVALENT (sob o domínio D e o limite de desenrolamento k)
  5. Qualquer UNKNOWN ou ERROR, inclusive limite k insuficiente -> NOT_PROVEN.
Este baseline não aplica a política do auditor nem as classes de confiança.
"""
from __future__ import annotations

from pathlib import Path

from mafec.config import Config
from mafec.encoder.miter import EQUIV_MSG, write_miter
from mafec.pairs import Pair
from mafec.solvers.esbmc_runner import run_esbmc
from mafec.types import CheckResult, EsbmcRun, Status, Verdict


def _not_proven(reason: str, k: int, pair: Pair, runs: list[EsbmcRun]) -> CheckResult:
    return CheckResult(Verdict.NOT_PROVEN, reason, k, list(pair.spec.domain), {}, runs)


def check_pair(pair: Pair, cfg: Config, unwind: int | None = None) -> CheckResult:
    k = unwind or pair.unwind or cfg.unwind
    src_a = pair.a_path.read_text(encoding="utf-8")
    src_b = pair.b_path.read_text(encoding="utf-8")
    work = Path(cfg.work_dir) / pair.id
    runs: list[EsbmcRun] = []

    def go(mode: str, flags: list[str]) -> EsbmcRun:
        f = write_miter(work / f"{mode}.c", src_a, src_b, pair.spec, mode,
                        pair.a_path.name, pair.b_path.name)
        run = run_esbmc(cfg, f, flags, k, mode, pair.id)
        runs.append(run)
        return run

    # 1) UB em cada programa isolado
    ub_a, ub_b = go("ub_a", cfg.flags_ub), go("ub_b", cfg.flags_ub)
    for r in (ub_a, ub_b):
        if r.status in (Status.UNKNOWN, Status.ERROR):
            why = r.error or "consulta de UB inconclusiva"
            return _not_proven(f"{r.query}: {why} (k={k})", k, pair, runs)
    found_a, found_b = ub_a.status is Status.SAT, ub_b.status is Status.SAT
    if found_a != found_b:
        who = "A" if found_a else "B"
        r = ub_a if found_a else ub_b
        return CheckResult(Verdict.NOT_EQUIVALENT,
                           f"assimetria de UB: só o programa {who} tem UB em D "
                           f"({r.violated_property})", k, list(pair.spec.domain),
                           r.counterexample, runs, kind="ub_asymmetry", ub_program=who)
    if found_a and found_b:
        return _not_proven("UB nos dois programas: assimetria exige consulta "
                           "conjunta (Etapa 4)", k, pair, runs)

    # 2) Equivalência de saídas, sem UB em nenhum dos dois
    eq = go("equiv", cfg.flags_equiv)
    if eq.status is Status.UNSAT:
        return CheckResult(Verdict.EQUIVALENT,
                           f"UNSAT: sem divergência em D com k={k} "
                           "(laços totalmente desenrolados)", k,
                           list(pair.spec.domain), {}, runs)
    if eq.status is Status.SAT:
        if eq.violated_property and EQUIV_MSG in eq.violated_property:
            return CheckResult(Verdict.NOT_EQUIVALENT,
                               "SAT: saídas diferentes (candidato, sem reprodução)",
                               k, list(pair.spec.domain), eq.counterexample, runs,
                               kind="output_divergence")
        return _not_proven(f"SAT em propriedade inesperada: {eq.violated_property}",
                           k, pair, runs)
    return _not_proven(f"equiv: {eq.error or eq.status.value} (k={k})", k, pair, runs)
