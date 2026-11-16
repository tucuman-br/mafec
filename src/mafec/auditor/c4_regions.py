"""Isolamento de regiões de UB (Etapa 4a): decide U_A(x) = U_B(x) quando há UB nos dois.

Problema (D2): o ESBMC só diz "existe x com UB em P". Não dá para perguntar "UB em A e não em B"
sem tratar UB como valor. Solução sem depender de flags novas do ESBMC:
  1. o ESBMC prova que FORA de uma região R não há UB em nenhum dos programas (consultas UNSAT);
  2. dentro de R, a Eq. (1) é verificada por execução nativa EXAUSTIVA (UBSan, enumeração da
     caixa inteira, sem amostragem), por isso R precisa ser pequena (cfg.max_region_scan).
R vem das testemunhas: igualdades param == valor, de subconjuntos dos parâmetros (D14).
A exclusão só vale com a verificação exaustiva; sem ela a guarda (T4) veta o veredito.
"""
from __future__ import annotations

import itertools
import re
from dataclasses import dataclass, field, replace

from mafec.config import Config
from mafec.encoder.miter import IN_PREFIX, _norm
from mafec.groundtruth.enumerate import _FULL, TruthError, run_truth
from mafec.pairs import Pair
from mafec.replay.runner import _literal

MAX_PARAMS_SUBSETS = 4


class GuardViolation(RuntimeError):
    """O domínio usado diverge de D + regiões verificadas (ameaça T4)."""


@dataclass
class RegionCheck:
    expr: str
    status: str                  # verified | divergence | skipped | error
    detail: str = ""
    size: int = 0
    ub_both: int = 0
    witness: dict[str, int] = field(default_factory=dict)
    witness_kind: str = ""       # output_divergence | ub_asymmetry
    ub_program: str = ""


def plain(ce: dict[str, int]) -> dict[str, int]:
    return {k[len(IN_PREFIX):] if k.startswith(IN_PREFIX) else k: v for k, v in ce.items()}


def candidates(pair: Pair, witness: dict[str, int]) -> list[tuple[tuple[str, ...], str]]:
    """Regiões candidatas: igualdades dos parâmetros ao valor da testemunha, por tamanho de subconjunto."""
    names = [p.name for p in pair.spec.params if p.name in witness]
    types = {p.name: p.type for p in pair.spec.params}
    out = []
    sizes = range(1, len(names) + 1) if len(names) <= MAX_PARAMS_SUBSETS else (1, len(names))
    for r in sizes:
        for sub in itertools.combinations(names, r):
            expr = " && ".join(f"({n} == {_literal(witness[n], types[n])})" for n in sub)
            out.append((sub, expr))
    return out


def _box_size(pair: Pair, fixed: tuple[str, ...]) -> int | None:
    n = 1
    for p in pair.spec.params:
        if p.name in fixed:
            continue
        rng = _FULL.get(_norm(p.type))
        if rng is None:
            return None
        n *= rng[1] - rng[0] + 1
    return n


_W = re.compile(r"^(ub|out) (.*?) A=(\S+) B=(\S+)$")


def _parse_witness(line: str, pair: Pair) -> tuple[str, dict[str, int], str]:
    m = _W.match(line)
    if not m:
        return "", {}, ""
    kind, inputs_s, a, b = m.groups()
    inputs = {k: int(v) for k, v in (kv.split("=") for kv in inputs_s.split())}
    if kind == "out":
        return "output_divergence", inputs, ""
    return "ub_asymmetry", inputs, "A" if a == "UB" else "B"


def verify_region(pair: Pair, cfg: Config, fixed: tuple[str, ...], expr: str,
                  witness: dict[str, int]) -> RegionCheck:
    size = _box_size(pair, fixed)
    if size is None:
        return RegionCheck(expr, "skipped", "parâmetro livre sem faixa conhecida (64 bits)")
    if size > cfg.max_region_scan:
        return RegionCheck(expr, "skipped", f"região com {size} entradas excede max_region_scan", size)
    box = {p.name: [(witness[p.name],) * 2] if p.name in fixed else [_FULL[_norm(p.type)]]
           for p in pair.spec.params}
    rp = replace(pair, spec=replace(pair.spec, domain=pair.spec.domain + (expr,)), enum_ranges=box)
    try:
        rec = run_truth(rp, cfg, persist=False, covers_domain=True, max_scan=cfg.max_region_scan)
    except TruthError as e:
        return RegionCheck(expr, "error", str(e), size)
    if rec["status"] != "exhaustive":                       # defesa: nunca aceitar amostrada
        return RegionCheck(expr, "error", "enumeração da região não foi exaustiva", size)
    if rec["label"] == "not_equivalent":
        kind, inputs, who = _parse_witness(rec["witnesses"][0], pair) if rec["witnesses"] else ("", {}, "")
        return RegionCheck(expr, "divergence", f"ub≠={rec['ub_mismatch']} saída≠={rec['output_mismatch']}",
                           size, rec["ub_both"], inputs, kind, who)
    return RegionCheck(expr, "verified", f"{rec['in_domain']} entradas na região, UB nos dois: {rec['ub_both']}",
                       size, rec["ub_both"])


def soundness_guard(original: tuple[str, ...], used: tuple[str, ...], verified: list[str]) -> None:
    """T4: o domínio usado = D original + exclusões `!(R)` com R verificada. Qualquer outra coisa é violação."""
    if tuple(used[:len(original)]) != tuple(original):
        raise GuardViolation("o domínio original foi alterado")
    allowed = {f"!({e})" for e in verified}
    extra = [d for d in used[len(original):] if d not in allowed]
    if extra:
        raise GuardViolation(f"restrição de domínio sem verificação exaustiva: {extra}")
