"""Consolidação (P6): variantes base/manual/llm por par e contagem de chamadas por modelo."""
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import equibench_consolida as K  # noqa: E402

LOTE = ["pair", "rotulo", "nativo", "veredito", "classe", "tempo_s", "ub_a_z3", "ub_a_bw", "ub_a_nat", "ub_b_z3", "ub_b_bw", "ub_b_nat"]


def _csv(p, cols, rows):
    with p.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        for r in rows:
            w.writerow({c: r.get(c, "") for c in cols})


def _rodada(tmp_path, nome, rows):
    cols = ["pair", "lado", "quente", "vencedor", "phi", "tempo_s"] + [f"{m}_{c}" for m in K.MODELOS for c in K.CAMPOS]
    p = tmp_path / nome
    _csv(p, cols, rows)
    return p


def test_variantes_e_contagem(tmp_path, capsys):
    lote = tmp_path / "lote.csv"
    _csv(lote, LOTE, [
        {"pair": 1, "rotulo": "not_equivalent", "nativo": "timeout", "veredito": "not_equivalent", "classe": "A", "tempo_s": 5,
         "ub_a_z3": "UNWIND", "ub_a_bw": "-", "ub_a_nat": "timeout", "ub_b_z3": "SUCCESSFUL", "ub_b_bw": "SUCCESSFUL", "ub_b_nat": "limpo"},
        {"pair": 2, "rotulo": "equivalent", "nativo": "igual", "veredito": "equivalent", "classe": "A", "tempo_s": 4,
         "ub_a_z3": "SUCCESSFUL", "ub_a_bw": "SUCCESSFUL", "ub_a_nat": "limpo", "ub_b_z3": "SUCCESSFUL", "ub_b_bw": "SUCCESSFUL", "ub_b_nat": "limpo"}])
    linha = {"pair": 1, "lado": "A", "quente": 1, "vencedor": "claude", "phi": "g_1 != 0", "tempo_s": 30,
             "gemini_resultado": "rejeitado", "gemini_chamadas": 2, "claude_resultado": "certificou", "claude_chamadas": 1,
             "claude_tok_in": 1000, "claude_tok_out": 200}
    r1 = _rodada(tmp_path, "r1.csv", [linha])
    r2 = _rodada(tmp_path, "r2.csv", [linha])                       # linha idêntica repetida por --retomar: não soma de novo
    calls = tmp_path / "calls.jsonl"
    calls.write_text("\n".join(json.dumps(d) for d in [
        {"provider": "claude", "model": "m", "cached": False, "tokens_in": 1000, "tokens_out": 200},
        {"provider": "claude", "model": "m", "cached": True, "tokens_in": 0, "tokens_out": 0},
        {"provider": "gemini", "model": "g", "cached": False, "tokens_in": 50, "tokens_out": 5}]))
    K.consolida(lote, [r1, r2], calls, str(tmp_path / "out"))
    ps = {int(r["pair"]): r for r in csv.DictReader((tmp_path / "out_pares.csv").open())}
    assert ps[1]["veredito_base"] == "not_proven" and ps[1]["veredito_llm"] == "not_equivalent" and ps[1]["classe_llm"] == "A"
    assert ps[1]["chamadas_reais"] == "3" and ps[1]["certificados_llm"] == "A:claude"       # 2 gemini + 1 claude, sem dupla contagem
    assert ps[2]["no_conjunto_llm"] == "0" and ps[2]["veredito_llm"] == "equivalent"
    ms = {r["modelo"]: r for r in csv.DictReader((tmp_path / "out_modelos.csv").open())}
    assert ms["claude"]["chamadas_reais"] == "1" and ms["claude"]["reutilizadas_do_cache"] == "1" and ms["claude"]["certificou"] == "1"
    assert ms["gemini"]["certificou"] == "0" and ms["claude"]["so_este_certificou"] == "1"
    out = capsys.readouterr().out
    assert "Pares cujo veredito mudou" in out and "not_proven -> not_equivalent/A" in out
