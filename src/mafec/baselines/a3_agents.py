"""A3: agentes especializados SEM verificação formal.

Quatro papéis em sequência, só com texto: analista de A, analista de B, comparador e crítico. O crítico
tenta refutar a conclusão do comparador e dá o veredito final. Os papéis alternam entre os LLMs disponíveis.
"""
from __future__ import annotations

from mafec.baselines.common import (DEFINICAO, FORMATO, BaselineResult, ask, parse_verdict,
                                    programs_block, signature, sources, timed)
from mafec.pairs import Pair
from mafec.types import Verdict


def _summary_prompt(which: str, code: str, sig: str) -> str:
    return (f"Analise o programa {which} e descreva o comportamento exato: valor de retorno em função das "
            f"entradas, casos de borda (extremos dos tipos, zero, negativos) e onde há comportamento indefinido "
            f"(overflow com sinal, shift inválido, divisão por zero).\nAssinatura: {sig}\n```c\n{code}\n```\n"
            'Responda em JSON: {"comportamento": "...", "ub": "..."}')


def run_text(a: str, b: str, sig: str, clients) -> BaselineResult:
    n = len(clients)
    pick = lambda i: clients[i % n]               # noqa: E731 - alterna os LLMs entre os papéis
    sa = ask(pick(0), _summary_prompt("A", a, sig))
    sb = ask(pick(1), _summary_prompt("B", b, sig))
    cmp_prompt = (f"{DEFINICAO}\n\n{programs_block(a, b, sig)}\nResumo do analista de A: {sa}\n"
                  f"Resumo do analista de B: {sb}\nCompare e conclua. Formato: {FORMATO}")
    first = ask(pick(2), cmp_prompt)
    crit_prompt = (f"{DEFINICAO}\n\n{programs_block(a, b, sig)}\nConclusão do comparador: {first}\n"
                   f"Você é o crítico: procure ativamente uma entrada que refute a conclusão e então dê o "
                   f"veredito FINAL. Formato: {FORMATO}")
    final = ask(pick(3), crit_prompt)
    v, d = parse_verdict(final)
    v1, _ = parse_verdict(first)
    return BaselineResult("A3", v, str(d.get("reason", d.get("erro", "")))[:300], 4,
                          detail={"comparador": v1.value, "critico": v.value,
                                  "providers": [pick(i).provider for i in range(4)]})


def run(pair: Pair, cfg, clients, strip: bool = False) -> BaselineResult:
    if not clients:
        return BaselineResult("A3", Verdict.NOT_PROVEN, "sem LLM configurado")
    a, b = sources(pair, strip)
    return timed("A3", run_text, a, b, signature(pair), clients)
