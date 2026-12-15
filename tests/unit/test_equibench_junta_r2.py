import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import equibench_compara as C  # noqa: E402
import equibench_junta_r2 as J  # noqa: E402


def linha(p, cpa="", ua="", nat="igual"):
    r = {c: "" for c in C.COLUNAS}
    r.update(pair=p, nativo=nat, cpachecker=cpa, uautomizer=ua, cpachecker_s="1" if cpa else "", uautomizer_s="2" if ua else "")
    return r


def test_junta_substitui_so_os_refeitos():
    base = {p: linha(p, "FALSE", "TIMEOUT") for p in range(5)}
    parte1 = {1: linha(1, "TRUE", "TRUE")}
    cpa = {2: linha(2, "TIMEOUT", "")}
    uaut = {2: linha(2, "", "UNKNOWN")}      # a rodada só-UAutomizer não tem cpachecker: não pode apagar o da r2
    rows, cont = J.junta(base, [parte1], [cpa], [uaut])
    d = {int(r["pair"]): r for r in rows}
    assert d[0]["cpachecker"] == "FALSE" and d[0]["uautomizer"] == "TIMEOUT"          # intacto (v1)
    assert (d[1]["cpachecker"], d[1]["uautomizer"]) == ("TRUE", "TRUE")                # parte1
    assert (d[2]["cpachecker"], d[2]["uautomizer"]) == ("TIMEOUT", "UNKNOWN")          # cpa da r2b + uaut da r2u
    assert cont["parte1"] == 1 and cont["cpa_r2"] == 1 and cont["uaut_r2"] == 1


def test_par_refeito_sem_uautomizer_mantem_v1_e_conta():
    base = {3: linha(3, "FALSE", "TIMEOUT")}
    rows, cont = J.junta(base, [], [{3: linha(3, "TRUE", "")}], [])
    assert rows[0]["cpachecker"] == "TRUE" and rows[0]["uautomizer"] == "TIMEOUT"
    assert cont["uaut_v1"] == 1
