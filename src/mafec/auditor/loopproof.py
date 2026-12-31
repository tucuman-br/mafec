"""Prova de equivalência com laço por invariante + variante propostos por LLM (Etapa 5).

Para o programa P com um laço `S; W(cond){corpo; passo}; T`, o LLM propõe uma invariante I e uma variante V.
Nada do LLM é confiado: cada obrigação é uma consulta do ESBMC (dois solvers), sem desenrolar o laço:
  INIT   D => (S; I)                                   a invariante vale na entrada
  STEP   (S; havoc W; I && cond; corpo; passo) => I'   é preservada (e o corpo não tem UB)
  FRAME  nenhuma variável fora de W muda no corpo      confere a análise sintática de W (T1)
  TERM   I && cond => V >= 0 e V' < V                  o laço termina
Com isso o laço pode ser trocado por `havoc(W); assume(I && !cond)` (programa resumido A'), que é sem laço.
A' contra B passa pelo auditor completo (UB, vacuidade, 2º solver); o replay usa os programas ORIGINAIS.
Defesa extra: execução nativa do programa original conferindo I e V a cada iteração em amostras de D.
Erro do LLM só pode causar falha de obrigação (not_proven), nunca um falso "equivalent".
"""
from __future__ import annotations

import hashlib
import json
import resource
import shutil
import subprocess
from dataclasses import dataclass, field, replace
from pathlib import Path

from mafec.agents.invariants import (Proposal, ProposalError, SYSTEM, allowed_names, build_prompt,
                                     parse_proposal, to_c, validate_expr)
from mafec.auditor import invval
from mafec.auditor.invgate import ENUM_BUDGET, MinedClient, gate_proposal, input_loops
from mafec.auditor.pipeline import audit_pair
from mafec.config import Config
from mafec.encoder.miter import (EQUIV_MSG, IN_PREFIX, MiterError, _domain_expr, _nondet, _norm, _prelude)
from mafec.ir.loops import LoopInfo, LoopUnsupported, decompose
from mafec.llm.client import LLMClient, LLMError
from mafec.pairs import Pair
from mafec.replay import sandbox
from mafec.solvers.esbmc_runner import EsbmcConfigError, run_esbmc
from mafec.types import CheckResult, EsbmcRun, Status, Verdict

OBLIGATIONS = ("INIT", "STEP", "TERM")


@dataclass
class ObligationResult:
    name: str
    status: str                  # proved | failed | ub | unknown
    detail: str = ""
    second: str = "n/a"          # agree | disagree | unavailable
    counterexample: dict[str, int] = field(default_factory=dict)
    val: dict = field(default_factory=dict)   # validador interno (inv_ir): veredito/motivo/contra/tempo


def _decl(t: str, n: str, v: str) -> str:
    return f"  {_norm(t)} {n} = {v};"


def _havoc(info: LoopInfo) -> list[str]:
    ty = info.types()
    return [f"  {n} = {_nondet(ty[n])};" for n in info.modified]


def _snapshots(info: LoopInfo) -> list[str]:
    ty = info.types()
    return [f"  {_norm(ty[n])} {n}__s = {n};" for n, _ in info.scope if n not in info.modified]


def _frame(info: LoopInfo) -> str:
    keep = [n for n, _ in info.scope if n not in info.modified]
    return " && ".join(f"{n} == {n}__s" for n in keep) or "1"


def _main_header(info: LoopInfo, spec) -> list[str]:
    out = ["int main(void) {"]
    for n, t in info.params:
        out.append(_decl(t, IN_PREFIX + n, _nondet(t)))
    for d in spec.domain:
        out.append(f"  __ESBMC_assume({_domain_expr(d, spec)});")
    for n, t in info.params:
        out.append(_decl(t, n, IN_PREFIX + n))
        out.append(_decl(t, n + "__in", IN_PREFIX + n))
    out.append("  " + info.pro.strip().replace("\n", "\n  "))
    return out


def obligation_source(info: LoopInfo, spec, name: str, inv: str, var: str) -> str:
    """Programa C (sem laços) com a obrigação `name`; inv e var já em C (long long)."""
    L = _main_header(info, spec)
    if name == "INIT":
        L.append(f'  __ESBMC_assert(({inv}), "MAFEC_INV_INIT");')
    else:
        L += _havoc(info)
        L.append(f"  __ESBMC_assume(({inv}));")
        L.append(f"  __ESBMC_assume(({info.cond}));")
        if name == "STEP":
            L += _snapshots(info)
        else:
            L.append(f"  long long mafec_v0 = ({var});")
            L.append('  __ESBMC_assert(mafec_v0 >= 0, "MAFEC_INV_TERM");')
            L += _snapshots(info)
        L.append("  " + info.body)
        if info.step:
            L.append(f"  {info.step};")
        if name == "STEP":
            L.append(f'  __ESBMC_assert({_frame(info)}, "MAFEC_INV_FRAME");')
            L.append(f'  __ESBMC_assert(({inv}), "MAFEC_INV_STEP");')
        else:
            L.append(f'  __ESBMC_assert(({var}) < mafec_v0, "MAFEC_INV_TERM");')
    L += ["  return 0;", "}"]
    return _prelude() + "\n" + "\n".join(L) + "\n"


def summary_source(info: LoopInfo, inv: str) -> str:
    """A': a função com o laço trocada por havoc(W); assume(I && !cond). Sem laços."""
    ty = info.types()
    sig = ", ".join(f"{_norm(t)} {n}" for n, t in info.params)
    L = [f"{info.ret} {info.func}({sig}) {{"]
    L += [f"  {_norm(t)} {n}__in = {n};" for n, t in info.params]
    L.append("  " + info.pro.strip().replace("\n", "\n  "))
    L += _havoc(info)
    L.append(f"  __ESBMC_assume(({inv}));")
    L.append(f"  __ESBMC_assume(!({info.cond}));")
    L.append("  " + info.suffix.strip().replace("\n", "\n  "))
    L.append("}")
    return "\n".join(L) + "\n"


def _property(run: EsbmcRun) -> str:
    return run.violated_property or ""


def progress(msg: str) -> None:
    """Gancho de progresso (a CLI o substitui por uma escrita em stderr)."""


def _prove(cfg: Config, f: Path, k: int, name: str, tag: str) -> tuple[Status, EsbmcRun, str]:
    """Roda a obrigação nos DOIS solvers ao mesmo tempo (tempo de parede = o mais lento, não a soma).
    Devolve (status, execução decisiva, 'agree'|'disagree'|'unavailable'|'single'|'n/a')."""
    from concurrent.futures import ThreadPoolExecutor
    ocfg = replace(cfg, timeout_s=cfg.loop_obligation_timeout_s)
    has2 = bool(cfg.solver2) and cfg.solver2 != cfg.solver

    def run2():
        try:
            return run_esbmc(ocfg, f, cfg.flags_ub, k, f"loop_{name}", tag, cfg.solver2)
        except EsbmcConfigError:
            return None

    ex = ThreadPoolExecutor(max_workers=2)
    fut2 = ex.submit(run2) if has2 else None
    try:
        run = run_esbmc(ocfg, f, cfg.flags_ub, k, f"loop_{name}", tag)
        progress(f"    {name}: {cfg.solver} -> {run.status.value} ({run.elapsed_s:.0f}s)")
        if run.status is Status.SAT or fut2 is None:
            if fut2 is not None:
                fut2.cancel()
            return run.status, run, ("n/a" if run.status is Status.SAT else "unavailable")
        r2 = fut2.result()
        if r2 is not None:
            progress(f"    {name}: {cfg.solver2} -> {r2.status.value} ({r2.elapsed_s:.0f}s)")
        if run.status is Status.UNKNOWN:
            if r2 is not None and r2.status is not Status.UNKNOWN:
                r2.error = (r2.error + " " if r2.error else "") + f"(o primário esgotou o tempo; decidido por {cfg.solver2})"
                return r2.status, r2, "single"          # só um solver decidiu: no máximo classe B
            return run.status, run, "unavailable"
        if run.status is Status.UNSAT:
            if r2 is None:
                return run.status, run, "unavailable"
            sec = "agree" if r2.status is Status.UNSAT else "disagree" if r2.status is Status.SAT else "unavailable"
            return run.status, run, sec
        return run.status, run, "n/a"
    finally:
        ex.shutdown(wait=False)


def _validar(cfg: Config, f: Path) -> dict:
    """Validador interno (z3 sobre o IR) da obrigação escrita em `f`. {} se desligado. Nunca levanta."""
    if getattr(cfg, "inv_validador", "off") == "off":
        return {}
    try:
        v = invval.validar(f, python=cfg.inv_validador_python, timeout_s=cfg.inv_validador_timeout_s)
    except Exception as e:                       # defesa extra: o validador nunca derruba a prova
        v = {"veredito": "NAO_DECIDIDO", "motivo": f"erro no adaptador: {e}", "contra": {}, "tempo": 0.0}
    try:
        (f.parent / f"validador_{f.stem}.json").write_text(json.dumps(v, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    return v


def check_obligations(cfg: Config, pair: Pair, info: LoopInfo, inv: str, var: str, work: Path, k: int = 2) -> list[ObligationResult]:
    res: list[ObligationResult] = []
    for name in OBLIGATIONS:
        f = work / f"obl_{name}.c"
        f.write_text(obligation_source(info, pair.spec, name, inv, var), encoding="utf-8")
        val = _validar(cfg, f)
        if val and cfg.inv_validador == "ativo" and val["veredito"] == "INVALIDA":
            # só INVALIDA reprova; o contraexemplo (estado do laço) vai no texto, no formato da falha do ESBMC
            kind = "failed" if val["motivo"].startswith("assert:") else "ub"
            estado = invval.contra_texto(val["contra"])
            res.append(ObligationResult(name, kind, f"validador interno: {val['motivo']}"
                                        + (f"; estado que viola: {estado}" if estado else ""), val=val))
            break
        status, run, sec = _prove(cfg, f, k, name, pair.id)
        if status is Status.UNSAT:
            res.append(ObligationResult(name, "proved", run.error, sec, val=val))
        elif status is Status.SAT:
            prop = _property(run)
            kind = "failed" if "MAFEC_INV" in prop else "ub"
            res.append(ObligationResult(name, kind, prop or "violação", counterexample=run.counterexample, val=val))
            break                      # as seguintes dependem desta
        else:
            res.append(ObligationResult(name, "unknown", f"{run.error or run.status.value} ({run.elapsed_s:.0f}s)", val=val))
            break
    return res


# ---------------------------------------------------------------- verificação dinâmica (rede de segurança)

_DYN_TYPES = {"char": 8, "signed char": 8, "int8_t": 8, "unsigned char": 8, "uint8_t": 8, "short": 16,
              "int16_t": 16, "unsigned short": 16, "uint16_t": 16}


def dynamic_source(info: LoopInfo, spec, inv: str, var: str, samples: int = 400, cap: int = 2_000_000) -> str:
    L = ["#include <stdio.h>", "#include <stdlib.h>", "#include <stdint.h>",
         "static unsigned long long mafec_s = 88172645463325252ULL;",
         "static unsigned long long mafec_rnd(void) { mafec_s ^= mafec_s << 13; mafec_s ^= mafec_s >> 7; mafec_s ^= mafec_s << 17; return mafec_s; }",
         'static void mafec_fail(const char *w) { printf("MAFEC_DYN_FAIL %s\\n", w); exit(3); }',
         "static long long mafec_tot = 0;",
         "int main(void) {", "  long valid = 0; int mafec_trunc = 0;"]
    op, cl, enum = input_loops(info, spec, samples)
    L += op
    L.append("    valid++;")
    L.append("    {")
    L.append("      " + info.pro.strip().replace("\n", "\n      "))
    L.append(f'      if (!({inv})) mafec_fail("INIT");')
    L.append("      unsigned long long it = 0;")
    L.append("      for (;;) {")
    L.append(f"        if (!({info.cond})) break;")
    L.append(f"        long long v0 = ({var});")
    L.append('        if (v0 < 0) mafec_fail("TERM-nonneg");')
    L.append("        " + info.body)
    if info.step:
        L.append(f"        {info.step};")
    L.append(f'        if (!({inv})) mafec_fail("STEP");')
    L.append(f'        if (!(({var}) < v0)) mafec_fail("TERM-decrease");')
    L.append(f'        if (++it > {cap}ULL) mafec_fail("CAP");')
    if enum:
        L.append(f"        if (++mafec_tot > {ENUM_BUDGET}LL) {{ mafec_trunc = 1; goto mafec_done; }}")
    L.append("      }")
    L.append("    }")
    L += cl
    L.append("  mafec_done: ;")
    L.append('  printf("MAFEC_DYN_OK %ld EXH %d\\n", valid, ' + ("!mafec_trunc" if enum else "0") + ");")
    L += ["  return 0;", "}"]
    return "\n".join(L) + "\n"


def run_dynamic(cfg: Config, info: LoopInfo, spec, inv: str, var: str, work: Path) -> tuple[str, str]:
    """('ok'|'fail'|'inconclusive', detalhe). Roda no sandbox, com UBSan em modo trap."""
    cc = next((c for c in cfg.compilers if shutil.which(c)), None)
    if cc is None:
        return "inconclusive", "sem compilador"
    work.mkdir(parents=True, exist_ok=True)
    src, exe = work / "dyn.c", work / "dyn.bin"
    src.write_text(dynamic_source(info, spec, inv, var), encoding="utf-8")
    cp = subprocess.run(sandbox.wrap(cfg, [cc, "-O0", "-std=gnu17", "-w", "-fsanitize=undefined",
                                          "-fsanitize-undefined-trap-on-error", str(src), "-o", str(exe)], work),
                        capture_output=True, text=True, timeout=60, env={"PATH": "/usr/bin:/bin"})
    if cp.returncode != 0:
        return "fail", f"não compila: {cp.stderr.strip()[-160:]}"
    lim = cfg.loop_dynamic_timeout_s

    def limits():
        resource.setrlimit(resource.RLIMIT_CPU, (lim, lim))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))

    try:
        rp = subprocess.run(sandbox.wrap(cfg, [str(exe)], work), capture_output=True, text=True,
                            timeout=lim + 10, cwd=str(work), preexec_fn=limits)
    except subprocess.TimeoutExpired:
        return "inconclusive", "tempo esgotado"
    out = rp.stdout.strip().splitlines()
    ok = next((l for l in out if l.startswith("MAFEC_DYN_OK")), None)
    if ok and rp.returncode == 0:
        parts = ok.split()
        n = int(parts[1])
        if len(parts) > 3 and parts[3] == "1" and n >= 1:
            return "ok", f"exaustivo: {n} execuções, domínio D inteiro"
        return ("ok", f"{n} execuções válidas") if n >= 30 else ("inconclusive", f"só {n} amostras no domínio")
    if rp.returncode in (-9, 137, -24, 152):
        return "inconclusive", "limite de CPU"
    fail = next((l for l in out if l.startswith("MAFEC_DYN_FAIL")), None)
    return "fail", fail or f"código {rp.returncode} (UB ou falha na execução nativa)"


# ---------------------------------------------------------------- orquestração

@dataclass
class LoopProofResult:
    result: CheckResult
    proposals: list[dict] = field(default_factory=list)


def _side_with_loop(pair: Pair, cfg: Config, work: Path) -> tuple[str, LoopInfo]:
    errs = {}
    found = {}
    for tag, path in (("A", pair.a_path), ("B", pair.b_path)):
        try:
            found[tag] = decompose(path.read_text(encoding="utf-8"), pair.spec, cfg, work / f"decomp_{tag}")
        except LoopUnsupported as e:
            errs[tag] = str(e)
    if len(found) == 1:
        tag = next(iter(found))
        return tag, found[tag]
    if len(found) == 2:
        raise LoopUnsupported("laço nos dois programas: exige invariante relacional (fora do escopo desta etapa)")
    raise LoopUnsupported("; ".join(f"{t}: {e}" for t, e in errs.items()))


def _synth_pair(pair: Pair, side: str, a_prime: str, work: Path, tag: str) -> Pair:
    d = work / f"synth_{tag}"
    d.mkdir(parents=True, exist_ok=True)
    (d / "a.c").write_text(pair.a_path.read_text(encoding="utf-8"), encoding="utf-8")
    (d / "b.c").write_text(pair.b_path.read_text(encoding="utf-8"), encoding="utf-8")
    target = d / ("a.c" if side == "A" else "b.c")
    target.write_text(a_prime, encoding="utf-8")
    (d / "meta.json").write_text((pair.dir / "meta.json").read_text(encoding="utf-8"), encoding="utf-8")
    return replace(pair, id=f"{pair.id}__loop_{tag}", dir=d, a_path=d / "a.c", b_path=d / "b.c")


def loop_audit(pair: Pair, cfg: Config, clients: list[LLMClient], unwind: int | None = None) -> LoopProofResult:
    """Auditor completo + prova de laço. Só tenta o laço se o auditor comum não decidiu."""
    if cfg.loop_skip_base:      # diagnóstico: força o caminho da invariante mesmo se o auditor comum decidiria
        base = CheckResult(Verdict.NOT_PROVEN, "auditor comum dispensado (diagnóstico do laço)",
                           unwind or cfg.unwind, list(pair.spec.domain))
    else:
        base = audit_pair(pair, replace(cfg, timeout_s=min(cfg.timeout_s, cfg.loop_base_timeout_s)), unwind)
    log: list[dict] = []
    if base.verdict not in (Verdict.NOT_PROVEN, Verdict.INCONCLUSIVE) or "V-C1" in base.reason:
        return LoopProofResult(base, log)
    work = Path(cfg.work_dir) / pair.id / "loopproof"
    work.mkdir(parents=True, exist_ok=True)
    try:
        side, info = _side_with_loop(pair, cfg, work)
    except LoopUnsupported as e:
        base.checks.append({"check": "laço", "result": "não suportado", "detail": str(e)})
        return LoopProofResult(base, log)
    other = (pair.b_path if side == "A" else pair.a_path).read_text(encoding="utf-8")
    feedback: list[str] = []
    best = base
    tried: set[tuple[str, str]] = set()
    history: list[str] = []                 # motivos reais das falhas (vão para o relatório)
    import time as _t
    t_start = _t.monotonic()
    mode = cfg.invariant_mode
    proposers = list(clients)
    if mode in ("mined", "hybrid"):          # gerador sem LLM entra pelo mesmo canal das propostas
        mined = MinedClient(cfg, info, pair.spec, work / "mined")
        proposers = [mined] if mode == "mined" else [mined] + proposers
    n_iter = 1 if mode == "mined" else cfg.max_iterations
    for it in range(n_iter):
        new_feedback: list[str] = []
        for cl in proposers:
            if _t.monotonic() - t_start > cfg.loop_budget_s:
                history.append(f"orçamento de tempo do laço esgotado ({cfg.loop_budget_s}s)")
                break
            tag = f"{it}_{cl.provider}"
            entry = {"iter": it, "provider": cl.provider, "model": cl.model}
            log.append(entry)
            progress(f"  [{pair.id}] iteração {it}: pedindo invariante a {cl.provider}...")
            t_llm = _t.monotonic()
            try:
                r = cl.complete(SYSTEM, build_prompt(info, side, other, list(pair.spec.domain), feedback))
                entry["llm_s"] = round(_t.monotonic() - t_llm, 1)
                progress(f"  [{pair.id}] {cl.provider} respondeu em {entry['llm_s']}s")
                prop = parse_proposal(r.text, info, cl.provider, cl.model)
            except (LLMError, ProposalError) as e:
                entry["erro"] = str(e)
                progress(f"  [{pair.id}] {cl.provider}: {str(e)[:150]}")
                new_feedback.append(f"{cl.provider}: resposta inválida ({e})")
                history.append(new_feedback[-1])
                continue
            entry.update(invariant=prop.invariant, variant=prop.variant)
            if (prop.invariant, prop.variant) in tried:
                entry["repetida"] = True
                new_feedback.append(f"{cl.provider}: proposta repetida (invariante `{prop.invariant}`): proponha outra")
                continue
            tried.add((prop.invariant, prop.variant))
            names = allowed_names(info)
            wk = work / tag
            wk.mkdir(parents=True, exist_ok=True)
            gate_note = ""
            if cfg.invariant_gate:
                # portão pré-ESBMC: execução nativa refuta conjuntos da invariante e variantes que não decrescem
                g = gate_proposal(cfg, info, pair.spec, prop.invariant, prop.variant, wk / "gate")
                entry["portao"] = {"status": g.status, "detalhe": g.detail,
                                   "refutados": [c for c, _ in g.dropped]}
                if g.dropped:
                    gate_note = "; conjuntos refutados por execução nativa: " + " | ".join(
                        f"`{c}` falsa em {st}" for c, st in g.dropped[:3])
                if g.status == "rejected":
                    msg = f"{cl.provider}: portão dinâmico rejeitou a proposta ({g.detail}){gate_note}"
                    progress(f"  [{pair.id}] {msg[:200]}")
                    new_feedback.append(msg)
                    history.append(msg)
                    continue
                if g.status == "ok" and g.dropped:
                    prop = replace(prop, invariant=g.invariant)     # só enfraquece I; o ESBMC decide
                    entry["invariant_filtrada"] = prop.invariant
            inv_c, var_c = to_c(validate_expr(prop.invariant, names)), to_c(validate_expr(prop.variant, names))
            progress(f"  [{pair.id}] {cl.provider}: I = {prop.invariant} | V = {prop.variant}")
            t_obl = _t.monotonic()
            obl = check_obligations(cfg, pair, info, inv_c, var_c, wk)
            entry["obrigacoes_s"] = round(_t.monotonic() - t_obl, 1)
            entry["obrigacoes"] = [(o.name, o.status, o.detail) for o in obl]
            if any(o.val for o in obl):          # (obrigação, veredito do validador, motivo, status do ESBMC)
                entry["validador_inv"] = [(o.name, o.val.get("veredito"), o.val.get("motivo"), o.status)
                                           for o in obl if o.val]
            bad = [o for o in obl if o.status != "proved"]
            if bad or len(obl) < len(OBLIGATIONS):
                o = bad[0]
                msg = f"{cl.provider}: obrigação {o.name} {o.status} ({o.detail}) com invariante `{prop.invariant}`, variante `{prop.variant}`{gate_note}"
                if o.counterexample:
                    msg += f"; entradas {({k[len(IN_PREFIX):]: v for k, v in o.counterexample.items()})}"
                new_feedback.append(msg)
                history.append(msg)
                continue
            dyn, dyn_msg = run_dynamic(cfg, info, pair.spec, inv_c, var_c, wk / "dyn")
            entry["dinamica"] = (dyn, dyn_msg)
            seconds = {o.second for o in obl}
            loop_second = "disagree" if "disagree" in seconds else "unavailable" if seconds & {"unavailable", "single"} else "agree"
            synth = _synth_pair(pair, side, summary_source(info, inv_c), work, tag)
            extra = {"loop_proof": True, "loop_dynamic": dyn, "loop_second": loop_second}
            res = audit_pair(synth, cfg, unwind, orig=pair, c1=False, extra=extra)
            res.checks[:0] = [{"check": f"laço ({cl.provider})", "result": "obrigações provadas",
                               "detail": f"I: {prop.invariant} | V: {prop.variant} | dinâmica: {dyn} ({dyn_msg}){gate_note}"}]
            entry["resultado"] = f"{res.verdict.value} {res.confidence.value if res.confidence else '-'}"
            if res.verdict not in (Verdict.NOT_PROVEN, Verdict.INCONCLUSIVE):
                return LoopProofResult(replace(res, reason=f"[invariante de {cl.provider}] {res.reason}"), log)
            new_feedback.append(f"{cl.provider}: obrigações ok, mas o programa resumido não bate com a outra função: {res.reason[:200]}")
            history.append(new_feedback[-1])
            best = res
        feedback = new_feedback or feedback
    detail = " | ".join(dict.fromkeys(history or feedback))[:700]
    best.checks.append({"check": "laço", "result": "sem prova", "detail": detail})
    return LoopProofResult(replace(best, reason=f"laço sem prova: {detail}"), log)
