"""A4: agentes integrados ao Z3, com FORMALIZAÇÃO LIVRE feita pelo LLM.

O LLM traduz os dois programas para SMT-LIB 2 e o Z3 decide. Diferente do MAFEC, nada garante que a
fórmula represente o programa (ameaça T1): o miter não é gerado por código e não há C1, replay, guarda,
vacuidade nem segundo solver. unsat -> EQUIVALENT, sat -> NOT_EQUIVALENT (sem reprodução), resto -> NOT_PROVEN.
"""
from __future__ import annotations

from pathlib import Path

from mafec.baselines import z3run
from mafec.baselines.common import (DEFINICAO, BaselineResult, ask, extract_json, programs_block,
                                    signature, sources, timed)
from mafec.pairs import Pair
from mafec.types import Verdict

FORM_FORMATO = ('{"smt2": "script SMT-LIB 2 completo", "notes": "como você modelou UB e os tipos"}\n'
                "Regras do script: use (_ BitVec N) com a largura exata de cada tipo; declare as entradas com "
                "declare-const; defina o resultado de A e de B com define-fun; faça (assert (distinct ra rb)) "
                "(ou a condição de divergência que você julgar correta) e termine com (check-sat). "
                "Só os comandos set-logic, set-info, declare-const, declare-fun, define-fun, define-sort, "
                "assert e check-sat são aceitos.")


def formalize_prompt(a: str, b: str, sig: str, feedback: str = "") -> str:
    extra = f"\nProblema da tentativa anterior: {feedback}\nCorrija.\n" if feedback else ""
    return (f"{DEFINICAO}\n\n{programs_block(a, b, sig)}\nTraduza o problema 'A e B diferem para alguma entrada?' "
            f"para SMT-LIB 2.{extra}\nFormato da resposta: {FORM_FORMATO}")


def solve(text: str, cfg, work: Path) -> tuple[str, str, str]:
    """-> (status, detalhe, smt2 validado). status: sat|unsat|unknown|error|invalid."""
    d = extract_json(text)
    if d is None or not isinstance(d.get("smt2"), str):
        return "invalid", "resposta sem campo smt2", ""
    try:
        smt2 = z3run.validate_smt2(d["smt2"])
    except z3run.SmtError as e:
        return "invalid", str(e), ""
    st, det = z3run.run_smt2(smt2, cfg, work)
    return st, det, smt2


def to_verdict(status: str) -> Verdict:
    return {"unsat": Verdict.EQUIVALENT, "sat": Verdict.NOT_EQUIVALENT}.get(status, Verdict.NOT_PROVEN)


def run_text(a: str, b: str, sig: str, client, cfg, work: Path) -> BaselineResult:
    st, det, _ = solve(ask(client, formalize_prompt(a, b, sig)), cfg, work)
    return BaselineResult("A4", to_verdict(st), f"z3: {st} {det}".strip(), 1,
                          detail={"status": st, "provider": client.provider})


def run(pair: Pair, cfg, clients, strip: bool = False) -> BaselineResult:
    if not clients:
        return BaselineResult("A4", Verdict.NOT_PROVEN, "sem LLM configurado")
    a, b = sources(pair, strip)
    return timed("A4", run_text, a, b, signature(pair), clients[0], cfg, Path(cfg.work_dir) / pair.id / "a4")
