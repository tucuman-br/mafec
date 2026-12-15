"""Testes do gerador de miter SV-COMP e dos analisadores de saída (sem CPAchecker/UAutomizer)."""
import csv
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import equibench_compara as C  # noqa: E402

PROG = """
#include "csmith.h"
static int g_1 = 0;
static int g_2 = 5;
static int func_1(void) { g_1 = %s; return g_1; }
int main(int argc, char *argv[]) { func_1(); g_2 = g_2 + 1; return 0; }
"""
tem = shutil.which("clang") and shutil.which("gcc")


@pytest.fixture
def rt(tmp_path):
    d = tmp_path / "rt"
    d.mkdir()
    (d / "csmith.h").write_text("#include <stdint.h>\n#include <stdlib.h>\n")
    return [f"-I{d}"]


@pytest.mark.skipif(not tem, reason="sem clang/gcc")
def test_par_igual_tem_sanidade_ok(tmp_path, rt):
    g = C.gera_sv(PROG % "3", PROG % "1 + 2", rt, tmp_path, 1)
    assert g["nativo"] == "igual" and g["sanidade"] == "ok" and g["i"].exists()
    txt = g["i"].read_text()
    assert "reach_error" in txt and "__ESBMC_assert" not in txt and "#include" not in txt
    assert "__eqb_memcmp(" in txt and " memcmp(" not in txt.replace("__eqb_memcmp(", "")


@pytest.mark.skipif(not tem, reason="sem clang/gcc")
def test_par_diferente_alcanca_reach_error(tmp_path, rt):
    g = C.gera_sv(PROG % "3", PROG % "4", rt, tmp_path, 2)
    assert g["nativo"] == "DIFERENTE" and g["sanidade"] == "ok"


def test_parse_cpachecker():
    assert C.parse_cpa("Verification result: TRUE. No property violation", False) == ("TRUE", "")
    assert C.parse_cpa("Verification result: FALSE. Property violation (unreach-call)", False)[0] == "FALSE"
    assert C.parse_cpa("Verification result: UNKNOWN, incomplete analysis.", False)[0] == "UNKNOWN"
    assert C.parse_cpa("", True)[0] == "TIMEOUT"
    assert C.parse_cpa("Exception in thread main", False)[0] == "ERRO"


def test_parse_uautomizer():
    assert C.parse_uaut("....\nResult:\nTRUE\n", False)[0] == "TRUE"
    assert C.parse_uaut("....\nResult:\nFALSE\n", False)[0] == "FALSE"
    assert C.parse_uaut("....\nResult:\nUNKNOWN\n", False)[0] == "UNKNOWN"
    assert C.parse_uaut("..." , True)[0] == "TIMEOUT"
    assert C.parse_uaut("Result:\nERROR\n", False)[0] == "ERRO"


def test_resumo_marca_falsa_equivalencia(tmp_path, capsys):
    p = tmp_path / "r.csv"
    with p.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=C.COLUNAS)
        w.writeheader()
        w.writerow({**{c: "" for c in C.COLUNAS}, "pair": 1, "rotulo": "not_equivalent", "nativo": "DIFERENTE",
                    "sanidade": "ok", "cpachecker": "TRUE", "cpachecker_s": "3.0"})
        w.writerow({**{c: "" for c in C.COLUNAS}, "pair": 2, "rotulo": "equivalent", "nativo": "igual",
                    "sanidade": "ok", "cpachecker": "FALSE", "cpachecker_s": "2.0"})
    C.resumo(p)
    out = capsys.readouterr().out
    assert "FALSA EQUIVALENCIA" in out and "falsa diferença" in out


def test_caminhos_relativos_nao_duplicam(tmp_path, monkeypatch):
    """Regressão: com --workdir relativo o spec era passado relativo e o cwd=wd duplicava o caminho."""
    fake = tmp_path / "fakecpa.sh"
    fake.write_text("#!/bin/sh\nwhile [ $# -gt 0 ]; do [ \"$1\" = --spec ] && S=$2; shift; done\n"
                    "[ -f \"$S\" ] && echo 'Verification result: TRUE. ok' || echo 'Exception: spec ausente'\n")
    fake.chmod(0o755)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "w").mkdir()
    (tmp_path / "w" / "m.i").write_text("int main(void){return 0;}")

    class A:
        cpachecker = str(fake); heap = "100M"; timeout = 5; workdir = Path("w")

    v, seg, obs = C.roda_ferramenta("cpachecker", Path("w/m.i"), Path("w"), A())
    assert v == "TRUE", obs


def test_cpachecker_limite_de_cpu_e_timeout():
    o = "Analysis was terminated (The CPU-time limit of 120s has elapsed.)\nVerification result: UNKNOWN, incomplete analysis."
    assert C.parse_cpa(o, False)[0] == "TIMEOUT"


def test_floatn_substituido():
    s = C.RX_FLOATN.sub(lambda m: C.FLOATN[m.group(1)], "extern _Float128 f(_Float64x, _Float32 y); int _Float1280;")
    assert "_Float" not in s.replace("_Float1280", "") and "long double f(long double, float y)" in s


def test_menores_escolhe_os_menores(tmp_path, monkeypatch, capsys):
    import json
    f = tmp_path / "d.jsonl"
    mk = lambda i, n: json.dumps({"pair_id": i, "truth_label": True, "program_1_code": "x" * n, "program_2_code": "y" * n})
    f.write_text("\n".join([mk(0, 90), mk(1, 10), mk(2, 50), mk(3, 20)]))
    monkeypatch.setattr(sys, "argv", ["x", str(f), "--todos", "--menores", "2", "--dry-run", "--workdir", str(tmp_path / "w"),
                                      "--out", str(tmp_path / "o.csv")])
    try:
        C.main()
    except Exception:
        pass
    assert "pares escolhidos (menores): 1,3" in capsys.readouterr().out


@pytest.mark.skipif(not tem, reason="sem clang/gcc")
def test_globais_comparadas_por_tipo(tmp_path, rt):
    g = C.gera_sv(PROG % "3", PROG % "3", rt, tmp_path, 7)
    txt = g["i"].read_text()
    assert "g_1_A == g_1_B" in txt.replace("(", "").replace(")", "")
    assert "__eqb_memcmp((const void *)&g_1_A" not in txt


def test_certo_e_placar():
    assert C.certo("TRUE", "igual") == "acerto" and C.certo("FALSE", "DIFERENTE") == "acerto"
    assert C.certo("TRUE", "DIFERENTE") == "falsa_equiv" and C.certo("not_equivalent", "igual") == "falsa_dif"
    assert C.certo("UNKNOWN", "igual") == "indeciso" and C.certo("TRUE", "timeout") == "sem_ref"
    p = C.placar([{"nat": "igual", "v": "TRUE", "t": 2.0}, {"nat": "DIFERENTE", "v": "TRUE", "t": 4.0}], lambda r: r["t"])
    assert p["acerto"] == 1 and p["falsa_equiv"] == 1 and p["tempo_total_s"] == 6


def test_junta_mafec_e_amostra(tmp_path, capsys, monkeypatch):
    import json
    cols = C.COLUNAS
    r = {c: "" for c in cols}
    r.update(pair=1, rotulo="equivalent", nativo="igual", sanidade="ok", cpachecker="TRUE", cpachecker_s="3.0", uautomizer="UNKNOWN", uautomizer_s="9.0")
    p = tmp_path / "c.csv"
    with p.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        w.writerow(r)
    m = tmp_path / "m.csv"
    m.write_text("pair,nativo,veredito,classe,tempo_s,tempo_div_s\n1,igual,equivalent,A,4.0,0.0\n")
    C.resumo(p, m, "MAFEC (sem LLM)", tmp_path / "t.csv")
    out = capsys.readouterr().out
    assert "MAFEC (sem LLM)" in out and (tmp_path / "t.csv").exists()
    d = tmp_path / "d.jsonl"
    mk = lambda i, lab: json.dumps({"pair_id": i, "truth_label": lab, "program_1_code": "x", "program_2_code": "y"})
    d.write_text("\n".join(mk(i, i % 2 == 0) for i in range(20)))
    for _ in range(2):
        monkeypatch.setattr(sys, "argv", ["x", str(d), "--todos", "--amostra", "6", "--semente", "3", "--dry-run",
                                          "--workdir", str(tmp_path / "w"), "--out", str(tmp_path / "o.csv")])
        try:
            C.main()
        except Exception:
            pass
    linhas = [l for l in capsys.readouterr().out.splitlines() if l.startswith("amostra")]
    assert len(linhas) == 2 and linhas[0] == linhas[1]          # reprodutível


PROG_PTR = """
#include "csmith.h"
static int g_1 = 0;
static int32_t *g_3 = (void*)0;
static volatile int32_t * volatile g_4[3] = {(void*)0, (void*)0, (void*)0};
union U0 { int32_t *f0; int32_t f1; };
static union U0 g_5 = {(void*)0};
static int func_1(void) { g_1 = %s; return g_1; }
int main(int argc, char *argv[]) { func_1(); return 0; }
"""


@pytest.mark.skipif(not tem, reason="sem clang/gcc")
def test_ponteiros_comparados_por_valor_sem_memcmp(tmp_path, rt):
    """Regressão (pares 100/118/146/364 do lote): global ponteiro (ou array de ponteiros) ficava com memcmp byte a byte,
    que o CPAchecker modela mal => falsa diferença. No executor passa a comparar o valor do ponteiro."""
    g = C.gera_sv(PROG_PTR % "3", PROG_PTR % "3", rt, tmp_path, 8)
    assert g["erro"] == "", g["erro"]
    txt = g["i"].read_text()
    assert "__eqb_memcmp((const void *)&g_3_A" not in txt
    assert "__eqb_memcmp((const void *)&g_4_A" not in txt
    assert "(const void *)(g_3_A) == (const void *)(g_3_B)" in txt
    assert "(const void *)(g_4_A[2]) == (const void *)(g_4_B[2])" in txt
    assert g["sanidade"] == "ok"
