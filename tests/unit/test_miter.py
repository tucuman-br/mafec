import shutil
import subprocess
from pathlib import Path

from mafec.config import ROOT
from mafec.encoder.miter import MiterError, build_miter
from mafec.pairs import list_pairs, load_pair
from mafec.types import FuncSpec, Param

PAIRS = ROOT / "benchmarks" / "pairs"


def _src(p, name):
    return (p.dir / name).read_text()


def test_equiv_miter_structure():
    p = load_pair(PAIRS / "pair_001")
    m = build_miter(_src(p, "a.c"), _src(p, "b.c"), p.spec, "equiv")
    assert "#define f f_A" in m and "#define f f_B" in m
    assert "#undef f" in m
    assert "mafec_in_x" in m
    assert '"MAFEC_EQUIV"' in m
    assert "__ESBMC_assume(mafec_in_x >= -1000);" in m
    assert "__ESBMC_assume(mafec_in_x <= 1000);" in m


def test_domain_rename_multiple_params():
    p = load_pair(PAIRS / "pair_006")
    m = build_miter(_src(p, "a.c"), _src(p, "b.c"), p.spec, "equiv")
    assert "__ESBMC_assume(mafec_in_y >= 0);" in m
    assert "mafec_in_mafec_in" not in m


def test_ub_modes_include_only_one_program():
    p = load_pair(PAIRS / "pair_004")
    a, b = _src(p, "a.c"), _src(p, "b.c")
    ma = build_miter(a, b, p.spec, "ub_a")
    mb = build_miter(a, b, p.spec, "ub_b")
    assert "f_A" in ma and "f_B" not in ma and "MAFEC_EQUIV" not in ma
    assert "f_B" in mb and "f_A" not in mb


def test_unsupported_type_raises():
    spec = FuncSpec("f", "double", (Param("x", "int"),))
    try:
        build_miter("double f(int x){return 0;}", "", spec, "ub_a")
    except MiterError:
        return
    raise AssertionError("era esperado MiterError")


def test_all_miters_are_valid_c():
    gcc = shutil.which("gcc")
    if not gcc:
        import pytest
        pytest.skip("gcc ausente")
    tmp = ROOT / "var" / "tmp" / "unit"
    tmp.mkdir(parents=True, exist_ok=True)
    for p in list_pairs(PAIRS):
        for mode in ("equiv", "ub_a", "ub_b"):
            f = tmp / f"{p.id}_{mode}.c"
            f.write_text(build_miter(_src(p, "a.c"), _src(p, "b.c"), p.spec, mode))
            r = subprocess.run([gcc, "-fsyntax-only", "-w", str(f)],
                               capture_output=True, text=True)
            assert r.returncode == 0, f"{f.name}: {r.stderr}"
