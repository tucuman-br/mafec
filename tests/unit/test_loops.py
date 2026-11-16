"""Decomposição de laços (ir/loops.py): fatias exatas, V correto, recusas explícitas. Precisa do clang."""
import shutil
import tempfile
from pathlib import Path

import pytest

from mafec.config import ROOT, Config
from mafec.ir.loops import LoopUnsupported, decompose
from mafec.pairs import load_pair
from mafec.types import FuncSpec, Param

SP = FuncSpec("f", "int", (Param("n", "int"),))


def dec(src, spec=SP):
    if not shutil.which("clang"):
        pytest.skip("clang ausente")
    cfg = Config(work_dir=Path(tempfile.mkdtemp()))
    return decompose(src, spec, cfg, cfg.work_dir / "d")


def test_for_loop_pieces_and_modified_set():
    li = dec("int f(int n) {\n int s = 0;\n for (int i = 1; i <= n; i++) { s += i; }\n return s;\n}")
    assert li.kind == "for" and li.cond == "i <= n" and li.step == "i++" and li.body == "{ s += i; }"
    assert li.modified == ["s", "i"] and "int s = 0;" in li.pro and "int i = 1;" in li.pro
    assert li.suffix.strip() == "return s;"


def test_while_loop_modifying_parameter():
    li = dec("int f(int n) { int s = 0; while (n > 0) { s += n; n--; } return s; }")
    assert li.kind == "while" and li.step == "" and set(li.modified) == {"s", "n"}


def test_body_local_variable_is_not_in_v():
    li = dec("int f(int n) { int s = 0; for (int i = 0; i < n; i++) { int t = i * 2; s += t; } return s; }")
    assert "t" not in li.modified and set(li.modified) == {"s", "i"}


def test_benchmark_loop_pairs_decompose():
    for pid in ("pair_005", "pair_019", "pair_021", "pair_022", "pair_014"):
        p = load_pair(ROOT / "benchmarks" / "pairs" / pid)
        li = dec(p.a_path.read_text(), p.spec)
        assert li.modified


@pytest.mark.parametrize("src,why", [
    ("int f(int n){int s=0; for(int i=0;i<n;i++){ if(i==3) break; s+=i;} return s;}", "break"),
    ("int f(int n){int s=0; for(int i=0;i<n;i++){ continue; } return s;}", "continue"),
    ("int f(int n){int s=0; for(int i=0;i<n;i++){ for(int j=0;j<2;j++) s++; } return s;}", "aninhado"),
    ("int f(int n){int s=0; for(int i=0;i<n;i++){ return i; } return s;}", "return"),
    ("int f(int n){int s=0; int *p=&s; for(int i=0;i<n;i++){ *p += i; } return s;}", "unário"),
    ("int h(int); int f(int n){int s=0; for(int i=0;i<n;i++){ s+=h(i);} return s;}", "chamada"),
    ("int f(int n){int s=0; do { s++; } while (s<n); return s;}", "do-while"),
    ("int f(int n){ return n; }", "esperado 1 laço"),
    ("int f(int n){int s=0; for(int i=0;i<n;i++) s+=i; return s;}", "sem chaves"),
    ("int f(int n){int s=0; for(;;){ s++; } return s;}", "sem condição"),
    ("int f(int n){int s=0; while(n>0){s+=n;n--;} while(s>5){s--;} return s;}", "esperado 1 laço"),
    ("int f(int n){int a[3]={0}; int s=0; for(int i=0;i<n;i++){ a[0]=i; s+=a[0]; } return s;}", "vetor"),
    ("#define STEP i++\nint f(int n){int s=0; for(int i=0;i<n;STEP){ s+=i; } return s;}", "macro"),
])
def test_unsupported_shapes_are_refused_with_reason(src, why):
    with pytest.raises(LoopUnsupported) as e:
        dec(src)
    assert why in str(e.value) or "atribuição" in str(e.value), str(e.value)


def test_pieces_reconstruct_the_function_body():
    p = load_pair(ROOT / "benchmarks" / "pairs" / "pair_019")
    li = dec(p.a_path.read_text(), p.spec)
    assert "for (int i = 1; i <= n; i++)" in li.original and li.suffix.strip() in li.original
