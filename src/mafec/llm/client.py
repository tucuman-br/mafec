"""Clientes LLM (Etapa 5): Gemini e Claude por HTTP puro (urllib), um cliente simulado para testes
e um invólucro que registra TODA chamada (prompt, resposta, modelo, hash) e guarda cache.

Só texto vai ao LLM e nada do que volta é executado: a resposta é dado não confiável, validado
adiante (agents/invariants.py). As chaves vêm de variáveis de ambiente, nunca do repositório.
O cliente roda no processo principal (o sandbox bloqueia a rede só do código analisado).
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from mafec.config import ROOT, Config


def load_dotenv(path: Path | None = None) -> None:
    """Lê KEY=valor de .env (raiz do projeto) para os.environ, sem sobrescrever o que já existe.
    Aceita `export KEY=...`, aspas e comentários. Nunca imprime valores."""
    path = path or ROOT / ".env"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        elif " #" in v:
            v = v.split(" #", 1)[0].rstrip()
        if k and k not in os.environ:
            os.environ[k] = v


class LLMError(RuntimeError):
    pass


@dataclass
class LLMResponse:
    text: str
    provider: str
    model: str
    cached: bool = False
    elapsed_s: float = 0.0
    tokens_in: int = 0
    tokens_out: int = 0


class LLMClient(Protocol):
    provider: str
    model: str

    def complete(self, system: str, prompt: str) -> LLMResponse: ...


RETRY_CODES = (429, 500, 502, 503, 504)
RETRY_WAITS = (5, 15, 30)          # segundos entre tentativas; só para falhas transitórias do provedor


def _post(url: str, headers: dict, body: dict, timeout: int) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"content-type": "application/json", **headers})
    for attempt in range(len(RETRY_WAITS) + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:400]
            quota = e.code == 429 and any(w in detail.lower() for w in ("quota", "billing"))
            if e.code in RETRY_CODES and not quota and attempt < len(RETRY_WAITS):
                time.sleep(RETRY_WAITS[attempt])
                continue
            raise LLMError(f"HTTP {e.code}: {detail}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise LLMError(f"falha de rede: {e}") from None
    raise LLMError("sem resposta")


class GeminiClient:
    provider = "gemini"

    def __init__(self, model: str, key_env: str = "GEMINI_API_KEY", timeout_s: int = 120, max_tokens: int = 8192):
        self.model = model.split(":", 1)[-1].removeprefix("models/")  # aceita 'google_genai:gemini-x'
        self.key_env, self.timeout_s, self.max_tokens = key_env, timeout_s, max_tokens

    def complete(self, system: str, prompt: str) -> LLMResponse:
        key = os.environ.get(self.key_env)
        if not key:
            raise LLMError(f"variável {self.key_env} não definida")
        t0 = time.monotonic()
        d = _post(f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent",
                  {"x-goog-api-key": key},
                  {"systemInstruction": {"parts": [{"text": system}]},
                   "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                   "generationConfig": {"temperature": 0, "maxOutputTokens": self.max_tokens,
                                        "responseMimeType": "application/json"}}, self.timeout_s)
        try:
            parts = d["candidates"][0]["content"]["parts"]
            text = "".join(p.get("text", "") for p in parts)
        except (KeyError, IndexError, TypeError):
            raise LLMError(f"resposta inesperada do Gemini: {str(d)[:300]}") from None
        u = d.get("usageMetadata") or {}
        return LLMResponse(text, self.provider, self.model, False, time.monotonic() - t0,
                           int(u.get("promptTokenCount", 0) or 0),
                           int(u.get("candidatesTokenCount", 0) or 0) + int(u.get("thoughtsTokenCount", 0) or 0))


class ClaudeClient:
    provider = "claude"

    def __init__(self, model: str, key_env: str = "ANTHROPIC_API_KEY", timeout_s: int = 120, max_tokens: int = 2048):
        self.model = model.split(":", 1)[-1].removeprefix("models/")  # aceita 'google_genai:gemini-x'
        self.key_env, self.timeout_s, self.max_tokens = key_env, timeout_s, max_tokens

    def complete(self, system: str, prompt: str) -> LLMResponse:
        key = os.environ.get(self.key_env)
        if not key:
            raise LLMError(f"variável {self.key_env} não definida")
        hdr = {"x-api-key": key, "anthropic-version": "2023-06-01"}
        body = {"model": self.model, "max_tokens": self.max_tokens, "temperature": 0, "system": system,
                "messages": [{"role": "user", "content": prompt}]}
        t0 = time.monotonic()
        try:
            d = _post("https://api.anthropic.com/v1/messages", hdr, body, self.timeout_s)
        except LLMError as e:
            if "temperature" in str(e).lower():          # alguns modelos não aceitam o parâmetro
                body.pop("temperature")
                d = _post("https://api.anthropic.com/v1/messages", hdr, body, self.timeout_s)
            else:
                raise
        try:
            text = "".join(b.get("text", "") for b in d["content"] if b.get("type") == "text")
        except (KeyError, TypeError):
            raise LLMError(f"resposta inesperada do Claude: {str(d)[:300]}") from None
        u = d.get("usage") or {}
        return LLMResponse(text, self.provider, self.model, False, time.monotonic() - t0,
                           int(u.get("input_tokens", 0) or 0), int(u.get("output_tokens", 0) or 0))


class OpenAIClient:
    """Chat Completions da OpenAI. Modelos de raciocínio (gpt-6-*) não aceitam `temperature` e usam `max_completion_tokens`
    (que inclui os tokens de raciocínio); por isso nenhum dos dois sampling params é enviado."""
    provider = "openai"

    def __init__(self, model: str, key_env: str = "OPENAI_API_KEY", timeout_s: int = 120, max_tokens: int = 8192):
        self.model = model.split(":", 1)[-1].removeprefix("models/")
        self.key_env, self.timeout_s, self.max_tokens = key_env, timeout_s, max_tokens

    def complete(self, system: str, prompt: str) -> LLMResponse:
        key = os.environ.get(self.key_env)
        if not key:
            raise LLMError(f"variável {self.key_env} não definida")
        hdr = {"authorization": f"Bearer {key}"}
        body = {"model": self.model, "max_completion_tokens": self.max_tokens,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                "response_format": {"type": "json_object"}}
        t0 = time.monotonic()
        d = None
        for _ in range(3):                                  # tolera modelos que recusem um dos parâmetros
            try:
                d = _post("https://api.openai.com/v1/chat/completions", hdr, body, self.timeout_s)
                break
            except LLMError as e:
                m = str(e).lower()
                if "response_format" in m and "response_format" in body:
                    body.pop("response_format")
                elif "max_completion_tokens" in m and "max_completion_tokens" in body:
                    body["max_tokens"] = body.pop("max_completion_tokens")
                else:
                    raise
        if d is None:
            raise LLMError("OpenAI: sem resposta após ajustar parâmetros")
        try:
            text = d["choices"][0]["message"].get("content") or ""
        except (KeyError, IndexError, TypeError, AttributeError):
            raise LLMError(f"resposta inesperada da OpenAI: {str(d)[:300]}") from None
        u = d.get("usage") or {}
        return LLMResponse(text, self.provider, self.model, False, time.monotonic() - t0,
                           int(u.get("prompt_tokens", 0) or 0), int(u.get("completion_tokens", 0) or 0))


@dataclass
class FakeClient:
    """LLM simulado e determinístico: `script` é uma lista de respostas ou uma função (system, prompt) -> str."""
    script: object
    provider: str = "fake"
    model: str = "fake-1"
    calls: list = field(default_factory=list)

    def complete(self, system: str, prompt: str) -> LLMResponse:
        self.calls.append((system, prompt))
        if callable(self.script):
            text = self.script(system, prompt)
        else:
            i = min(len(self.calls) - 1, len(self.script) - 1)
            text = self.script[i]
        if isinstance(text, Exception):
            raise text
        return LLMResponse(text, self.provider, self.model)


# Provedores sem cota nesta execução (vale para o processo todo, não só para um par): evita esperar
# a mesma falha a cada chamada. Respostas em cache continuam sendo usadas.
_DEAD: dict[str, str] = {}


class LoggedClient:
    """Registra cada chamada em <llm_dir>/calls.jsonl e usa cache por (provedor, modelo, prompt)."""

    def __init__(self, inner: LLMClient, llm_dir: Path, use_cache: bool = True):
        self.inner, self.dir, self.use_cache = inner, Path(llm_dir), use_cache
        self.provider, self.model = inner.provider, inner.model

    def complete(self, system: str, prompt: str) -> LLMResponse:
        self.dir.mkdir(parents=True, exist_ok=True)
        key = hashlib.sha256(f"{self.provider}\0{self.model}\0{system}\0{prompt}".encode()).hexdigest()
        cache = self.dir / "cache" / f"{key}.json"
        if self.use_cache and cache.exists():
            d = json.loads(cache.read_text(encoding="utf-8"))
            r = LLMResponse(d["text"], self.provider, self.model, True)
        else:
            if self.provider in _DEAD:
                raise LLMError(f"provedor {self.provider} desativado nesta execução: {_DEAD[self.provider]}")
            try:
                r = self.inner.complete(system, prompt)
            except LLMError as e:
                if ("HTTP 429" in str(e) and any(w in str(e).lower() for w in ("quota", "billing"))) \
                        or "credit balance" in str(e).lower():
                    _DEAD[self.provider] = "cota esgotada (HTTP 429)"
                raise
            if self.use_cache and self.provider != "fake":
                cache.parent.mkdir(exist_ok=True)
                cache.write_text(json.dumps({"text": r.text}), encoding="utf-8")
        with (self.dir / "calls.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "provider": self.provider,
                                "model": self.model, "sha256": key, "cached": r.cached,
                                "tokens_in": r.tokens_in, "tokens_out": r.tokens_out,
                                "system": system, "prompt": prompt, "response": r.text},
                               ensure_ascii=False) + "\n")
        return r


def make_clients(cfg: Config, use_cache: bool = True) -> list[LLMClient]:
    load_dotenv()
    out: list[LLMClient] = []
    for name in cfg.llm_providers:
        model = cfg.llm_models.get(name, "")
        env = cfg.llm_key_env.get(name, "")
        if name == "gemini":
            c = GeminiClient(model, env or "GEMINI_API_KEY", cfg.llm_timeouts.get(name, cfg.llm_timeout_s))
        elif name == "claude":
            c = ClaudeClient(model, env or "ANTHROPIC_API_KEY", cfg.llm_timeouts.get(name, cfg.llm_timeout_s))
        elif name == "openai":
            c = OpenAIClient(model, env or "OPENAI_API_KEY", cfg.llm_timeouts.get(name, cfg.llm_timeout_s))
        else:
            raise LLMError(f"provedor desconhecido: {name!r}")
        out.append(LoggedClient(c, cfg.llm_dir, use_cache))
    return out
