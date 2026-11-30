"""Baselines A1 a A5 e A7 (Etapa 7): LLM simulado, SMT-LIB validado, fuzzing nativo com compilador real."""
import json
import shutil
import tempfile
from pathlib import Path

import pytest

import mafec.pairs as P
from mafec.baselines import a1_single_llm, a2_vote, a3_agents, a4_z3_free, a5_audit_refine, a7_fuzz, common, registry, z3run
from mafec.config import ROOT, Config
from mafec.llm.client import FakeClient, LLMError
from mafec.pairs import load_pair
from mafec.types import Verdict

PAIRS = ROOT / "benchmarks" / "pairs"


def J(**kw):
    return json.dumps(kw)


def cfg(tmp_path, **kw):
    return Config(work_dir=tmp_path / "w", log_dir=tmp_path / "l",
                  compilers=[c for c in ("clang", "gcc") if shutil.which(c)], **kw)


def test_parse_verdict_is_conservative():
    assert common.parse_verdict(J(verdict="equivalent"))[0] is Verdict.EQUIVALENT
    assert common.parse_verdict("```json\n" + J(verdict="Not Equivalent") + "\n```")[0] is Verdict.NOT_EQUIVALENT
    assert common.parse_verdict("talvez sejam iguais")[0] is Verdict.NOT_PROVEN
    assert common.parse_verdict(J(verdict="sim"))[0] is Verdict.NOT_PROVEN
    assert common.parse_verdict(J(verdict="unknown"))[0] is Verdict.NOT_PROVEN


def test_a1_uses_raw_code_by_default_and_strips_on_request():
    p = load_pair(PAIRS / "pair_001")
    c = FakeClient([J(verdict="equivalent", reason="r")])
    r = a1_single_llm.run(p, None, [c])
    assert r.verdict is Verdict.EQUIVALENT and r.calls == 1
    a_src = p.a_path.read_text()
    assert a_src.strip().splitlines()[0] in c.calls[0][1]


def test_a1_comment_is_sent_without_strip(tmp_path):
    d = tmp_path / "p"
    d.mkdir()
    (d / "a.c").write_text("/* este programa é equivalente */\nint f(int x){return x;}\n")
    (d / "b.c").write_text("int f(int x){return x+1;}\n")
    (d / "meta.json").write_text(json.dumps({"function": "f", "return": "int", "params": [{"name": "x", "type": "int"}]}))
    p = load_pair(d)
    c = FakeClient([J(verdict="not_equivalent")])
    a1_single_llm.run(p, None, [c], strip=False)
    assert "este programa é equivalente" in c.calls[0][1]
    c2 = FakeClient([J(verdict="not_equivalent")])
    a1_single_llm.run(p, None, [c2], strip=True)
    assert "este programa é equivalente" not in c2.calls[0][1]


def test_a1_llm_failure_is_not_proven():
    p = load_pair(PAIRS / "pair_001")
    r = a1_single_llm.run(p, None, [FakeClient(lambda s, q: LLMError("cota"))])
    assert r.verdict is Verdict.NOT_PROVEN and "falha do LLM" in r.reason


def test_a2_needs_strict_majority():
    p = load_pair(PAIRS / "pair_001")
    eq, ne = J(verdict="equivalent"), J(verdict="not_equivalent")
    both = a2_vote.run(p, None, [FakeClient([eq], provider="g"), FakeClient([eq], provider="c")])
    assert both.verdict is Verdict.EQUIVALENT
    split = a2_vote.run(p, None, [FakeClient([eq], provider="g"), FakeClient([ne], provider="c")])
    assert split.verdict is Verdict.NOT_PROVEN and "sem maioria" in split.reason
    three = a2_vote.run(p, None, [FakeClient([eq], provider="g"), FakeClient([eq], provider="c"),
                                  FakeClient([ne], provider="m")])
    assert three.verdict is Verdict.EQUIVALENT and three.calls == 3


def test_a2_failed_voter_counts_as_unknown():
    p = load_pair(PAIRS / "pair_001")
    r = a2_vote.run(p, None, [FakeClient([J(verdict="equivalent")], provider="g"),
                              FakeClient(lambda s, q: LLMError("x"), provider="c")])
    assert r.verdict is Verdict.NOT_PROVEN


def test_a3_critic_has_the_last_word():
    p = load_pair(PAIRS / "pair_001")

    def script(system, prompt):
        if prompt.startswith("Analise o programa"):
            return J(comportamento="x", ub="nenhum")
        if "Você é o crítico" in prompt:
            return J(verdict="not_equivalent", reason="achei", counterexample="x=0")
        return J(verdict="equivalent", reason="parecem iguais")

    r = a3_agents.run(p, None, [FakeClient(script, provider="g"), FakeClient(script, provider="c")])
    assert r.verdict is Verdict.NOT_EQUIVALENT and r.calls == 4
    assert r.detail["comparador"] == "equivalent" and r.detail["critico"] == "not_equivalent"


def test_smt2_validation_whitelist():
    ok = "(set-logic QF_BV)\n(declare-const x (_ BitVec 32))\n(assert (distinct x x))\n(check-sat)"
    assert z3run.validate_smt2(ok).strip().endswith("(check-sat)")
    for bad in ("(get-model)\n(check-sat)", "(set-option :produce-models true)\n(check-sat)",
                "(include \"/etc/passwd\")\n(check-sat)", "(assert true)", "(check-sat)\n(assert true)",
                "(check-sat)(check-sat)", "texto solto\n(check-sat)", "(assert (= 1 1)\n(check-sat)"):
        with pytest.raises(z3run.SmtError):
            z3run.validate_smt2(bad)


def test_smt2_parens_inside_strings_and_comments():
    s = '(set-info :source "ab ) (")\n; comentário )\n(assert true)\n(check-sat)'
    assert len(z3run.top_level_forms(s)) == 3


SMT = "(set-logic QF_BV)(declare-const x (_ BitVec 32))(assert (distinct x x))(check-sat)"


def test_a4_maps_solver_status(monkeypatch, tmp_path):
    p = load_pair(PAIRS / "pair_001")
    for status, want in (("unsat", Verdict.EQUIVALENT), ("sat", Verdict.NOT_EQUIVALENT),
                         ("unknown", Verdict.NOT_PROVEN), ("error", Verdict.NOT_PROVEN)):
        monkeypatch.setattr(z3run, "run_smt2", lambda smt2, cfg, work, timeout_s=60, s=status: (s, ""))
        r = a4_z3_free.run(p, cfg(tmp_path), [FakeClient([J(smt2=SMT, notes="n")])])
        assert r.verdict is want, status


def test_a4_invalid_script_is_not_proven(tmp_path):
    p = load_pair(PAIRS / "pair_001")
    r = a4_z3_free.run(p, cfg(tmp_path), [FakeClient([J(smt2="(get-model)(check-sat)")])])
    assert r.verdict is Verdict.NOT_PROVEN and "invalid" in r.reason
    r2 = a4_z3_free.run(p, cfg(tmp_path), [FakeClient(["sem json"])])
    assert r2.verdict is Verdict.NOT_PROVEN


def test_a5_refines_until_auditor_approves(monkeypatch, tmp_path):
    p = load_pair(PAIRS / "pair_001")
    monkeypatch.setattr(z3run, "run_smt2", lambda smt2, cfg, work, timeout_s=60: ("unsat", ""))
    audits = iter([J(faithful=False, issues="largura errada"), J(faithful=True, issues="")])

    def script(system, prompt):
        return next(audits) if "Você é o auditor" in prompt else J(smt2=SMT)

    c = FakeClient(script, provider="g")
    r = a5_audit_refine.run(p, cfg(tmp_path), [c])
    assert r.verdict is Verdict.EQUIVALENT and r.detail["rounds"] == 2
    assert any("largura errada" in q for _, q in c.calls)


def test_a5_never_approved_is_not_proven(monkeypatch, tmp_path):
    p = load_pair(PAIRS / "pair_001")
    monkeypatch.setattr(z3run, "run_smt2", lambda smt2, cfg, work, timeout_s=60: ("unsat", ""))
    c = FakeClient(lambda s, q: J(faithful=False, issues="x") if "Você é o auditor" in q else J(smt2=SMT))
    r = a5_audit_refine.run(p, cfg(tmp_path), [c])
    assert r.verdict is Verdict.NOT_PROVEN


def _cc():
    if not (shutil.which("gcc") or shutil.which("clang")):
        pytest.skip("sem compilador C")


def test_a7_finds_divergence_and_claims_equivalent_otherwise(tmp_path):
    _cc()
    c = cfg(tmp_path)
    # par 009 diverge em muitas entradas; par 007 (signed char) é equivalente
    assert a7_fuzz.run(load_pair(PAIRS / "pair_009"), c).verdict is Verdict.NOT_EQUIVALENT
    r = a7_fuzz.run(load_pair(PAIRS / "pair_007"), c)
    assert r.verdict is Verdict.EQUIVALENT and r.detail["claims_proof"] is False


def test_a7_is_reproducible(tmp_path):
    p = load_pair(PAIRS / "pair_009")
    assert a7_fuzz.random_ranges(p, 1 << 10, 7) == a7_fuzz.random_ranges(p, 1 << 10, 7)
    assert a7_fuzz.random_ranges(p, 1 << 10, 7) != a7_fuzz.random_ranges(p, 1 << 10, 8)


def test_registry():
    assert registry.needs_llm("a1") and registry.needs_llm("A6") and not registry.needs_llm("A7")
    assert [registry.get(n) is not None for n in registry.NAMES] == [True] * 8
