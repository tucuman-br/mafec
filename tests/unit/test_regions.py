"""Regiões de UB (c4_regions): verificação exaustiva nativa e guarda de domínio. Precisa de gcc ou clang."""
import json
import shutil
import tempfile
from pathlib import Path

import pytest

import mafec.pairs as P
from mafec.auditor import c4_regions as R
from mafec.config import ROOT, Config
from mafec.pairs import load_pair

PAIRS = ROOT / "benchmarks" / "pairs"


def _cfg(**kw):
    if not (shutil.which("gcc") or shutil.which("clang")):
        pytest.skip("sem compilador C")
    d = Path(tempfile.mkdtemp())
    P.TRUTH_DIR = d / "gt"
    return Config(work_dir=d / "tmp", log_dir=d / "logs",
                  compilers=[c for c in ("clang", "gcc") if shutil.which(c)], **kw)


def test_candidates_order_and_literals():
    p = load_pair(PAIRS / "pair_011")
    c = R.candidates(p, {"x": -5, "y": 0})
    assert [f for f, _ in c] == [("x",), ("y",), ("x", "y")]
    assert c[1][1] == "(y == (signed char)(0LL))"


def test_region_y_zero_is_verified_in_pair_011():
    cfg = _cfg()
    p = load_pair(PAIRS / "pair_011")
    rc = R.verify_region(p, cfg, ("y",), "(y == (signed char)(0LL))", {"x": 7, "y": 0})
    assert rc.status == "verified" and rc.size == 256 and rc.ub_both == 256


def test_region_does_not_write_ground_truth():
    cfg = _cfg()
    p = load_pair(PAIRS / "pair_011")
    R.verify_region(p, cfg, ("y",), "(y == (signed char)(0LL))", {"x": 7, "y": 0})
    assert not p.truth_path.exists()


def test_region_with_divergence_returns_witness_pair_010():
    cfg = _cfg()
    p = load_pair(PAIRS / "pair_010")        # divisão por zero só em B
    rc = R.verify_region(p, cfg, ("y",), "(y == (signed char)(0LL))", {"x": 1, "y": 0})
    assert rc.status == "divergence" and rc.witness_kind == "ub_asymmetry" and rc.ub_program == "B"
    assert rc.witness["y"] == 0


def test_large_region_is_skipped_not_sampled():
    cfg = _cfg(max_region_scan=100)
    p = load_pair(PAIRS / "pair_011")
    rc = R.verify_region(p, cfg, ("y",), "(y == (signed char)(0LL))", {"x": 7, "y": 0})
    assert rc.status == "skipped"


def test_32bit_free_parameter_is_skipped():
    cfg = _cfg()
    p = load_pair(PAIRS / "pair_006")        # dois inteiros de 32 bits: caixa de 2^32 > limite
    rc = R.verify_region(p, cfg, ("x",), "(x == (int)(1LL))", {"x": 1, "y": 1})
    assert rc.status == "skipped"


def test_guard_accepts_only_verified_exclusions():
    dom = ("x > 0",)
    R.soundness_guard(dom, dom, [])
    R.soundness_guard(dom, dom + ("!((y == 0))",), ["(y == 0)"])
    with pytest.raises(R.GuardViolation):
        R.soundness_guard(dom, dom + ("!((y == 0))",), [])           # exclusão sem verificação
    with pytest.raises(R.GuardViolation):
        R.soundness_guard(dom, ("x > 5",), [])                        # domínio original alterado
    with pytest.raises(R.GuardViolation):
        R.soundness_guard(dom, dom + ("y < 10",), ["(y == 0)"])      # estreitamento qualquer
