"""Todo 'expected' do benchmark precisa bater com a enumeração exaustiva (rode `mafec truth-all` antes)."""
import pytest

from mafec.config import ROOT
from mafec.groundtruth.enumerate import check_label
from mafec.pairs import list_pairs

PAIRS = list_pairs(ROOT / "benchmarks" / "pairs")


@pytest.mark.parametrize("pair", PAIRS, ids=[p.id for p in PAIRS])
def test_label_matches_ground_truth(pair):
    state, msg = check_label(pair)
    assert state == "ok", f"{state}: {msg}"
