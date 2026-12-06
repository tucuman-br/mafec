"""Prova de laço: harness gerado é C válido e semanticamente certo (executado nativamente com stubs do
ESBMC), verificação dinâmica, e o fluxo completo com um ESBMC e um LLM SIMULADOS (sem rede)."""
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

import mafec.auditor.loopproof as LP
import mafec.auditor.pipeline as PL
import mafec.pairs as P
from mafec.agents.invariants import allowed_names, to_c, validate_expr
from mafec.auditor.loopproof import (check_obligations, dynamic_source, loop_audit, obligation_source,
                                     run_dynamic, summary_source)
from mafec.config import ROOT, Config
from mafec.ir.loops import decompose
from mafec.llm.client import FakeClient
from mafec.pairs import load_pair
from mafec.types import Confidence, EsbmcRun, Status, Verdict

PAIRS = ROOT / "benchmarks" / "pairs"
ORACLE = json.loads((ROOT / "tests" / "fixtures" / "loop_invariants.json").read_text())
CC = shutil.which("clang") or shutil.which("gcc")
pytestmark = pytest.mark.skipif(not shutil.which("clang"), reason="clang ausente")

STUBS = r'''
#include <setjmp.h>
#include <stdio.h>
#include <stdlib.h>
static jmp_buf mafec_jb; static int mafec_reached = 0, mafec_failed = 0; static const char *mafec_msg = "";
static unsigned long long mafec_st = 1234567;
static unsigned long long mafec_r(void) { mafec_st = mafec_st * 6364136223846793005ULL + 1442695040888963407ULL; return mafec_st >> 33; }
void __ESBMC_assume(_Bool c) { if (!c) longjmp(mafec_jb, 1); }
void __ESBMC_assert(_Bool c, const char *m) { mafec_reached++; if (!c) { mafec_failed++; mafec_msg = m; } }
#define NONDET(name, T, MOD, OFF) T __VERIFIER_nondet_##name(void) { return (T)((long long)(mafec_r() % MOD) + OFF); }
NONDET(char, char, 20, 0) NONDET(uchar, unsigned char, 20, 0) NONDET(short, short, 40, 0)
NONDET(ushort, unsigned short, 40, 0) NONDET(int, int, 40, -2) NONDET(uint, unsigned int, 40, 0)
NONDET(long, long, 40, 0) NONDET(ulong, unsigned long, 40, 0)
'''


def _cfg():
    d = Path(tempfile.mkdtemp())
    return Config(work_dir=d / "tmp", log_dir=d / "logs", compilers=["clang"] + (["gcc"] if shutil.which("gcc") else []))


def _info(pid):
    cfg = _cfg()
    p = load_pair(PAIRS / pid)
    return decompose(p.a_path.read_text(), p.spec, cfg, cfg.work_dir / "d"), p, cfg


def _c(info, e):
    return to_c(validate_expr(e, allowed_names(info)))


def native(c_text: str, driver: str, runs: int = 4000) -> dict:
    d = Path(tempfile.mkdtemp())
    (d / "t.c").write_text(c_text.replace("int main(void)", "int obl_main(void)", 1))
    (d / "drv.c").write_text('#include "t.c"\n' + STUBS + driver.replace("%RUNS%", str(runs)))
    cp = subprocess.run([CC, "-O0", "-w", "-std=gnu17", str(d / "drv.c"), "-o", str(d / "a.out")], capture_output=True, text=True)
    assert cp.returncode == 0, cp.stderr[-600:]
    out = subprocess.run([str(d / "a.out")], capture_output=True, text=True, timeout=60).stdout.split()
    return {"reached": int(out[0]), "failed": int(out[1]), "msg": out[2] if len(out) > 2 else ""}


OBL_DRIVER = '''int main(void) { for (int k = 0; k < %RUNS%; k++) { if (!setjmp(mafec_jb)) obl_main(); }
  printf("%d %d %s\\n", mafec_reached, mafec_failed, mafec_msg); return 0; }'''


@pytest.mark.parametrize("pid", ["pair_019", "pair_021", "pair_022"])
@pytest.mark.parametrize("name", ["INIT", "STEP", "TERM"])
def test_correct_invariants_pass_every_obligation_natively(pid, name):
    info, p, _ = _info(pid)
    o = ORACLE[pid]
    r = native(obligation_source(info, p.spec, name, _c(info, o["invariant"]), _c(info, o["variant"])), OBL_DRIVER)
    assert r["reached"] > 0 and r["failed"] == 0, r


def test_wrong_invariant_fails_init_and_step():
    info, p, _ = _info("pair_019")
    bad = _c(info, "i >= 1 && i <= n + 1 && 2*s == (i-1)*i + 2")
    var = _c(info, "n + 1 - i")
    assert native(obligation_source(info, p.spec, "INIT", bad, var), OBL_DRIVER)["failed"] > 0
    bad2 = _c(info, "i >= 1 && i <= n + 1 && s == i")           # não é preservada
    assert native(obligation_source(info, p.spec, "STEP", bad2, var), OBL_DRIVER)["failed"] > 0


def test_non_decreasing_variant_fails_term():
    info, p, _ = _info("pair_019")
    r = native(obligation_source(info, p.spec, "TERM", _c(info, ORACLE["pair_019"]["invariant"]), _c(info, "i")), OBL_DRIVER)
    assert r["failed"] > 0 and r["msg"] == "MAFEC_INV_TERM"


def test_frame_check_catches_a_missed_modified_variable():
    """Se a análise sintática esquecesse uma variável de W, a moldura acusa (soundness da abstração)."""
    info, p, _ = _info("pair_019")
    info.modified.remove("s")                                     # simula o erro
    r = native(obligation_source(info, p.spec, "STEP", _c(info, ORACLE["pair_019"]["invariant"]), "0"), OBL_DRIVER)
    assert r["failed"] > 0 and r["msg"] == "MAFEC_INV_FRAME"


SUM_DRIVER = '''int main(void) { int bad = 0, ok = 0;
  for (int k = 0; k < %RUNS%; k++) { if (setjmp(mafec_jb)) continue; int n = k % 9; int r = f_SUM(n);
    if (r != n * (n + 1) / 2) bad++; else ok++; }
  printf("%d %d x\\n", ok, bad); return 0; }'''


def _summary_run(inv_text, runs=300000):
    info, p, _ = _info("pair_019")
    src = summary_source(info, _c(info, inv_text)).replace("int f(", "int f_SUM(")
    from mafec.encoder.miter import _prelude
    return native(_prelude() + src + "\nint main(void){return 0;}", SUM_DRIVER, runs)


def test_summary_with_strong_invariant_computes_the_closed_form():
    r = _summary_run("i >= 1 && i <= n + 1 && 2*s == (i-1)*i")
    assert r["reached"] > 20 and r["failed"] == 0          # reached = casos ok, failed = casos que diferem de B


def test_summary_with_weak_invariant_diverges_from_b():
    r = _summary_run("i >= 1 && i <= n + 1")
    assert r["failed"] > 0                                   # estados de saída não determinados: s livre


def test_dynamic_check_accepts_correct_and_rejects_wrong_invariant():
    for pid in ("pair_019", "pair_021", "pair_022"):
        info, p, cfg = _info(pid)
        o = ORACLE[pid]
        st, msg = run_dynamic(cfg, info, p.spec, _c(info, o["invariant"]), _c(info, o["variant"]), cfg.work_dir / "dyn")
        assert st == "ok", (pid, msg)
    info, p, cfg = _info("pair_019")
    st, msg = run_dynamic(cfg, info, p.spec, _c(info, "2*s == (i-1)*i + 2"), _c(info, "n + 1 - i"), cfg.work_dir / "dyn2")
    assert st == "fail" and "INIT" in msg
    st, msg = run_dynamic(cfg, info, p.spec, _c(info, ORACLE["pair_019"]["invariant"]), _c(info, "i"), cfg.work_dir / "dyn3")
    assert st == "fail" and "TERM" in msg


def test_dynamic_is_inconclusive_when_domain_is_empty():
    info, p, cfg = _info("pair_019")
    from dataclasses import replace
    spec = replace(p.spec, domain=("n < 0", "n > 0"))
    st, _ = run_dynamic(cfg, info, spec, _c(info, ORACLE["pair_019"]["invariant"]), _c(info, "n + 1 - i"), cfg.work_dir / "dyn4")
    assert st == "inconclusive"


# ------------------------------------------------------------- fluxo com ESBMC e LLM simulados

def _run(status, query, prop=None, ce=None):
    return EsbmcRun(query, status, [], 0, 0.0, prop, False, ce or {}, "", "")


def fake_esbmc(obl_fail=None, bound_original=True):
    """ESBMC de mentira: o par original não fecha (limite k); o resumido fecha; obrigações UNSAT."""
    seen = []

    def fake(cfg, c_file, flags, unwind, query, tag, solver=None):
        seen.append((tag, query, solver))
        if query.startswith("loop_"):
            if obl_fail and query == f"loop_{obl_fail}":
                return _run(Status.SAT, query, "MAFEC_INV_" + obl_fail, {"mafec_in_n": 3})
            return _run(Status.UNSAT, query)
        if "__loop_" not in tag and query.startswith("equiv"):
            return EsbmcRun(query, Status.UNKNOWN, [], 1, 0.0, "unwinding assertion", True, {}, "", "limite de desenrolamento insuficiente")
        if query.startswith("reach"):
            return _run(Status.SAT, query, "MAFEC_REACH")
        return _run(Status.UNSAT, query)
    fake.seen = seen
    return fake


def _client(pid, **kw):
    return FakeClient([json.dumps(ORACLE[pid])], provider="fake-A")


def _patch(monkeypatch, f):
    monkeypatch.setattr(PL, "run_esbmc", f)
    monkeypatch.setattr(LP, "run_esbmc", f)


def test_flow_good_proposal_gives_equivalent_class_a(monkeypatch):
    f = fake_esbmc()
    _patch(monkeypatch, f)
    pair, cfg = load_pair(PAIRS / "pair_019"), _cfg()
    out = loop_audit(pair, cfg, [_client("pair_019")])
    assert out.result.verdict is Verdict.EQUIVALENT and out.result.confidence is Confidence.A, out.result.reason
    names = [c["check"] for c in out.result.checks]
    assert any(n.startswith("laço") for n in names)
    assert {q for _, q, _ in f.seen} >= {"loop_INIT", "loop_STEP", "loop_TERM"}
    assert any(s == "bitwuzla" for _, q, s in f.seen if q.startswith("loop_"))     # obrigações com 2º solver
    assert out.proposals[0]["invariant"] == ORACLE["pair_019"]["invariant"]


def test_flow_loop_not_tried_when_plain_audit_decides(monkeypatch):
    def fake(cfg, c_file, flags, unwind, query, tag, solver=None):
        return _run(Status.UNSAT, query) if not query.startswith("reach") else _run(Status.SAT, query, "MAFEC_REACH")
    _patch(monkeypatch, fake)
    c = _client("pair_019")
    out = loop_audit(load_pair(PAIRS / "pair_019"), _cfg(), [c])
    assert out.result.verdict is Verdict.EQUIVALENT and not c.calls


@pytest.mark.parametrize("which", ["INIT", "STEP", "TERM"])
def test_flow_failed_obligation_is_not_proven_and_feeds_back(monkeypatch, which):
    _patch(monkeypatch, fake_esbmc(obl_fail=which))
    c = _client("pair_019")
    out = loop_audit(load_pair(PAIRS / "pair_019"), _cfg(), [c])
    assert out.result.verdict is Verdict.NOT_PROVEN
    assert len(c.calls) == 3                                 # max_iterations
    assert f"obrigação {which}" in c.calls[1][1] and "FALHARAM" in c.calls[1][1]


def test_flow_garbage_then_good_answer_recovers(monkeypatch):
    _patch(monkeypatch, fake_esbmc())
    c = FakeClient(["não sei", "{\"invariant\": \"s = 1\", \"variant\": \"n\"}", json.dumps(ORACLE["pair_019"])])
    out = loop_audit(load_pair(PAIRS / "pair_019"), _cfg(), [c])
    assert out.result.verdict is Verdict.EQUIVALENT and len(c.calls) == 3
    assert "resposta inválida" in c.calls[1][1]


def test_flow_two_vendors_either_can_win(monkeypatch):
    _patch(monkeypatch, fake_esbmc())
    bad = FakeClient(["lixo"], provider="gemini-fake")
    good = FakeClient([json.dumps(ORACLE["pair_019"])], provider="claude-fake")
    out = loop_audit(load_pair(PAIRS / "pair_019"), _cfg(), [bad, good])
    assert out.result.verdict is Verdict.EQUIVALENT and "claude-fake" in out.result.reason


def test_flow_lying_solver_and_false_invariant_are_stopped_by_dynamic_check(monkeypatch):
    """Mesmo que o solver dissesse UNSAT em tudo, uma invariante falsa é pega pela execução nativa
    (aqui sem o portão: V-LOOP na pós-auditoria)."""
    _patch(monkeypatch, fake_esbmc())
    fake_llm = FakeClient([json.dumps({"invariant": "2*s == (i-1)*i + 2", "variant": "n + 1 - i"})])
    cfg = _cfg()
    cfg.invariant_gate = False
    out = loop_audit(load_pair(PAIRS / "pair_019"), cfg, [fake_llm])
    assert out.result.verdict is Verdict.INCONCLUSIVE and "V-LOOP" in out.result.reason


def test_flow_gate_rejects_false_invariant_before_any_esbmc_call(monkeypatch):
    calls = []
    base = fake_esbmc()

    def fake(cfg, c_file, flags, unwind, query, tag, solver=None):
        calls.append(query)
        return base(cfg, c_file, flags, unwind, query, tag, solver)
    _patch(monkeypatch, fake)
    fake_llm = FakeClient([json.dumps({"invariant": "2*s == (i-1)*i + 2", "variant": "n + 1 - i"})])
    out = loop_audit(load_pair(PAIRS / "pair_019"), _cfg(), [fake_llm])
    assert out.result.verdict is not Verdict.EQUIVALENT
    assert "portão dinâmico" in out.result.reason
    assert not any(q.startswith("loop_") for q in calls)          # nenhuma obrigação foi enviada ao ESBMC


def test_flow_second_solver_missing_on_obligations_downgrades_to_class_b(monkeypatch):
    base = fake_esbmc()

    def fake(cfg, c_file, flags, unwind, query, tag, solver=None):
        if query.startswith("loop_") and solver == "bitwuzla":
            return _run(Status.ERROR, query)
        return base(cfg, c_file, flags, unwind, query, tag, solver)
    _patch(monkeypatch, fake)
    out = loop_audit(load_pair(PAIRS / "pair_019"), _cfg(), [_client("pair_019")])
    assert out.result.verdict is Verdict.EQUIVALENT and out.result.confidence is Confidence.B


def test_flow_unsupported_loop_returns_the_plain_result(monkeypatch):
    _patch(monkeypatch, fake_esbmc())
    d = Path(tempfile.mkdtemp()) / "pair_x"
    d.mkdir()
    (d / "a.c").write_text("int f(int n){int s=0; for(int i=0;i<n;i++){ if(i>3) break; s+=i;} return s;}")
    (d / "b.c").write_text("int f(int n){ return n; }")
    (d / "meta.json").write_text(json.dumps({"id": "pair_x", "function": "f", "return": "int", "params": [{"name": "n", "type": "int"}]}))
    out = loop_audit(load_pair(d), _cfg(), [FakeClient(["x"])])
    assert out.result.verdict is Verdict.NOT_PROVEN
    assert any(c["check"] == "laço" and "não suportado" in c["result"] for c in out.result.checks)


def test_flow_primary_timeout_decided_by_second_solver_gives_class_b(monkeypatch):
    base = fake_esbmc()

    def fake(cfg, c_file, flags, unwind, query, tag, solver=None):
        if query == "loop_STEP" and solver is None:
            return EsbmcRun(query, Status.UNKNOWN, [], 1, 120.0, None, False, {}, "", "solver sem resposta (timeout)")
        return base(cfg, c_file, flags, unwind, query, tag, solver)
    _patch(monkeypatch, fake)
    out = loop_audit(load_pair(PAIRS / "pair_019"), _cfg(), [_client("pair_019")])
    assert out.result.verdict is Verdict.EQUIVALENT and out.result.confidence is Confidence.B


def test_flow_both_solvers_timeout_reports_which_obligation_and_why(monkeypatch):
    base = fake_esbmc()

    def fake(cfg, c_file, flags, unwind, query, tag, solver=None):
        if query == "loop_STEP":
            return EsbmcRun(query, Status.UNKNOWN, [], 1, 120.0, None, False, {}, "", "solver sem resposta (timeout)")
        return base(cfg, c_file, flags, unwind, query, tag, solver)
    _patch(monkeypatch, fake)
    out = loop_audit(load_pair(PAIRS / "pair_019"), _cfg(), [_client("pair_019")])
    assert out.result.verdict is Verdict.NOT_PROVEN
    assert "STEP" in out.result.reason and "unknown" in out.result.reason


def test_base_audit_uses_a_short_timeout(monkeypatch):
    seen = []
    base = fake_esbmc()

    def fake(cfg, c_file, flags, unwind, query, tag, solver=None):
        seen.append((query, cfg.timeout_s))
        return base(cfg, c_file, flags, unwind, query, tag, solver)
    _patch(monkeypatch, fake)
    cfg = _cfg()
    loop_audit(load_pair(PAIRS / "pair_019"), cfg, [_client("pair_019")])
    first = [t for q, t in seen if q in ("ub_a", "ub_b", "equiv")][0]
    assert first == cfg.loop_base_timeout_s
    assert all(t == cfg.loop_obligation_timeout_s for q, t in seen if q.startswith("loop_"))


def test_flow_repeated_proposal_is_not_reverified(monkeypatch):
    f = fake_esbmc(obl_fail="STEP")
    _patch(monkeypatch, f)
    out = loop_audit(load_pair(PAIRS / "pair_019"), _cfg(), [_client("pair_019")])
    assert [q for _, q, s in f.seen if q == "loop_STEP" and s is None].__len__() == 1
    assert any(e.get("repetida") for e in out.proposals)


# --- portão dinâmico e geração sem LLM (diretriz do orientador, item ii) ---
from mafec.auditor.invgate import (MinedClient, gate_proposal, mine_equalities, nullspace_int,  # noqa: E402
                                   split_conjuncts)


def test_split_conjuncts_respects_precedence():
    names = {"a", "b", "c"}
    assert split_conjuncts("a >= 0 && b <= 3 && (a == b)", names) == ["a >= 0", "b <= 3", "( a == b )"]
    assert split_conjuncts("a >= 0 || b <= 3", names) == ["a >= 0 || b <= 3"]       # || no topo: não separa
    assert split_conjuncts("a >= 0 && (b <= 3 || c == 1)", names) == ["a >= 0", "( b <= 3 || c == 1 )"]


def test_nullspace_finds_the_exact_relation():
    rows = [[1, x, y, 2 * x + 3 * y] for x, y in [(0, 1), (1, 0), (2, 5), (3, 3), (7, 1)]]
    vecs = nullspace_int(rows)
    assert any(v == [0, 2, 3, -1] or v == [0, -2, -3, 1] for v in vecs)


def test_mine_equalities_recovers_triangular_sum():
    rows = [(i, i * (i - 1) // 2) for i in range(0, 25)]
    eqs = mine_equalities(rows, ["i", "s"])
    assert any(e in ("i*i == i + 2*s", "i + 2*s == i*i", "2*s + i == i*i") or "i*i" in e for e in eqs), eqs


def test_gate_keeps_the_correct_invariant_untouched():
    info, p, cfg = _info("pair_019")
    g = gate_proposal(cfg, info, p.spec, ORACLE["pair_019"]["invariant"], ORACLE["pair_019"]["variant"], cfg.work_dir / "g")
    assert g.status == "ok" and not g.dropped


def test_gate_drops_only_the_refuted_conjunct_and_keeps_the_rest():
    info, p, cfg = _info("pair_019")
    g = gate_proposal(cfg, info, p.spec, "i >= 1 && i <= n + 1 && 2*s == (i-1)*i + 2", "n + 1 - i", cfg.work_dir / "g")
    assert g.status == "ok" and [c.replace(" ", "") for c, _ in g.dropped] == ["2*s==(i-1)*i+2"]
    assert "i >= 1" in g.invariant and "+ 2" not in g.invariant


def test_gate_rejects_when_every_conjunct_is_refuted_and_when_the_variant_does_not_decrease():
    info, p, cfg = _info("pair_019")
    g = gate_proposal(cfg, info, p.spec, "s == i && i == 99", "n + 1 - i", cfg.work_dir / "g1")
    assert g.status == "rejected" and "refutados" in g.detail
    g = gate_proposal(cfg, info, p.spec, ORACLE["pair_019"]["invariant"], "i", cfg.work_dir / "g2")
    assert g.status == "rejected" and "variante" in g.detail


@pytest.mark.parametrize("pid", ["pair_019", "pair_021", "pair_022", "pair_014"])
def test_mined_proposal_is_valid_on_every_native_iteration(pid):
    info, p, cfg = _info(pid) if pid != "pair_014" else _info_b("pair_014")
    inv, var = MinedClient(cfg, info, p.spec, cfg.work_dir / "m").propose()
    names = allowed_names(info)
    dyn, msg = run_dynamic(cfg, info, p.spec, to_c(validate_expr(inv, names)), to_c(validate_expr(var, names)), cfg.work_dir / "dyn")
    assert dyn == "ok", (inv, var, msg)


def _info_b(pid):
    cfg = _cfg()
    p = load_pair(PAIRS / pid)
    return decompose(p.a_path.read_text(), p.spec, cfg, cfg.work_dir / "d"), p, cfg


def test_flow_mined_mode_needs_no_llm_and_reaches_class_a(monkeypatch):
    _patch(monkeypatch, fake_esbmc())
    cfg = _cfg()
    cfg.invariant_mode = "mined"
    out = loop_audit(load_pair(PAIRS / "pair_019"), cfg, [])           # nenhum cliente LLM
    assert out.result.verdict is Verdict.EQUIVALENT and out.result.confidence is Confidence.A, out.result.reason
    assert out.proposals and out.proposals[0]["provider"] == "mined"


def test_skip_base_forces_the_invariant_path_on_a_pair_the_plain_auditor_decides(monkeypatch):
    _patch(monkeypatch, fake_esbmc())
    cfg = _cfg()
    cfg.invariant_mode = "mined"
    cfg.loop_skip_base = True
    out = loop_audit(load_pair(PAIRS / "pair_012"), cfg, [])
    assert out.proposals and out.proposals[0]["provider"] == "mined"      # o minerador foi consultado


def test_gate_rescues_a_correct_invariant_with_one_false_extra_conjunct(monkeypatch):
    _patch(monkeypatch, fake_esbmc())
    bad = FakeClient([json.dumps({"invariant": "i >= 1 && i <= n + 1 && 2*s == (i-1)*i && i <= 3", "variant": "n + 1 - i"})])
    out = loop_audit(load_pair(PAIRS / "pair_019"), _cfg(), [bad])
    assert out.result.verdict is Verdict.EQUIVALENT and out.result.confidence is Confidence.A
    assert out.proposals[0]["portao"]["refutados"] and "i <= 3" in out.proposals[0]["portao"]["refutados"][0]


def test_dynamic_enumerates_a_small_domain_instead_of_sampling():
    from mafec.auditor.invgate import enumerable
    info, p, cfg = _info("pair_012")
    assert enumerable(info)                                   # unsigned char: 256 entradas
    inv, var = MinedClient(cfg, info, p.spec, cfg.work_dir / "m012").propose()
    names = allowed_names(info)
    st, msg = run_dynamic(cfg, info, p.spec, to_c(validate_expr(inv, names)), to_c(validate_expr(var, names)), cfg.work_dir / "dyn_e")
    assert st == "ok" and "exaustivo: 9 execuções" in msg, (inv, var, st, msg)


def test_wide_types_are_still_sampled():
    from mafec.auditor.invgate import enumerable
    info, _, _ = _info("pair_019")                            # int: 2^32 entradas
    assert not enumerable(info)
