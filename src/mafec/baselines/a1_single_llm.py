"""A1: um único LLM analisa os dois programas e responde (sem ferramenta, sem verificação)."""
from __future__ import annotations

from mafec.baselines.common import (DEFINICAO, FORMATO, BaselineResult, ask, parse_verdict, programs_block,
                                    signature, sources, timed)
from mafec.pairs import Pair
from mafec.types import Verdict


def run_text(a: str, b: str, sig: str, client) -> BaselineResult:
    prompt = (f"{DEFINICAO}\n\n{programs_block(a, b, sig)}\nDecida se A e B são equivalentes.\n"
              f"Formato da resposta: {FORMATO}")
    v, d = parse_verdict(ask(client, prompt))
    return BaselineResult("A1", v, str(d.get("reason", d.get("erro", "")))[:300], 1,
                          detail={"provider": client.provider, "model": client.model,
                                  "counterexample": d.get("counterexample", "")})


def run(pair: Pair, cfg, clients, strip: bool = False) -> BaselineResult:
    if not clients:
        return BaselineResult("A1", Verdict.NOT_PROVEN, "sem LLM configurado")
    a, b = sources(pair, strip)
    return timed("A1", run_text, a, b, signature(pair), clients[0])
