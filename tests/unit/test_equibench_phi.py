"""Testes do estágio LLM de φ (scripts/equibench_phi.py): reescrita, triagem nativa, prompt, portões, failover."""
import json
import shutil
import sys
from argparse import Namespace
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ / "scripts"))
sys.path.insert(0, str(RAIZ / "src"))
import equibench_div as D   # noqa: E402
import equibench_phi as P   # noqa: E402
from mafec.llm.client import FakeClient, LLMError, LLMResponse  # noqa: E402

TEM_CLANG = shutil.which("clang") is not None

PROG = """#include <stdint.h>
static int32_t g_1 = 1;
static uint8_t g_3 = 7;
static int32_t func_2(int32_t p_1)
{
    return p_1 + 1;
}
static int32_t func_1(void)
{
    int32_t l_1 = 5;
    l_1 += g_1;
lbl_9:
    g_3 = (uint8_t)(g_3 + 1);
    l_1 = func_2(l_1);
    if (g_1 != 0) goto lbl_9;
    return l_1;
}
int main(void)
{
    func_1();
    return 0;
}
"""

TERMINA = PROG.replace("static int32_t g_1 = 1;", "static int32_t g_1 = 0;")


def a_ns(**kw):
    base = dict(unwind=200, timeout=60, gate_n=5000, gate_t=20, max_tent=3, timeout_tri=20, modo="portfolio",
                out_dir=Path("."), gate_san=False)
    base.update(kw)
    return Namespace(**base)


# ---------------------------------------------------------------- reescrita
def test_reescreve_for_vazio():
    s = "int f(void){ int i; for (i = 0; i < 3; i++) {} for (i = 0; i < 2; i++) { i += 0; } return 0; }"
    r = P.reescreve_for_vazio(s)
    assert "lbl_cert_1:" in r and "if (i < 3) { i++; goto lbl_cert_1; }" in r
    assert "for (i = 0; i < 2; i++) { i += 0; }" in r            # corpo não vazio: intocado
    assert "lbl_cert_2" not in r


def test_reescreve_for_vazio_cond_vazia_e_parenteses_aninhados():
    r = P.reescreve_for_vazio("void f(void){ for (g = (1+(2)); ; g = g(3)) {} }")
    assert "if (1)" in r and "g = g(3);" in r and "g = (1+(2));" in r


def test_reescreve_nao_toca_declaracao_no_init():
    s = "void f(void){ for (int i = 0; i < 3; i++) {} }"
    assert P.reescreve_for_vazio(s) == s


# ---------------------------------------------------------------- funções e candidatos
def test_funcoes_e_candidatos():
    fs = P.funcoes(PROG)
    assert set(fs) == {"func_1", "func_2"}
    assert P.candidatos(PROG) == [("func_1", "lbl_9")]
    assert P.candidatos(PROG.replace("goto lbl_9;", "return 0;")) == []


# ---------------------------------------------------------------- triagem nativa (clang real)
@pytest.mark.skipif(not TEM_CLANG, reason="sem clang")
def test_triagem_acha_rotulo_quente_e_observacoes(tmp_path):
    t = P.triagem(PROG, [], tmp_path / "tri", n=3000, timeout=20)
    assert t.quente and (t.funcao, t.rotulo) == ("func_1", "lbl_9")
    assert [n for n, _ in t.obs] == [1, 2, 1000, 3000]
    assert all(v["g_1"] == 1 for _, v in t.obs)
    obs = P.observacoes(t)
    assert "Constantes em todas as chegadas: g_1=1" in obs and "g_3" in obs


@pytest.mark.skipif(not TEM_CLANG, reason="sem clang")
def test_triagem_programa_que_termina_nao_e_quente(tmp_path):
    t = P.triagem(TERMINA, [], tmp_path / "tri", n=3000, timeout=20)
    assert not t.quente and "nenhum rótulo" in t.motivo


# ---------------------------------------------------------------- prompt
def test_prompt_tem_funcao_obs_callee_e_feedback():
    tri = P.Triagem("func_1", "lbl_9", [(1, {"g_1": 1}), (2, {"g_1": 1})])
    p = P.monta_prompt(PROG, tri, [])
    assert "lbl_9" in p and "g_3 = (uint8_t)(g_3 + 1)" in p and "static int32_t g_1" in p
    assert "return p_1 + 1" in p and "g_1=1" in p and "REJEITADAS" not in p
    p2 = P.monta_prompt(PROG, tri, ["φ = g_1 > 5 → φ é FALSA"])
    assert "REJEITADAS" in p2 and "φ = g_1 > 5" in p2
    assert "tabela" not in p.lower()                                # nada da tabela manual vaza


# ---------------------------------------------------------------- portão G0 e parse
@pytest.mark.parametrize("phi,ok", [
    ("g_1 != 0", True), ("(g_1 & 1U) == 1U && g_3 >= 0", True), ("(uint8_t)(g_3 + 1) != 0", True),
    ("g_1 = 3", False), ("g_1++ > 0", False), ("f(g_1)", False), ("g_1; g_2", False), ("", False),
    ("x" * 400, False), ("__ESBMC_assume(1)", False), ("g_1 != 0 // c", False),
])
def test_valida_phi(phi, ok):
    assert (P.valida_phi(phi) == "") is ok


def test_parse_resposta():
    d = P.parse_resposta('```json\n{"phi":"g_1 != 0","havoc_extra":["l_1:int32_t"],"explicacao":"x"}\n```')
    assert d["phi"] == "g_1 != 0" and d["havoc_extra"] == ["l_1:int32_t"] and d["callargs"] == ""
    assert P.parse_resposta('texto antes {"phi":"1"} depois')["phi"] == "1"
    assert P.parse_resposta("não é json") is None
    assert P.parse_resposta('{"phi": 3}') is None
    assert P.valida_havoc_extra(["l_1:int32_t", "v#4x3:uint8_t"]) == ""
    assert P.valida_havoc_extra(["p:int *"]) != ""


# ---------------------------------------------------------------- cota e proponente
def test_classe_erro():
    assert P.classe_erro("HTTP 429: You exceeded your current quota") == "quota"
    assert P.classe_erro("HTTP 400: Your credit balance is too low") == "quota"
    assert P.classe_erro("provedor gemini desativado nesta execução: cota") == "quota"
    assert P.classe_erro("HTTP 503 unavailable") == "transitorio"


def test_proponente_conta_e_esgota_por_cota():
    c = FakeClient([LLMResponse("{}", "fake", "m"), LLMError("HTTP 429 quota exceeded")], provider="gemini")
    c.script = [LLMResponse("{}", "g", "m")] * 1 + [LLMError("HTTP 429 quota exceeded")]
    p = P.Proponente("gemini", c)
    t, e = p.pergunta("s", "p1")
    assert e == "" and p.reais == 1
    t, e = p.pergunta("s", "p2")
    assert t is None and p.estado == "esgotado" and "quota" in p.motivo
    t, e = p.pergunta("s", "p3")                                         # nem chama mais
    assert t is None and len(c.calls) == 2


def test_proponente_limite_simulado_de_chamadas():
    c = FakeClient(lambda s, p: "{}", provider="claude")
    p = P.Proponente("claude", c, max_chamadas=2)
    for _ in range(2):
        assert p.pergunta("s", "x")[0] == "{}"
    t, e = p.pergunta("s", "x")
    assert t is None and p.estado == "esgotado" and "limite simulado" in e


def test_proponente_tres_falhas_seguidas_indisponivel():
    c = FakeClient(lambda s, p: LLMError("HTTP 503"), provider="claude")
    p = P.Proponente("claude", c)
    for _ in range(3):
        p.pergunta("s", "x")
    assert p.estado == "indisponivel"


def test_proponente_tokens_quando_o_cliente_informa():
    class C:
        provider, model = "gemini", "m"

        def complete(self, s, p):
            r = LLMResponse("{}", "gemini", "m")
            r.tokens_in, r.tokens_out = 120, 30
            return r
    p = P.Proponente("gemini", C())
    p.pergunta("s", "x")
    assert (p.tok_in, p.tok_out) == (120, 30)


# ---------------------------------------------------------------- portões e ciclo (ESBMC simulado, clang real)
class _Esb:
    def __init__(self, resp=None):
        self.resp, self.n = resp or {}, []

    def __call__(self, arq, unwind, inc, solver, timeout):
        nome = Path(arq).stem.rsplit("_", 1)[-1]
        self.n.append(nome)
        return self.resp.get(nome, "FAILED[vacuo]" if nome == "vac" else "SUCCESSFUL")


def _tri():
    return P.Triagem("func_1", "lbl_9", [(1, {"g_1": 1})])


def _resp(phi, extra=()):
    return json.dumps({"phi": phi, "havoc_extra": list(extra), "explicacao": "t"})


@pytest.mark.skipif(not TEM_CLANG, reason="sem clang")
def test_ciclo_aprende_com_feedback_e_certifica(tmp_path, monkeypatch):
    esb = _Esb()
    monkeypatch.setattr(D, "esbmc_cert", esb)
    arq = tmp_path / "p.c"
    arq.write_text(PROG)
    c = FakeClient([_resp("g_1 != 1"), _resp("g_1 != 0", ["l_1:int32_t"])], provider="gemini")
    p = P.Proponente("gemini", c)
    r = P.resolve_programa(arq, _tri(), p, [], tmp_path / "o", a_ns(), PROG)
    assert r["ok"] and r["tentativas"] == 2 and r["phi"] == "g_1 != 0"
    assert len(r["rejeicoes"]) == 1 and r["rejeicoes"][0].startswith("G2")       # 1ª φ barrada no gate nativo
    assert "FALSA" in c.calls[1][1] and "g_1 != 1" in c.calls[1][1]               # feedback chegou ao 2º prompt
    assert esb.n.count("init") == 2                                               # ESBMC só rodou para a φ que passou no gate


@pytest.mark.skipif(not TEM_CLANG, reason="sem clang")
def test_phi_impura_nao_chega_nem_ao_clang(tmp_path, monkeypatch):
    esb = _Esb()
    monkeypatch.setattr(D, "esbmc_cert", esb)
    arq = tmp_path / "p.c"
    arq.write_text(PROG)
    p = P.Proponente("claude", FakeClient([_resp("g_1 = 1")], provider="claude"))
    r = P.resolve_programa(arq, _tri(), p, [], tmp_path / "o", a_ns(max_tent=1), PROG)
    assert not r["ok"] and r["etapa_final"] == "G0" and esb.n == []


@pytest.mark.skipif(not TEM_CLANG, reason="sem clang")
def test_vacuidade_barra_phi_inalcancavel(tmp_path, monkeypatch):
    monkeypatch.setattr(D, "esbmc_cert", _Esb({"vac": "SUCCESSFUL"}))
    arq = tmp_path / "p.c"
    arq.write_text(PROG)
    p = P.Proponente("claude", FakeClient([_resp("g_1 != 0")], provider="claude"))
    r = P.resolve_programa(arq, _tri(), p, [], tmp_path / "o", a_ns(max_tent=1), PROG)
    assert not r["ok"] and "vacuidade" in r["detalhe"]


@pytest.mark.skipif(not TEM_CLANG, reason="sem clang")
def test_failover_quando_um_modelo_esgota(tmp_path, monkeypatch):
    monkeypatch.setattr(D, "esbmc_cert", _Esb())
    arq = tmp_path / "p.c"
    arq.write_text(PROG)
    gem = P.Proponente("gemini", FakeClient([LLMError("HTTP 429 quota exceeded")], provider="gemini"))
    cla = P.Proponente("claude", FakeClient([_resp("g_1 != 0")], provider="claude"))
    a = a_ns(max_tent=2)
    rg = P.resolve_programa(arq, _tri(), gem, [], tmp_path / "o", a, PROG)
    rc = P.resolve_programa(arq, _tri(), cla, [], tmp_path / "o", a, PROG)
    assert not rg["ok"] and gem.estado == "esgotado"
    assert rc["ok"] and cla.estado == "ativo"                                      # o outro segue e certifica
    rg2 = P.resolve_programa(arq, _tri(), gem, [], tmp_path / "o2", a, PROG)       # programa seguinte: sem nova chamada
    assert rg2["tentativas"] == 0 and len(gem.cliente.calls) == 1


# ---------------------------------------------------------------- processa() ponta a ponta (arquivos reais, ESBMC simulado)
@pytest.mark.skipif(not TEM_CLANG, reason="sem clang")
def test_processa_portfolio_dois_modelos_e_programa_que_termina(tmp_path, monkeypatch):
    monkeypatch.setattr(D, "esbmc_cert", _Esb())
    wd = tmp_path / "wd"
    wd.mkdir()
    (wd / "miter_7_ubA.c").write_text(PROG)
    (wd / "miter_8_ubB.c").write_text(TERMINA)
    props = {"gemini": P.Proponente("gemini", FakeClient([_resp("g_1 != 0")], provider="gemini")),
             "claude": P.Proponente("claude", FakeClient([_resp("g_1 == 1")], provider="claude"))}
    a = a_ns(out_dir=tmp_path / "phi", modo="portfolio")
    r1 = P.processa((7, "A", wd / "miter_7_ubA.c", "UNWIND"), props, [], a)
    assert r1["quente"] == 1 and r1["rotulo"] == "lbl_9" and r1["vencedor"] in ("gemini", "claude")
    assert r1["gemini_chamadas"] == 1 and r1["claude_chamadas"] == 1
    r2 = P.processa((8, "B", wd / "miter_8_ubB.c", "UNWIND"), props, [], a)
    assert r2["quente"] == 0 and r2["vencedor"] == "" and r2["gemini_chamadas"] == 0   # termina: zero LLM
    assert len(props["gemini"].cliente.calls) == 1


def test_alvos_le_estados_sem_resposta(tmp_path):
    wd = tmp_path
    for n in ("miter_1_ubA.c", "miter_2_ubB.c"):
        (wd / n).write_text("x")
    f = tmp_path / "l.csv"
    f.write_text("pair,ub_a_z3,ub_b_z3\n1,UNWIND,SUCCESSFUL\n2,SUCCESSFUL,ERRO\n3,UNWIND,UNWIND\n")
    assert [(p, x) for p, x, _, _ in P.alvos(f, wd, None)] == [(1, "A"), (2, "B")]        # 3: arquivos ausentes
    assert [(p, x) for p, x, _, _ in P.alvos(f, wd, {2})] == [(2, "B")]


def test_indisponivel_volta_depois_da_pausa():
    c = FakeClient(lambda s, p: LLMError("HTTP 503 UNAVAILABLE"), provider="gemini")
    p = P.Proponente("gemini", c, cooldown_s=0.2)
    for _ in range(3):
        p.pergunta("s", "x")
    assert p.estado == "indisponivel" and p.pausas == 1 and not p.pergunta("s", "x")[0]
    import time as _t
    _t.sleep(0.25)
    c.script = lambda s, p: "{}"
    assert p.ativo and p.pergunta("s", "x")[0] == "{}" and p.estado == "ativo"


def test_feedback_step_saida_nao_fala_de_execucao_nativa():
    f = P.feedback_de({"etapa": "G3", "detalhe": "step z3: FAILED[saida: fn retornou]"}, _tri())
    assert "SAIR da função" in f and "nativa" not in f
    assert "FALSA" in P.feedback_de({"etapa": "G2", "detalhe": "gate: PHI_VIOLADO"}, _tri())


def test_prompt_pede_so_json():
    assert "NÃO escreva raciocínio" in P.SISTEMA


def test_completo():
    assert P.completo({"quente": "0"}, ["gemini", "claude"])
    assert P.completo({"quente": "1", "gemini_estado": "ativo", "claude_estado": "ativo"}, ["gemini", "claude"])
    assert not P.completo({"quente": "1", "gemini_estado": "esgotado", "claude_estado": "ativo"}, ["gemini", "claude"])
    assert P.completo({"quente": "1", "gemini_estado": "esgotado", "claude_estado": "ativo"}, ["claude"])


def test_veredito_pares(tmp_path):
    f = tmp_path / "l.csv"
    f.write_text("pair,rotulo,veredito,classe,ub_a_z3,ub_a_bw,ub_a_nat,ub_b_z3,ub_b_bw,ub_b_nat\n"
                 "1,not_equivalent,not_proven,,UNWIND,-,limpo,UNWIND,-,limpo\n"
                 "2,not_equivalent,not_proven,,UNWIND,-,limpo,SUCCESSFUL,SUCCESSFUL,limpo\n"
                 "3,equivalent,not_proven,,UNWIND,-,limpo,UNWIND,-,limpo\n")
    rows = [{"pair": "1", "lado": "A", "vencedor": "claude"}, {"pair": "1", "lado": "B", "vencedor": "gemini"},
            {"pair": "2", "lado": "A", "vencedor": "gemini"}, {"pair": "3", "lado": "A", "vencedor": ""}]
    r = {x["pair"]: x for x in P.veredito_pares(rows, f)}
    assert r[1]["veredito_llm"] == "inconclusive" and r[1]["certificados_llm"] == "A:claude B:gemini"      # os dois divergem
    assert r[2]["veredito_llm"] == "not_equivalent" and r[2]["classe_llm"] == "A"                           # só A diverge, B limpo
    assert r[3]["veredito_llm"] == "not_proven" and r[3]["certificados_llm"] == ""                          # nada certificado


def test_escopo_no_prompt_e_feedback_de_identificador_fora_de_escopo():
    tri = P.Triagem("func_1", "lbl_9", [(1, {"g_1": 1})])
    esc = P.escopo_txt(PROG, tri)
    assert "l_1:int32_t" in esc and "DEPOIS do rótulo" in esc
    assert esc in P.monta_prompt(PROG, tri, [])
    f = P.feedback_de({"etapa": "G1", "detalhe": "x.c:1:1: error: use of undeclared identifier 'l_75'"}, tri, esc)
    assert "l_75" in f and "NÃO existe" in f and "l_1:int32_t" in f


@pytest.mark.skipif(not TEM_CLANG, reason="sem clang")
def test_contra_exemplo_acha_a_chegada_que_viola(tmp_path):
    tri = P.Triagem("func_1", "lbl_9", [])
    txt = P.contra_exemplo(PROG, tri, "g_3 < 10", [], tmp_path / "ce", a_ns())
    assert "nº 4" in txt and "g_3=10" in txt and "chegada 1" in txt and "g_3=7" in txt
    assert P.contra_exemplo(PROG, tri, "g_3 >= 0", [], tmp_path / "ce2", a_ns(gate_n=300)) == ""      # φ vale: sem contra-exemplo


@pytest.mark.skipif(not TEM_CLANG, reason="sem clang")
def test_ciclo_inclui_contra_exemplo_no_feedback(tmp_path, monkeypatch):
    monkeypatch.setattr(D, "esbmc_cert", _Esb())
    arq = tmp_path / "p.c"
    arq.write_text(PROG)
    c = FakeClient([_resp("g_3 < 10"), _resp("g_1 != 0")], provider="claude")
    r = P.resolve_programa(arq, _tri(), P.Proponente("claude", c), [], tmp_path / "o", a_ns(), PROG)
    assert r["ok"] and "Contra-exemplo real" in c.calls[1][1] and "g_3=10" in c.calls[1][1]
