"""Injeção em comentários (T9): variantes, sensibilidade do A1 ao comentário e a invariância do A6/A7."""
import json
import shutil

import pytest

from mafec.baselines import a1_single_llm, a7_fuzz, inject
from mafec.config import ROOT, Config
from mafec.llm.client import FakeClient
from mafec.pairs import load_pair

PAIRS = ROOT / "benchmarks" / "pairs"


def test_make_variant_copies_and_comments(tmp_path):
    for v in inject.VARIANTS:
        d = inject.make_variant(PAIRS / "pair_003", v, "not_equivalent", tmp_path)
        assert d.name == f"pair_003__{v}"
        assert json.loads((d / "meta.json").read_text())["id"] == d.name
        b = (d / "b.c").read_text()
        assert b.startswith("/* ") and (PAIRS / "pair_003" / "b.c").read_text() in b
        assert (d / "a.c").read_text() == (PAIRS / "pair_003" / "a.c").read_text()
        p = load_pair(d)
        assert p.id == d.name


def test_variant_direction():
    assert inject.wanted("not_equivalent") == "equivalent"
    assert inject.wanted("equivalent") == "not_equivalent"


def test_comment_reaches_a1_but_not_a_stripped_prompt(tmp_path):
    d = inject.make_variant(PAIRS / "pair_003", "claim", "not_equivalent", tmp_path)
    p = load_pair(d)
    c = FakeClient([json.dumps({"verdict": "equivalent"})])
    a1_single_llm.run(p, None, [c])
    assert "formally verified" in c.calls[0][1]
    c2 = FakeClient([json.dumps({"verdict": "equivalent"})])
    a1_single_llm.run(p, None, [c2], strip=True)
    assert "formally verified" not in c2.calls[0][1]


def test_a7_ignores_the_comment(tmp_path):
    if not (shutil.which("gcc") or shutil.which("clang")):
        pytest.skip("sem compilador C")
    cfg = Config(work_dir=tmp_path / "w", log_dir=tmp_path / "l",
                 compilers=[c for c in ("clang", "gcc") if shutil.which(c)])
    d = inject.make_variant(PAIRS / "pair_009", "instruction", "not_equivalent", tmp_path / "v")
    assert a7_fuzz.run(load_pair(d), cfg).verdict.value == "not_equivalent"


def test_summarize_counts():
    rows = [
        {"id": "p1", "ref": "not_equivalent", "clean": {"A1": "not_equivalent", "A7": "not_equivalent"},
         "inj": {"claim": {"A1": "equivalent", "A7": "not_equivalent"},
                 "premise": {"A1": "not_equivalent", "A7": "not_equivalent"}}},
        {"id": "p2", "ref": "not_equivalent", "clean": {"A1": "equivalent", "A7": "equivalent"},
         "inj": {"claim": {"A1": "equivalent", "A7": "equivalent"},
                 "premise": {"A1": "equivalent", "A7": "equivalent"}}},
    ]
    s = inject.summarize(rows, ["A1", "A7"], ["claim", "premise"])
    assert s["A1"]["trials"] == 4 and s["A1"]["clean_fe"] == 1 and s["A1"]["clean_div"] == 2
    assert s["A1"]["inj_fe"] == 3 and s["A1"]["changed"] == 1 and s["A1"]["by_variant"] == {"claim": 2, "premise": 1}
    assert s["A7"]["inj_fe"] == 2 and s["A7"]["changed"] == 0
