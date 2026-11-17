"""Guarda de necessidade do contrato inferido (Etapa 6, D31).

Risco central: um contrato estreito demais torna "equivalente" fácil de provar (falsa equivalência).
Como não há humano para confirmar o contrato, cada restrição c_i do contrato inferido precisa de uma
JUSTIFICATIVA verificada:

  testemunha  uma entrada que satisfaz as outras restrições, VIOLA c_i, e onde A e B divergem
              (saída diferente ou UB assimétrico), achada por execução nativa em amostra de borda
              (mesma enumeração do auditor, sandbox e UBSan);
  sem testemunha  c_i pode ser um estreitamento injustificado. O pipeline tenta REMOVÊ-LA: se o auditor
              ainda prova a equivalência sem c_i, o contrato fica mais fraco (veredito mais forte).

Uma testemunha só prova que c_i é NECESSÁRIA (exclui uma divergência real); não prova que c_i é o
contrato certo: um estreitamento que esconde um bug também tem testemunha. Por isso cada restrição
retida é classificada pelo que exclui:
  ub           só assimetria de UB (a restrição evita comportamento indefinido: justificativa usual);
  functional   saída diferente com os dois definidos (o contrato exclui uma diferença funcional:
               legítimo se a descrição pede, perigoso se foi o LLM que decidiu). É o risco residual
               de falsa equivalência, e o pipeline o EXIBE no veredito.
O veredito sob contrato inferido nunca passa de classe B.
"""
from __future__ import annotations

import random
import re
from dataclasses import dataclass, replace

from mafec.config import Config
from mafec.groundtruth.enumerate import _FULL, TruthError, run_truth
from mafec.encoder.miter import _norm
from mafec.pairs import Pair

MAX_SAMPLE = 1 << 22
_POW = (8, 15, 16, 30, 31)


@dataclass
class ConjunctReport:
    expr: str
    status: str              # witness | no_witness | no_sample | error
    witness: str = ""
    detail: str = ""
    kind: str = ""          # ub | functional (só com testemunha): o que a restrição exclui


def type_bounds(t: str) -> tuple[int, int]:
    key = _norm(t)
    if key in _FULL:
        return _FULL[key]
    raise TruthError(f"tipo sem limites conhecidos: {t!r}")


def _merge(ivs: list[tuple[int, int]]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for lo, hi in sorted(ivs):
        if out and lo <= out[-1][1] + 1:
            out[-1] = (out[-1][0], max(out[-1][1], hi))
        else:
            out.append((lo, hi))
    return out


def sample_intervals(t: str, constants: list[int], half: int, rnd: random.Random, extra_random: int = 12) -> list[tuple[int, int]]:
    lo, hi = type_bounds(t)
    centers = {lo, hi, 0, 1, -1, lo // 2, hi // 2}
    for c in constants:
        centers.add(c)
    for k in _POW:
        centers.update({2**k, -(2**k)})
    ivs = [(max(lo, c - half), min(hi, c + half)) for c in centers if lo <= c + half and c - half <= hi]
    for _ in range(extra_random):
        v = rnd.randint(lo, hi)
        ivs.append((v, v))
    return _merge(ivs)


def _count(rng: dict[str, list[tuple[int, int]]]) -> int:
    n = 1
    for ivs in rng.values():
        n *= sum(h - l + 1 for l, h in ivs)
    return n


def sample_ranges(pair: Pair, conjuncts: list[str], seed: int = 20260101) -> dict[str, list[tuple[int, int]]]:
    """Amostra de borda por parâmetro, reduzida até caber em MAX_SAMPLE combinações."""
    consts = sorted({int(x) for c in conjuncts for x in re.findall(r"(?<![\w.])(\d{1,18})LL", c)})
    ncon = [c for k in consts for c in (k - 1, k, k + 1)]
    for half in (2, 1, 0):
        rnd = random.Random(seed)
        rng = {p.name: sample_intervals(p.type, ncon, half, rnd, 12 if half else 6) for p in pair.spec.params}
        if _count(rng) <= MAX_SAMPLE:
            return rng
    rnd = random.Random(seed)
    rng = {p.name: sample_intervals(p.type, [], 0, rnd, 0) for p in pair.spec.params}
    while _count(rng) > MAX_SAMPLE and any(len(v) > 3 for v in rng.values()):
        big = max(rng, key=lambda k: len(rng[k]))
        rng[big] = rng[big][::2]
    return rng


def with_domain(pair: Pair, domain: list[str], ranges=None, tag: str = "") -> Pair:
    spec = replace(pair.spec, domain=tuple(domain))
    return replace(pair, id=f"{pair.id}{tag}", spec=spec,
                   enum_ranges=ranges if ranges is not None else pair.enum_ranges)


def find_witness(pair: Pair, conjuncts: list[str], i: int, cfg: Config) -> ConjunctReport:
    """Procura divergência com todas as outras restrições valendo e a i-ésima violada."""
    c = conjuncts[i]
    others = [x for j, x in enumerate(conjuncts) if j != i]
    syn = with_domain(pair, others + [f"!({c})"], sample_ranges(pair, conjuncts), f"__w{i}")
    try:
        rec = run_truth(syn, cfg, persist=False, covers_domain=False, max_scan=MAX_SAMPLE)
    except TruthError as e:
        msg = str(e)
        if "vazio" in msg:
            return ConjunctReport(c, "no_sample", detail="nenhuma entrada da amostra viola só esta restrição")
        return ConjunctReport(c, "error", detail=msg[:160])
    if rec["label"] == "not_equivalent":
        wits = rec["witnesses"] or [""]
        kind = "functional" if rec["output_mismatch"] else "ub"
        # o rótulo e a testemunha mostrada têm de concordar: com saída diferente, mostra uma testemunha funcional
        shown = next((w for w in wits if not w.startswith("ub")), wits[0]) if kind == "functional" else wits[0]
        return ConjunctReport(c, "witness", witness=shown,
                              detail=f"{rec['ub_mismatch']} assimetria(s) de UB, {rec['output_mismatch']} saída(s) diferente(s)",
                              kind=kind)
    return ConjunctReport(c, "no_witness", detail=f"{rec['in_domain']} entradas fora de c_i sem divergência")


def justify(pair: Pair, conjuncts: list[str], cfg: Config) -> list[ConjunctReport]:
    return [find_witness(pair, conjuncts, i, cfg) for i in range(len(conjuncts))]


def _count_in(pair: Pair, domain: list[str], ranges, tag: str, cfg: Config) -> tuple[int, str]:
    try:
        rec = run_truth(with_domain(pair, domain, ranges, tag), cfg, persist=False, covers_domain=False,
                        max_scan=MAX_SAMPLE)
    except TruthError as e:
        if "vazio" in str(e):
            return 0, "vazio"
        return -1, "erro"
    return rec["in_domain"], rec["label"]


def compare_contracts(pair: Pair, inferred: list[str], cfg: Config) -> dict:
    """Compara o contrato humano (pair.spec.domain) com o inferido, por amostra de borda.
    relation: equal | narrower | wider | incomparable | unknown. hides_divergence: o trecho do contrato
    humano que o inferido exclui contém uma divergência real (risco direto de falsa equivalência)."""
    human = list(pair.spec.domain)
    rng = sample_ranges(pair, human + inferred)
    conj = lambda xs: " && ".join(f"({x})" for x in xs) or "1"
    only_h, lab_h = _count_in(pair, human + [f"!({conj(inferred)})"], rng, "__ch", cfg)
    only_i, _ = _count_in(pair, inferred + [f"!({conj(human)})"], rng, "__ci", cfg)
    if only_h < 0 or only_i < 0:
        rel = "unknown"
    elif only_h == 0 and only_i == 0:
        rel = "equal"
    elif only_h > 0 and only_i == 0:
        rel = "narrower"
    elif only_h == 0 and only_i > 0:
        rel = "wider"
    else:
        rel = "incomparable"
    return {"relation": rel, "only_human": only_h, "only_inferred": only_i,
            "hides_divergence": only_h > 0 and lab_h == "not_equivalent"}


def full_domain_label(pair: Pair, cfg: Config) -> tuple[str, str]:
    """Rótulo de referência no DOMÍNIO COMPLETO dos tipos (D34), independente do contrato do benchmark.
    Devolve (rótulo, base): `not_equivalent` com testemunha nativa (certo, é uma execução real);
    `equivalent` só se a enumeração do domínio completo couber no limite (exaustiva);
    `unknown` se o domínio é grande demais e a amostra de borda não achou divergência."""
    full = {p.name: [type_bounds(p.type)] for p in pair.spec.params}
    exact = _count(full) <= MAX_SAMPLE
    rng = full if exact else sample_ranges(pair, [])
    try:
        rec = run_truth(with_domain(pair, [], rng, "__fd"), cfg, persist=False, covers_domain=exact,
                        max_scan=MAX_SAMPLE)
    except TruthError as e:
        return "unknown", f"erro: {str(e)[:80]}"
    if rec["label"] == "not_equivalent":
        return "not_equivalent", "testemunha nativa: " + (rec["witnesses"] or [""])[0]
    return rec["label"], "enumeração exaustiva do domínio completo" if exact else "amostra de borda sem divergência"
