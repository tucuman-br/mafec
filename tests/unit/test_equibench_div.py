"""Testes do estágio de divergência do lote EquiBench (scripts/equibench_div.py e a política compor_div)."""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ / "scripts"))
import equibench_batch as B   # noqa: E402
import equibench_div as D     # noqa: E402

PROG = """#include <stdint.h>
static int32_t g_1 = 1;
static uint16_t g_2[3] = {1, 2, 3};
static uint8_t g_3 = 7;
static int32_t *g_4 = &g_1;
static int32_t func_1(void)
{
    int32_t l_1 = 5;
    l_1 += *g_4;
lbl_9:
    g_3 = (uint8_t)(g_3 + 1);
    g_2[1] = (uint16_t)(g_2[1] + 1);
    if (g_1 %s) goto lbl_9;
    return l_1;
}
int main(void)
{
    func_1();
    return 0;
}
"""
SPEC = dict(funcao="func_1", rotulo="lbl_9", ancora="lbl_9:", phi="g_1 != 0", havoc="@auto")


def spec(**kw):
    return D.Spec(pair=0, lado="A", **{**SPEC, **kw})


# ---------------------------------------------------------------- política
@pytest.mark.parametrize("sa,sb,esperado", [
    ("diverge", "diverge", ("inconclusive", "")),
    ("diverge", "limpo", ("not_equivalent", "A")),
    ("limpo", "diverge", ("not_equivalent", "A")),
    ("diverge", "limpo_B", ("not_equivalent", "B")),
    ("diverge", "silencio", ("not_proven", "")),
    ("silencio", "diverge", ("not_proven", "")),
    ("diverge", "UB", ("inconclusive", "")),
    ("diverge", "conflito", ("inconclusive", "")),      # regra anterior à divergência: conflito de UB
    ("diverge", "UB_nativo", ("inconclusive", "")),
])
def test_compor_ub_com_divergencia(sa, sb, esperado):
    v, c, m = B.compor_ub(sa, sb, None)
    assert (v, c) == esperado, m


def test_sem_divergencia_nada_muda():
    assert B.compor_ub("silencio", "limpo", None)[0] == "not_proven"
    assert B.compor_ub("UB", "limpo", None)[:2] == ("not_equivalent", "A")


def test_diverge_nao_pede_fase_de_equivalencia():
    assert B.precisa_equiv("diverge", "limpo") is False
    assert B.precisa_equiv("diverge", "diverge") is False


# ---------------------------------------------------------------- tabela
def test_tabela_do_repo_cobre_os_23_pares():
    tab = D.carregar_tabela(RAIZ / "configs" / "equibench_div_certs.csv")
    pares = {p for p, _ in tab}
    assert pares == {98, 99, 190, 191, 202, 203, 205, 210, 211, 218, 219, 240, 241, 260, 261, 282, 283, 293, 306, 307, 320, 321, 337}
    assert not [k for k, s in tab.items() if s.pendente]
    assert tab[(205, "B")].subs and tab[(205, "B")].unwind == 2000


# ---------------------------------------------------------------- havoc e rótulo
def test_havoc_auto_pega_inteiros_e_pula_ponteiros():
    h, skip = D.havoc_auto(PROG % "")
    assert "g_1:int32_t" in h and "g_2#3:uint16_t" in h and "g_3:uint8_t" in h
    assert "g_4" not in h and any("g_4" in x for x in skip)


def test_rotulo_auto_unico_e_ambiguo():
    assert D.rotulo_auto(PROG % "", "func_1") == "lbl_9"
    dois = PROG.replace("return l_1;", "lbl_8: l_1++;\n    if (l_1 < 3) goto lbl_8;\n    return l_1;") % ""
    with pytest.raises(ValueError):
        D.rotulo_auto(dois, "func_1")


def test_havoc_stmt_vetor_e_escalar():
    assert "for (__h0 = 0; __h0 < 3; __h0++)" in D.havoc_stmt("g_2#3", "uint16_t")
    assert D.havoc_stmt("g_3", "uint8_t") == "g_3 = (uint8_t)nondet_ulong();\n"
    assert D.havoc_stmt("g_1", "int32_t") == "g_1 = (int32_t)nondet_long();\n"


# ---------------------------------------------------------------- geração
@pytest.mark.skipif(not shutil.which("clang"), reason="sem clang")
@pytest.mark.parametrize("modo", ["init", "step", "gate"])
def test_harness_compila(tmp_path, modo):
    src = PROG % ""
    h, _ = D.havoc_auto(src)
    s = D.gera(src, modo, spec(), h)
    f = tmp_path / f"{modo}.c"
    f.write_text(s)
    r = subprocess.run(["clang", "-fsyntax-only", "-w", str(f)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[:400]


def test_step_poe_o_prologo_depois_das_declaracoes():
    src = PROG % ""
    s = D.gera(src, "step", spec(), "g_1:int32_t")
    assert s.index("int32_t l_1 = 5;") < s.index("__cert_on") < s.index("lbl_9:")
    assert s.count('"step"') == 1 and "goto lbl_9; }" in s       # só o goto do prólogo sobrevive
    assert 'func_1();' in s and "saida: fn retornou" in s


def test_subst_label_exige_um_rotulo():
    with pytest.raises(ValueError):
        D.subst_label(PROG % "", "lbl_inexistente", "x")


# ---------------------------------------------------------------- gate nativo
@pytest.mark.skipif(not shutil.which("clang"), reason="sem clang")
def test_gate_ok_e_saiu(tmp_path):
    for cond, esperado in (("", "GATE_OK"), ("&& g_3 != 9", "SAIU(rc=0)")):
        f = tmp_path / "g.c"
        f.write_text(D.gera(PROG % cond, "gate", spec(), "", gate_n=10000))
        assert D.gate_nativo(f, [], 20, san=False) == esperado


@pytest.mark.skipif(not shutil.which("clang"), reason="sem clang")
def test_gate_phi_violado(tmp_path):
    f = tmp_path / "g.c"
    f.write_text(D.gera(PROG % "&& g_3 != 9", "gate", spec(phi="g_3 != 8"), "", gate_n=10000))
    assert D.gate_nativo(f, [], 20, san=False) == "PHI_VIOLADO"


# ---------------------------------------------------------------- ponta a ponta (precisa do ESBMC)
@pytest.mark.skipif(not (shutil.which("esbmc") and shutil.which("clang")), reason="sem esbmc/clang")
def test_certificar_ponta_a_ponta(tmp_path):
    p = tmp_path / "p.c"
    p.write_text(PROG % "")
    ok = D.certificar(p, spec(), [], tmp_path / "ok", timeout=120, gate_n=20000, gate_t=30, gate_san=False)
    assert ok["estado"] == "diverge", ok
    neg = D.certificar(p, spec(phi="g_1 == 0"), [], tmp_path / "neg", timeout=120, gate_n=20000, gate_t=30, gate_san=False)
    assert neg["estado"] == "nao_validado" and "init" in neg["detalhe"]       # controle negativo: φ falsa não certifica
    fin = tmp_path / "f.c"
    fin.write_text(PROG % "&& g_3 != 9")
    t = D.certificar(fin, spec(), [], tmp_path / "t", timeout=120, gate_n=20000, gate_t=30, gate_san=False)
    assert t["estado"] == "nao_validado"                                       # programa que termina nunca é certificado


def test_certificar_sem_parametros_e_arquivo_ruim(tmp_path):
    r = D.certificar(tmp_path / "nao_existe.c", spec(rotulo="?"), [], tmp_path / "x")
    assert r["estado"] == "sem_parametros"
    r = D.certificar(tmp_path / "nao_existe.c", spec(), [], tmp_path / "y")
    assert r["estado"] == "nao_validado" and r["detalhe"].startswith("erro")   # nunca derruba o lote


def test_resumo_div_imprime_tempo_e_llm(capsys):
    rows = [{"pair": 98, "div_a": "diverge", "div_b": "diverge", "veredito": "inconclusive", "classe": "",
             "tempo_s": "120.5", "tempo_div_s": "98.0", "chamadas_llm": 0}]
    B.resumo_div(rows, 0)
    out = capsys.readouterr().out
    assert "tempo 120.5s" in out and "chamadas LLM 0" in out and "variou em 0 linhas" in out


def test_contar_chamadas_llm(tmp_path):
    assert D.contar_chamadas_llm(tmp_path) is None
    (tmp_path / "var" / "llm").mkdir(parents=True)
    (tmp_path / "var" / "llm" / "calls.jsonl").write_text('{"a":1}\n\n{"a":2}\n')
    assert D.contar_chamadas_llm(tmp_path) == 2


# ---------------------------------------------------------------- modo estrito e vacuidade
PROG2 = """#include <stdint.h>
union U0 { int32_t f0; uint8_t f1; };
static int32_t g_1 = 1;
static uint8_t g_3 = 7;
static int32_t g_9[2][3] = {{1,2,3},{4,5,6}};
static int32_t func_5(int32_t p_6, uint16_t p_7, int32_t *p_8, union U0 p_9)
{
    int32_t l_1 = 5;
    int32_t l_2[4] = {1, 2, 3, 4};
    int16_t *l_3 = (void *)0;
    int i, j;
    uint8_t l_4 = 9;
lbl_9:
    g_3 = (uint8_t)(g_3 + 1);
    if (g_1 + p_6 %s) goto lbl_9;
    return l_1 + *p_8;
}
int main(void)
{
    func_5(0, 0, &g_1, (union U0){0});
    return 0;
}
"""
SPEC2 = dict(funcao="func_5", rotulo="lbl_9", ancora="lbl_9:", phi="g_1 + p_6 != 0", callargs="0,0,&g_1,(union U0){0}", havoc="g_1:int32_t,g_3:uint8_t")


def test_parse_params_e_locais():
    ps = D.parse_params(PROG2 % "", "func_5")
    assert [(p["nome"], p["ptr"], p["agregado"]) for p in ps] == [("p_6", False, False), ("p_7", False, False), ("p_8", True, False), ("p_9", False, True)]
    assert D.parse_params(PROG % "", "func_1") == []
    loc = D.locais_antes(PROG2 % "", "func_5", "lbl_9")
    assert "l_1:int32_t" in loc and "l_2#4:int32_t" in loc and "i:int" in loc and "j:int" in loc and "l_4:uint8_t" in loc
    assert not any(x.startswith("l_3") for x in loc)                 # ponteiro local fica de fora


def test_endurecer_acrescenta_params_locais_e_ponteiros():
    sp = spec(**SPEC2)
    sp2, hv = D.endurecer(PROG2 % "", sp, sp.havoc)
    itens = hv.split(",")
    assert "p_6:int32_t" in itens and "p_7:uint16_t" in itens and "l_1:int32_t" in itens
    assert not any(x.startswith("p_8") or x.startswith("p_9") for x in itens)
    assert sp2.phi == "(g_1 + p_6 != 0) && p_8 == (&g_1)"
    assert sp2.callargs == "0,0,&g_1,(union U0){0}"


def test_endurecer_sorteia_agregado_usado_no_laco_e_rejeita_callargs_errados():
    usa = (PROG2 % "").replace("if (g_1 + p_6", "if (p_9.f0 + g_1 + p_6")
    sp2, hv = D.endurecer(usa, spec(**SPEC2), SPEC2["havoc"])
    assert "p_9^:union U0" in hv.split(",")
    sp3, hv3 = D.endurecer(PROG2 % "", spec(**SPEC2), SPEC2["havoc"])          # agregado NÃO usado depois do rótulo: fica de fora
    assert not any(x.startswith("p_9") for x in hv3.split(","))
    with pytest.raises(ValueError):
        D.endurecer(PROG2 % "", spec(**{**SPEC2, "callargs": "0,0"}), "")


def test_havoc_stmt_agregado_sorteia_bytes():
    st = D.havoc_stmt("p_9^", "union U0")
    assert "sizeof(p_9)" in st and "(unsigned char *)&p_9" in st and "nondet_ulong" in st


@pytest.mark.skipif(not shutil.which("clang"), reason="sem clang")
@pytest.mark.parametrize("modo,vac", [("step", False), ("step", True)])
def test_harness_com_agregado_compila(tmp_path, modo, vac):
    src = (PROG2 % "").replace("if (g_1 + p_6", "if (p_9.f0 + g_1 + p_6")
    sp, hv = D.endurecer(src, spec(**SPEC2), SPEC2["havoc"])
    f = tmp_path / "h.c"
    f.write_text(D.gera(src, modo, sp, hv, vac=vac))
    r = subprocess.run(["clang", "-fsyntax-only", "-w", str(f)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[:500]


def test_callargs_padrao():
    ps = D.parse_params(PROG2 % "", "func_5")
    assert D.callargs_padrao(ps) == ["0", "0", "0", "(union U0){0}"]


@pytest.mark.skipif(not shutil.which("clang"), reason="sem clang")
@pytest.mark.parametrize("modo,vac", [("init", False), ("step", False), ("step", True), ("gate", False)])
def test_harness_estrito_compila(tmp_path, modo, vac):
    src = PROG2 % ""
    sp, hv = D.endurecer(src, spec(**SPEC2), SPEC2["havoc"])
    f = tmp_path / "h.c"
    f.write_text(D.gera(src, modo, sp, hv, vac=vac))
    r = subprocess.run(["clang", "-fsyntax-only", "-w", str(f)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[:500]


def test_vac_troca_o_goto_do_prologo_por_assert():
    s = D.gera(PROG % "", "step", spec(), "g_1:int32_t", vac=True)
    assert 'assert(0,"vacuo")' in s and "goto lbl_9; }" not in s.split("int main")[0].split("__cert_on")[1].split("}")[0]
    s2 = D.gera(PROG % "", "step", spec(), "g_1:int32_t", vac=False)
    assert 'assert(0,"vacuo")' not in s2


# ---------------------------------------------------------------- ordem das obrigações em certificar (ESBMC simulado)
class _FakeEsbmc:
    def __init__(self, respostas):
        self.respostas, self.chamadas = respostas, []

    def __call__(self, arq, unwind, inc, solver, timeout):
        nome = Path(arq).stem.rsplit("_", 1)[-1]
        self.chamadas.append((nome, solver))
        return self.respostas.get(nome, "SUCCESSFUL")


@pytest.mark.skipif(not shutil.which("clang"), reason="sem clang")
def test_certificar_valido_com_esbmc_simulado(tmp_path, monkeypatch):
    p = tmp_path / "p.c"
    p.write_text(PROG % "")
    fake = _FakeEsbmc({"vac": "FAILED[vacuo]"})
    monkeypatch.setattr(D, "esbmc_cert", fake)
    r = D.certificar(p, spec(), [], tmp_path / "o", gate_n=5000, gate_t=20, gate_san=False)
    assert r["estado"] == "diverge", r
    assert [c[0] for c in fake.chamadas] == ["init", "init", "step", "step", "vac"]


@pytest.mark.skipif(not shutil.which("clang"), reason="sem clang")
def test_certificar_passo_vazio_nao_valida(tmp_path, monkeypatch):
    p = tmp_path / "p.c"
    p.write_text(PROG % "")
    monkeypatch.setattr(D, "esbmc_cert", _FakeEsbmc({"vac": "SUCCESSFUL"}))      # φ inalcançável: assert(0) nunca falha
    r = D.certificar(p, spec(), [], tmp_path / "o", gate_n=5000, gate_t=20, gate_san=False)
    assert r["estado"] == "nao_validado" and "vacuidade" in r["detalhe"]


@pytest.mark.skipif(not shutil.which("clang"), reason="sem clang")
def test_gate_antes_barra_phi_falsa_sem_chamar_esbmc(tmp_path, monkeypatch):
    p = tmp_path / "p.c"
    p.write_text(PROG % "&& g_3 != 9")
    fake = _FakeEsbmc({})
    monkeypatch.setattr(D, "esbmc_cert", fake)
    r = D.certificar(p, spec(phi="g_3 != 8"), [], tmp_path / "o", gate_n=5000, gate_t=20, gate_san=False, gate_antes=True)
    assert r["estado"] == "nao_validado" and r["gate"] == "PHI_VIOLADO" and fake.chamadas == []


@pytest.mark.skipif(not shutil.which("clang"), reason="sem clang")
def test_gate_antes_barra_erro_de_compilacao(tmp_path, monkeypatch):
    p = tmp_path / "p.c"
    p.write_text(PROG % "")
    fake = _FakeEsbmc({})
    monkeypatch.setattr(D, "esbmc_cert", fake)
    r = D.certificar(p, spec(phi="nome_que_nao_existe != 0"), [], tmp_path / "o", gate_antes=True)
    assert r["estado"] == "nao_validado" and r["detalhe"].startswith("compilacao") and fake.chamadas == []


@pytest.mark.skipif(not shutil.which("clang"), reason="sem clang")
def test_certificar_estrito_ponta_a_ponta_simulada(tmp_path, monkeypatch):
    p = tmp_path / "p.c"
    p.write_text(PROG2 % "")
    sp = spec(**SPEC2)
    sp.estrito = True
    monkeypatch.setattr(D, "esbmc_cert", _FakeEsbmc({"vac": "FAILED[vacuo]"}))
    r = D.certificar(p, sp, [], tmp_path / "o", gate_n=5000, gate_t=20, gate_san=False, gate_antes=True)
    assert r["estado"] == "diverge", r
    assert "p_8 == (&g_1)" in (tmp_path / "o" / "p_gate.c").read_text()


PROG3 = """#include <stdint.h>
static int32_t g_1 = 1;
static int32_t func_7(int32_t p_1)
{
    int32_t l_1 = 5;
    for (l_1 = 0; l_1 < 3; l_1++)
    {
        int32_t l_75 = 2;
        g_1 += l_75;
    }
    {
        int16_t l_95[2][3] = {{0}};
        g_1 += l_95[0][0];
    }
    if (g_1)
    {
        int8_t l_7 = 1;
        {
lbl_3:
            g_1 += l_7;
            if (g_1) goto lbl_3;
        }
    }
    return l_1;
}
int main(void)
{
    func_7(0);
    return 0;
}
"""


def test_locais_antes_ignora_blocos_ja_fechados():
    loc = D.locais_antes(PROG3, "func_7", "lbl_3")
    nomes = [x.split(":")[0].split("#")[0] for x in loc]
    assert "l_1" in nomes and "l_7" in nomes                    # função e bloco ainda aberto no rótulo
    assert "l_75" not in nomes and "l_95" not in nomes          # blocos fechados: o nome não existe no rótulo
