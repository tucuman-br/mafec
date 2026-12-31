"""Adaptador do validador de invariantes: nunca veta por falha; só INVALIDA reprova (sem depender do z3)."""
import json
import sys
from pathlib import Path

from mafec.auditor import invval


def _fake(tmp_path, corpo: str) -> Path:
    s = tmp_path / "fake_inv_ir.py"
    s.write_text(corpo, encoding="utf-8")
    return s


def _obl(tmp_path, nome="STEP") -> Path:
    f = tmp_path / f"obl_{nome}.c"
    f.write_text("int main(void){return 0;}\n", encoding="utf-8")
    return f


def _run(tmp_path, corpo, nome="STEP", timeout=10):
    return invval.validar(_obl(tmp_path, nome), python=sys.executable, script=_fake(tmp_path, corpo), timeout_s=timeout)


def _emite(d) -> str:
    return f"import json\nprint(json.dumps({d!r}))\n"


def test_invalida_devolve_contraexemplo(tmp_path):
    r = _run(tmp_path, _emite({"STEP": {"veredito": "INVALIDA", "motivo": "ub:signed-overflow",
                                          "contra": {"n": 3, "s": 2147468240, "i": -1}}, "geral": "INVALIDA"}))
    assert r["veredito"] == "INVALIDA" and r["contra"]["s"] == 2147468240
    assert invval.contra_texto(r["contra"]) == "n=3, s=2147468240, i=-1"


def test_valida_e_nao_decidido_passam(tmp_path):
    assert _run(tmp_path, _emite({"INIT": {"veredito": "VALIDA", "motivo": "", "contra": {}}}), "INIT")["veredito"] == "VALIDA"
    r = _run(tmp_path, _emite({"TERM": {"veredito": "NAO_DECIDIDO", "motivo": "Undecided: x", "contra": {}}}), "TERM")
    assert r["veredito"] == "NAO_DECIDIDO" and "Undecided" in r["motivo"]


def test_falhas_nunca_viram_invalida(tmp_path):
    casos = {
        "crash": "import sys\nsys.stderr.write('Traceback\\nModuleNotFoundError: z3\\n')\nsys.exit(1)\n",
        "lixo": "print('isto nao e json')\n",
        "veredito_estranho": _emite({"STEP": {"veredito": "TALVEZ", "contra": {}}}),
        "chave_ausente": _emite({"INIT": {"veredito": "INVALIDA", "contra": {}}}),     # pediu STEP, veio INIT
        "contra_ruim": _emite({"STEP": {"veredito": "INVALIDA", "contra": {"x": "abc"}}}),
    }
    for nome, corpo in casos.items():
        r = _run(tmp_path, corpo)
        assert r["veredito"] == "NAO_DECIDIDO", nome


def test_timeout_e_ausencias(tmp_path):
    r = _run(tmp_path, "import time\ntime.sleep(5)\n", timeout=1)
    assert r["veredito"] == "NAO_DECIDIDO" and "timeout" in r["motivo"]
    assert invval.validar(_obl(tmp_path), python=sys.executable, script=tmp_path / "nao_existe.py")["veredito"] == "NAO_DECIDIDO"
    assert invval.validar(_obl(tmp_path), python="/nao/existe/python", script=_fake(tmp_path, "pass\n"))["veredito"] == "NAO_DECIDIDO"
    bad = tmp_path / "qualquer.c"
    bad.write_text("x", encoding="utf-8")
    assert invval.validar(bad, python=sys.executable, script=_fake(tmp_path, "pass\n"))["veredito"] == "NAO_DECIDIDO"


def test_padrao_python_respeita_env(monkeypatch):
    monkeypatch.setenv("MAFEC_VALIDADOR_PY", "/x/py")
    assert invval.padrao_python() == "/x/py"
