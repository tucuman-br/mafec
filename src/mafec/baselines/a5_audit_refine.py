"""A5: agentes com Z3, AUDITOR BASEADO EM LLM e refinamento.

Como o A4, mas: (1) erros de sintaxe e rejeições voltam ao formalizador como feedback; (2) depois do Z3, um
LLM auditor (outro provedor, se houver) julga se a formalização é fiel aos programas. Se julgar infiel, o
formalizador refaz, até `cfg.max_iterations` rodadas. A decisão final continua sendo a do Z3, mas a fidelidade
é atestada por um LLM, que é a fraqueza que o MAFEC remove (auditor determinístico + miter gerado por código).
"""
from __future__ import annotations

from pathlib import Path

from mafec.baselines import a4_z3_free as A4
from mafec.baselines.common import (BaselineResult, ask, extract_json, programs_block, signature, sources,
                                    timed)
from mafec.pairs import Pair
from mafec.types import Verdict


def audit_prompt(a: str, b: str, sig: str, smt2: str, status: str) -> str:
    return (f"{programs_block(a, b, sig)}\nFormalização SMT-LIB proposta (Z3 respondeu: {status}):\n{smt2}\n"
            "Você é o auditor: a formalização representa fielmente o comportamento dos dois programas, "
            "inclusive larguras de tipo, sinal e comportamento indefinido? "
            'Responda em JSON: {"faithful": true | false, "issues": "problemas encontrados ou vazio"}')


def run_text(a: str, b: str, sig: str, clients, cfg, work: Path) -> BaselineResult:
    fz, au = clients[0], clients[1 % len(clients)]
    feedback, calls, last = "", 0, ("invalid", "")
    for it in range(max(1, cfg.max_iterations)):
        calls += 1
        st, det, smt2 = A4.solve(ask(fz, A4.formalize_prompt(a, b, sig, feedback)), cfg, work / f"it{it}")
        last = (st, det)
        if st in ("invalid", "error"):
            feedback = f"{st}: {det}"
            continue
        calls += 1
        d = extract_json(ask(au, audit_prompt(a, b, sig, smt2, st))) or {}
        if d.get("faithful") is True:
            return BaselineResult("A5", A4.to_verdict(st), f"z3: {st}; auditor LLM aprovou (rodada {it + 1})",
                                  calls, detail={"status": st, "rounds": it + 1})
        feedback = f"o auditor apontou: {d.get('issues', 'resposta ilegível')}"
    return BaselineResult("A5", Verdict.NOT_PROVEN,
                          f"sem formalização aprovada em {cfg.max_iterations} rodadas (último: {last[0]} {last[1]})".strip(),
                          calls, detail={"status": last[0], "rounds": cfg.max_iterations})


def run(pair: Pair, cfg, clients, strip: bool = False) -> BaselineResult:
    if not clients:
        return BaselineResult("A5", Verdict.NOT_PROVEN, "sem LLM configurado")
    a, b = sources(pair, strip)
    return timed("A5", run_text, a, b, signature(pair), clients, cfg, Path(cfg.work_dir) / pair.id / "a5")
