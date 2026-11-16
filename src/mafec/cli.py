from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer

from mafec.config import ROOT, load_config

app = typer.Typer(help="MAFEC - Multi-Agent Formal Equivalence Checking")


def _ensure_flags(cfg) -> None:
    """Aborta com mensagem clara se o ESBMC ou o replay falharem (nunca mascara como not_proven)."""
    from mafec.solvers.preflight import preflight
    bad = [(n, m) for n, ok, m in preflight(cfg) if not ok]
    if bad:
        for n, m in bad:
            typer.echo(f"PRÉ-CHECAGEM FALHOU [{n}]: {m}", err=True)
        typer.echo("Ajuste configs/mafec.toml (veja scripts/probe_esbmc_flags.sh).", err=True)
        raise typer.Exit(2)


def _run(pair, cfg, unwind, replay):
    from mafec.auditor.c2_execution import apply_c2
    from mafec.baselines.a8_esbmc import check_pair
    res = check_pair(pair, cfg, unwind)
    return apply_c2(pair, cfg, res) if replay else res


@app.callback()
def main() -> None:
    """MAFEC."""


@app.command()
def version() -> None:
    from mafec import __version__
    typer.echo(__version__)


@app.command()
def preflight() -> None:
    """Confere se o ESBMC aceita as flags e se o replay (gcc + UBSan) funciona."""
    from mafec.solvers.preflight import preflight as run
    cfg = load_config()
    ok_all = True
    for name, ok, msg in run(cfg):
        typer.echo(f"{'OK    ' if ok else 'FALHOU'} {name} {msg}")
        ok_all &= ok
    raise typer.Exit(0 if ok_all else 2)


@app.command()
def check(pair_dir: Path = typer.Argument(..., help="pasta com a.c, b.c e meta.json"),
          unwind: Optional[int] = typer.Option(None, help="limite de desenrolamento k"),
          replay: bool = typer.Option(True, "--replay/--no-replay",
                                      help="reproduz o contraexemplo em execução concreta (C2)")) -> None:
    """Verifica um par: A8 (ESBMC sobre o miter) e, por padrão, C2 (replay)."""
    from mafec.pairs import load_pair
    cfg = load_config()
    _ensure_flags(cfg)
    pair = load_pair(pair_dir)
    res = _run(pair, cfg, unwind, replay)
    typer.echo(f"par:       {pair.id}")
    typer.echo(f"veredito:  {res.verdict.value}" + (f"  (classe {res.confidence.value})" if res.confidence else ""))
    typer.echo(f"motivo:    {res.reason}")
    typer.echo(f"k:         {res.unwind}")
    typer.echo(f"domínio:   {res.domain or 'completo'}")
    if res.counterexample:
        typer.echo(f"contraexemplo: {res.counterexample}")
    if res.replay:
        typer.echo(f"replay:    {res.replay.outcome.value} | {res.replay.detail}")
    for r in res.runs:
        typer.echo(f"  [{r.query}] {r.status.value} em {r.elapsed_s:.1f}s  log: {r.log_path}")


@app.command()
def bench(root: Path = typer.Argument(ROOT / "benchmarks" / "pairs"),
          unwind: Optional[int] = typer.Option(None, help="força k para todos os pares"),
          replay: bool = typer.Option(True, "--replay/--no-replay")) -> None:
    """Roda A8 (+ C2) em todos os pares e compara com o esperado."""
    from mafec.pairs import list_pairs
    cfg = load_config()
    _ensure_flags(cfg)
    ok = total = 0
    typer.echo(f"{'par':<10}{'esperado':<16}{'obtido':<16}{'classe':<8}{'ok':<5}{'tempo':>7}  motivo")
    for p in list_pairs(root):
        res = _run(p, cfg, unwind, replay)
        t = sum(r.elapsed_s for r in res.runs)
        good = p.expected is not None and res.verdict.value == p.expected
        total += p.expected is not None
        ok += good
        cl = res.confidence.value if res.confidence else "-"
        typer.echo(f"{p.id:<10}{str(p.expected):<16}{res.verdict.value:<16}{cl:<8}"
                   f"{'sim' if good else 'NÃO':<5}{t:>6.1f}s  {res.reason[:60]}")
    typer.echo(f"\n{ok}/{total} conforme o esperado")
