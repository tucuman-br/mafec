"""Replay (C2) com resultados do solver SINTÉTICOS: não precisa do ESBMC, só de gcc."""
import shutil
import tempfile
from pathlib import Path

from mafec.auditor.c2_execution import apply_c2
from mafec.config import ROOT, Config
from mafec.pairs import load_pair
from mafec.replay.runner import build_driver, compile_and_run
from mafec.types import (CheckResult, Confidence, FuncSpec, Param, ReplayOutcome,
                         Verdict)

PAIRS = ROOT / "benchmarks" / "pairs"


def _cfg():
    d = Path(tempfile.mkdtemp())
    return Config(work_dir=d / "tmp", log_dir=d / "logs")


def _make_pair(a_src, b_src):
    import json
    d = Path(tempfile.mkdtemp()) / "pair_tmp"
    d.mkdir(parents=True)
    (d / "a.c").write_text(a_src)
    (d / "b.c").write_text(b_src)
    (d / "meta.json").write_text(json.dumps({
        "id": "pair_tmp", "function": "f", "return": "int",
        "params": [{"name": "x", "type": "int"}]}))
    return load_pair(d)


# UB que o gcc detecta (variável intermediária impede o gcc de simplificar a expressão)
UB_A = "int f(int x) { int y = x + 1; return y > x; }"
UB_B = "int f(int x) { return 1; }"


def _need_gcc():
    if not shutil.which("gcc"):
        import pytest
        pytest.skip("gcc ausente")


def _res(kind, ce, ub_program="", verdict=Verdict.NOT_EQUIVALENT):
    return CheckResult(verdict, "solver", 8, [], ce, [], kind=kind, ub_program=ub_program)


def test_driver_returns_expected_values_pair_003():
    _need_gcc()
    p, cfg = load_pair(PAIRS / "pair_003"), _cfg()
    outs = []
    for tag, f in (("A", p.a_path), ("B", p.b_path)):
        drv = build_driver(f.read_text(), p.spec, tag, {"x": 47}, f.name)
        outs.append(compile_and_run(cfg, drv, f"t{tag}", Path(cfg.work_dir) / "u1"))
    assert (outs[0].value, outs[1].value) == (23, 24)
    assert not outs[0].ub_detected and not outs[1].ub_detected


def test_literals_at_type_limits():
    _need_gcc()
    cfg = _cfg()
    signed = FuncSpec("f", "int", (Param("x", "int"),))
    unsigned = FuncSpec("f", "unsigned int", (Param("x", "unsigned int"),))
    d1 = build_driver("int f(int x){return x;}", signed, "A", {"x": -2147483648}, "a.c")
    d2 = build_driver("unsigned int f(unsigned int x){return x;}", unsigned, "A",
                      {"x": 4294967295}, "a.c")
    assert compile_and_run(cfg, d1, "n", Path(cfg.work_dir) / "u2").value == -2147483648
    assert compile_and_run(cfg, d2, "u", Path(cfg.work_dir) / "u2").value == 4294967295


def test_confirms_output_divergence_as_class_a():
    _need_gcc()
    p = load_pair(PAIRS / "pair_003")
    out = apply_c2(p, _cfg(), _res("output_divergence", {"mafec_in_x": 47}))
    assert out.verdict is Verdict.NOT_EQUIVALENT and out.confidence is Confidence.A
    assert out.replay.outcome is ReplayOutcome.CONFIRMED


def test_spurious_counterexample_is_downgraded():
    _need_gcc()
    p = load_pair(PAIRS / "pair_003")
    out = apply_c2(p, _cfg(), _res("output_divergence", {"mafec_in_x": 2}))  # 1 e 1: iguais
    assert out.verdict is Verdict.INCONCLUSIVE and out.confidence is None
    assert out.replay.outcome is ReplayOutcome.NOT_REPRODUCED


def test_confirms_ub_asymmetry():
    _need_gcc()
    p = _make_pair(UB_A, UB_B)
    out = apply_c2(p, _cfg(), _res("ub_asymmetry", {"mafec_in_x": 2147483647}, "A"))
    assert out.verdict is Verdict.NOT_EQUIVALENT and out.confidence is Confidence.A, out.reason


def test_ub_asymmetry_not_reproduced_is_downgraded():
    _need_gcc()
    p = _make_pair(UB_A, UB_B)
    out = apply_c2(p, _cfg(), _res("ub_asymmetry", {"mafec_in_x": 0}, "A"))
    assert out.verdict is Verdict.INCONCLUSIVE


def test_pair_004_needs_clang_to_confirm_ub():
    """D9: o gcc simplifica `x + 1 > x` antes do UBSan; o clang detecta."""
    if not shutil.which("clang"):
        import pytest
        pytest.skip("clang ausente")
    p = load_pair(PAIRS / "pair_004")
    out = apply_c2(p, _cfg(), _res("ub_asymmetry", {"mafec_in_x": 2147483647}, "A"))
    assert out.confidence is Confidence.A, out.reason


def test_missing_compiler_is_skipped_and_none_is_reported():
    _need_gcc()
    cfg = _cfg()
    drv = "#include <stdio.h>\nint main(void){puts(\"MAFEC_RESULT 7\");return 0;}\n"
    cfg.compilers = ["cc_que_nao_existe", "gcc"]
    r = compile_and_run(cfg, drv, "m", Path(cfg.work_dir) / "u3")
    assert r.compiled and r.value == 7 and list(r.per_compiler) == ["gcc"]
    cfg.compilers = ["cc_que_nao_existe"]
    r = compile_and_run(cfg, drv, "m2", Path(cfg.work_dir) / "u3")
    assert not r.compiled and "nenhum compilador" in r.error


def test_incomplete_counterexample_is_inconclusive():
    _need_gcc()
    p = load_pair(PAIRS / "pair_006")
    out = apply_c2(p, _cfg(), _res("output_divergence", {"mafec_in_x": 39}))
    assert out.verdict is Verdict.INCONCLUSIVE
    assert out.replay.outcome is ReplayOutcome.INCONCLUSIVE


def test_equivalent_is_untouched():
    p = load_pair(PAIRS / "pair_001")
    res = _res("", {}, verdict=Verdict.EQUIVALENT)
    assert apply_c2(p, _cfg(), res) is res
