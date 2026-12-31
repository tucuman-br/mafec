#!/usr/bin/env python3
"""aplica_inv_validador.py - liga o validador interno de invariantes (inv_ir) ao modo FUNCAO do MAFEC.

Alteracoes (ancoras EXATAS, cada uma deve ocorrer exatamente uma vez; nada e escrito se alguma falhar):
  src/mafec/config.py            campos inv_validador / inv_validador_python / inv_validador_timeout_s + leitura de [loop]
  configs/mafec.toml             inv_validador = "off" na secao [loop]
  src/mafec/auditor/loopproof.py import invval; campo `val` em ObligationResult; _validar(); chamada em
                                 check_obligations (antes do ESBMC); registro em entry["validador_inv"]
  src/mafec/cli.py               opcao --inv-validador em loopcheck e bench-loops
Pre-requisito: src/mafec/auditor/invval.py presente. Cria backups *.bak_pre_inv; recusa rodar duas vezes.
Uso (da raiz do repositorio):  python3 scripts/validacao/phi_ir/aplica_inv_validador.py [--dry] [--root DIR]
"""
import argparse
import difflib
import shutil
import sys
from pathlib import Path

# ----------------------------------------------------------------------------- edicoes
CONFIG = [
    ("    invariant_gate: bool = True            # portão dinâmico (execução nativa) antes das obrigações do ESBMC\n",
     "    invariant_gate: bool = True            # portão dinâmico (execução nativa) antes das obrigações do ESBMC\n"
     "    inv_validador: str = \"off\"             # off | sombra | ativo: validador interno (z3 sobre o IR) de INIT/STEP/TERM\n"
     "    inv_validador_python: str = \"\"         # vazio: $MAFEC_VALIDADOR_PY, senão o .venv do repositório\n"
     "    inv_validador_timeout_s: int = 60      # por obrigação; estourar o tempo = NAO_DECIDIDO (nunca veta)\n"),
    ("    cfg.invariant_gate = bool(lp.get(\"gate\", cfg.invariant_gate))\n",
     "    cfg.invariant_gate = bool(lp.get(\"gate\", cfg.invariant_gate))\n"
     "    cfg.inv_validador = str(lp.get(\"inv_validador\", cfg.inv_validador))\n"
     "    cfg.inv_validador_python = str(lp.get(\"inv_validador_python\", cfg.inv_validador_python))\n"
     "    cfg.inv_validador_timeout_s = int(lp.get(\"inv_validador_timeout_s\", cfg.inv_validador_timeout_s))\n"
     "    if cfg.inv_validador not in (\"off\", \"sombra\", \"ativo\"):\n"
     "        raise ValueError(f\"loop.inv_validador inválido: {cfg.inv_validador}\")\n"),
]

TOML = [
    ("gate = true\n",
     "gate = true\n"
     "inv_validador = \"off\"      # validador interno das obrigações: off | sombra | ativo\n"),
]

LOOPPROOF = [
    ("from mafec.auditor.invgate import ENUM_BUDGET, MinedClient, gate_proposal, input_loops\n",
     "from mafec.auditor import invval\n"
     "from mafec.auditor.invgate import ENUM_BUDGET, MinedClient, gate_proposal, input_loops\n"),
    ("    counterexample: dict[str, int] = field(default_factory=dict)\n",
     "    counterexample: dict[str, int] = field(default_factory=dict)\n"
     "    val: dict = field(default_factory=dict)   # validador interno (inv_ir): veredito/motivo/contra/tempo\n"),
    ("def check_obligations(cfg: Config, pair: Pair, info: LoopInfo, inv: str, var: str, work: Path, k: int = 2) -> list[ObligationResult]:\n"
     "    res: list[ObligationResult] = []\n"
     "    for name in OBLIGATIONS:\n"
     "        f = work / f\"obl_{name}.c\"\n"
     "        f.write_text(obligation_source(info, pair.spec, name, inv, var), encoding=\"utf-8\")\n"
     "        status, run, sec = _prove(cfg, f, k, name, pair.id)\n"
     "        if status is Status.UNSAT:\n"
     "            res.append(ObligationResult(name, \"proved\", run.error, sec))\n"
     "        elif status is Status.SAT:\n"
     "            prop = _property(run)\n"
     "            kind = \"failed\" if \"MAFEC_INV\" in prop else \"ub\"\n"
     "            res.append(ObligationResult(name, kind, prop or \"violação\", counterexample=run.counterexample))\n"
     "            break                      # as seguintes dependem desta\n"
     "        else:\n"
     "            res.append(ObligationResult(name, \"unknown\", f\"{run.error or run.status.value} ({run.elapsed_s:.0f}s)\"))\n"
     "            break\n"
     "    return res\n",
     "def _validar(cfg: Config, f: Path) -> dict:\n"
     "    \"\"\"Validador interno (z3 sobre o IR) da obrigação escrita em `f`. {} se desligado. Nunca levanta.\"\"\"\n"
     "    if getattr(cfg, \"inv_validador\", \"off\") == \"off\":\n"
     "        return {}\n"
     "    try:\n"
     "        v = invval.validar(f, python=cfg.inv_validador_python, timeout_s=cfg.inv_validador_timeout_s)\n"
     "    except Exception as e:                       # defesa extra: o validador nunca derruba a prova\n"
     "        v = {\"veredito\": \"NAO_DECIDIDO\", \"motivo\": f\"erro no adaptador: {e}\", \"contra\": {}, \"tempo\": 0.0}\n"
     "    try:\n"
     "        (f.parent / f\"validador_{f.stem}.json\").write_text(json.dumps(v, ensure_ascii=False), encoding=\"utf-8\")\n"
     "    except OSError:\n"
     "        pass\n"
     "    return v\n"
     "\n"
     "\n"
     "def check_obligations(cfg: Config, pair: Pair, info: LoopInfo, inv: str, var: str, work: Path, k: int = 2) -> list[ObligationResult]:\n"
     "    res: list[ObligationResult] = []\n"
     "    for name in OBLIGATIONS:\n"
     "        f = work / f\"obl_{name}.c\"\n"
     "        f.write_text(obligation_source(info, pair.spec, name, inv, var), encoding=\"utf-8\")\n"
     "        val = _validar(cfg, f)\n"
     "        if val and cfg.inv_validador == \"ativo\" and val[\"veredito\"] == \"INVALIDA\":\n"
     "            # só INVALIDA reprova; o contraexemplo (estado do laço) vai no texto, no formato da falha do ESBMC\n"
     "            kind = \"failed\" if val[\"motivo\"].startswith(\"assert:\") else \"ub\"\n"
     "            estado = invval.contra_texto(val[\"contra\"])\n"
     "            res.append(ObligationResult(name, kind, f\"validador interno: {val['motivo']}\"\n"
     "                                        + (f\"; estado que viola: {estado}\" if estado else \"\"), val=val))\n"
     "            break\n"
     "        status, run, sec = _prove(cfg, f, k, name, pair.id)\n"
     "        if status is Status.UNSAT:\n"
     "            res.append(ObligationResult(name, \"proved\", run.error, sec, val=val))\n"
     "        elif status is Status.SAT:\n"
     "            prop = _property(run)\n"
     "            kind = \"failed\" if \"MAFEC_INV\" in prop else \"ub\"\n"
     "            res.append(ObligationResult(name, kind, prop or \"violação\", counterexample=run.counterexample, val=val))\n"
     "            break                      # as seguintes dependem desta\n"
     "        else:\n"
     "            res.append(ObligationResult(name, \"unknown\", f\"{run.error or run.status.value} ({run.elapsed_s:.0f}s)\", val=val))\n"
     "            break\n"
     "    return res\n"),
    ("            entry[\"obrigacoes\"] = [(o.name, o.status, o.detail) for o in obl]\n",
     "            entry[\"obrigacoes\"] = [(o.name, o.status, o.detail) for o in obl]\n"
     "            if any(o.val for o in obl):          # (obrigação, veredito do validador, motivo, status do ESBMC)\n"
     "                entry[\"validador_inv\"] = [(o.name, o.val.get(\"veredito\"), o.val.get(\"motivo\"), o.status)\n"
     "                                           for o in obl if o.val]\n"),
]

CLI = [
    ("\n\n\ndef _loop_clients(",
     "\n\n\ndef _set_inv_validador(cfg, modo: Optional[str]) -> None:\n"
     "    if modo:\n"
     "        if modo not in (\"off\", \"sombra\", \"ativo\"):\n"
     "            raise typer.BadParameter(\"use off, sombra ou ativo\")\n"
     "        cfg.inv_validador = modo\n"
     "\n\n\ndef _loop_clients("),
    ("              sem_portao: bool = typer.Option(False, \"--sem-portao\", help=\"desliga o portão dinâmico (para medir a sua contribuição)\")) -> None:\n",
     "              sem_portao: bool = typer.Option(False, \"--sem-portao\", help=\"desliga o portão dinâmico (para medir a sua contribuição)\"),\n"
     "              inv_validador: Optional[str] = typer.Option(None, \"--inv-validador\", help=\"validador interno das obrigações: off | sombra | ativo\")) -> None:\n"),
    ("    _set_modo(cfg, modo)\n    cfg.loop_skip_base = sem_base\n",
     "    _set_modo(cfg, modo)\n    _set_inv_validador(cfg, inv_validador)\n    cfg.loop_skip_base = sem_base\n"),
    ("                modo: Optional[str] = typer.Option(None, help=\"origem das invariantes: llm | mined (sem LLM) | hybrid\")) -> None:\n"
     "    \"\"\"Pares que exigem invariante de laço: verdade x auditor com prova de laço.\"\"\"\n",
     "                modo: Optional[str] = typer.Option(None, help=\"origem das invariantes: llm | mined (sem LLM) | hybrid\"),\n"
     "                inv_validador: Optional[str] = typer.Option(None, \"--inv-validador\", help=\"validador interno das obrigações: off | sombra | ativo\")) -> None:\n"
     "    \"\"\"Pares que exigem invariante de laço: verdade x auditor com prova de laço.\"\"\"\n"),
    ("    from mafec.pairs import list_pairs\n"
     "    import time as _time\n"
     "    loopproof.progress = lambda m: typer.echo(_time.strftime('%H:%M:%S ') + m, err=True)\n"
     "    cfg = load_config()\n"
     "    _set_modo(cfg, modo)\n",
     "    from mafec.pairs import list_pairs\n"
     "    import time as _time\n"
     "    loopproof.progress = lambda m: typer.echo(_time.strftime('%H:%M:%S ') + m, err=True)\n"
     "    cfg = load_config()\n"
     "    _set_modo(cfg, modo)\n"
     "    _set_inv_validador(cfg, inv_validador)\n"),
]

ALVOS = [("src/mafec/config.py", CONFIG), ("configs/mafec.toml", TOML),
         ("src/mafec/auditor/loopproof.py", LOOPPROOF), ("src/mafec/cli.py", CLI)]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=str(Path(__file__).resolve().parents[3]))
    ap.add_argument("--dry", action="store_true", help="mostra o diff e nao escreve nada")
    a = ap.parse_args()
    root = Path(a.root)
    if not (root / "src/mafec/auditor/invval.py").exists():
        sys.exit("falta src/mafec/auditor/invval.py (copie o adaptador antes)")
    novos, erros = {}, []
    for rel, edits in ALVOS:
        p = root / rel
        if not p.exists():
            erros.append(f"{rel}: arquivo ausente")
            continue
        txt = p.read_text(encoding="utf-8")
        if "inv_validador" in txt:
            erros.append(f"{rel}: ja contem 'inv_validador' (integracao ja aplicada?)")
            continue
        for i, (old, new) in enumerate(edits, 1):
            n = txt.count(old)
            if n != 1:
                erros.append(f"{rel}: ancora {i} ocorre {n}x (esperava 1): {old.strip()[:70]!r}")
                continue
            txt = txt.replace(old, new, 1)
        novos[rel] = txt
    if erros:
        print("NADA FOI ALTERADO. Problemas:")
        for e in erros:
            print("  -", e)
        sys.exit(1)
    for rel, txt in novos.items():
        old = (root / rel).read_text(encoding="utf-8")
        if a.dry:
            sys.stdout.writelines(difflib.unified_diff(old.splitlines(True), txt.splitlines(True), rel, rel + " (novo)", n=1))
    if a.dry:
        print("\n(--dry: nada foi escrito)")
        return
    for rel, txt in novos.items():
        p = root / rel
        shutil.copy2(p, str(p) + ".bak_pre_inv")
        p.write_text(txt, encoding="utf-8")
        print("alterado:", rel, "(backup .bak_pre_inv)")


if __name__ == "__main__":
    main()
