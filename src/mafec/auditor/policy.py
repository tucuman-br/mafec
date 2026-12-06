"""Política de decisão do auditor (Etapa 4a): evidências entram, veredito e classe saem.

Dois vereditos "sem decisão", com semântica distinta:
  inconclusive  há evidências CONTRADITÓRIAS (um verificador diz SAT e outro UNSAT, ou o contraexemplo
                do solver não se reproduz na execução concreta). Não é falha de classe: é um estado explícito.
  not_proven    SOMENTE falta de resposta do verificador: timeout, UNKNOWN, erro de ferramenta, limite de regiões.
                Rejeição pela C1 (fora do escopo) e guarda T4/regiões (prova que não cobre D) são inconclusive.

O resultado SAT do solver (contraexemplo) e o UNSAT (prova) são reavaliados por funções distintas:
  decide_sat    o contraexemplo precisa ser reproduzido por execução concreta (C2):
                  confirmado -> not_equivalent (classe A); não reproduzido/inconclusivo -> inconclusive (V-REPLAY).
  decide_unsat  a prova só vale se passar por: guarda T4 (V-GUARDA), regiões (V-REGIAO), execução nativa
                das invariantes (V-LOOP), vacuidade (V-VACUO) e segundo solver (V-SOLVER2: discordância -> inconclusive).
A política só pode REBAIXAR um veredito do solver, nunca promovê-lo sem prova.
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


def _inconclusive(code: str, why: str) -> Decision:
    return Decision(Verdict.INCONCLUSIVE, None, f"{code}: {why}", [code])


def _not_proven(code: str, why: str) -> Decision:
    return Decision(Verdict.NOT_PROVEN, None, f"veto {code}: {why}", [code])


def decide_sat(ev: Evidence) -> Decision:
    """Contraexemplo do solver: só vale se reproduzido em execução concreta."""
    if ev.replay is ReplayOutcome.CONFIRMED:
        return Decision(Verdict.NOT_EQUIVALENT, Confidence.A, "divergência reproduzida em execução concreta", [])
    got = ev.replay.value if ev.replay else "sem replay"
    return _inconclusive("V-REPLAY", f"SAT sem reprodução concreta ({got}): contraexemplo possivelmente espúrio")


def decide_unsat(ev: Evidence, *, require_second_solver_for_a: bool = True,
                 require_vacuity: bool = True) -> Decision:
    """Prova (UNSAT): reavaliada por guarda T4, regiões, invariantes, vacuidade e 2º solver."""
    if not ev.guard_ok:
        return _inconclusive("V-GUARDA", "UNSAT não vale em D: domínio estreitado sem justificativa")
    if not ev.regions_verified:
        return _inconclusive("V-REGIAO", "UNSAT não vale em D: região de exclusão sem verificação exaustiva")
    if ev.loop_dynamic == "fail":
        return _inconclusive("V-LOOP", "UNSAT do solver, mas a execução nativa viola a invariante ou a variante do laço")
    if ev.vacuity is False or (ev.vacuity is None and require_vacuity):
        return _inconclusive("V-VACUO", "UNSAT possivelmente vácuo: testes de vacuidade falharam ou não rodaram")
    if ev.second_solver == "disagree":
        return _inconclusive("V-SOLVER2", "um solver diz UNSAT e o outro SAT")
    if ev.loop_dynamic == "inconclusive":
        return Decision(Verdict.EQUIVALENT, Confidence.B, "laço: execução nativa inconclusiva (poucas amostras): classe B", [])
    if ev.second_solver == "agree":
        return Decision(Verdict.EQUIVALENT, Confidence.A, "dois solvers concordam; vacuidade ok", [])
    if require_second_solver_for_a:
        return Decision(Verdict.EQUIVALENT, Confidence.B,
                        "um solver só (segundo indisponível/inconclusivo): classe B", [])
    return Decision(Verdict.EQUIVALENT, Confidence.A, "vacuidade ok (segundo solver dispensado)", [])


def decide(ev: Evidence, *, require_second_solver_for_a: bool = True,
           require_vacuity: bool = True) -> Decision:
    if not ev.c1_ok:
        return _inconclusive("V-C1", "código rejeitado pela verificação estrutural (fora do escopo)")
    if ev.solver is Verdict.NOT_EQUIVALENT:
        if not ev.guard_ok:
            return _inconclusive("V-GUARDA", "UNSAT não vale em D: domínio estreitado sem justificativa")
        if not ev.regions_verified:
            return _inconclusive("V-REGIAO", "UNSAT não vale em D: região de exclusão sem verificação exaustiva")
        return decide_sat(ev)
    if ev.solver is Verdict.EQUIVALENT:
        return decide_unsat(ev, require_second_solver_for_a=require_second_solver_for_a,
                            require_vacuity=require_vacuity)
    # sem conclusão do solver: timeout, UNKNOWN, erro
    return Decision(Verdict.NOT_PROVEN, None, "solver sem conclusão (timeout, UNKNOWN ou erro)", [])
