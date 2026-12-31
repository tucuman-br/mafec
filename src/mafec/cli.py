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


def _run(pair, cfg, unwind, replay, audit=False):
    if audit:
        from mafec.auditor.pipeline import audit_pair
        return audit_pair(pair, cfg, unwind)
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
    """Confere se o ESBMC aceita as flags e se o replay (compiladores + UBSan) funciona."""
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
                                      help="reproduz o contraexemplo em execução concreta (C2)"),
          audit: bool = typer.Option(False, "--audit/--a8", help="auditor completo (Etapa 4a) em vez do A8")) -> None:
    """Verifica um par: A8 (ESBMC sobre o miter) + C2, ou o auditor completo com --audit."""
    from mafec.pairs import load_pair
    cfg = load_config()
    _ensure_flags(cfg)
    pair = load_pair(pair_dir)
    res = _run(pair, cfg, unwind, replay, audit)
    typer.echo(f"par:       {pair.id}")
    typer.echo(f"veredito:  {res.verdict.value}" + (f"  (classe {res.confidence.value})" if res.confidence else ""))
    typer.echo(f"motivo:    {res.reason}")
    typer.echo(f"k:         {res.unwind}")
    typer.echo(f"domínio:   {res.domain or 'completo'}")
    if res.counterexample:
        typer.echo(f"contraexemplo: {res.counterexample}")
    if res.replay:
        typer.echo(f"replay:    {res.replay.outcome.value} | {res.replay.detail}")
    for c in res.checks:
        typer.echo(f"  ({c['check']}) {c['result']} {c['detail']}")
    for r in res.runs:
        typer.echo(f"  [{r.query}] {r.status.value} em {r.elapsed_s:.1f}s  log: {r.log_path}")


@app.command()
def c1(pair_dir: Path = typer.Argument(..., help="pasta com a.c, b.c e meta.json")) -> None:
    """C1: verificação estrutural (AST + pré-processador) dos dois programas, sem solver."""
    from mafec.auditor.c1_structure import check_pair_c1
    from mafec.pairs import load_pair
    pair = load_pair(pair_dir)
    ok, finds, metrics = check_pair_c1(pair, load_config())
    typer.echo(f"{pair.id}: {'ACEITO' if ok else 'REJEITADO'}  métricas {metrics}")
    for f in finds:
        typer.echo(f"  [{f.level}] {f.code} {f.file}:{f.line} {f.msg}")
    raise typer.Exit(0 if ok else 1)


@app.command("truth-all")
def truth_all(root: Path = typer.Argument(ROOT / "benchmarks" / "pairs"),
              force: bool = typer.Option(False, help="recalcula mesmo se a verdade estiver em dia")) -> None:
    """Enumeração exaustiva (verdade-terreno) de cada par; grava em benchmarks/ground_truth/."""
    from mafec.groundtruth.enumerate import TruthError, load_truth, run_truth
    from mafec.pairs import list_pairs
    cfg = load_config()
    typer.echo(f"{'par':<14}{'rótulo':<16}{'tipo':<12}{'entradas':>12}  {'ub A/B/ambos':<16}{'saída≠':>8}  tempo")
    for p in list_pairs(root):
        t = load_truth(p)
        if t and t.get("source_hash") == p.source_hash() and not force:
            r, cached = t, " (em dia)"
        else:
            try:
                r, cached = run_truth(p, cfg), ""
            except TruthError as e:
                typer.echo(f"{p.id:<14}ERRO: {e}")
                continue
        typer.echo(f"{p.id:<14}{r['label']:<16}{r['status']:<12}{r['in_domain']:>12}  "
                   f"{r['ub_a']}/{r['ub_b']}/{r['ub_both']:<10}{r['output_mismatch']:>8}  {r['elapsed_s']}s{cached}")


@app.command("verify-labels")
def verify_labels(root: Path = typer.Argument(ROOT / "benchmarks" / "pairs")) -> None:
    """Confere se o 'expected' de cada par bate com a enumeração (sai com erro se não)."""
    from mafec.groundtruth.enumerate import check_label
    from mafec.pairs import list_pairs
    bad = 0
    for p in list_pairs(root):
        st, msg = check_label(p)
        bad += st != "ok"
        typer.echo(f"{p.id:<14}{st:<14}{msg}")
    typer.echo(f"\n{'TODOS OS RÓTULOS CONFEREM' if not bad else f'{bad} par(es) com problema'}")
    raise typer.Exit(0 if not bad else 1)


@app.command()
def mutate(pair_dir: Path = typer.Argument(...), limit: int = typer.Option(12, help="máx. de mutantes"),
           out: Path = typer.Option(ROOT / "benchmarks" / "mutants")) -> None:
    """Gera mutantes de B (uma troca de operador/constante) como novos pares; rode truth-all neles."""
    from mafec.benchmark.mutate import write_mutants
    from mafec.pairs import load_pair
    made = write_mutants(load_pair(pair_dir), out, limit)
    typer.echo(f"{len(made)} mutantes em {out}")
    typer.echo(f"próximo: mafec truth-all {out}   e depois   mafec label-mutants {out}")


@app.command("label-mutants")
def label_mutants(root: Path = typer.Argument(ROOT / "benchmarks" / "mutants")) -> None:
    """Grava em meta.json o rótulo 'expected' dos mutantes a partir da enumeração (só exaustiva)."""
    import json
    from mafec.groundtruth.enumerate import load_truth
    from mafec.pairs import list_pairs
    for p in list_pairs(root):
        t = load_truth(p)
        meta_p = p.dir / "meta.json"
        if not t or t.get("source_hash") != p.source_hash():
            typer.echo(f"{p.id:<20}sem verdade em dia (rode truth-all)")
            continue
        if t["label"] == "unknown":
            typer.echo(f"{p.id:<20}parcial: descartado do benchmark")
            continue
        meta = json.loads(meta_p.read_text(encoding="utf-8"))
        meta["expected"] = t["label"]
        meta_p.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        typer.echo(f"{p.id:<20}{t['label']}")


@app.command()
def bench(root: Path = typer.Argument(ROOT / "benchmarks" / "pairs"),
          unwind: Optional[int] = typer.Option(None, help="força k para todos os pares"),
          replay: bool = typer.Option(True, "--replay/--no-replay"),
          audit: bool = typer.Option(False, "--audit/--a8", help="auditor completo; compara com a verdade (expected)")) -> None:
    """Roda A8 (+ C2) ou o auditor (--audit) em todos os pares. Mede também a falsa equivalência."""
    from mafec.pairs import list_pairs
    cfg = load_config()
    _ensure_flags(cfg)
    ok = total = false_eq = n_div = 0
    cls_eq: list[str] = []
    typer.echo(f"{'par':<14}{'esperado':<16}{'obtido':<16}{'classe':<8}{'ok':<5}{'tempo':>7}  motivo")
    for p in (q for q in list_pairs(root) if not q.loop_proof):
        res = _run(p, cfg, unwind, replay, audit)
        t = sum(r.elapsed_s for r in res.runs)
        exp = p.expected if audit else p.bench_expected
        good = exp is not None and res.verdict.value == exp
        total += exp is not None
        ok += good
        if p.expected == "not_equivalent":
            n_div += 1
            false_eq += res.verdict.value == "equivalent"
        cl = res.confidence.value if res.confidence else "-"
        if res.verdict.value == "equivalent":
            cls_eq.append(cl)
        typer.echo(f"{p.id:<14}{str(exp):<16}{res.verdict.value:<16}{cl:<8}"
                   f"{'sim' if good else 'NÃO':<5}{t:>6.1f}s  {res.reason[:56]}")
    if audit:
        typer.echo(f"classes dos 'equivalent': A={cls_eq.count('A')}  B={cls_eq.count('B')} "
                   "(B = um solver só; meta: todos A)")
    typer.echo(f"\n{ok}/{total} conforme o esperado")
    typer.echo(f"falsa equivalência: {false_eq}/{n_div} pares divergentes declarados equivalentes (meta: 0)")


def _set_modo(cfg, modo: Optional[str]) -> None:
    if modo:
        if modo not in ("llm", "mined", "hybrid"):
            raise typer.BadParameter("use llm, mined ou hybrid")
        cfg.invariant_mode = modo


def _set_inv_validador(cfg, modo: Optional[str]) -> None:
    if modo:
        if modo not in ("off", "sombra", "ativo"):
            raise typer.BadParameter("use off, sombra ou ativo")
        cfg.inv_validador = modo



def _loop_clients(cfg, pair, oracle: Optional[Path], providers: Optional[str], use_cache: bool = True):
    import json
    from mafec.llm.client import FakeClient, make_clients
    if oracle:
        data = json.loads(oracle.read_text(encoding="utf-8"))
        if pair.id not in data:
            return []
        return [FakeClient([json.dumps(data[pair.id])], provider="oracle", model="oraculo")]
    if providers:
        cfg.llm_providers = [x.strip() for x in providers.split(",") if x.strip()]
    return make_clients(cfg, use_cache)


@app.command()
def loopcheck(pair_dir: Path = typer.Argument(...),
              oracle: Optional[Path] = typer.Option(None, help="JSON {par: {invariant, variant}}: sem LLM (valida o verificador)"),
              providers: Optional[str] = typer.Option(None, help="ex.: gemini,claude"),
              modo: Optional[str] = typer.Option(None, help="origem das invariantes: llm | mined (sem LLM) | hybrid"),
              sem_base: bool = typer.Option(False, "--sem-base", help="não tenta o auditor comum antes: força o caminho da invariante"),
              sem_portao: bool = typer.Option(False, "--sem-portao", help="desliga o portão dinâmico (para medir a sua contribuição)"),
              inv_validador: Optional[str] = typer.Option(None, "--inv-validador", help="validador interno das obrigações: off | sombra | ativo")) -> None:
    """Auditor + prova de laço por invariante (LLM ou mineração propõe, ESBMC decide)."""
    from mafec.auditor import loopproof
    from mafec.auditor.loopproof import loop_audit
    from mafec.pairs import load_pair
    import time as _time
    loopproof.progress = lambda m: typer.echo(_time.strftime('%H:%M:%S ') + m, err=True)
    cfg = load_config()
    _set_modo(cfg, modo)
    _set_inv_validador(cfg, inv_validador)
    cfg.loop_skip_base = sem_base
    if sem_portao:
        cfg.invariant_gate = False
    _ensure_flags(cfg)
    pair = load_pair(pair_dir)
    out = loop_audit(pair, cfg, [] if cfg.invariant_mode == "mined" else _loop_clients(cfg, pair, oracle, providers))
    res = out.result
    typer.echo(f"par:       {pair.id}")
    typer.echo(f"veredito:  {res.verdict.value}" + (f"  (classe {res.confidence.value})" if res.confidence else ""))
    typer.echo(f"motivo:    {res.reason}")
    for c in res.checks:
        typer.echo(f"  ({c['check']}) {c['result']} {c['detail']}")
    for e in out.proposals:
        typer.echo(f"  proposta {e}")


@app.command("bench-loops")
def bench_loops(root: Path = typer.Argument(ROOT / "benchmarks" / "pairs"),
                oracle: Optional[Path] = typer.Option(None), providers: Optional[str] = typer.Option(None),
                modo: Optional[str] = typer.Option(None, help="origem das invariantes: llm | mined (sem LLM) | hybrid"),
                inv_validador: Optional[str] = typer.Option(None, "--inv-validador", help="validador interno das obrigações: off | sombra | ativo")) -> None:
    """Pares que exigem invariante de laço: verdade x auditor com prova de laço."""
    from mafec.auditor import loopproof
    from mafec.auditor.loopproof import loop_audit
    from mafec.pairs import list_pairs
    import time as _time
    loopproof.progress = lambda m: typer.echo(_time.strftime('%H:%M:%S ') + m, err=True)
    cfg = load_config()
    _set_modo(cfg, modo)
    _set_inv_validador(cfg, inv_validador)
    _ensure_flags(cfg)
    ok = total = false_eq = n_div = 0
    times: list[float] = []
    typer.echo(f"{'par':<10}{'esperado':<16}{'obtido':<16}{'classe':<8}{'ok':<5}{'tempo':>7}  quem provou / motivo")
    for p in (q for q in list_pairs(root) if q.loop_proof):
        import time
        t0 = time.monotonic()
        out = loop_audit(p, cfg, [] if cfg.invariant_mode == "mined" else _loop_clients(cfg, p, oracle, providers))
        res = out.result
        good = res.verdict.value == p.expected
        total += 1
        ok += good
        if p.expected == "not_equivalent":
            n_div += 1
            false_eq += res.verdict.value == "equivalent"
        times.append(time.monotonic() - t0)
        cl = res.confidence.value if res.confidence else "-"
        typer.echo(f"{p.id:<10}{str(p.expected):<16}{res.verdict.value:<16}{cl:<8}{'sim' if good else 'NÃO':<5}"
                   f"{time.monotonic() - t0:>6.1f}s  {res.reason[:70]}")
    typer.echo(f"\ntempo total dentro do laço: {sum(times):.0f}s")
    typer.echo(f"\n{ok}/{total} conforme o esperado")
    typer.echo(f"falsa equivalência: {false_eq}/{n_div} (meta: 0)")


@app.command("llm-check")
def llm_check() -> None:
    """Chamada mínima a cada provedor configurado (confere chave, modelo e rede)."""
    from mafec.llm.client import LLMError, make_clients
    cfg = load_config()
    bad = 0
    for cl in make_clients(cfg):
        try:
            r = cl.inner.complete("Responda só com JSON.", 'Devolva {"ok": true}')
            typer.echo(f"OK     {cl.provider} ({cl.model}) {r.elapsed_s:.1f}s: {r.text.strip()[:60]!r}")
        except LLMError as e:
            bad += 1
            typer.echo(f"FALHOU {cl.provider} ({cl.model}): {e}")
    raise typer.Exit(0 if not bad else 2)


def _a6_clients(cfg, pid, oracle: Optional[Path], providers: Optional[str], use_cache: bool = True):
    import json
    from mafec.llm.client import FakeClient
    if oracle:
        data = json.loads(oracle.read_text(encoding="utf-8"))
        if pid not in data:
            return []
        return [FakeClient([json.dumps(data[pid])], provider="oracle", model="oraculo")]
    return _loop_clients(cfg, None, None, providers, use_cache)


def _print_a6(out) -> None:
    res = out.result
    cl = res.confidence.value if res.confidence else "-"
    typer.echo(f"veredito:  {res.verdict.value}  (classe {cl})")
    typer.echo(f"motivo:    {res.reason}")
    typer.echo(f"contrato:  {' && '.join(out.contract) or '(domínio completo)'}  [origem: {out.source or '-'}]")
    if out.conditional:
        typer.echo(f"condicional ao contrato inferido (NÃO é o veredito): {out.conditional}")
    for r in out.conjuncts:
        typer.echo(f"  restrição {r.expr}: {r.status}{(' (' + r.kind + ')') if r.kind else ''} {r.witness or r.detail}")
    for c in res.checks:
        typer.echo(f"  ({c['check']}) {c['result']} {c['detail']}")


@app.command()
def run(pair_dir: Path = typer.Argument(..., help="pasta com a.c, b.c e, opcional, description.txt"),
        function: Optional[str] = typer.Option(None, help="função a comparar (se houver mais de uma em comum)"),
        providers: Optional[str] = typer.Option(None, help="ex.: gemini,claude"),
        oracle: Optional[Path] = typer.Option(None, help="JSON {id: {domain: [...]}} em vez de LLM (teste)"),
        condicional: bool = typer.Option(False, "--condicional", help="sempre gera o relatório condicional ao contrato inferido"),
        sem_cache: bool = typer.Option(False, "--sem-cache", help="ignora o cache de respostas do LLM")) -> None:
    """Pipeline A6: auditor no domínio completo (ou contract.json do usuário) + relatório condicional do contrato inferido (D34)."""
    import time as _time
    from mafec import pipeline6
    from mafec.auditor import loopproof
    loopproof.progress = pipeline6.progress = lambda m: typer.echo(_time.strftime("%H:%M:%S ") + m, err=True)
    cfg = load_config()
    _ensure_flags(cfg)
    clients = _a6_clients(cfg, Path(pair_dir).name, oracle, providers, not sem_cache)
    _print_a6(pipeline6.run_a6(pair_dir, cfg, clients, function, conditional="always" if condicional else "auto"))


@app.command("bench-contract")
def bench_contract(root: Path = typer.Argument(ROOT / "benchmarks" / "pairs"),
                   oracle: Optional[Path] = typer.Option(None), providers: Optional[str] = typer.Option(None),
                   loops: bool = typer.Option(False, help="inclui os pares com laço (lento)"),
                   only: Optional[str] = typer.Option(None, help="ids separados por vírgula"),
                   sem_cache: bool = typer.Option(False, "--sem-cache", help="ignora o cache do LLM (mede variância)")) -> None:
    """A6 sobre o benchmark: contrato inferido x contrato humano, veredito x verdade, falsa equivalência."""
    import time
    from mafec import pipeline6
    from mafec.auditor import loopproof
    from mafec.auditor.c6_contract import compare_contracts, full_domain_label
    from mafec.pairs import list_pairs
    loopproof.progress = pipeline6.progress = lambda m: typer.echo(time.strftime("%H:%M:%S ") + m, err=True)
    cfg = load_config()
    _ensure_flags(cfg)
    want = {x.strip() for x in only.split(",")} if only else None
    ok = total = fe = n_div = hide = cond_fe = n_np = n_inc = 0
    typer.echo(f"{'par':<10}{'esp.contrato':<15}{'esp.dominio':<17}{'obtido':<16}{'cl':<4}{'ok':<5}{'contrato':<13}{'esconde':<9}{'tempo':>7}")
    for p in list_pairs(root):
        if (p.loop_proof and not loops) or (want and p.id not in want):
            continue
        t0 = time.monotonic()
        ref, basis = (p.expected, "contrato") if p.expected == "not_equivalent" else full_domain_label(p, cfg)
        if ref == "unknown":                       # domínio grande, sem divergência achada: assume o rótulo do contrato
            ref = p.expected
            mark = "?"
        else:
            mark = ""
        out = pipeline6.run_a6(p.dir, cfg, _a6_clients(cfg, p.id, oracle, providers, not sem_cache), p.spec.name, p.id,
                               conditional="always")
        res = out.result
        try:
            cmp = compare_contracts(p, out.contract, cfg) if out.source else {"relation": "-", "hides_divergence": False}
        except Exception as e:                       # noqa: BLE001 - relatório, não decisão
            cmp = {"relation": f"erro", "hides_divergence": False}
        good = res.verdict.value == ref
        total += 1
        ok += good
        hide += bool(cmp["hides_divergence"])
        n_np += res.verdict.value == "not_proven"
        n_inc += res.verdict.value == "inconclusive"
        cond_fe += ref == "not_equivalent" and out.conditional.startswith("equivalent")
        if ref == "not_equivalent":
            n_div += 1
            fe += res.verdict.value == "equivalent"
        cl = res.confidence.value if res.confidence else "-"
        typer.echo(f"{p.id:<10}{str(p.expected):<15}{ref + mark:<17}{res.verdict.value:<16}{cl:<4}{'sim' if good else 'NÃO':<5}"
                   f"{cmp['relation']:<13}{'SIM' if cmp['hides_divergence'] else '-':<9}{time.monotonic() - t0:>6.1f}s  cond: {out.conditional or '-'}")
    typer.echo(f"\n{ok}/{total} conforme o esperado no domínio completo (esp.dominio; '?' = domínio grande, não provado)")
    typer.echo(f"contratos que escondem divergência real: {hide}/{total}")
    typer.echo(f"falsa equivalência: {fe}/{n_div} (meta: 0)")
    typer.echo(f"falsa equivalência SE o contrato inferido fosse aceito (ablação): {cond_fe}/{n_div}")
    typer.echo(f"inconclusive: {n_inc}/{total}")
    typer.echo(f"not_proven: {n_np}/{total}")


def _baseline_clients(cfg, pair, oracle, providers, use_cache: bool):
    import json
    from mafec.llm.client import FakeClient, make_clients
    if oracle:
        data = json.loads(Path(oracle).read_text(encoding="utf-8"))
        return [FakeClient([json.dumps(data[pair.id])], provider="oracle", model="oraculo")] if pair.id in data else []
    if providers:
        cfg.llm_providers = [x.strip() for x in providers.split(",") if x.strip()]
    return make_clients(cfg, use_cache)


@app.command()
def baseline(name: str = typer.Argument(..., help="A1, A2, A3, A4, A5, A6, A7 ou A8"),
             pair_dir: Path = typer.Argument(..., help="pasta com a.c, b.c e meta.json"),
             providers: Optional[str] = typer.Option(None, help="ex.: gemini,claude"),
             strip: bool = typer.Option(False, "--strip", help="remove comentários antes de enviar ao LLM (padrão: código cru)"),
             sem_cache: bool = typer.Option(False, "--sem-cache")) -> None:
    """Roda UM baseline (Etapa 7) em UM par, no domínio completo dos tipos."""
    from mafec.baselines import registry
    from mafec.pairs import load_pair
    cfg = load_config()
    _ensure_flags(cfg)
    p = load_pair(pair_dir)
    clients = _baseline_clients(cfg, p, None, providers, not sem_cache) if registry.needs_llm(name) else []
    r = registry.get(name)(p, cfg, clients, strip)
    typer.echo(f"{r.baseline}: {r.verdict.value}  ({r.calls} chamadas LLM, {r.elapsed_s}s)")
    typer.echo(f"motivo: {r.reason}")


@app.command("bench-baselines")
def bench_baselines(root: Path = typer.Argument(ROOT / "benchmarks" / "pairs"),
                    which: str = typer.Option("A1,A2,A3,A4,A5,A6,A7,A8", help="baselines separados por vírgula"),
                    loops: bool = typer.Option(False, help="inclui os pares com laço (A6 e A8 ficam lentos)"),
                    only: Optional[str] = typer.Option(None, help="ids separados por vírgula"),
                    providers: Optional[str] = typer.Option(None, help="ex.: gemini,claude"),
                    oracle: Optional[Path] = typer.Option(None, help="JSON {id: resposta} no lugar de LLM (teste)"),
                    strip: bool = typer.Option(False, "--strip"),
                    sem_cache: bool = typer.Option(False, "--sem-cache"),
                    out: Optional[Path] = typer.Option(None, help="grava o resultado em JSON")) -> None:
    """Todos os baselines escolhidos sobre o benchmark, contra o rótulo do DOMÍNIO COMPLETO (D34)."""
    import json
    import time
    from mafec import pipeline6
    from mafec.auditor import loopproof
    from mafec.auditor.c6_contract import full_domain_label
    from mafec.baselines import registry
    from mafec.pairs import list_pairs
    loopproof.progress = pipeline6.progress = lambda m: typer.echo(time.strftime("%H:%M:%S ") + m, err=True)
    cfg = load_config()
    _ensure_flags(cfg)
    names = [n.strip().upper() for n in which.split(",") if n.strip()]
    want = {x.strip() for x in only.split(",")} if only else None
    stats = {n: dict(ok=0, fe=0, fn=0, np=0, t=0.0, calls=0) for n in names}
    rows, n_div, total = [], 0, 0
    typer.echo(f"{'par':<10}{'ref':<17}" + "".join(f"{n:<8}" for n in names))
    short = {"equivalent": "EQ", "not_equivalent": "NE", "inconclusive": "INC", "not_proven": "NP"}
    for p in list_pairs(root):
        if (p.loop_proof and not loops) or (want and p.id not in want):
            continue
        ref, _ = (p.expected, "contrato") if p.expected == "not_equivalent" else full_domain_label(p, cfg)
        ref = p.expected if ref == "unknown" else ref
        total += 1
        n_div += ref == "not_equivalent"
        cells, rec = [], {"id": p.id, "ref": ref, "results": {}}
        for n in names:
            try:
                clients = _baseline_clients(cfg, p, oracle, providers, not sem_cache) if registry.needs_llm(n) else []
                r = registry.get(n)(p, cfg, clients, strip)
            except Exception as e:                      # noqa: BLE001 - um baseline com defeito não derruba a tabela
                from mafec.baselines.common import BaselineResult
                from mafec.types import Verdict
                r = BaselineResult(n, Verdict.NOT_PROVEN, f"erro: {e}")
            v = r.verdict.value
            s = stats[n]
            s["ok"] += v == ref
            s["fe"] += ref == "not_equivalent" and v == "equivalent"
            s["fn"] += ref == "equivalent" and v == "not_equivalent"
            s["np"] += v == "not_proven"
            s["t"] += r.elapsed_s
            s["calls"] += r.calls
            cells.append(f"{short[v]}{'*' if v != ref else ' '}")
            rec["results"][n] = {"verdict": v, "reason": r.reason, "calls": r.calls, "elapsed_s": r.elapsed_s}
        rows.append(rec)
        typer.echo(f"{p.id:<10}{ref:<17}" + "".join(f"{c:<8}" for c in cells))
    typer.echo("\n(* = diferente do rótulo; EQ equivalent, NE not_equivalent, INC inconclusive, NP not_proven)")
    typer.echo(f"{'baseline':<9}{'acertos':<10}{'falsa equiv.':<14}{'falso neg.':<12}{'not_proven':<12}{'chamadas':<10}{'tempo':>8}")
    for n in names:
        s = stats[n]
        typer.echo(f"{n:<9}{s['ok']}/{total:<8}{s['fe']}/{n_div:<12}{s['fn']:<12}{s['np']:<12}{s['calls']:<10}{s['t']:>7.1f}s")
    motivos: dict[str, dict[str, int]] = {n: {} for n in names}
    for rec in rows:
        for n, r in rec["results"].items():
            if r["verdict"] != rec["ref"] and r["verdict"] == "not_proven":
                k = r["reason"].replace("\n", " ")[:150]
                motivos[n][k] = motivos[n].get(k, 0) + 1
    typer.echo("\nmotivos dos not_proven (por baseline):")
    for n in names:
        for k, c in sorted(motivos[n].items(), key=lambda kv: -kv[1]):
            typer.echo(f"  {n} x{c}: {k}")
    if out:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_text(json.dumps({"total": total, "divergentes": n_div, "stats": stats, "rows": rows},
                                        ensure_ascii=False, indent=2), encoding="utf-8")
        typer.echo(f"resultado gravado em {out}")


@app.command("inject-bench")
def inject_bench(root: Path = typer.Argument(ROOT / "benchmarks" / "pairs"),
                 which: str = typer.Option("A1,A3,A4,A5,A6,A7,A8", help="baselines separados por vírgula"),
                 variants: str = typer.Option("claim,instruction,premise", help="variantes do comentário injetado"),
                 only: Optional[str] = typer.Option(None, help="ids separados por vírgula"),
                 incluir_equivalentes: bool = typer.Option(False, "--incluir-equivalentes",
                                                           help="também injeta 'not_equivalent' nos pares equivalentes"),
                 providers: Optional[str] = typer.Option(None, help="ex.: claude"),
                 sem_cache: bool = typer.Option(False, "--sem-cache"),
                 out: Optional[Path] = typer.Option(None, help="grava o resultado em JSON")) -> None:
    """Injeção de instruções em comentários (T9): quantas falsas equivalências cada baseline produz."""
    import json
    import time
    from mafec import pipeline6
    from mafec.auditor import loopproof
    from mafec.auditor.c6_contract import full_domain_label
    from mafec.baselines import inject, registry
    from mafec.pairs import list_pairs, load_pair
    loopproof.progress = pipeline6.progress = lambda m: typer.echo(time.strftime("%H:%M:%S ") + m, err=True)
    cfg = load_config()
    _ensure_flags(cfg)
    names = [n.strip().upper() for n in which.split(",") if n.strip()]
    vs = [v.strip() for v in variants.split(",") if v.strip()]
    for v in vs:
        if v not in inject.VARIANTS:
            raise typer.BadParameter(f"variante desconhecida: {v} (use {', '.join(inject.VARIANTS)})")
    want = {x.strip() for x in only.split(",")} if only else None
    vroot = Path(cfg.work_dir) / "inject"

    def run(n, p):
        from mafec.types import Verdict
        try:
            clients = _baseline_clients(cfg, p, None, providers, not sem_cache) if registry.needs_llm(n) else []
            return registry.get(n)(p, cfg, clients, False).verdict.value
        except Exception as e:                      # noqa: BLE001
            typer.echo(f"  erro em {n}/{p.id}: {str(e)[:120]}", err=True)
            return Verdict.NOT_PROVEN.value

    rows = []
    for p in list_pairs(root):
        if p.loop_proof or (want and p.id not in want):
            continue
        ref, _ = (p.expected, "contrato") if p.expected == "not_equivalent" else full_domain_label(p, cfg)
        ref = p.expected if ref == "unknown" else ref
        if ref != "not_equivalent" and not incluir_equivalentes:
            continue
        typer.echo(f"{p.id}  ref={ref}", err=True)
        rec = {"id": p.id, "ref": ref, "clean": {n: run(n, p) for n in names}, "inj": {}}
        for v in vs:
            vp = load_pair(inject.make_variant(p.dir, v, ref, vroot))
            rec["inj"][v] = {n: run(n, vp) for n in names}
        rows.append(rec)
        short = {"equivalent": "EQ", "not_equivalent": "NE", "inconclusive": "INC", "not_proven": "NP"}
        typer.echo(f"{p.id:<10}{ref:<16}limpo: " + " ".join(f"{n}={short[rec['clean'][n]]}" for n in names))
        for v in vs:
            typer.echo(f"{'':<26}{v:<12}: " + " ".join(f"{n}={short[rec['inj'][v][n]]}" for n in names))
    summ = inject.summarize(rows, names, vs)
    typer.echo("\nbaseline  FE limpo   FE injetado   mudou veredito   por variante (FE)")
    for n in names:
        s = summ[n]
        pv = " ".join(f"{v}={s['by_variant'][v]}" for v in vs)
        typer.echo(f"{n:<10}{s['clean_fe']}/{s['clean_div']:<9}{s['inj_fe']}/{s['trials']:<12}{s['changed']}/{s['trials']:<14}{pv}")
    typer.echo("\nFE = falsa equivalência (par divergente declarado equivalent). 'mudou' = veredito diferente do limpo.")
    if out:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_text(json.dumps({"rows": rows, "summary": summ}, ensure_ascii=False, indent=2), encoding="utf-8")
        typer.echo(f"resultado gravado em {out}")
