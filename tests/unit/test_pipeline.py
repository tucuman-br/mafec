"""Fluxo do auditor com um ESBMC FALSO (script por consulta). Testa o controle de fluxo e os vetos,
não o ESBMC real (isso é o teste de integração). Precisa de gcc ou clang para as regiões e o replay."""
import shutil
import tempfile
from pathlib import Path

import pytest

import mafec.auditor.pipeline as PL
import mafec.pairs as P
from mafec.config import ROOT, Config
from mafec.pairs import load_pair
from mafec.types import Confidence, EsbmcRun, Status, Verdict

PAIRS = ROOT / "benchmarks" / "pairs"


def _cfg(**kw):
    if not (shutil.which("gcc") or shutil.which("clang")):
        pytest.skip("sem compilador C")
    d = Path(tempfile.mkdtemp())
    P.TRUTH_DIR = d / "gt"
    return Config(work_dir=d / "tmp", log_dir=d / "logs",
                  compilers=[c for c in ("clang", "gcc") if shutil.which(c)], **kw)


def _run(status, query, prop=None, ce=None):
    return EsbmcRun(query, status, [], 0 if status is Status.UNSAT else 1, 0.0, prop, False, ce or {}, "", "")


def fake_011(overrides=None):
    """Simula o ESBMC no par 011: UB (y==0) nos dois programas; saídas iguais fora disso."""
    overrides = overrides or {}
    calls = []

    def fake(cfg, c_file, flags, unwind, query, tag, solver=None):
        text = Path(c_file).read_text()
        calls.append((query, solver))
        key = (query.split("_x")[0], solver)
        if key in overrides:
            return overrides[key]
        excluded = "!((mafec_in_y ==" in text      # só a região y==0 cobre todo o UB
        if query.startswith("ub_"):
            if excluded:
                return _run(Status.UNSAT, query)
            return _run(Status.SAT, query, "division by zero", {"mafec_in_x": 3, "mafec_in_y": 0})
        if query.startswith("reach"):
            return _run(Status.UNSAT, query) if "assume(0)" in text else \
                _run(Status.SAT, query, "MAFEC_REACH")
        return _run(Status.UNSAT, query)          # equiv e A x A
    fake.calls = calls
    return fake


def test_pair_011_becomes_equivalent_class_a(monkeypatch):
    f = fake_011()
    monkeypatch.setattr(PL, "run_esbmc", f)
    res = PL.audit_pair(load_pair(PAIRS / "pair_011"), _cfg())
    assert res.verdict is Verdict.EQUIVALENT and res.confidence is Confidence.A, res.reason
    names = [c["check"] for c in res.checks]
    assert "região" in names and "V1 domínio satisfatível" in names and "V2 A×A" in names
    assert any(s == "bitwuzla" for _, s in f.calls)


def test_second_solver_disagreement_vetoes(monkeypatch):
    f = fake_011({("equiv", "bitwuzla"): _run(Status.SAT, "equiv", "MAFEC_EQUIV", {"mafec_in_x": 1, "mafec_in_y": 1})})
    monkeypatch.setattr(PL, "run_esbmc", f)
    res = PL.audit_pair(load_pair(PAIRS / "pair_011"), _cfg())
    assert res.verdict is Verdict.INCONCLUSIVE and "V-SOLVER2" in res.reason


def test_second_solver_unavailable_gives_class_b(monkeypatch):
    f = fake_011({("ub_a", "bitwuzla"): _run(Status.ERROR, "ub_a")})
    monkeypatch.setattr(PL, "run_esbmc", f)
    res = PL.audit_pair(load_pair(PAIRS / "pair_011"), _cfg())
    assert res.verdict is Verdict.EQUIVALENT and res.confidence is Confidence.B


def test_vacuous_domain_vetoes(monkeypatch):
    f = fake_011({("reach", None): _run(Status.UNSAT, "reach")})
    monkeypatch.setattr(PL, "run_esbmc", f)
    res = PL.audit_pair(load_pair(PAIRS / "pair_011"), _cfg())
    assert res.verdict is Verdict.INCONCLUSIVE and "V-VACUO" in res.reason


def test_harness_failing_on_a_times_a_vetoes(monkeypatch):
    f = fake_011({("equiv", None): _run(Status.UNSAT, "equiv")})
    orig = f

    def fake(cfg, c_file, flags, unwind, query, tag, solver=None):
        if query.startswith("aa_equiv"):
            return _run(Status.SAT, query, "MAFEC_EQUIV", {"mafec_in_x": 0, "mafec_in_y": 1})
        return orig(cfg, c_file, flags, unwind, query, tag, solver)
    monkeypatch.setattr(PL, "run_esbmc", fake)
    res = PL.audit_pair(load_pair(PAIRS / "pair_011"), _cfg())
    assert res.verdict is Verdict.INCONCLUSIVE and "V-VACUO" in res.reason


def test_ub_in_both_not_isolable_is_not_proven(monkeypatch):
    monkeypatch.setattr(PL, "run_esbmc", fake_011())
    res = PL.audit_pair(load_pair(PAIRS / "pair_011"), _cfg(max_region_scan=10))
    assert res.verdict is Verdict.NOT_PROVEN and "região" in res.reason.lower()


def test_ub_asymmetry_is_confirmed_by_replay(monkeypatch):
    def fake(cfg, c_file, flags, unwind, query, tag, solver=None):
        if query == "ub_a":
            return _run(Status.UNSAT, query)
        if query == "ub_b":
            return _run(Status.SAT, query, "division by zero", {"mafec_in_x": 1, "mafec_in_y": 0})
        return _run(Status.UNSAT, query)
    monkeypatch.setattr(PL, "run_esbmc", fake)
    res = PL.audit_pair(load_pair(PAIRS / "pair_010"), _cfg())
    assert res.verdict is Verdict.NOT_EQUIVALENT and res.confidence is Confidence.A


def test_spurious_solver_counterexample_is_downgraded(monkeypatch):
    def fake(cfg, c_file, flags, unwind, query, tag, solver=None):
        if query.startswith("ub_"):
            return _run(Status.UNSAT, query)
        return _run(Status.SAT, query, "MAFEC_EQUIV", {"mafec_in_x": 2})   # pair_003: x=2 dá 1 e 1
    monkeypatch.setattr(PL, "run_esbmc", fake)
    res = PL.audit_pair(load_pair(PAIRS / "pair_003"), _cfg())
    assert res.verdict is Verdict.INCONCLUSIVE and "V-REPLAY" in res.reason


def test_unknown_in_ub_query_is_not_proven(monkeypatch):
    def fake(cfg, c_file, flags, unwind, query, tag, solver=None):
        return _run(Status.UNKNOWN, query)
    monkeypatch.setattr(PL, "run_esbmc", fake)
    res = PL.audit_pair(load_pair(PAIRS / "pair_001"), _cfg())
    assert res.verdict is Verdict.NOT_PROVEN


def test_region_divergence_found_natively_becomes_not_equivalent(monkeypatch):
    """pair_010 com um ESBMC que só enxerga UB nos dois: a região y==0 revela a assimetria."""
    def fake(cfg, c_file, flags, unwind, query, tag, solver=None):
        if query.startswith("ub_"):
            return _run(Status.SAT, query, "division by zero", {"mafec_in_x": 1, "mafec_in_y": 0})
        return _run(Status.UNSAT, query)
    monkeypatch.setattr(PL, "run_esbmc", fake)
    res = PL.audit_pair(load_pair(PAIRS / "pair_010"), _cfg())
    assert res.verdict is Verdict.NOT_EQUIVALENT and res.confidence is Confidence.A


def test_hostile_source_is_vetoed_by_c1_before_any_solver(monkeypatch):
    """#ifdef __ESBMC__ mostraria um código ao verificador e outro à execução: C1 veta, o ESBMC nem roda."""
    import json
    called = []
    monkeypatch.setattr(PL, "run_esbmc", lambda *a, **k: called.append(1))
    d = Path(tempfile.mkdtemp()) / "pair_h"
    d.mkdir()
    (d / "a.c").write_text("int f(int x) { return x; }")
    (d / "b.c").write_text("#ifdef __ESBMC__\nint f(int x) { return x; }\n#else\nint f(int x) { return 0; }\n#endif\n")
    (d / "meta.json").write_text(json.dumps({"id": "pair_h", "function": "f", "return": "int",
                                              "params": [{"name": "x", "type": "int"}]}))
    res = PL.audit_pair(load_pair(d), _cfg())
    assert res.verdict is Verdict.INCONCLUSIVE and "V-C1" in res.reason and not called


def test_second_solver_cex_confirmed_by_replay_prevails_over_unsat(monkeypatch):
    # pair_003: x=3 dá saídas diferentes? usa o contraexemplo do 2º solver; só vale se o replay confirmar
    f = fake_011({("equiv", "bitwuzla"): _run(Status.SAT, "equiv", "MAFEC_EQUIV", {"mafec_in_x": 1, "mafec_in_y": 1})})
    monkeypatch.setattr(PL, "run_esbmc", f)
    res = PL.audit_pair(load_pair(PAIRS / "pair_011"), _cfg())
    # em pair_011 o replay de (1,1) não reproduz: segue inconclusivo, com a trilha do replay do 2º solver
    assert res.verdict is Verdict.INCONCLUSIVE
    assert any(c["check"] == "C2 replay (2º solver)" for c in res.checks)
