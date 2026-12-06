"""Regras de veto da política de decisão (sem ESBMC, sem compilador)."""
import pytest

from mafec.auditor.policy import Evidence, decide
from mafec.types import Confidence, ReplayOutcome, Verdict

EQ, NE, NP = Verdict.EQUIVALENT, Verdict.NOT_EQUIVALENT, Verdict.NOT_PROVEN


def d(**kw):
    solver = kw.pop("solver")
    return decide(Evidence(solver=solver, **kw))


def test_equivalent_with_two_solvers_and_vacuity_is_class_a():
    r = d(solver=EQ, vacuity=True, second_solver="agree")
    assert (r.verdict, r.confidence) == (EQ, Confidence.A)


def test_equivalent_without_second_solver_is_class_b():
    r = d(solver=EQ, vacuity=True, second_solver="unavailable")
    assert (r.verdict, r.confidence) == (EQ, Confidence.B)


@pytest.mark.parametrize("vac", [False, None])
def test_vacuity_veto(vac):
    r = d(solver=EQ, vacuity=vac, second_solver="agree")
    assert r.verdict is Verdict.INCONCLUSIVE and "V-VACUO" in r.vetoes


def test_second_solver_disagreement_vetoes_equivalent():
    r = d(solver=EQ, vacuity=True, second_solver="disagree")
    assert r.verdict is Verdict.INCONCLUSIVE and "V-SOLVER2" in r.vetoes


def test_guard_and_region_vetoes_beat_everything():
    for kw, code in (({"guard_ok": False}, "V-GUARDA"), ({"regions_verified": False}, "V-REGIAO")):
        r = d(solver=EQ, vacuity=True, second_solver="agree", **kw)
        assert r.verdict is Verdict.INCONCLUSIVE and code in r.vetoes


def test_not_equivalent_needs_replay():
    assert d(solver=NE, replay=ReplayOutcome.CONFIRMED).confidence is Confidence.A
    for rp in (ReplayOutcome.NOT_REPRODUCED, ReplayOutcome.INCONCLUSIVE, None):
        r = d(solver=NE, replay=rp)
        assert r.verdict is Verdict.INCONCLUSIVE and "V-REPLAY" in r.vetoes


def test_class_c_hints_never_change_the_verdict():
    base = d(solver=EQ, vacuity=True, second_solver="agree")
    hinted = d(solver=EQ, vacuity=True, second_solver="agree", hints_c=["LLM acha que difere"])
    assert (hinted.verdict, hinted.confidence) == (base.verdict, base.confidence)
    r = d(solver=NP, hints_c=["LLM diz equivalente"])
    assert r.verdict is NP


def test_never_equivalent_unless_solver_said_so():
    for v in (NE, NP):
        r = d(solver=v, vacuity=True, second_solver="agree", replay=ReplayOutcome.CONFIRMED)
        assert r.verdict is not EQ


def test_vacuity_can_be_disabled_by_config_only():
    r = decide(Evidence(solver=EQ, vacuity=None, second_solver="agree"), require_vacuity=False)
    assert r.verdict is EQ


# --- INCONCLUSIVE x NOT_PROVEN e separação SAT/UNSAT (diretrizes do orientador, 2026-12) ---
from mafec.auditor.policy import decide_sat, decide_unsat  # noqa: E402


def test_sat_confirmed_is_not_equivalent_class_a():
    d = decide_sat(Evidence(solver=Verdict.NOT_EQUIVALENT, replay=ReplayOutcome.CONFIRMED))
    assert d.verdict is Verdict.NOT_EQUIVALENT and d.confidence is Confidence.A


@pytest.mark.parametrize("rep", [ReplayOutcome.NOT_REPRODUCED, ReplayOutcome.INCONCLUSIVE, None])
def test_sat_not_reproduced_is_inconclusive(rep):
    d = decide_sat(Evidence(solver=Verdict.NOT_EQUIVALENT, replay=rep))
    assert d.verdict is Verdict.INCONCLUSIVE and d.vetoes == ["V-REPLAY"]


@pytest.mark.parametrize("kw,code", [
    ({"vacuity": False}, "V-VACUO"), ({"second_solver": "disagree", "vacuity": True}, "V-SOLVER2"),
    ({"loop_dynamic": "fail", "vacuity": True}, "V-LOOP")])
def test_unsat_conflicts_are_inconclusive(kw, code):
    d = decide_unsat(Evidence(solver=Verdict.EQUIVALENT, **kw))
    assert d.verdict is Verdict.INCONCLUSIVE and d.vetoes == [code]


@pytest.mark.parametrize("kw,code", [({"guard_ok": False}, "V-GUARDA"), ({"regions_verified": False}, "V-REGIAO")])
def test_unsat_without_coverage_is_inconclusive(kw, code):
    d = decide(Evidence(solver=Verdict.EQUIVALENT, vacuity=True, **kw))
    assert d.verdict is Verdict.INCONCLUSIVE and d.vetoes == [code]


def test_only_solver_silence_is_not_proven():
    assert decide(Evidence(solver=Verdict.NOT_PROVEN)).verdict is Verdict.NOT_PROVEN
    assert decide(Evidence(solver=Verdict.NOT_PROVEN, c1_ok=False)).verdict is Verdict.INCONCLUSIVE
