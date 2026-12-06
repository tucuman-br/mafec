"""C2: reprodução do contraexemplo em execução concreta (ameaça T5).

Regra (decisions.md, D7): um NOT_EQUIVALENT do solver só vira "não equivalente, classe A"
se a divergência for reproduzida nos programas compilados. Se não for reproduzida, o resultado
é rebaixado para INCONCLUSIVE, porque o modelo do solver e a execução discordam, e isso é um
sinal de erro de modelo ou de bug (T5, T6). Resultados EQUIVALENT não são tocados aqui
(dependem de C1, C3, vacuidade e segundo solver, Etapa 4).
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from mafec.config import Config
from mafec.encoder.miter import IN_PREFIX, MiterError
from mafec.pairs import Pair
from mafec.replay.runner import build_driver, compile_and_run
from mafec.types import (CheckResult, Confidence, ProgramRun, ReplayOutcome,
                         ReplayResult, Verdict)


def _plain_inputs(counterexample: dict[str, int]) -> dict[str, int]:
    return {k[len(IN_PREFIX):] if k.startswith(IN_PREFIX) else k: v
            for k, v in counterexample.items()}


def _describe(r: ProgramRun) -> str:
    if not r.compiled:
        return f"{r.name}: {r.error}"
    per = ", ".join(f"{cc}={v}" for cc, v in r.per_compiler.items())
    if r.timed_out:
        return f"{r.name}: timeout ({per})"
    if r.ub_detected:
        return f"{r.name}: UB observado [{','.join(r.ub_kinds) or '?'}] ({per})"
    return f"{r.name}: retorno {r.value} ({per})"


def replay_counterexample(pair: Pair, cfg: Config, res: CheckResult) -> ReplayResult:
    inputs = _plain_inputs(res.counterexample)
    missing = [p.name for p in pair.spec.params if p.name not in inputs]
    if missing:
        return ReplayResult(ReplayOutcome.INCONCLUSIVE,
                            f"contraexemplo sem valor para {missing}", inputs)
    work = Path(cfg.work_dir) / pair.id / "replay"
    runs = {}
    for tag, path in (("A", pair.a_path), ("B", pair.b_path)):
        try:
            drv = build_driver(path.read_text(encoding="utf-8"), pair.spec, tag,
                               inputs, path.name)
        except MiterError as e:
            return ReplayResult(ReplayOutcome.INCONCLUSIVE, str(e), inputs)
        runs[tag] = compile_and_run(cfg, drv, f"replay_{tag}", work, label=tag)
    ra, rb = runs["A"], runs["B"]
    base = dict(inputs=inputs, run_a=ra, run_b=rb)
    for r in (ra, rb):
        if not r.compiled or r.timed_out or r.error:
            return ReplayResult(ReplayOutcome.INCONCLUSIVE, r.error or _describe(r) + f" [{_describe(r)}]", **base)

    if res.kind == "ub_asymmetry":
        x, y = (ra, rb) if res.ub_program == "A" else (rb, ra)
        if x.ub_detected and not y.ub_detected:
            return ReplayResult(ReplayOutcome.CONFIRMED,
                                f"UB reproduzido só em {x.name}; {_describe(y)}", **base)
        return ReplayResult(ReplayOutcome.NOT_REPRODUCED,
                            f"esperado UB só em {x.name}; obtido {_describe(ra)} | {_describe(rb)}",
                            **base)

    # divergência de saída (consulta sem UB)
    if ra.ub_detected or rb.ub_detected:
        return ReplayResult(ReplayOutcome.INCONCLUSIVE,
                            "UB observado na execução, mas o ESBMC não o apontou: "
                            f"{_describe(ra)} | {_describe(rb)}", **base)
    if ra.value is not None and rb.value is not None and ra.value != rb.value:
        return ReplayResult(ReplayOutcome.CONFIRMED,
                            f"saídas diferentes: A={ra.value}, B={rb.value}", **base)
    return ReplayResult(ReplayOutcome.NOT_REPRODUCED,
                        f"saídas iguais na execução: {_describe(ra)} | {_describe(rb)}", **base)


def apply_c2(pair: Pair, cfg: Config, res: CheckResult) -> CheckResult:
    """Promove (classe A) ou rebaixa (INCONCLUSIVE: contraexemplo não reproduzido) um NOT_EQUIVALENT do solver."""
    if res.verdict is not Verdict.NOT_EQUIVALENT:
        return res
    rep = replay_counterexample(pair, cfg, res)
    if rep.outcome is ReplayOutcome.CONFIRMED:
        return replace(res, confidence=Confidence.A, replay=rep,
                       reason=f"{res.reason} | C2: {rep.detail}")
    return replace(res, verdict=Verdict.INCONCLUSIVE, confidence=None, replay=rep,
                   reason=f"C2 {rep.outcome.value}: {rep.detail} (solver: {res.reason})")
