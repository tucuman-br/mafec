"""Prova de laço com o ESBMC real e invariantes escritas à mão (sem LLM, sem rede).
Valida o VERIFICADOR: invariante certa prova, errada nunca produz falso 'equivalent'."""
import json
import os
import shutil

import pytest

from mafec.auditor.loopproof import loop_audit
from mafec.baselines.a8_esbmc import check_pair
from mafec.config import ROOT, load_config
from mafec.llm.client import FakeClient
from mafec.pairs import load_pair

CFG = load_config()
PAIRS = ROOT / "benchmarks" / "pairs"
ORACLE = json.loads((ROOT / "tests" / "fixtures" / "loop_invariants.json").read_text())
HAS_ESBMC = os.path.exists(CFG.esbmc) or shutil.which(CFG.esbmc)
pytestmark = pytest.mark.skipif(not HAS_ESBMC, reason="ESBMC não encontrado")


def run(pid, proposal=None):
    pair = load_pair(PAIRS / pid)
    cl = FakeClient([json.dumps(proposal or ORACLE[pid])], provider="oracle")
    return loop_audit(pair, CFG, [cl]).result


@pytest.mark.parametrize("pid", ["pair_019", "pair_021", "pair_022"])
def test_oracle_invariant_proves_equivalence_class_a(pid):
    res = run(pid)
    assert res.verdict.value == "equivalent" and res.confidence.value == "A", f"{res.reason} | {res.checks}"


def test_oracle_invariant_on_wrong_formula_gives_not_equivalent():
    res = run("pair_020")
    assert res.verdict.value == "not_equivalent" and res.confidence.value == "A", res.reason


@pytest.mark.parametrize("pid", ["pair_019", "pair_021", "pair_022"])
def test_without_invariant_the_plain_auditor_cannot_decide(pid):
    """O ganho do laço: sem invariante, k=8 não cobre n até 46340."""
    assert check_pair(load_pair(PAIRS / pid), CFG).verdict.value == "not_proven"


def test_weak_invariant_never_gives_false_equivalence():
    res = run("pair_019", {"invariant": "i >= 1 && i <= n + 1", "variant": "n + 1 - i"})
    assert res.verdict.value == "not_proven", res.reason


def test_unsound_invariants_never_give_equivalent():
    bad = [{"invariant": "1", "variant": "n + 1 - i"},
           {"invariant": "s >= 0", "variant": "n + 1 - i"},
           {"invariant": "i >= 1 && 2*s == (i-1)*i", "variant": "n + 1 - i"},      # sem limite superior de i
           {"invariant": "i >= 1 && i <= n + 1 && 2*s == (i-1)*i", "variant": "i"}]  # variante que cresce
    for prop in bad:
        for pid in ("pair_019", "pair_021"):
            res = run(pid, prop)
            assert res.verdict.value != "equivalent", (pid, prop, res.reason)


def test_wrong_formula_is_never_equivalent_with_any_invariant():
    for prop in (ORACLE["pair_019"], {"invariant": "1", "variant": "n"}, {"invariant": "s >= 0", "variant": "n + 1 - i"}):
        assert run("pair_020", prop).verdict.value != "equivalent"
