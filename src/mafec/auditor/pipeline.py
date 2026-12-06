"""Auditor determinístico (Etapa 4a): A8 reforçado + regiões de UB + vacuidade + segundo solver + política.

Fluxo:
  1. UB por programa (ESBMC). Assimetria -> NOT_EQUIVALENT candidato. UB nos dois -> isola a
     região de UB (c4_regions) e repete as consultas fora dela.
  2. Equivalência de saídas fora das regiões (ESBMC).
  3. Para EQUIVALENT: guarda de domínio (T4), vacuidade V1 (D satisfatível) e V2 (A x A dá UNSAT),
     segundo solver repetindo cada UNSAT.
  4. Para NOT_EQUIVALENT: replay (C2).
  5. A política (policy.decide) decide veredito e classe; nada aqui promove sem prova.
Nenhuma LLM participa.
"""
from __future__ import annotations

import hashlib
from dataclasses import replace
from pathlib import Path

from mafec.auditor import c4_regions as R
from mafec.auditor.c2_execution import replay_counterexample
from mafec.auditor.c1_structure import check_pair_c1
from mafec.auditor.policy import Evidence, decide
from mafec.config import Config
from mafec.encoder.miter import EQUIV_MSG, REACH_MSG, MiterError, write_miter
from mafec.pairs import Pair
from mafec.solvers.esbmc_runner import EsbmcConfigError, run_esbmc
from mafec.types import CheckResult, Confidence, EsbmcRun, ReplayOutcome, Status, Verdict


class _Ctx:
    def __init__(self, pair: Pair, cfg: Config, k: int, orig: Pair | None = None, c1: bool = True,
                 extra: dict | None = None):
        self.pair, self.cfg, self.k = pair, cfg, k
        self.orig = orig or pair          # programas ORIGINAIS: região nativa e replay usam estes
        self.c1_on, self.extra = c1, extra or {}
        self.src_a = pair.a_path.read_text(encoding="utf-8")
        self.src_b = pair.b_path.read_text(encoding="utf-8")
        self.work = Path(cfg.work_dir) / pair.id
        self.runs: list[EsbmcRun] = []
        self.checks: list[dict] = []
        self.verified: list[str] = []          # exclusões verificadas
        self._cache: dict = {}

    def spec(self, excl: list[str]):
        s = self.pair.spec
        return replace(s, domain=s.domain + tuple(f"!({e})" for e in excl))

    def go(self, mode: str, excl: list[str], solver: str | None = None, aa: bool = False) -> EsbmcRun:
        key = (mode, tuple(excl), solver, aa)
        if key in self._cache:
            return self._cache[key]
        flags = self.cfg.flags_equiv if mode in ("equiv", "reach") else self.cfg.flags_ub
        tag = hashlib.md5("|".join(excl).encode()).hexdigest()[:6]
        name = ("aa_" if aa else "") + mode + (f"_x{len(excl)}_{tag}" if excl else "")
        f = write_miter(self.work / f"{name}.c", self.src_a, self.src_a if aa else self.src_b,
                        self.spec(excl), mode, self.pair.a_path.name,
                        self.pair.a_path.name if aa else self.pair.b_path.name)
        run = run_esbmc(self.cfg, f, flags, self.k, name, self.pair.id, solver)
        self.runs.append(run)
        self._cache[key] = run
        return run

    s2_sat: "EsbmcRun | None" = None     # SAT do 2º solver na consulta de equivalência (candidato a contraexemplo)

    def note(self, name: str, result: str, detail: str = "") -> None:
        self.checks.append({"check": name, "result": result, "detail": detail})


def _np(ctx: _Ctx, why: str) -> CheckResult:
    return CheckResult(Verdict.NOT_PROVEN, why, ctx.k, list(ctx.pair.spec.domain), {}, ctx.runs,
                       checks=ctx.checks)


def _inconclusive(runs) -> str | None:
    for r in runs:
        if r.status in (Status.UNKNOWN, Status.ERROR):
            return f"{r.query}: {r.error or r.status.value}"
    return None


def _ub_phase(ctx: _Ctx):
    """Devolve (resultado_parcial | None, exclusões). Resultado parcial = veredito NOT_EQUIVALENT/NOT_PROVEN."""
    cfg, pair = ctx.cfg, ctx.pair
    excl: list[str] = []
    for _ in range(cfg.max_exclusion_regions + 1):
        ua, ub = ctx.go("ub_a", excl), ctx.go("ub_b", excl)
        bad = _inconclusive((ua, ub))
        if bad:
            return _np(ctx, f"consulta de UB inconclusiva: {bad} (k={ctx.k})"), excl
        fa, fb = ua.status is Status.SAT, ub.status is Status.SAT
        if not fa and not fb:
            return None, excl
        if fa != fb:
            who, r = ("A", ua) if fa else ("B", ub)
            return CheckResult(Verdict.NOT_EQUIVALENT,
                               f"assimetria de UB: só o programa {who} tem UB em D ({r.violated_property})",
                               ctx.k, list(pair.spec.domain), r.counterexample, ctx.runs, kind="ub_asymmetry",
                               ub_program=who, checks=ctx.checks), excl
        # UB nos dois: isolar a região
        if len(excl) >= cfg.max_exclusion_regions:
            return _np(ctx, f"UB nos dois programas não isolado em {cfg.max_exclusion_regions} regiões"), excl
        fallback, seen = None, set()
        for run in (ua, ub):
            w = R.plain(run.counterexample)
            for fixed, expr in R.candidates(ctx.orig, w):
                if expr in seen or expr in ctx.verified:
                    continue
                seen.add(expr)
                rc = R.verify_region(ctx.orig, cfg, fixed, expr, w)
                ctx.note("região", rc.status, f"{expr} | {rc.detail}")
                if rc.status == "divergence":
                    ce = {R.IN_PREFIX + k: v for k, v in rc.witness.items()}
                    return CheckResult(Verdict.NOT_EQUIVALENT,
                                       f"divergência na região {expr}: {rc.detail}", ctx.k,
                                       list(pair.spec.domain), ce, ctx.runs, kind=rc.witness_kind,
                                       ub_program=rc.ub_program, checks=ctx.checks), excl
                if rc.status != "verified":
                    continue
                fallback = fallback or expr
                ca, cb = ctx.go("ub_a", excl + [expr]), ctx.go("ub_b", excl + [expr])
                if ca.status is Status.UNSAT and cb.status is Status.UNSAT:
                    ctx.verified.append(expr)
                    excl = excl + [expr]
                    return None, excl
        if fallback is None:
            return _np(ctx, "UB nos dois programas: nenhuma região pequena o isola (D14)"), excl
        ctx.verified.append(fallback)
        excl = excl + [fallback]
    return _np(ctx, "limite de regiões atingido"), excl


def _second_solver(ctx: _Ctx, excl: list[str], fully_covered: bool) -> str:
    s2 = ctx.cfg.solver2
    if not s2 or s2 == ctx.cfg.solver:
        return "unavailable"
    qs = [("ub_a", False), ("ub_b", False)] + ([] if fully_covered else [("equiv", False)])
    for mode, aa in qs:
        try:
            r = ctx.go(mode, excl, solver=s2, aa=aa)
        except EsbmcConfigError as e:
            ctx.note("2º solver", "indisponível", str(e))
            return "unavailable"
        if r.status is Status.SAT:
            ctx.note("2º solver", "DISCORDA", f"{mode}: {s2} encontrou violação")
            ctx.s2_sat = r if (mode == "equiv" and r.violated_property and EQUIV_MSG in r.violated_property) else None
            return "disagree"
        if r.status is not Status.UNSAT:
            ctx.note("2º solver", "inconclusivo", f"{mode}: {r.error or r.status.value}")
            return "unavailable"
    ctx.note("2º solver", "concorda", f"{s2} confirma {len(qs)} consultas UNSAT")
    return "agree"


def _vacuity(ctx: _Ctx, excl: list[str]) -> tuple[bool, bool]:
    """(ok, toda_a_D_coberta_pelas_regiões). V1: D satisfatível. V2: A x A dá UNSAT fora das regiões."""
    r1 = ctx.go("reach", [])
    if not (r1.status is Status.SAT and r1.violated_property and REACH_MSG in r1.violated_property):
        ctx.note("V1 domínio satisfatível", "FALHOU", r1.error or r1.status.value)
        return False, False
    ctx.note("V1 domínio satisfatível", "ok")
    covered = False
    if excl:
        r1b = ctx.go("reach", excl)
        if r1b.status is Status.UNSAT:
            covered = True
            ctx.note("V1b D menos regiões", "vazio", "toda a D coberta pelas regiões verificadas")
    if covered:
        return True, True
    r2 = ctx.go("equiv", excl, aa=True)
    if r2.status is not Status.UNSAT:
        ctx.note("V2 A×A", "FALHOU", r2.error or r2.status.value)
        return False, False
    ctx.note("V2 A×A", "ok", "UNSAT")
    return True, False


def audit_pair(pair: Pair, cfg: Config, unwind: int | None = None, *, orig: Pair | None = None,
               c1: bool = True, extra: dict | None = None) -> CheckResult:
    """orig/c1/extra: usados pela prova de laço (auditor/loopproof.py), em que `pair` é o programa
    resumido (A') e `orig` o par original."""
    k = unwind or pair.unwind or cfg.unwind
    ctx = _Ctx(pair, cfg, k, orig, c1, extra)
    try:
        return _audit(ctx)
    except (MiterError, R.GuardViolation) as e:
        ctx.note("erro", type(e).__name__, str(e))
        return _np(ctx, f"{type(e).__name__}: {e}")


def _audit(ctx: _Ctx) -> CheckResult:
    pair, cfg = ctx.pair, ctx.cfg
    if cfg.c1_enabled and ctx.c1_on:
        ok, finds, metrics = check_pair_c1(pair, cfg)
        for f in finds:
            ctx.note(f"C1 {f.code}", "REJEITA" if f.level == "reject" else "dica (classe C)",
                     f"{f.file}:{f.line} {f.msg}" if f.file else f.msg)
        if not ok:
            dec = decide(Evidence(solver=Verdict.NOT_PROVEN, c1_ok=False))
            why = "; ".join(f.msg for f in finds if f.level == "reject")[:200]
            return replace(_np(ctx, ""), verdict=dec.verdict, reason=f"C1: {why} | política: {dec.reason}")
        ctx.note("C1 estrutura", "ok", f"A={metrics['A']} B={metrics['B']}")
    partial, excl = _ub_phase(ctx)
    covered = False
    res = partial
    if res is None:
        # D menos regiões pode ser vazio: só então o ESBMC não precisa provar a equivalência
        eq = ctx.go("equiv", excl)
        if eq.status is Status.UNSAT:
            res = CheckResult(Verdict.EQUIVALENT, f"UNSAT: sem divergência em D com k={ctx.k}", ctx.k,
                              list(pair.spec.domain), {}, ctx.runs, checks=ctx.checks)
        elif eq.status is Status.SAT and eq.violated_property and EQUIV_MSG in eq.violated_property:
            res = CheckResult(Verdict.NOT_EQUIVALENT, "SAT: saídas diferentes (candidato)", ctx.k,
                              list(pair.spec.domain), eq.counterexample, ctx.runs, kind="output_divergence",
                              checks=ctx.checks)
        elif eq.status is Status.SAT:
            res = _np(ctx, f"SAT em propriedade inesperada: {eq.violated_property}")
        else:
            res = _np(ctx, f"equiv: {eq.error or eq.status.value} (k={ctx.k})")

    ev = Evidence(solver=res.verdict, loop_proof=ctx.extra.get("loop_proof"),
                  loop_dynamic=ctx.extra.get("loop_dynamic", "n/a"))
    if res.verdict is Verdict.EQUIVALENT:
        try:
            R.soundness_guard(pair.spec.domain, ctx.spec(excl).domain, ctx.verified)
        except R.GuardViolation as e:
            ctx.note("guarda T4", "VIOLADA", str(e))
            ev.guard_ok = False
        ok, covered = _vacuity(ctx, excl) if cfg.vacuity_checks else (None, False)
        ev.vacuity = ok
        if ok is not False:
            ev.second_solver = _second_solver(ctx, excl, covered)
            ls = ctx.extra.get("loop_second")
            if ls == "disagree" or (ls == "unavailable" and ev.second_solver == "agree"):
                ev.second_solver = ls            # obrigações do laço sem 2º solver rebaixam para B
    elif res.verdict is Verdict.NOT_EQUIVALENT:
        rep = replay_counterexample(ctx.orig, cfg, res)
        res = replace(res, replay=rep)
        ev.replay = rep.outcome
        ctx.note("C2 replay", rep.outcome.value, rep.detail)
    if res.verdict is Verdict.EQUIVALENT and ev.second_solver == "disagree" and ctx.s2_sat is not None:
        # solvers discordam: o contraexemplo do 2º solver é validado por execução concreta
        cand = CheckResult(Verdict.NOT_EQUIVALENT, f"SAT do 2º solver ({cfg.solver2}) contradiz o UNSAT de {cfg.solver}",
                           ctx.k, list(pair.spec.domain), ctx.s2_sat.counterexample, ctx.runs,
                           kind="output_divergence", checks=ctx.checks)
        rep2 = replay_counterexample(ctx.orig, cfg, cand)
        ctx.note("C2 replay (2º solver)", rep2.outcome.value, rep2.detail)
        if rep2.outcome is ReplayOutcome.CONFIRMED:
            return replace(cand, confidence=Confidence.A, replay=rep2, runs=ctx.runs, checks=ctx.checks,
                           reason=f"{cand.reason} | C2: {rep2.detail} | política: contraexemplo reproduzido prevalece sobre o UNSAT")
    dec = decide(ev, require_second_solver_for_a=cfg.require_second_solver_for_a,
                 require_vacuity=cfg.vacuity_checks)
    reason = res.reason + (f" | regiões: {len(excl)}" if excl else "") + f" | política: {dec.reason}"
    return replace(res, verdict=dec.verdict, confidence=dec.confidence, reason=reason,
                   runs=ctx.runs, checks=ctx.checks)
