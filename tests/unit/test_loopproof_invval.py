"""Fluxo do validador interno de invariantes dentro de check_obligations / loop_audit.

Regras testadas (as mesmas do portão GV): só INVALIDA reprova, e só no modo `ativo`; no `sombra` o veredito
apenas é registrado e o ESBMC decide como sempre; VALIDA/NAO_DECIDIDO/erro nunca reprovam; `off` não executa nada.
O ESBMC e o validador são simulados (não precisa de z3 nem de ESBMC); precisa de clang (decompõe o laço do par).
"""
import json
import shutil
import tempfile
from pathlib import Path

import pytest

import mafec.auditor.loopproof as LP
import mafec.auditor.pipeline as PL
from mafec.agents.invariants import allowed_names, to_c, validate_expr
from mafec.auditor import invval
from mafec.auditor.loopproof import check_obligations, loop_audit
from mafec.config import ROOT, Config
from mafec.ir.loops import decompose
from mafec.llm.client import FakeClient
from mafec.pairs import load_pair
from mafec.types import EsbmcRun, Status, Verdict

PAIRS = ROOT / "benchmarks" / "pairs"
ORACLE = json.loads((ROOT / "tests" / "fixtures" / "loop_invariants.json").read_text())
pytestmark = pytest.mark.skipif(not shutil.which("clang"), reason="clang ausente")

PID = "pair_019"
INVALIDA_STEP = {"veredito": "INVALIDA", "motivo": "ub:signed-overflow",
                 "contra": {"n": 3, "s": 2147468240, "i": -1}, "tempo": 0.2}
INVALIDA_ASSERT = {"veredito": "INVALIDA", "motivo": "assert:MAFEC_INV_STEP", "contra": {"s": 1, "i": 1}, "tempo": 0.2}


def _cfg(modo: str) -> Config:
    d = Path(tempfile.mkdtemp())
    cfg = Config(work_dir=d / "tmp", log_dir=d / "logs", compilers=["clang"] + (["gcc"] if shutil.which("gcc") else []))
    cfg.inv_validador = modo
    return cfg


def _setup(modo: str):
    cfg = _cfg(modo)
    pair = load_pair(PAIRS / PID)
    info = decompose(pair.a_path.read_text(), pair.spec, cfg, cfg.work_dir / "d")
    names = allowed_names(info)
    inv = to_c(validate_expr(ORACLE[PID]["invariant"], names))
    var = to_c(validate_expr(ORACLE[PID]["variant"], names))
    return cfg, pair, info, inv, var


def _run(status, query, prop=None):
    return EsbmcRun(query, status, [], 0, 0.0, prop, False, {}, "", "")


def _fake_prove(monkeypatch, status=Status.UNSAT):
    chamadas = []

    def f(cfg, arq, k, name, tag):
        chamadas.append(name)
        return status, _run(status, f"loop_{name}", "MAFEC_INV_" + name if status is Status.SAT else None), "agree"
    monkeypatch.setattr(LP, "_prove", f)
    return chamadas


def _fake_validar(monkeypatch, por_nome: dict):
    chamadas = []

    def f(arq, python="", script=None, timeout_s=60):
        nome = Path(arq).name[4:-2]                       # obl_STEP.c -> STEP
        chamadas.append(nome)
        return dict(por_nome.get(nome, {"veredito": "VALIDA", "motivo": "sem violacao", "contra": {}, "tempo": 0.01}))
    monkeypatch.setattr(invval, "validar", f)
    return chamadas


def test_off_nao_executa_o_validador(monkeypatch, tmp_path):
    cfg, pair, info, inv, var = _setup("off")
    pv = _fake_validar(monkeypatch, {"STEP": INVALIDA_STEP})
    pe = _fake_prove(monkeypatch)
    res = check_obligations(cfg, pair, info, inv, var, tmp_path)
    assert pv == [] and pe == ["INIT", "STEP", "TERM"]
    assert [o.status for o in res] == ["proved"] * 3 and all(o.val == {} for o in res)
    assert list(tmp_path.glob("validador_*.json")) == []


def test_sombra_registra_mas_nao_reprova(monkeypatch, tmp_path):
    cfg, pair, info, inv, var = _setup("sombra")
    pv = _fake_validar(monkeypatch, {"STEP": INVALIDA_STEP})
    pe = _fake_prove(monkeypatch)
    res = check_obligations(cfg, pair, info, inv, var, tmp_path)
    assert pv == ["INIT", "STEP", "TERM"] and pe == ["INIT", "STEP", "TERM"]       # o ESBMC decide as três
    assert [o.status for o in res] == ["proved"] * 3                                  # nada de veto em sombra
    assert [o.val["veredito"] for o in res] == ["VALIDA", "INVALIDA", "VALIDA"]
    gravado = json.loads((tmp_path / "validador_obl_STEP.json").read_text())
    assert gravado["veredito"] == "INVALIDA" and gravado["contra"]["s"] == 2147468240


@pytest.mark.parametrize("val,status", [(INVALIDA_STEP, "ub"), (INVALIDA_ASSERT, "failed")])
def test_ativo_invalida_reprova_sem_chamar_o_esbmc(monkeypatch, tmp_path, val, status):
    cfg, pair, info, inv, var = _setup("ativo")
    _fake_validar(monkeypatch, {"STEP": val})
    pe = _fake_prove(monkeypatch)
    res = check_obligations(cfg, pair, info, inv, var, tmp_path)
    assert pe == ["INIT"]                                         # STEP vetado antes do ESBMC; TERM nem chega
    assert [o.name for o in res] == ["INIT", "STEP"] and res[0].status == "proved"
    assert res[1].status == status and res[1].counterexample == {}
    assert res[1].detail.startswith("validador interno: " + val["motivo"])
    assert "estado que viola: " + ", ".join(f"{k}={v}" for k, v in val["contra"].items()) in res[1].detail


def test_ativo_invalida_na_init_nao_chama_o_esbmc(monkeypatch, tmp_path):
    cfg, pair, info, inv, var = _setup("ativo")
    _fake_validar(monkeypatch, {"INIT": {"veredito": "INVALIDA", "motivo": "assert:MAFEC_INV_INIT", "contra": {}, "tempo": 0.1}})
    pe = _fake_prove(monkeypatch)
    res = check_obligations(cfg, pair, info, inv, var, tmp_path)
    assert pe == [] and [o.name for o in res] == ["INIT"] and res[0].status == "failed"
    assert "estado que viola" not in res[0].detail                 # sem contraexemplo: nada a mostrar


@pytest.mark.parametrize("v", [
    {"veredito": "VALIDA", "motivo": "", "contra": {}, "tempo": 0.1},
    {"veredito": "NAO_DECIDIDO", "motivo": "Undecided: x", "contra": {}, "tempo": 0.1},
])
def test_ativo_valida_e_nao_decidido_seguem_para_o_esbmc(monkeypatch, tmp_path, v):
    cfg, pair, info, inv, var = _setup("ativo")
    _fake_validar(monkeypatch, {"INIT": v, "STEP": v, "TERM": v})
    pe = _fake_prove(monkeypatch)
    res = check_obligations(cfg, pair, info, inv, var, tmp_path)
    assert pe == ["INIT", "STEP", "TERM"] and [o.status for o in res] == ["proved"] * 3


def test_ativo_o_esbmc_ainda_reprova_o_que_o_validador_nao_pegou(monkeypatch, tmp_path):
    cfg, pair, info, inv, var = _setup("ativo")
    _fake_validar(monkeypatch, {})                                  # tudo VALIDA
    pe = _fake_prove(monkeypatch, Status.SAT)
    res = check_obligations(cfg, pair, info, inv, var, tmp_path)
    assert pe == ["INIT"] and res[0].status == "failed" and res[0].val["veredito"] == "VALIDA"


def test_ativo_erro_do_adaptador_nunca_reprova(monkeypatch, tmp_path):
    cfg, pair, info, inv, var = _setup("ativo")

    def explode(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(invval, "validar", explode)
    pe = _fake_prove(monkeypatch)
    res = check_obligations(cfg, pair, info, inv, var, tmp_path)
    assert pe == ["INIT", "STEP", "TERM"] and [o.status for o in res] == ["proved"] * 3
    assert res[0].val["veredito"] == "NAO_DECIDIDO" and "boom" in res[0].val["motivo"]


# ------------------------------------------------------------------ loop_audit (fluxo completo)
def fake_esbmc():
    seen = []

    def fake(cfg, c_file, flags, unwind, query, tag, solver=None):
        seen.append((tag, query, solver))
        if query.startswith("loop_"):
            return _run(Status.UNSAT, query)
        if "__loop_" not in tag and query.startswith("equiv"):
            return EsbmcRun(query, Status.UNKNOWN, [], 1, 0.0, "unwinding assertion", True, {}, "", "limite de desenrolamento insuficiente")
        if query.startswith("reach"):
            return _run(Status.SAT, query, "MAFEC_REACH")
        return _run(Status.UNSAT, query)
    fake.seen = seen
    return fake


def _client():
    return FakeClient([json.dumps(ORACLE[PID])], provider="fake-A")


def _patch_esbmc(monkeypatch, f):
    monkeypatch.setattr(PL, "run_esbmc", f)
    monkeypatch.setattr(LP, "run_esbmc", f)


def test_loop_audit_sombra_grava_validador_inv_e_o_resultado_nao_muda(monkeypatch):
    f = fake_esbmc()
    _patch_esbmc(monkeypatch, f)
    _fake_validar(monkeypatch, {})
    out = loop_audit(load_pair(PAIRS / PID), _cfg("sombra"), [_client()])
    assert out.result.verdict is Verdict.EQUIVALENT, out.result.reason                # igual ao fluxo sem validador
    reg = out.proposals[0]["validador_inv"]
    assert [(n, v, st) for n, v, _, st in reg] == [("INIT", "VALIDA", "proved"), ("STEP", "VALIDA", "proved"),
                                                    ("TERM", "VALIDA", "proved")]


def test_loop_audit_off_nao_tem_validador_inv(monkeypatch):
    _patch_esbmc(monkeypatch, fake_esbmc())
    pv = _fake_validar(monkeypatch, {})
    out = loop_audit(load_pair(PAIRS / PID), _cfg("off"), [_client()])
    assert out.result.verdict is Verdict.EQUIVALENT and pv == []
    assert "validador_inv" not in out.proposals[0]


def test_loop_audit_ativo_veto_vira_feedback_e_poupa_o_esbmc(monkeypatch):
    f = fake_esbmc()
    _patch_esbmc(monkeypatch, f)
    _fake_validar(monkeypatch, {"STEP": INVALIDA_STEP})
    out = loop_audit(load_pair(PAIRS / PID), _cfg("ativo"), [_client()])
    assert out.result.verdict is Verdict.NOT_PROVEN
    assert "validador interno" in out.result.reason and "estado que viola" in out.result.reason
    assert {q for _, q, _ in f.seen if q.startswith("loop_")} == {"loop_INIT"}         # STEP/TERM nunca chegaram ao ESBMC
