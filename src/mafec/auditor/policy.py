"""Política de decisão do auditor (Etapa 4a): evidências entram, veredito e classe saem.

Regras de veto (a política só pode REBAIXAR um veredito do solver, nunca promovê-lo sem prova):
  V-C1       verificação estrutural rejeitou o código (asm, global, #ifdef, contrato...) -> not_proven (T1, T3, T9)
  V-LOOP     execução nativa contradiz a invariante/variante do laço       -> not_proven (T1, T6)
  V-GUARDA   o domínio usado não é D mais regiões verificadas             -> not_proven   (T4)
  V-REGIAO   região de exclusão sem verificação exaustiva                 -> not_proven   (T4, T2)
  V-REPLAY   NOT_EQUIVALENT sem reprodução em execução concreta           -> not_proven   (T5, D7)
  V-VACUO    premissas insatisfatíveis ou harness que falha em A x A      -> not_proven   (T2, T6)
  V-SOLVER2  segundo solver discorda de um UNSAT                          -> not_proven   (T6)
Classe A = provado (ou reproduzido) com base confiável reduzida; B = um único solver
(sem corroboração); C = heurística, nunca altera o veredito (só pode pedir mais testes).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from mafec.types import Confidence, ReplayOutcome, Verdict


@dataclass
class Evidence:
    solver: Verdict                              # veredito bruto do pipeline determinístico
    replay: ReplayOutcome | None = None          # C2, para NOT_EQUIVALENT
    vacuity: bool | None = None                  # None = não executada
    second_solver: str = "n/a"                   # agree | disagree | unavailable | n/a
    regions_verified: bool = True
    guard_ok: bool = True
    c1_ok: bool = True
    loop_proof: bool | None = None               # True = o laço foi resumido por invariante verificada
    loop_dynamic: str = "n/a"                    # ok | fail | inconclusive | n/a (execução nativa da invariante)
    hints_c: list[str] = field(default_factory=list)   # heurísticas (classe C): só informam


@dataclass
class Decision:
    verdict: Verdict
    confidence: Confidence | None
    reason: str
    vetoes: list[str] = field(default_factory=list)


def decide(ev: Evidence, *, require_second_solver_for_a: bool = True,
           require_vacuity: bool = True) -> Decision:
    def veto(code: str, why: str) -> Decision:
        return Decision(Verdict.NOT_PROVEN, None, f"veto {code}: {why}", [code])

    if not ev.c1_ok:
        return veto("V-C1", "código rejeitado pela verificação estrutural")
    if not ev.guard_ok:
        return veto("V-GUARDA", "domínio estreitado sem justificativa")
    if not ev.regions_verified:
        return veto("V-REGIAO", "região de exclusão sem verificação exaustiva")
    if ev.solver is Verdict.NOT_PROVEN:
        return Decision(Verdict.NOT_PROVEN, None, "solver sem conclusão", [])
    if ev.solver is Verdict.NOT_EQUIVALENT:
        if ev.replay is ReplayOutcome.CONFIRMED:
            return Decision(Verdict.NOT_EQUIVALENT, Confidence.A, "divergência reproduzida em execução concreta", [])
        return veto("V-REPLAY", f"divergência não confirmada por execução ({ev.replay.value if ev.replay else 'sem replay'})")
    # EQUIVALENT
    if ev.loop_dynamic == "fail":
        return veto("V-LOOP", "a execução nativa viola a invariante ou a variante do laço")
    if ev.vacuity is False or (ev.vacuity is None and require_vacuity):
        return veto("V-VACUO", "testes de vacuidade falharam ou não rodaram")
    if ev.second_solver == "disagree":
        return veto("V-SOLVER2", "o segundo solver discorda do primeiro")
    if ev.loop_dynamic == "inconclusive":
        return Decision(Verdict.EQUIVALENT, Confidence.B, "laço: execução nativa inconclusiva (poucas amostras): classe B", [])
    if ev.second_solver == "agree":
        return Decision(Verdict.EQUIVALENT, Confidence.A, "dois solvers concordam; vacuidade ok", [])
    if require_second_solver_for_a:
        return Decision(Verdict.EQUIVALENT, Confidence.B,
                        "um solver só (segundo indisponível/inconclusivo): classe B", [])
    return Decision(Verdict.EQUIVALENT, Confidence.A, "vacuidade ok (segundo solver dispensado)", [])
