import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import equibench_anota as A  # noqa: E402

L = [{"pair": "250", "veredito": "not_proven", "classe": "", "motivo": "silêncio"},
     {"pair": "1", "veredito": "equivalent", "classe": "A", "motivo": "ok"}]


def test_rebaixa_para_inconclusive_e_guarda_original():
    out = A.aplicar(L, [{"pair": "250", "veredito": "inconclusive", "classe": "", "motivo": "UB"}])
    r = {x["pair"]: x for x in out}
    assert r["250"]["veredito"] == "inconclusive" and r["250"]["anotado"] == "1"
    assert r["250"]["veredito_original"] == "not_proven" and "UB" in r["250"]["motivo"]
    assert r["1"]["veredito"] == "equivalent" and r["1"]["anotado"] == "0"
    assert L[0]["veredito"] == "not_proven"            # entrada não é alterada


@pytest.mark.parametrize("v", ["equivalent", "not_equivalent", "qualquer"])
def test_nunca_promove(v):
    with pytest.raises(ValueError):
        A.aplicar(L, [{"pair": "250", "veredito": v, "classe": "A", "motivo": "x"}])


def test_par_inexistente_e_duplicado():
    with pytest.raises(ValueError):
        A.aplicar(L, [{"pair": "999", "veredito": "inconclusive", "classe": "", "motivo": "x"}])
    with pytest.raises(ValueError):
        A.aplicar(L, [{"pair": "250", "veredito": "inconclusive", "classe": "", "motivo": "x"}] * 2)
