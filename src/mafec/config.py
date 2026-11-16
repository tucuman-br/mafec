"""Configuração do MAFEC (lê configs/mafec.toml)."""
from __future__ import annotations

import shutil
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # raiz do projeto (src/mafec/config.py)


@dataclass
class Config:
    esbmc: str = "/usr/local/bin/esbmc"
    solver: str = "z3"
    timeout_s: int = 60
    unwind: int = 8
    flags_equiv: list[str] = field(default_factory=lambda: [
        "--no-bounds-check", "--no-pointer-check", "--no-div-by-zero-check"])
    flags_ub: list[str] = field(default_factory=lambda: ["--overflow-check", "--ub-shift-check"])
    compilers: list[str] = field(default_factory=lambda: ["clang", "gcc"])
    replay_timeout_s: int = 5
    replay_memory_mb: int = 512
    work_dir: Path = ROOT / "var" / "tmp"
    log_dir: Path = ROOT / "var" / "logs"


def load_config(path: Path | None = None) -> Config:
    path = path or ROOT / "configs" / "mafec.toml"
    cfg = Config()
    if path.exists():
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        cfg.esbmc = data.get("paths", {}).get("esbmc", cfg.esbmc)
        s = data.get("solver", {})
        cfg.solver = s.get("primary", cfg.solver)
        cfg.timeout_s = int(s.get("timeout_s", cfg.timeout_s))
        cfg.unwind = int(s.get("unwind", cfg.unwind))
        fl = data.get("esbmc", {}).get("flags", {})
        cfg.flags_equiv = list(fl.get("equiv", cfg.flags_equiv))
        cfg.flags_ub = list(fl.get("ub", cfg.flags_ub))
        rp = data.get("replay", {})
        cfg.compilers = list(rp.get("compilers", cfg.compilers))
        cfg.replay_timeout_s = int(rp.get("timeout_s", cfg.replay_timeout_s))
        cfg.replay_memory_mb = int(rp.get("memory_mb", cfg.replay_memory_mb))
    if not Path(cfg.esbmc).exists():
        cfg.esbmc = shutil.which("esbmc") or cfg.esbmc
    return cfg
