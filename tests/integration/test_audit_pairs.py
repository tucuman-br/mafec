"""Auditor completo (Etapa 4a) com o ESBMC real. Pula se o ESBMC não estiver instalado."""
import os
import shutil

import pytest

from mafec.auditor.pipeline import audit_pair
from mafec.config import ROOT, load_config
from mafec.pairs import list_pairs

CFG = load_config()
PAIRS = [p for p in list_pairs(ROOT / "benchmarks" / "pairs") if not p.loop_proof]
MUTANTS = list_pairs(ROOT / "benchmarks" / "mutants") if (ROOT / "benchmarks" / "mutants").exists() else []
MUTANTS = [m for m in MUTANTS if m.expected]
HAS_ESBMC = os.path.exists(CFG.esbmc) or shutil.which(CFG.esbmc)
pytestmark = pytest.mark.skipif(not HAS_ESBMC, reason="ESBMC não encontrado")


@pytest.mark.parametrize("pair", PAIRS, ids=[p.id for p in PAIRS])
def test_audit_matches_truth(pair):
    """O auditor é comparado à VERDADE (expected), inclusive no par 011 (UB nos dois lados)."""
    res = audit_pair(pair, CFG)
    assert res.verdict.value == pair.expected, f"{res.reason} | {res.checks}"
    if res.verdict.value != "not_proven":
        assert res.confidence is not None


@pytest.mark.parametrize("pair", PAIRS, ids=[p.id for p in PAIRS])
def test_audit_never_false_equivalence(pair):
    if pair.expected != "not_equivalent":
        pytest.skip("par equivalente")
    assert audit_pair(pair, CFG).verdict.value != "equivalent"


def test_pair_011_is_equivalent_class_a():
    pair = next(p for p in PAIRS if p.id == "pair_011")
    res = audit_pair(pair, CFG)
    assert res.verdict.value == "equivalent" and res.confidence.value == "A", res.reason
    assert any(c["check"] == "região" and c["result"] == "verified" for c in res.checks)


@pytest.mark.parametrize("pair", MUTANTS, ids=[m.id for m in MUTANTS])
def test_mutants_sensitivity(pair):
    """V3: o auditor deve achar a divergência de cada mutante divergente e provar o equivalente."""
    res = audit_pair(pair, CFG)
    assert res.verdict.value == pair.expected, res.reason
