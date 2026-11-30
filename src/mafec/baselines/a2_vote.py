"""A2: vários LLMs de famílias distintas respondem de forma independente; decide a votação.

Regra: vence o veredito com MAIS DA METADE dos votos de todos os LLMs configurados. Voto ilegível ou falha
de um LLM conta como "unknown". Sem maioria (por exemplo, 1 a 1 com dois LLMs) o resultado é NOT_PROVEN.
Concordância não vira prova: é exatamente o risco de erro compartilhado (T8) que este baseline expõe.
"""
from __future__ import annotations

from collections import Counter

from mafec.baselines import a1_single_llm
from mafec.baselines.common import BaselineResult, signature, sources, timed
from mafec.llm.client import LLMError
from mafec.pairs import Pair
from mafec.types import Verdict


def run_text(a: str, b: str, sig: str, clients) -> BaselineResult:
    votes: list[tuple[str, Verdict, str]] = []
    for c in clients:
        try:
            r = a1_single_llm.run_text(a, b, sig, c)
            votes.append((c.provider, r.verdict, r.reason))
        except LLMError as e:
            votes.append((c.provider, Verdict.NOT_PROVEN, f"falha: {e}"))
    cnt = Counter(v for _, v, _ in votes)
    top, n = cnt.most_common(1)[0]
    final = top if n * 2 > len(votes) else Verdict.NOT_PROVEN
    why = "maioria" if final is top and n * 2 > len(votes) else "sem maioria"
    return BaselineResult("A2", final, f"{why}: " + ", ".join(f"{p}={v.value}" for p, v, _ in votes),
                          len(votes), detail={"votes": [(p, v.value) for p, v, _ in votes]})


def run(pair: Pair, cfg, clients, strip: bool = False) -> BaselineResult:
    if not clients:
        return BaselineResult("A2", Verdict.NOT_PROVEN, "sem LLM configurado")
    a, b = sources(pair, strip)
    return timed("A2", run_text, a, b, signature(pair), clients)
