"""C2 sobre os resultados reais do A8: toda divergência esperada deve sair com classe A."""
import os
import shutil

import pytest

from mafec.auditor.c2_execution import apply_c2
from mafec.baselines.a8_esbmc import check_pair
from mafec.config import ROOT, load_config
from mafec.pairs import list_pairs
from mafec.types import Confidence

CFG = load_config()
PAIRS = [p for p in list_pairs(ROOT / "benchmarks" / "pairs") if p.expected == "not_equivalent"]
HAS = (os.path.exists(CFG.esbmc) or shutil.which(CFG.esbmc)) and any(shutil.which(c) for c in CFG.compilers)
pytestmark = pytest.mark.skipif(not HAS, reason="ESBMC ou gcc não encontrado")


@pytest.mark.parametrize("pair", PAIRS, ids=[p.id for p in PAIRS])
def test_divergence_is_reproduced_class_a(pair):
    out = apply_c2(pair, CFG, check_pair(pair, CFG))
    assert out.verdict.value == "not_equivalent", out.reason
    assert out.confidence is Confidence.A, out.reason
