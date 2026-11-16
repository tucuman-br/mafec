"""Contrato da interpretação da saída do ESBMC.

ATENÇÃO: as amostras abaixo são SINTÉTICAS (escritas de memória do formato).
A conferência real é feita pelos testes de integração e pelos logs em var/logs/.
"""
from mafec.solvers.esbmc_runner import parse_output
from mafec.types import Status

OK = "Some output\nVERIFICATION SUCCESSFUL\n"
FAIL = """[Counterexample]

State 1 file miter.c line 30 column 3 function main thread 0
----------------------------------------------------
  mafec_in_x = 1 (00000000 00000000 00000000 00000001)

Violated property:
  file miter.c line 35 column 3 function main
  MAFEC_EQUIV
  mafec_ra == mafec_rb

VERIFICATION FAILED
"""
UNW = """Violated property:
  file a.c line 3 column 5 function f_A
  unwinding assertion loop 0

VERIFICATION FAILED
"""


def test_unsat():
    assert parse_output(OK)[0] is Status.UNSAT


def test_sat_with_counterexample():
    st, prop, bound, ce, _ = parse_output(FAIL)
    assert st is Status.SAT and "MAFEC_EQUIV" in prop and not bound
    assert ce == {"mafec_in_x": 1}


def test_unwinding_assertion_is_unknown():
    st, prop, bound, ce, err = parse_output(UNW)
    assert st is Status.UNKNOWN and bound and "desenrolamento" in err


def test_error_when_no_verdict():
    assert parse_output("ERROR: syntax error")[0] is Status.ERROR
