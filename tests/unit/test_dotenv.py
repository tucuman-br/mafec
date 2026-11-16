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
