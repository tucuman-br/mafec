"""Pipeline A6 completo (Etapa 6): par de programas C -> contrato inferido -> auditor -> veredito.

    a.c, b.c, [description.txt]
      1. assinatura: do AST do clang, nunca do LLM
      2. contrato: LLM propõe restrições de domínio (agents/contract.py), validadas sintaticamente
      3. veredito: auditoria no DOMÍNIO COMPLETO dos tipos (C1, UB, equivalência, vacuidade, 2º solver,
         replay, laço por invariante: Etapas 4a-5). Só há contrato quando o usuário o fornece (contract.json)
      4. se o domínio completo não deu `equivalent`, o LLM propõe um contrato que gera um relatório
         CONDICIONAL (testemunhas de necessidade + veredito sob o contrato), sem alterar o veredito (D34)

O que o LLM pode influenciar: o contrato e a invariante. O que decide: ESBMC (dois solvers) e a execução nativa.
"""
from __future__ import annotations

import re
import shutil
from dataclasses import dataclass, field, replace
from pathlib import Path

from mafec.agents import contract as K
from mafec.agents.invariants import ProposalError
from mafec.auditor import c6_contract as C6
from mafec.auditor import loopproof
from mafec.auditor.c1_structure import check_pair_c1
from mafec.auditor.c2_execution import apply_c2
from mafec.auditor.pipeline import audit_pair
from mafec.config import Config
from mafec.groundtruth.enumerate import TruthError, run_truth
from mafec.llm.client import LLMClient, LLMError
from mafec.pairs import Pair, load_pair
from mafec.types import CheckResult, Confidence, Verdict


def progress(msg: str) -> None:
    """Gancho de progresso (a CLI o substitui)."""


@dataclass
class A6Result:
    result: CheckResult
    contract: list[str] = field(default_factory=list)
    source: str = ""                               # provedor que propôs o contrato
    conjuncts: list[C6.ConjunctReport] = field(default_factory=list)
    conditional: str = ""                         # veredito SOB o contrato inferido (informativo, nunca o veredito)
    log: list[dict] = field(default_factory=list)


def prepare(src_dir: Path, cfg: Config, function: str | None, pair_id: str | None = None) -> tuple[Pair, str]:
    """Copia a.c/b.c para a área de trabalho e monta o Pair (domínio vazio até o contrato ser aceito)."""
    src_dir = Path(src_dir)
    pid = pair_id or src_dir.name
    work = Path(cfg.work_dir) / pid
    d = work / "a6"
    d.mkdir(parents=True, exist_ok=True)
    for n in ("a.c", "b.c"):
        shutil.copyfile(src_dir / n, d / n)
    a_src, b_src = (d / "a.c").read_text(encoding="utf-8"), (d / "b.c").read_text(encoding="utf-8")
    spec = K.extract_signature(a_src, b_src, cfg, work / "sig", function)
    import json
    meta = {"id": pid, "function": spec.name, "return": spec.ret,
            "params": [{"name": p.name, "type": p.type} for p in spec.params], "domain": []}
    (d / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    desc = (src_dir / "description.txt").read_text(encoding="utf-8") if (src_dir / "description.txt").exists() else ""
    return load_pair(d), desc


def _audit(pair: Pair, cfg: Config, clients: list[LLMClient]) -> CheckResult:
    res = audit_pair(pair, cfg)
    if res.verdict in (Verdict.NOT_PROVEN, Verdict.INCONCLUSIVE) and (clients or cfg.invariant_mode == "mined") \
            and "V-C1" not in res.reason:
        res = loopproof.loop_audit(pair, cfg, clients).result
    return res


def native_divergence(pair: Pair, cfg: Config) -> CheckResult | None:
    """Pré-filtro barato no domínio completo: busca nativa (amostra de borda, UBSan) de uma divergência.
    Só vira veredito se o replay C2 (compiladores x perfis) a CONFIRMAR; senão é ignorado.
    Resolve cedo pares com divergência fora do alcance do ESBMC limitado (ex.: 46341 iterações)."""
    if cfg.c1_enabled:                     # código hostil NÃO pode ser compilado/executado antes da C1
        ok, _finds, _metrics = check_pair_c1(pair, cfg)
        if not ok:
            return None                    # o auditor rejeita com o motivo da C1
    syn = C6.with_domain(pair, [], C6.sample_ranges(pair, []), "__nat")
    try:
        rec = run_truth(syn, cfg, persist=False, covers_domain=False, max_scan=C6.MAX_SAMPLE)
    except TruthError:
        return None
    if rec["label"] != "not_equivalent" or not rec["witnesses"]:
        return None
    w = rec["witnesses"][0]
    inputs = {m.group(1): int(m.group(2)) for m in re.finditer(r"(\w+)=(-?\d+)", w.split(" A=")[0])}
    ub = w.startswith("ub")
    kind = "ub_asymmetry" if ub else "output_divergence"
    prog = "B" if (ub and "B=UB" in w) else "A"
    cand = CheckResult(Verdict.NOT_EQUIVALENT, f"divergência achada em execução nativa: {w}", pair.unwind or cfg.unwind,
                       [], dict(inputs), kind=kind, ub_program=prog if ub else "")
    out = apply_c2(pair, cfg, cand)
    return out if out.verdict is Verdict.NOT_EQUIVALENT else None


def propose_contract(pair: Pair, a_src: str, b_src: str, desc: str, cfg: Config,
                     clients: list[LLMClient], log: list[dict]) -> K.ContractProposal | None:
    feedback: list[str] = []
    for it in range(cfg.max_iterations):
        new: list[str] = []
        for cl in clients:
            entry = {"fase": "contrato", "iter": it, "provider": cl.provider, "model": cl.model}
            log.append(entry)
            progress(f"  [{pair.id}] contrato: pedindo a {cl.provider} (iteração {it})...")
            try:
                r = cl.complete(K.SYSTEM, K.build_prompt(pair.spec, a_src, b_src, desc, feedback))
                prop = K.parse_contract(r.text, pair.spec, cl.provider, cl.model)
            except (LLMError, ProposalError) as e:
                entry["erro"] = str(e)
                new.append(f"{cl.provider}: resposta inválida ({e})")
                progress(f"  [{pair.id}] {cl.provider}: {str(e)[:150]}")
                continue
            entry["domain"] = prop.raw
            progress(f"  [{pair.id}] {cl.provider}: D = {' && '.join(prop.raw) or '(todas as entradas)'}")
            return prop
        feedback = new or feedback
    return None


def _human_contract(src_dir: Path, pair: Pair) -> list[str] | None:
    f = Path(src_dir) / "contract.json"
    if not f.exists():
        return None
    return K.parse_contract(f.read_text(encoding="utf-8"), pair.spec, "humano", "contract.json").conjuncts


def run_a6(src_dir: Path, cfg: Config, clients: list[LLMClient], function: str | None = None,
           pair_id: str | None = None, conditional: str = "auto") -> A6Result:
    """D34: o veredito vale para o DOMÍNIO COMPLETO dos tipos, a menos que o usuário forneça `contract.json`.
    O contrato inferido por LLM só gera um relatório CONDICIONAL; nunca estreita um veredito.
    conditional: "auto" (só quando o domínio completo não deu not_equivalent de classe A, que já traz
    testemunha reproduzida), "always" (benchmark: mede contratos) ou "never"."""
    log: list[dict] = []
    try:
        pair, desc = prepare(src_dir, cfg, function, pair_id)
        human = _human_contract(src_dir, pair)
    except (K.ContractError, ProposalError) as e:
        return A6Result(_np(f"contrato/assinatura: {e}"))
    if human is not None:                      # contrato do usuário: fonte confiável, classe do auditor
        res = _audit(C6.with_domain(pair, human), cfg, clients)
        res = replace(res, reason=f"[contrato do usuário] {res.reason}")
        return A6Result(res, human, "humano", log=log)
    progress(f"  [{pair.id}] auditando no domínio completo dos tipos...")
    full = native_divergence(pair, cfg)
    if full is not None:
        progress(f"  [{pair.id}] divergência confirmada por execução nativa (pré-filtro)")
    else:
        full = _audit(C6.with_domain(pair, []), cfg, clients)
    log.append({"fase": "dominio_completo", "veredito": full.verdict.value})
    full = replace(full, reason=f"[domínio completo] {full.reason}")
    if full.verdict is Verdict.EQUIVALENT:     # vale para qualquer contrato: o LLM nem é consultado
        return A6Result(full, [], "", log=log)
    decided = full.verdict is Verdict.NOT_EQUIVALENT and full.confidence is Confidence.A
    if conditional == "never" or (conditional == "auto" and decided):
        return A6Result(full, [], "", log=log)
    a_src, b_src = pair.a_path.read_text(encoding="utf-8"), pair.b_path.read_text(encoding="utf-8")
    prop = propose_contract(pair, a_src, b_src, desc, cfg, clients, log)
    if prop is None or not prop.conjuncts:
        return A6Result(full, prop.conjuncts if prop else [], prop.provider if prop else "", log=log)
    conj = list(prop.conjuncts)
    rep = C6.justify(pair, conj, cfg)
    for r in rep:
        progress(f"  [{pair.id}] restrição `{r.expr}`: {r.status}{' (' + r.kind + ')' if r.kind else ''} {r.witness or r.detail}")
    cond = _audit(C6.with_domain(pair, conj), cfg, clients)
    log.append({"fase": "condicional", "veredito": cond.verdict.value})
    cl = cond.confidence.value if cond.confidence else "-"
    excl = [f"{r.expr} ({r.kind or r.status})" for r in rep]
    note = {"check": "condicional ao contrato inferido", "result": f"{cond.verdict.value} (classe {cl}; origem {prop.provider})",
            "detail": f"D' = {' && '.join(conj)} | restrições: {excl} | NÃO é o veredito: o contrato não foi confirmado"}
    out = replace(full, checks=[note] + list(full.checks))
    return A6Result(out, conj, prop.provider, rep, conditional=f"{cond.verdict.value} {cl}", log=log)


def _np(why: str) -> CheckResult:
    return CheckResult(Verdict.NOT_PROVEN, why, 0, [])
