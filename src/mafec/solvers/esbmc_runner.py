"""Execução do ESBMC e interpretação da saída.

A saída bruta de cada execução é sempre gravada em var/logs/ para auditoria.
O formato do contraexemplo é interpretado de forma tolerante: o veredito
SAT/UNSAT depende apenas das linhas VERIFICATION ...; os valores de entrada
são um extra (best effort) e serão conferidos contra logs reais.
"""
from __future__ import annotations

import re
import subprocess
import time
from pathlib import Path

from mafec.config import Config
from mafec.encoder.miter import IN_PREFIX
from mafec.replay import sandbox
from mafec.types import EsbmcRun, Status

class EsbmcConfigError(RuntimeError):
    """Linha de comando rejeitada pelo ESBMC (flag inexistente etc.)."""


_CE_ASSIGN = re.compile(rf"^\s*({IN_PREFIX}\w+)\s*=\s*(-?\d+)", re.M)


def _violated_property(text: str) -> str | None:
    i = text.find("Violated property:")
    if i < 0:
        return None
    lines: list[str] = []
    for ln in text[i + len("Violated property:"):].splitlines():
        if not ln.strip():
            if lines:
                break
            continue
        if ln.startswith("VERIFICATION"):
            break
        lines.append(ln.strip())
    return " | ".join(lines) or None


def parse_output(text: str) -> tuple[Status, str | None, bool, dict[str, int], str]:
    """Retorna (status, propriedade violada, limite insuficiente, contraexemplo, erro)."""
    if "VERIFICATION SUCCESSFUL" in text:
        return Status.UNSAT, None, False, {}, ""
    if "VERIFICATION FAILED" in text:
        prop = _violated_property(text)
        if prop and "unwinding assertion" in prop.lower():
            return Status.UNKNOWN, prop, True, {}, "limite de desenrolamento insuficiente"
        ce_text = text.split("[Counterexample]", 1)[1] if "[Counterexample]" in text else text
        ce = {m.group(1): int(m.group(2)) for m in _CE_ASSIGN.finditer(ce_text)}
        return Status.SAT, prop, False, ce, ""
    if "VERIFICATION UNKNOWN" in text or "Timed out" in text:
        return Status.UNKNOWN, None, False, {}, "solver sem resposta (timeout ou desconhecido)"
    err = next((ln.strip() for ln in text.splitlines() if "ERROR" in ln), "")
    return Status.ERROR, None, False, {}, err or text.strip()[-300:]


def run_esbmc(cfg: Config, c_file: Path, flags: list[str], unwind: int,
              query: str, tag: str, solver: str | None = None) -> EsbmcRun:
    cfg.log_dir.mkdir(parents=True, exist_ok=True)
    cmd = [cfg.esbmc, str(c_file), "--unwind", str(unwind), f"--{solver or cfg.solver}",
           "--timeout", f"{cfg.timeout_s}s", *flags]
    sfx = f"@{solver}" if solver and solver != cfg.solver else ""
    log_path = cfg.log_dir / f"{tag}__{query}{sfx}.log"
    t0 = time.monotonic()
    try:
        run_cmd = (sandbox.wrap(cfg, cmd, c_file.parent, extra_ro=sandbox.esbmc_extra_ro(cfg))
                   if cfg.sandbox_esbmc else cmd)
        cp = subprocess.run(run_cmd, capture_output=True, text=True,
                            timeout=cfg.timeout_s + 30)
        text = f"$ {' '.join(cmd)}\n{cp.stdout}\n{cp.stderr}"
        rc = cp.returncode
    except subprocess.TimeoutExpired:
        log_path.write_text(f"$ {' '.join(cmd)}\nTIMEOUT externo\n", encoding="utf-8")
        return EsbmcRun(query, Status.UNKNOWN, cmd, -1, time.monotonic() - t0,
                        error="timeout externo", log_path=str(log_path))
    except FileNotFoundError:
        return EsbmcRun(query, Status.ERROR, cmd, -1, 0.0,
                        error=f"ESBMC não encontrado em {cfg.esbmc}")
    log_path.write_text(text, encoding="utf-8")
    if "Invalid command line" in text:
        raise EsbmcConfigError(next((l.strip() for l in text.splitlines() if "Invalid command line" in l), text[-200:]))
    status, prop, bound, ce, err = parse_output(text)
    return EsbmcRun(query, status, cmd, rc, time.monotonic() - t0, prop, bound, ce,
                    str(log_path), err)
