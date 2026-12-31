from __future__ import annotations
import shutil, tomllib
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


@dataclass
class Config:
    esbmc: str = "/usr/local/bin/esbmc"
    solver: str = "z3"
    solver2: str = "bitwuzla"
    timeout_s: int = 60
    unwind: int = 8
    flags_equiv: list[str] = field(default_factory=lambda: ["--no-bounds-check", "--no-pointer-check", "--no-div-by-zero-check"])
    flags_ub: list[str] = field(default_factory=lambda: ["--overflow-check", "--ub-shift-check"])
    compilers: list[str] = field(default_factory=lambda: ["clang", "gcc"])
    replay_timeout_s: int = 5
    replay_memory_mb: int = 512
    truth_timeout_s: int = 900
    truth_max_scan: int = 2**33
    # política do auditor (configs/policy.toml)
    require_second_solver_for_a: bool = True
    vacuity_checks: bool = True
    max_exclusion_regions: int = 4
    max_region_scan: int = 1 << 24
    max_iterations: int = 3
    c1_enabled: bool = True
    c1_allowed_includes: list[str] = field(default_factory=lambda: ["stdint.h", "limits.h", "stdbool.h"])
    c1_allowed_calls: list[str] = field(default_factory=list)
    # sandbox e perfis de sanitizers (Etapa 4b). Padrão da biblioteca = off; o toml liga o bwrap.
    sandbox_mode: str = "off"
    sandbox_esbmc: bool = False
    profiles: list[str] = field(default_factory=lambda: ["ubsan"])
    # LLM (Etapa 5)
    llm_providers: list[str] = field(default_factory=lambda: ["gemini", "claude"])
    llm_models: dict[str, str] = field(default_factory=lambda: {"gemini": "gemini-2.5-pro", "claude": "claude-sonnet-5-5", "openai": "gpt-6-luna"})
    llm_key_env: dict[str, str] = field(default_factory=lambda: {"gemini": "GEMINI_API_KEY", "claude": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"})
    llm_timeout_s: int = 120                # fallback para provedores sem valor próprio
    llm_timeouts: dict[str, int] = field(default_factory=lambda: {"gemini": 120, "claude": 45, "openai": 120})
    loop_dynamic_timeout_s: int = 30
    loop_budget_s: int = 300
    loop_base_timeout_s: int = 10          # auditor comum no laço original (só tenta; k pequeno raramente fecha)
    loop_obligation_timeout_s: int = 120   # cada obrigação INIT/STEP/TERM (aritmética não linear é pesada)
    invariant_mode: str = "llm"            # llm | mined (sem LLM, por traços) | hybrid (mined + LLM)
    loop_skip_base: bool = False           # diagnóstico: não tenta o auditor comum antes da prova de laço
    invariant_gate: bool = True            # portão dinâmico (execução nativa) antes das obrigações do ESBMC
    inv_validador: str = "off"             # off | sombra | ativo: validador interno (z3 sobre o IR) de INIT/STEP/TERM
    inv_validador_python: str = ""         # vazio: $MAFEC_VALIDADOR_PY, senão o .venv do repositório
    inv_validador_timeout_s: int = 20      # por obrigação; estourar o tempo = NAO_DECIDIDO (nunca veta)
    work_dir: Path = ROOT / "var" / "tmp"
    log_dir: Path = ROOT / "var" / "logs"
    llm_dir: Path = ROOT / "var" / "llm"


def load_config(path: Path | None = None) -> Config:
    path = path or ROOT / "configs" / "mafec.toml"
    cfg = Config()
    if path.exists():
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        cfg.esbmc = data.get("paths", {}).get("esbmc", cfg.esbmc)
        s = data.get("solver", {})
        cfg.solver = s.get("primary", cfg.solver)
        cfg.solver2 = s.get("secondary", cfg.solver2)
        cfg.timeout_s = int(s.get("timeout_s", cfg.timeout_s))
        cfg.unwind = int(s.get("unwind", cfg.unwind))
        fl = data.get("esbmc", {}).get("flags", {})
        cfg.flags_equiv = list(fl.get("equiv", cfg.flags_equiv))
        cfg.flags_ub = list(fl.get("ub", cfg.flags_ub))
        tr = data.get("truth", {})
        cfg.truth_timeout_s = int(tr.get("timeout_s", cfg.truth_timeout_s))
        cfg.truth_max_scan = int(tr.get("max_scan", cfg.truth_max_scan))
        rp = data.get("replay", {})
        cfg.compilers = list(rp.get("compilers", cfg.compilers))
        cfg.replay_timeout_s = int(rp.get("timeout_s", cfg.replay_timeout_s))
        cfg.replay_memory_mb = int(rp.get("memory_mb", cfg.replay_memory_mb))
        cfg.profiles = list(rp.get("profiles", cfg.profiles))
        sb = data.get("sandbox", {})
        cfg.sandbox_mode = str(sb.get("mode", cfg.sandbox_mode))
        cfg.sandbox_esbmc = bool(sb.get("esbmc", cfg.sandbox_esbmc))
    ll = data.get("llm", {}) if path.exists() else {}
    if ll:
        cfg.llm_providers = list(ll.get("providers", cfg.llm_providers))
        cfg.llm_timeout_s = int(ll.get("timeout_s", cfg.llm_timeout_s))
        cfg.loop_dynamic_timeout_s = int(ll.get("dynamic_timeout_s", cfg.loop_dynamic_timeout_s))
        for name in ("gemini", "claude", "openai"):
            sec = ll.get(name, {})
            cfg.llm_models[name] = sec.get("model", cfg.llm_models[name])
            cfg.llm_key_env[name] = sec.get("key_env", cfg.llm_key_env[name])
            if "timeout_s" in sec:
                cfg.llm_timeouts[name] = int(sec["timeout_s"])
    lp = data.get("loop", {}) if path.exists() else {}
    cfg.loop_budget_s = int(lp.get("budget_s", cfg.loop_budget_s))
    cfg.loop_base_timeout_s = int(lp.get("base_timeout_s", cfg.loop_base_timeout_s))
    cfg.loop_obligation_timeout_s = int(lp.get("obligation_timeout_s", cfg.loop_obligation_timeout_s))
    cfg.invariant_mode = str(lp.get("invariant_mode", cfg.invariant_mode))
    cfg.invariant_gate = bool(lp.get("gate", cfg.invariant_gate))
    cfg.inv_validador = str(lp.get("inv_validador", cfg.inv_validador))
    cfg.inv_validador_python = str(lp.get("inv_validador_python", cfg.inv_validador_python))
    cfg.inv_validador_timeout_s = int(lp.get("inv_validador_timeout_s", cfg.inv_validador_timeout_s))
    if cfg.inv_validador not in ("off", "sombra", "ativo"):
        raise ValueError(f"loop.inv_validador inválido: {cfg.inv_validador}")
    if cfg.invariant_mode not in ("llm", "mined", "hybrid"):
        raise ValueError(f"loop.invariant_mode inválido: {cfg.invariant_mode}")
    ppath = path.parent / "policy.toml"
    if ppath.exists():
        pol = tomllib.loads(ppath.read_text(encoding="utf-8")).get("policy", {})
        cfg.require_second_solver_for_a = bool(pol.get("require_second_solver_for_a", cfg.require_second_solver_for_a))
        cfg.vacuity_checks = bool(pol.get("vacuity_checks", cfg.vacuity_checks))
        cfg.max_exclusion_regions = int(pol.get("max_exclusion_regions", cfg.max_exclusion_regions))
        cfg.max_region_scan = int(pol.get("max_region_scan", cfg.max_region_scan))
        cfg.max_iterations = int(pol.get("max_iterations", cfg.max_iterations))
        cfg.c1_enabled = bool(pol.get("c1", cfg.c1_enabled))
        cfg.c1_allowed_includes = list(pol.get("c1_allowed_includes", cfg.c1_allowed_includes))
        cfg.c1_allowed_calls = list(pol.get("c1_allowed_calls", cfg.c1_allowed_calls))
    if not Path(cfg.esbmc).exists():
        cfg.esbmc = shutil.which("esbmc") or cfg.esbmc
    return cfg
