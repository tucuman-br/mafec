"""Integração com o ESBMC real. Pula se o ESBMC não estiver instalado."""
import os
import shutil

import pytest

from mafec.baselines.a8_esbmc import check_pair
from mafec.config import ROOT, load_config
from mafec.pairs import list_pairs

CFG = load_config()
PAIRS = [p for p in list_pairs(ROOT / "benchmarks" / "pairs") if not p.loop_proof]
HAS_ESBMC = os.path.exists(CFG.esbmc) or shutil.which(CFG.esbmc)
pytestmark = pytest.mark.skipif(not HAS_ESBMC, reason="ESBMC não encontrado")


@pytest.mark.parametrize("pair", PAIRS, ids=[p.id for p in PAIRS])
def test_pair_matches_expected(pair):
    res = check_pair(pair, CFG)
    assert res.verdict.value == pair.bench_expected, f"{res.reason} | logs: {[r.log_path for r in res.runs]}"


@pytest.mark.parametrize("pair", PAIRS, ids=[p.id for p in PAIRS])
def test_never_false_equivalence(pair):
    """Métrica principal da proposta: divergência real nunca pode virar 'equivalent'."""
    if pair.expected != "not_equivalent":
        pytest.skip("par equivalente")
    assert check_pair(pair, CFG).verdict.value != "equivalent"


def test_pair_005_small_k_is_not_proven():
    pair = next(p for p in PAIRS if p.id == "pair_005")
    res = check_pair(pair, CFG, unwind=8)
    assert res.verdict.value == "not_proven", res.reason
