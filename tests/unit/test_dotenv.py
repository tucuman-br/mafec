from mafec.llm.client import load_dotenv


def test_dotenv(tmp_path, monkeypatch):
    f = tmp_path / ".env"
    f.write_text('# c\nGEMINI_API_KEY="abc"\nexport ANTHROPIC_API_KEY=xyz # nota\nJA=novo\n')
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("JA", "velho")
    load_dotenv(f)
    import os
    assert os.environ["GEMINI_API_KEY"] == "abc"
    assert os.environ["ANTHROPIC_API_KEY"] == "xyz"
    assert os.environ["JA"] == "velho"
    monkeypatch.delenv("GEMINI_API_KEY"); monkeypatch.delenv("ANTHROPIC_API_KEY")


def test_dotenv_ausente(tmp_path):
    load_dotenv(tmp_path / "nao_existe")


def test_modelo_com_prefixo():
    from mafec.llm.client import GeminiClient
    assert GeminiClient("google_genai:gemini-3.6-flash").model == "gemini-3.6-flash"
    assert GeminiClient("models/gemini-x").model == "gemini-x"


def test_post_repete_503(monkeypatch):
    import io, json, urllib.error
    from mafec.llm import client
    monkeypatch.setattr(client, "RETRY_WAITS", (0, 0))
    n = {"c": 0}

    class R:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return b'{"ok": 1}'

    def fake(req, timeout=0):
        n["c"] += 1
        if n["c"] < 3:
            raise urllib.error.HTTPError("u", 503, "x", {}, io.BytesIO(b"busy"))
        return R()
    monkeypatch.setattr(client.urllib.request, "urlopen", fake)
    assert client._post("http://x", {}, {}, 1) == {"ok": 1}
    n["c"] = -10
    import pytest
    monkeypatch.setattr(client.urllib.request, "urlopen",
                        lambda r, timeout=0: (_ for _ in ()).throw(urllib.error.HTTPError("u", 404, "x", {}, io.BytesIO(b"no"))))
    with pytest.raises(client.LLMError):
        client._post("http://x", {}, {}, 1)


def test_429_de_cota_nao_repete_e_desativa_provedor(monkeypatch, tmp_path):
    import io, urllib.error
    from mafec.llm import client
    monkeypatch.setattr(client, "RETRY_WAITS", (0, 0, 0))
    monkeypatch.setattr(client, "_DEAD", {})
    n = {"c": 0}

    def fake(req, timeout=0):
        n["c"] += 1
        raise urllib.error.HTTPError("u", 429, "x", {}, io.BytesIO(b'{"error": "You exceeded your current quota"}'))
    monkeypatch.setattr(client.urllib.request, "urlopen", fake)
    monkeypatch.setenv("K", "k")
    inner = client.GeminiClient("m", "K")
    lc = client.LoggedClient(inner, tmp_path)
    import pytest
    with pytest.raises(client.LLMError):
        lc.complete("s", "p1")
    assert n["c"] == 1                       # sem repetição
    with pytest.raises(client.LLMError, match="desativado"):
        client.LoggedClient(inner, tmp_path).complete("s", "p2")
    assert n["c"] == 1                       # nem chamou de novo
