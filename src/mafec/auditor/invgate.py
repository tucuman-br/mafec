"""Portão de validação de invariantes propostas (diretriz do orientador, item ii).

Antes de gastar uma consulta do ESBMC, a proposta (invariante I e variante V) é testada em execuções
NATIVAS reais do programa original. Isso é seguro por construção:
  * uma invariante verdadeira vale em TODO estado alcançável no início de cada iteração; um estado alcançável que
    a viola é um contraexemplo concreto, então o conjunto falsificado é descartado com evidência;
  * descartar conjuntos só ENFRAQUECE I; quem decide continua sendo o ESBMC, que prova INIT, STEP e TERM sobre o que
    sobrou. Um erro do portão pode custar uma prova, nunca produzir um falso "equivalent".

Duas funções:
  gate_proposal   filtro estilo Houdini por conjunção: separa I em conjuntos de `&&`, remove os refutados por um
                  estado concreto e descarta a variante que não é >= 0 ou não decresce em estados alcançáveis.
  MinedClient     gerador SEM LLM: minera relações a partir de traços de execução (equalidades de grau até 2 pelo
                  espaço nulo exato, relações entre pares de variáveis, restrições do domínio) e propõe I e V pelo
                  mesmo canal das LLMs; o resto do fluxo (validação sintática, portão, ESBMC) é idêntico.
"""
from __future__ import annotations

import itertools
import json
import re
import resource
import shutil
import subprocess
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

from mafec.agents.invariants import ProposalError, allowed_names, to_c, validate_expr
from mafec.config import Config
from mafec.encoder.miter import _norm
from mafec.ir.loops import LoopInfo
from mafec.llm.client import LLMError, LLMResponse
from mafec.replay import sandbox
from mafec.types import FuncSpec

MAX_ROWS = 600            # linhas de traço mantidas para a mineração
MAX_CONJ = 24


# ---------------------------------------------------------------- separação em conjuntos

def split_conjuncts(expr: str, allowed: set[str]) -> list[str]:
    """Separa `a && b && c` no nível superior. Expressões com `||` ou `?:` no nível superior ficam inteiras
    (separar mudaria o significado). Cada parte é uma expressão válida na gramática do agente."""
    toks = validate_expr(expr, allowed)
    depth, cuts, flat_ok = 0, [], True
    for i, (k, t) in enumerate(toks):
        if k == "op":
            if t == "(":
                depth += 1
            elif t == ")":
                depth -= 1
            elif depth == 0 and t in ("||", "?", ":"):
                flat_ok = False
            elif depth == 0 and t == "&&":
                cuts.append(i)
    if not flat_ok or not cuts:
        return [expr.strip()]
    parts, prev = [], 0
    for c in cuts + [len(toks)]:
        parts.append(" ".join(t for _, t in toks[prev:c]))
        prev = c + 1
    return [p for p in parts if p][:MAX_CONJ] if len(parts) <= MAX_CONJ else [expr.strip()]


# ---------------------------------------------------------------- harness de sondagem

@dataclass
class ProbeResult:
    status: str                                    # ok | inconclusive
    detail: str = ""
    falsified: dict[int, dict[str, int]] = field(default_factory=dict)   # índice do conjunto -> 1º estado refutador
    variant_bad: dict[int, str] = field(default_factory=dict)            # índice da variante -> motivo
    rows: list[tuple[int, ...]] = field(default_factory=list)
    names: list[str] = field(default_factory=list)
    heads: int = 0
    exhaustive: bool = False                       # o domínio D inteiro foi enumerado


# ---------------------------------------------------------------- entradas: enumeração ou amostragem

_ENUM_TYPES = {"char": (8, True), "signed char": (8, True), "int8_t": (8, True), "unsigned char": (8, False),
               "uint8_t": (8, False), "short": (16, True), "int16_t": (16, True), "unsigned short": (16, False),
               "uint16_t": (16, False)}
ENUM_SPACE = 1 << 16          # produto máximo dos espaços de entrada para tentar a enumeração
ENUM_BUDGET = 30_000_000      # iterações de laço somadas; acima disso a enumeração é truncada


def enumerable(info: LoopInfo) -> bool:
    """Todos os parâmetros têm tipo estreito e o espaço de entradas cabe em ENUM_SPACE."""
    space = 1
    for _, t in info.params:
        if _norm(t) not in _ENUM_TYPES:
            return False
        space *= 1 << _ENUM_TYPES[_norm(t)][0]
    return bool(info.params) and space <= ENUM_SPACE


def input_loops(info: LoopInfo, spec: FuncSpec, samples: int, exhaustive: bool = True) -> tuple[list[str], list[str], bool]:
    """Linhas C que abrem o(s) laço(s) de entradas, já com o filtro do domínio D e as cópias n__in, e as que
    os fecham. Enumera o domínio todo quando ele é pequeno; caso contrário, amostra."""
    enum = exhaustive and enumerable(info)
    op: list[str] = []
    cl: list[str] = []
    if enum:
        for n, t in info.params:
            bits, signed = _ENUM_TYPES[_norm(t)]
            lo, hi = (-(1 << (bits - 1)), (1 << (bits - 1)) - 1) if signed else (0, (1 << bits) - 1)
            op.append(f"  for (long long mafec_e_{n} = {lo}LL; mafec_e_{n} <= {hi}LL; mafec_e_{n}++) {{")
            cl.append("  }")
        for n, t in info.params:
            op.append(f"    {_norm(t)} {n} = ({_norm(t)})mafec_e_{n};")
    else:
        op.append(f"  for (int mafec_k = 0; mafec_k < {samples}; mafec_k++) {{")
        cl.append("  }")
        for n, t in info.params:
            op.append(f"    long long mafec_raw_{n} = (long long)(mafec_rnd() & ((1ULL << (8 * (1 + mafec_rnd() % 4))) - 1));")
            op.append(f"    if (mafec_rnd() & 1) mafec_raw_{n} = -mafec_raw_{n};")
            op.append(f"    if (mafec_k < 16) mafec_raw_{n} = (long long)(mafec_k % 4) + (mafec_k / 4) * 3;")
            op.append(f"    {_norm(t)} {n} = ({_norm(t)})mafec_raw_{n};")
    for d in spec.domain:
        op.append(f"    if (!({d})) continue;")
    for n, t in info.params:
        op.append(f"    {_norm(t)} {n}__in = {n};")
    return op, cl, enum



def probe_source(info: LoopInfo, spec: FuncSpec, conj_c: list[str], var_c: list[str], names: list[str],
                 samples: int = 3000, seed: int = 88172645463325252, dump_rows: int = 0, cap: int = 200_000) -> str:
    L = ["#include <stdio.h>", "#include <stdlib.h>", "#include <stdint.h>",
         f"static unsigned long long mafec_s = {seed}ULL;",
         "static unsigned long long mafec_rnd(void) { mafec_s ^= mafec_s << 13; mafec_s ^= mafec_s >> 7; mafec_s ^= mafec_s << 17; return mafec_s; }",
         f"static long mafec_fc[{max(1, len(conj_c))}]; static long mafec_vn[{max(1, len(var_c))}], mafec_vd[{max(1, len(var_c))}];",
         f"static long long mafec_w[{max(1, len(conj_c))}][{max(1, len(names))}]; static int mafec_hw[{max(1, len(conj_c))}];",
         "static long mafec_heads = 0, mafec_rows = 0;",
         "static long long mafec_tot = 0;",
         "int main(void) {", "  long valid = 0; int mafec_trunc = 0;"]
    op, cl, enum = input_loops(info, spec, samples)
    L += op
    L.append("    valid++;")
    L.append("    {")
    L.append("      " + info.pro.strip().replace("\n", "\n      "))
    L.append("      unsigned long long it = 0; int first = 1;")
    L.append(f"      long long mafec_pv[{max(1, len(var_c))}];")
    L.append("      for (;;) {")
    # estado no início da iteração (e no teste de saída): conjuntos e traço
    L.append("        mafec_heads++;")
    if enum:
        L.append(f"        if (++mafec_tot > {ENUM_BUDGET}LL) {{ mafec_trunc = 1; goto mafec_done; }}")
    for j, c in enumerate(conj_c):
        L.append(f"        if (!({c})) {{ mafec_fc[{j}]++; if (!mafec_hw[{j}]) {{ mafec_hw[{j}] = 1;")
        for m, nm in enumerate(names):
            L.append(f"          mafec_w[{j}][{m}] = (long long){nm};")
        L.append("        } }")
    if dump_rows:
        L.append(f"        if (mafec_rows < {dump_rows} && (it < 40 || (it & 255) == 0)) {{ mafec_rows++; printf(\"ROW\");")
        for nm in names:
            L.append(f"          printf(\" %lld\", (long long){nm});")
        L.append('          printf("\\n"); }')
    L.append(f"        if (!({info.cond})) break;")
    for m, v in enumerate(var_c):
        L.append(f"        {{ long long v = ({v}); if (v < 0) mafec_vn[{m}]++;")
        L.append(f"          if (!first && !(v < mafec_pv[{m}])) mafec_vd[{m}]++; mafec_pv[{m}] = v; }}")
    L.append("        first = 0;")
    L.append("        " + info.body)
    if info.step:
        L.append(f"        {info.step};")
    L.append(f"        if (++it > {cap}ULL) break;")
    L.append("      }")
    L.append("    }")
    L += cl
    L.append("  mafec_done: ;")
    L.append('  printf("VALID %ld HEADS %ld EXH %d\\n", valid, mafec_heads, ' + ("!mafec_trunc" if enum else "0") + ");")
    for j in range(len(conj_c)):
        L.append(f'  if (mafec_fc[{j}]) {{ printf("FALSE {j}"); for (int q = 0; q < {len(names)}; q++) printf(" %lld", mafec_w[{j}][q]); printf("\\n"); }}')
    for m in range(len(var_c)):
        L.append(f'  printf("VAR {m} %ld %ld\\n", mafec_vn[{m}], mafec_vd[{m}]);')
    L += ["  return 0;", "}"]
    return "\n".join(L) + "\n"


def run_probe(cfg: Config, info: LoopInfo, spec: FuncSpec, conj_c: list[str], var_c: list[str], names: list[str],
              work: Path, dump_rows: int = 0, seed: int = 88172645463325252) -> ProbeResult:
    cc = next((c for c in cfg.compilers if shutil.which(c)), None)
    if cc is None:
        return ProbeResult("inconclusive", "sem compilador")
    work.mkdir(parents=True, exist_ok=True)
    src, exe = work / "probe.c", work / "probe.bin"
    src.write_text(probe_source(info, spec, conj_c, var_c, names, seed=seed, dump_rows=dump_rows), encoding="utf-8")
    cp = subprocess.run(sandbox.wrap(cfg, [cc, "-O0", "-std=gnu17", "-w", "-fsanitize=undefined",
                                          "-fsanitize-undefined-trap-on-error", str(src), "-o", str(exe)], work),
                        capture_output=True, text=True, timeout=60, env={"PATH": "/usr/bin:/bin"})
    if cp.returncode != 0:
        return ProbeResult("inconclusive", f"não compila: {cp.stderr.strip()[-160:]}")
    lim = cfg.loop_dynamic_timeout_s

    def limits():
        resource.setrlimit(resource.RLIMIT_CPU, (lim, lim))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))

    try:
        rp = subprocess.run(sandbox.wrap(cfg, [str(exe)], work), capture_output=True, text=True,
                            timeout=lim + 10, cwd=str(work), preexec_fn=limits)
    except subprocess.TimeoutExpired:
        return ProbeResult("inconclusive", "tempo esgotado")
    if rp.returncode != 0:
        return ProbeResult("inconclusive", f"código {rp.returncode} (UB na execução nativa ou limite de CPU)")
    res = ProbeResult("ok", names=list(names))
    for line in rp.stdout.splitlines():
        p = line.split()
        if not p:
            continue
        if p[0] == "ROW":
            res.rows.append(tuple(int(x) for x in p[1:]))
        elif p[0] == "VALID":
            res.heads = int(p[3])
            res.exhaustive = len(p) > 5 and p[5] == "1"
            if int(p[1]) < (1 if res.exhaustive else 30):
                return ProbeResult("inconclusive", f"só {p[1]} amostras no domínio", names=list(names))
        elif p[0] == "FALSE":
            res.falsified[int(p[1])] = dict(zip(names, (int(x) for x in p[2:])))
        elif p[0] == "VAR":
            m, neg, dec = int(p[1]), int(p[2]), int(p[3])
            if neg:
                res.variant_bad[m] = "fica negativa em estado alcançável"
            elif dec:
                res.variant_bad[m] = "não decresce estritamente a cada iteração"
    return res


# ---------------------------------------------------------------- portão (Houdini dinâmico)

@dataclass
class GateResult:
    status: str                       # ok | rejected | inconclusive
    invariant: str                    # sobreviventes, em sintaxe do agente
    variant: str
    dropped: list[tuple[str, dict[str, int]]] = field(default_factory=list)
    detail: str = ""


def gate_proposal(cfg: Config, info: LoopInfo, spec: FuncSpec, invariant: str, variant: str, work: Path) -> GateResult:
    names_set = allowed_names(info)
    names = sorted(names_set)
    try:
        conj = split_conjuncts(invariant, names_set)
    except ProposalError as e:
        return GateResult("inconclusive", invariant, variant, detail=str(e))
    conj_c = [to_c(validate_expr(c, names_set)) for c in conj]
    var_c = [to_c(validate_expr(variant, names_set))]
    pr = run_probe(cfg, info, spec, conj_c, var_c, names, work)
    if pr.status != "ok":
        return GateResult("inconclusive", invariant, variant, detail=pr.detail)
    dropped = [(conj[j], st) for j, st in sorted(pr.falsified.items())]
    keep = [c for j, c in enumerate(conj) if j not in pr.falsified]
    if 0 in pr.variant_bad:
        return GateResult("rejected", invariant, variant, dropped,
                          f"variante `{variant}` {pr.variant_bad[0]} (execução nativa, {pr.heads} estados)")
    if not keep:
        return GateResult("rejected", invariant, variant, dropped, "todos os conjuntos da invariante foram refutados")
    return GateResult("ok", " && ".join(f"({c})" for c in keep) if len(keep) > 1 else keep[0], variant, dropped,
                      f"{pr.heads} estados; {len(dropped)} de {len(conj)} conjuntos refutados")


# ---------------------------------------------------------------- mineração sem LLM

def nullspace_int(matrix: list[list[int]]) -> list[list[int]]:
    """Base inteira do espaço nulo (A x = 0) por eliminação de Gauss exata (Fraction)."""
    if not matrix:
        return []
    n = len(matrix[0])
    A = [[Fraction(v) for v in row] for row in matrix]
    piv, r = [], 0
    for c in range(n):
        p = next((i for i in range(r, len(A)) if A[i][c] != 0), None)
        if p is None:
            continue
        A[r], A[p] = A[p], A[r]
        inv = A[r][c]
        A[r] = [v / inv for v in A[r]]
        for i in range(len(A)):
            if i != r and A[i][c] != 0:
                f = A[i][c]
                A[i] = [a - f * b for a, b in zip(A[i], A[r])]
        piv.append(c)
        r += 1
        if r == len(A):
            break
    free = [c for c in range(n) if c not in piv]
    out = []
    for f in free:
        v = [Fraction(0)] * n
        v[f] = Fraction(1)
        for i, c in enumerate(piv):
            v[c] = -A[i][f]
        den = 1
        for x in v:
            den = den * x.denominator // _gcd(den, x.denominator)
        iv = [int(x * den) for x in v]
        g = 0
        for x in iv:
            g = _gcd(g, abs(x))
        out.append([x // g for x in iv] if g else iv)
    return out


def _gcd(a: int, b: int) -> int:
    while b:
        a, b = b, a % b
    return a


def _monomials(names: list[str], degree: int) -> list[tuple[str, ...]]:
    mons: list[tuple[str, ...]] = [()]
    for d in range(1, degree + 1):
        mons += list(itertools.combinations_with_replacement(names, d))
    return mons


def _mon_text(m: tuple[str, ...]) -> str:
    return "*".join(m) if m else "1"


def _equality_text(coefs: list[int], mons: list[tuple[str, ...]]) -> str:
    pos, neg = [], []
    for c, m in zip(coefs, mons):
        if c == 0:
            continue
        a = abs(c)
        t = _mon_text(m) if m else str(a)
        if m and a != 1:
            t = f"{a}*{t}"
        (pos if c > 0 else neg).append(t)
    if not pos and not neg:
        return ""
    return f"{' + '.join(pos) if pos else '0'} == {' + '.join(neg) if neg else '0'}"


def mine_equalities(rows: list[tuple[int, ...]], names: list[str], max_coef: int = 12, max_terms: int = 5) -> list[str]:
    """Equalidades polinomiais de grau <= 2 consistentes com TODOS os estados observados. Exato (sem
    estatística): a relação vale em cada linha do traço; a validação independente vem depois."""
    idx = {n: i for i, n in enumerate(names)}
    varying = [n for n in names if len({r[idx[n]] for r in rows}) > 1]
    if not varying or len(varying) > 6:
        return []
    out: list[str] = []
    seen_vec: set = set()
    for degree in (1, 2):
        vs = varying
        if degree == 2:      # uma variável sempre igual a outra só gera ruído de grau 2 (x*y == x*z...)
            vs, cols = [], set()
            for n in varying:
                col = tuple(r[idx[n]] for r in rows)
                if col not in cols:
                    cols.add(col)
                    vs.append(n)
        mons = _monomials(vs, degree)
        if len(rows) < 2 * len(mons):
            continue
        mat = []
        for r in rows:
            val = {n: r[idx[n]] for n in vs}
            row = []
            for m in mons:
                x = 1
                for v in m:
                    x *= val[v]
                row.append(x)
            mat.append(row)
        for vec in nullspace_int(mat):
            if sum(1 for c in vec if c) > max_terms or max(abs(c) for c in vec) > max_coef:
                continue
            key = (degree, tuple(vec))
            if key in seen_vec:
                continue
            seen_vec.add(key)
            t = _equality_text(vec, mons)
            if t and t not in out:
                out.append(t)
    return out


def mine_relations(rows: list[tuple[int, ...]], names: list[str], cond_vars: set[str] | None = None,
                   modified: set[str] | frozenset = frozenset(), cond_text: str = "") -> list[str]:
    """Sinais e relações de ordem (folga 0 ou 1) que valem em todo o traço. As relações entre pares só entram
    quando o primeiro operando aparece na condição do laço e o segundo não é acumulado pelo laço (limite do
    contador contra parâmetro); relações entre duas variáveis
    acumuladas costumam ser coincidência dos dados e não são indutivas."""
    idx = {n: i for i, n in enumerate(names)}
    out: list[str] = []
    for n in names:
        col = [r[idx[n]] for r in rows]
        if min(col) >= 0 and max(col) > 0:
            out.append(f"{n} >= 0")
    lits = sorted({int(x) for x in re.findall(r"(?<![\w.])\d+", cond_text)}) if cond_text else []
    for a in sorted(cond_vars or ()):
        if a in idx and a in modified:
            col = [r[idx[a]] for r in rows]
            for k in sorted({l + d for l in lits for d in (0, 1)}):
                if max(col) <= k:
                    out.append(f"{a} <= {k}")
                    break
    for a, b in itertools.permutations(names, 2):
        if cond_vars is not None and (a not in cond_vars or b in modified):
            continue
        ca, cb = [r[idx[a]] for r in rows], [r[idx[b]] for r in rows]
        if ca == cb:
            continue
        for off in (0, 1, -1):
            if all(x <= y + off for x, y in zip(ca, cb)):
                out.append(f"{a} <= {b}" if off == 0 else f"{a} <= {b} + {off}" if off > 0 else f"{a} <= {b} - {-off}")
                break
    return out


def domain_over_inputs(info: LoopInfo, spec: FuncSpec) -> list[str]:
    """Restrições do domínio D reescritas sobre os valores iniciais (n -> n__in). São verdadeiras por hipótese."""
    out = []
    for d in spec.domain:
        e = d
        for n, _ in info.params:
            e = re.sub(rf"\b{re.escape(n)}\b", f"{n}__in", e)
        out.append(e)
    return out


def variant_candidates(info: LoopInfo, names: list[str]) -> list[str]:
    """Variantes plausíveis a partir da condição do laço (`a < b`, `a <= b`, `a > b`, `a >= b`) e das variáveis
    modificadas. Quem decide é a execução nativa e depois o ESBMC (TERM)."""
    c = info.cond.strip()
    out: list[str] = []
    m = re.fullmatch(r"\(?\s*(.+?)\s*(<=|>=|<|>)\s*(.+?)\s*\)?", c)
    if m and "&&" not in c and "||" not in c:
        a, op, b = m.group(1), m.group(2), m.group(3)
        for x, y in ((b, a), (a, b)):
            out += [f"({x}) - ({y})", f"({x}) - ({y}) + 1"]
    out += [v for v in info.modified] + [f"{v}__in - {v}" for v in info.modified if f"{v}__in" in names]
    seen, res = set(), []
    for v in out:
        try:
            validate_expr(v, set(names))
        except ProposalError:
            continue
        if v not in seen:
            seen.add(v)
            res.append(v)
    return res


class MinedClient:
    """Proposta sem LLM, no mesmo formato das LLMs (JSON). O resto do pipeline não distingue."""
    provider = "mined"
    model = "trace-nullspace-v1"

    def __init__(self, cfg: Config, info: LoopInfo, spec: FuncSpec, work: Path):
        self.cfg, self.info, self.spec, self.work = cfg, info, spec, work
        self._cache: tuple[str, str] | None = None
        self.log: dict = {}

    def propose(self) -> tuple[str, str]:
        if self._cache:
            return self._cache
        names_set = allowed_names(self.info)
        names = sorted(names_set)
        # 1) traço de execução (semente A)
        tr = run_probe(self.cfg, self.info, self.spec, [], [], names, self.work / "trace", dump_rows=MAX_ROWS * 4)
        if tr.status != "ok" or len(tr.rows) < 12:
            raise LLMError(f"mineração sem traço suficiente ({tr.detail or len(tr.rows)} linhas)")
        rows = sorted(set(tr.rows))
        if len(rows) > MAX_ROWS:
            step = len(rows) / MAX_ROWS
            rows = [rows[int(i * step)] for i in range(MAX_ROWS)]
        cands = domain_over_inputs(self.info, self.spec) + mine_equalities(rows, names) + mine_relations(rows, names, set(re.findall(r'[A-Za-z_]\w*', self.info.cond)), set(self.info.modified), self.info.cond)
        cands = [c for i, c in enumerate(cands) if c not in cands[:i]]
        valid = []
        for c in cands:
            try:
                validate_expr(c, names_set)
                valid.append(c)
            except ProposalError:
                continue
        # 2) validação independente (semente B): o que o traço A sugeriu precisa valer em estados novos
        conj_c = [to_c(validate_expr(c, names_set)) for c in valid]
        variants = variant_candidates(self.info, names)
        var_c = [to_c(validate_expr(v, names_set)) for v in variants]
        pr = run_probe(self.cfg, self.info, self.spec, conj_c, var_c, names, self.work / "validate", seed=0x9E3779B97F4A7C15)
        if pr.status != "ok":
            raise LLMError(f"validação dinâmica inconclusiva ({pr.detail})")
        keep = [c for j, c in enumerate(valid) if j not in pr.falsified]
        good_var = [v for m, v in enumerate(variants) if m not in pr.variant_bad]
        self.log = {"candidatos": len(valid), "refutados": len(valid) - len(keep), "variantes": len(variants),
                    "variantes_validas": len(good_var)}
        if not keep:
            raise LLMError("nenhuma relação minerada sobreviveu à validação")
        if not good_var:
            raise LLMError("nenhuma variante candidata decresce em estados alcançáveis")
        self._cache = (" && ".join(f"({c})" for c in keep), good_var[0])
        return self._cache

    def complete(self, system: str, prompt: str) -> LLMResponse:
        inv, var = self.propose()
        return LLMResponse(json.dumps({"invariant": inv, "variant": var}), self.provider, self.model)
