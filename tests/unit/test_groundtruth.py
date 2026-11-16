"""Enumeração exaustiva (verdade-terreno). Precisa só de um compilador C (gcc ou clang)."""
import shutil
import tempfile
from pathlib import Path

import mafec.pairs as P
from mafec.benchmark.mutate import mutate_source
from mafec.config import ROOT, Config
from mafec.groundtruth.enumerate import TruthError, check_label, run_truth
from mafec.pairs import load_pair

PAIRS = ROOT / "benchmarks" / "pairs"


def _env():
    import pytest
    if not (shutil.which("gcc") or shutil.which("clang")):
        pytest.skip("sem compilador C")
    d = Path(tempfile.mkdtemp())
    P.TRUTH_DIR = d / "gt"
    return Config(work_dir=d / "tmp", log_dir=d / "logs",
                  compilers=[c for c in ("clang", "gcc") if shutil.which(c)])


def test_output_divergence_is_found_and_exhaustive():
    cfg = _env()
    r = run_truth(load_pair(PAIRS / "pair_009"), cfg)
    assert r["label"] == "not_equivalent" and r["status"] == "exhaustive"
    assert r["output_mismatch"] > 0 and r["ub_mismatch"] == 0


def test_ub_asymmetry_detected_by_trap():
    cfg = _env()
    r = run_truth(load_pair(PAIRS / "pair_010"), cfg)
    assert r["label"] == "not_equivalent" and r["ub_mismatch"] == 256 and r["ub_a"] == 0


def test_ub_on_both_sides_is_equivalent_per_eq1():
    cfg = _env()
    r = run_truth(load_pair(PAIRS / "pair_011"), cfg)
    assert r["label"] == "equivalent" and r["ub_both"] == 256 and r["ub_mismatch"] == 0


def test_partial_enumeration_never_proves_equivalence():
    """Faixa que não cobre o tipo e com D encostando na borda: sem divergência => 'unknown'."""
    import json
    cfg = _env()
    d = Path(tempfile.mkdtemp()) / "pair_p"
    shutil.copytree(PAIRS / "pair_002", d)
    m = json.loads((d / "meta.json").read_text())
    m["enum_ranges"] = {"x": [0, 1000]}
    (d / "meta.json").write_text(json.dumps(m))
    r = run_truth(load_pair(d), cfg)
    assert r["status"] == "sampled" and r["label"] == "unknown"


def test_missing_ranges_for_32bit_is_an_error():
    import json
    cfg = _env()
    d = Path(tempfile.mkdtemp()) / "pair_q"
    shutil.copytree(PAIRS / "pair_003", d)
    m = json.loads((d / "meta.json").read_text())
    m.pop("enum_ranges")
    (d / "meta.json").write_text(json.dumps(m))
    try:
        run_truth(load_pair(d), cfg)
    except TruthError:
        return
    raise AssertionError("era esperado TruthError")


def test_label_check_states():
    cfg = _env()
    p = load_pair(PAIRS / "pair_009")
    assert check_label(p)[0] == "sem_verdade"
    run_truth(p, cfg)
    assert check_label(p)[0] == "ok"
    p.expected = "equivalent"
    assert check_label(p)[0] == "diverge"


def test_mutants_are_distinct_and_single_edit():
    src = "int f(int x) { return x >= 0 ? x + 1 : 0 - x; }"
    muts = mutate_source(src)
    assert muts and all(s != src for _, s in muts)
    assert len({s for _, s in muts}) == len(muts)
