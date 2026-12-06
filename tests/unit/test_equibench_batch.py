import importlib.util
import sys
from pathlib import Path

import pytest

SC = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SC))
spec = importlib.util.spec_from_file_location("equibench_batch", SC / "equibench_batch.py")
B = importlib.util.module_from_spec(spec)
spec.loader.exec_module(B)

V = B.veredito


@pytest.mark.parametrize("nat,z3,bw,esperado", [
    ("igual", "SUCCESSFUL", "SUCCESSFUL", ("equivalent", "A")),
    ("igual", "SUCCESSFUL", None, ("equivalent", "B")),
    ("igual", "SUCCESSFUL", "timeout", ("equivalent", "B")),
    ("DIFERENTE", "FAILED", "FAILED", ("not_equivalent", "A")),
    ("DIFERENTE", "FAILED", None, ("not_equivalent", "A")),
    ("igual", "FAILED", None, ("inconclusive", "")),              # SAT não reproduzido pelo nativo
    ("DIFERENTE", "SUCCESSFUL", "SUCCESSFUL", ("inconclusive", "")),  # ESBMC prova, nativo diverge
    ("igual", "SUCCESSFUL", "FAILED", ("inconclusive", "")),      # SAT x UNSAT
    ("ERRO", None, None, ("inconclusive", "")),                   # miter não compila
    ("igual", "timeout", None, ("not_proven", "")),
    ("igual", "ERRO", None, ("not_proven", "")),
    ("timeout", "SUCCESSFUL", "SUCCESSFUL", ("inconclusive", "")),
    ("igual", "UNWIND", None, ("not_proven", "")),                 # só o limite de desenrolamento falhou
    ("igual", "SUCCESSFUL", "UNWIND", ("equivalent", "B")),        # 2º solver sem resposta
])
def test_veredito_truth_table(nat, z3, bw, esperado):
    v, c, _ = V(nat, z3, bw)
    assert (v, c) == esperado


def test_falhas_do_log_aceita_numero_de_linha_alinhado_com_espacos():
    log = ("  FAILED       [__memcmp_impl.assertion.1]  line 402  unwinding assertion loop 4\n"
           "  FAILED       [__memcmp_impl.assertion.1]  line  402  unwinding assertion loop 4\n"
           "  FAILED       [main.assertion.3]   line  747  g_8\n"
           "  PASSED       [main.assertion.1]   line  737  g_4\n")
    assert B.falhas_do_log(log) == ["unwinding", "unwinding", "g_8"]
