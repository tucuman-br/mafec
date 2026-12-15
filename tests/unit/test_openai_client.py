"""OpenAIClient (rede simulada): corpo da requisição, tokens, recuo de parâmetros recusados, cota."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from mafec.llm import client as C  # noqa: E402


def _resp(txt='{"phi":"1"}', pt=11, ct=7):
    return {"choices": [{"message": {"content": txt}}], "usage": {"prompt_tokens": pt, "completion_tokens": ct}}


@pytest.fixture(autouse=True)
def chave(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-teste")


def test_corpo_cabecalho_e_tokens(monkeypatch):
    vistos = []

    def post(url, headers, body, timeout):
        vistos.append((url, headers, body))
        return _resp()
    monkeypatch.setattr(C, "_post", post)
    r = C.OpenAIClient("gpt-6-luna").complete("sistema JSON", "prompt")
    url, h, b = vistos[0]
    assert url.endswith("/v1/chat/completions") and h["authorization"] == "Bearer sk-teste"
    assert b["model"] == "gpt-6-luna" and b["max_completion_tokens"] == 8192 and "temperature" not in b and "max_tokens" not in b
    assert b["messages"][0] == {"role": "system", "content": "sistema JSON"} and b["response_format"] == {"type": "json_object"}
    assert (r.text, r.provider, r.model, r.tokens_in, r.tokens_out, r.cached) == ('{"phi":"1"}', "openai", "gpt-6-luna", 11, 7, False)


def test_recua_parametros_recusados(monkeypatch):
    corpos = []

    def post(url, headers, body, timeout):
        corpos.append(dict(body))
        if "response_format" in body:
            raise C.LLMError("HTTP 400: Unsupported parameter: 'response_format'")
        if "max_completion_tokens" in body:
            raise C.LLMError("HTTP 400: Unrecognized request argument supplied: max_completion_tokens")
        return _resp()
    monkeypatch.setattr(C, "_post", post)
    r = C.OpenAIClient("m").complete("s", "p")
    assert r.text and "response_format" not in corpos[-1] and corpos[-1]["max_tokens"] == 8192 and len(corpos) == 3


def test_erro_de_cota_propaga_e_desativa_o_provedor(monkeypatch, tmp_path):
    C._DEAD.pop("openai", None)

    def post(url, headers, body, timeout):
        raise C.LLMError("HTTP 429: You exceeded your current quota, please check your plan and billing details")
    monkeypatch.setattr(C, "_post", post)
    lc = C.LoggedClient(C.OpenAIClient("m"), tmp_path)
    with pytest.raises(C.LLMError):
        lc.complete("s", "p")
    assert "openai" in C._DEAD
    C._DEAD.pop("openai", None)


def test_sem_chave_e_resposta_inesperada(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY")
    with pytest.raises(C.LLMError, match="OPENAI_API_KEY"):
        C.OpenAIClient("m").complete("s", "p")
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    monkeypatch.setattr(C, "_post", lambda *a, **k: {"choices": []})
    with pytest.raises(C.LLMError, match="inesperada"):
        C.OpenAIClient("m").complete("s", "p")


def test_make_clients_constroi_openai():
    from mafec.config import load_config
    cfg = load_config()
    cfg.llm_providers = ["openai"]
    cl = C.make_clients(cfg, use_cache=False)
    assert [c.provider for c in cl] == ["openai"] and cl[0].inner.model == "gpt-6-luna"
