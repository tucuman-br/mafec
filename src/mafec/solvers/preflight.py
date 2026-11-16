"""Pré-checagem: confirma que o ESBMC instalado aceita as flags da configuração."""
from __future__ import annotations

from pathlib import Path

from mafec.config import Config
from mafec.replay import sandbox
from mafec.replay.runner import selfcheck
from mafec.solvers.esbmc_runner import EsbmcConfigError, run_esbmc
from mafec.types import Status


def preflight(cfg: Config) -> list[tuple[str, bool, str]]:
    work = Path(cfg.work_dir) / "preflight"
    work.mkdir(parents=True, exist_ok=True)
    src = work / "trivial.c"
    src.write_text("int main(void) { return 0; }\n", encoding="utf-8")
    out: list[tuple[str, bool, str]] = []
    for name, flags in (("equiv", cfg.flags_equiv), ("ub", cfg.flags_ub)):
        try:
            run = run_esbmc(cfg, src, flags, 2, f"preflight_{name}", "preflight")
        except EsbmcConfigError as e:
            out.append((name, False, str(e)))
            continue
        ok = run.status is Status.UNSAT
        out.append((name, ok, "" if ok else (run.error or run.status.value)))
    if cfg.solver2 and cfg.solver2 != cfg.solver:
        try:
            run = run_esbmc(cfg, src, cfg.flags_equiv, 2, "preflight_solver2", "preflight", cfg.solver2)
            ok2 = run.status is Status.UNSAT
            out.append((f"solver2({cfg.solver2})", ok2,
                        "" if ok2 else f"indisponível: {run.error or run.status.value}. "
                        "Sem ele o auditor entrega no máximo classe B nos equivalentes"))
        except EsbmcConfigError as e:
            out.append((f"solver2({cfg.solver2})", False, f"flag rejeitada: {e}"))
    out.extend(sandbox.selfcheck(cfg))
    if cfg.sandbox_esbmc and sandbox.enabled(cfg):
        try:
            run = run_esbmc(cfg, src, cfg.flags_equiv, 2, "preflight_sandbox", "preflight")
            out.append(("esbmc no sandbox", run.status is Status.UNSAT, run.error or run.status.value))
        except EsbmcConfigError as e:
            out.append(("esbmc no sandbox", False, str(e)))
    ok, msg = selfcheck(cfg)
    out.append(("replay", ok, msg))
    return out
