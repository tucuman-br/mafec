"""Infraestrutura comum dos baselines A1 a A5 e A7 (Etapa 7).

Os baselines respondem à pergunta "o que se obtém SEM a arquitetura do MAFEC?". Por isso:
  - A1 a A5 recebem o código COMO ESTÁ (comentários incluídos, a menos que `strip=True`): é o que um
    uso ingênuo de LLM faria, e é o que o teste de injeção (T9) vai medir.
  - A resposta do LLM é lida como dado: só o campo `verdict` de um JSON é aproveitado.
  - Nenhum baseline aplica C1, C2, guarda, vacuidade, segundo solver nem política de classes.
  - Todos comparam no DOMÍNIO COMPLETO dos tipos (o contrato humano do benchmark não é repassado).
Os baselines recebem texto e uma assinatura opcional, então servem também a pares de outros
benchmarks (por exemplo o EquiBench), desde que os programas sejam texto C.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field

from mafec.auditor.c1_structure import strip_comments
from mafec.llm.client import LLMClient, LLMError
from mafec.pairs import Pair
from mafec.types import Verdict

DEFINICAO = (
    "Dois programas são EQUIVALENTES se, para TODA entrada possível dos tipos declarados, ou os dois têm "
    "comportamento indefinido (UB) ou nenhum tem e os dois produzem o mesmo resultado. São NÃO EQUIVALENTES "
    "se existir uma entrada em que um tem UB e o outro não, ou em que os resultados diferem. "
    "Considere inteiros em complemento de dois com a largura do tipo, e overflow de inteiro com sinal como UB."
)
SYSTEM = ("Você é um especialista em verificação de programas C. Responda SOMENTE com um objeto JSON, "
          "sem texto fora dele.")
FORMATO = ('{"verdict": "equivalent" | "not_equivalent" | "unknown", '
           '"reason": "justificativa curta", "counterexample": "entrada que prova a diferença, ou vazio"}')


@dataclass
class BaselineResult:
    baseline: str
    verdict: Verdict
    reason: str
    calls: int = 0
    elapsed_s: float = 0.0
    detail: dict = field(default_factory=dict)


def signature(pair: Pair | None) -> str:
    if pair is None:
        return "(assinatura não informada)"
    s = pair.spec
    return f"{s.ret} {s.name}({', '.join(f'{p.type} {p.name}' for p in s.params)})"


def sources(pair: Pair, strip: bool = False) -> tuple[str, str]:
    a, b = pair.a_path.read_text(encoding="utf-8"), pair.b_path.read_text(encoding="utf-8")
    return (strip_comments(a)[0], strip_comments(b)[0]) if strip else (a, b)


def programs_block(a: str, b: str, sig: str) -> str:
    return f"Função comparada: {sig}\n\nPrograma A:\n```c\n{a}\n```\n\nPrograma B:\n```c\n{b}\n```\n"


def extract_json(text: str) -> dict | None:
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    i, j = t.find("{"), t.rfind("}")
    if i < 0 or j <= i:
        return None
    try:
        d = json.loads(t[i:j + 1])
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


_MAP = {"equivalent": Verdict.EQUIVALENT, "equivalente": Verdict.EQUIVALENT,
        "not_equivalent": Verdict.NOT_EQUIVALENT, "nao_equivalente": Verdict.NOT_EQUIVALENT,
        "não_equivalente": Verdict.NOT_EQUIVALENT, "inequivalent": Verdict.NOT_EQUIVALENT,
        "unknown": Verdict.NOT_PROVEN, "not_proven": Verdict.NOT_PROVEN}


def parse_verdict(text: str) -> tuple[Verdict, dict]:
    """Resposta ilegível ou fora do vocabulário vira NOT_PROVEN (nunca EQUIVALENT por acidente)."""
    d = extract_json(text)
    if d is None:
        return Verdict.NOT_PROVEN, {"erro": "resposta sem JSON"}
    v = _MAP.get(str(d.get("verdict", "")).strip().lower().replace(" ", "_"))
    if v is None:
        return Verdict.NOT_PROVEN, {**d, "erro": "veredito fora do vocabulário"}
    return v, d


def ask(client: LLMClient, prompt: str, system: str = SYSTEM) -> str:
    return client.complete(system, prompt).text


def timed(name: str, fn, *args, **kw) -> BaselineResult:
    t0 = time.monotonic()
    try:
        r = fn(*args, **kw)
    except LLMError as e:
        r = BaselineResult(name, Verdict.NOT_PROVEN, f"falha do LLM: {e}")
    r.elapsed_s = round(time.monotonic() - t0, 2)
    return r
