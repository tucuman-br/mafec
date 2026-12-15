"""Classificação dos pares 'rótulo not_equivalent x veredito equivalent' (scripts/equibench_rotulo41.py)."""
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import equibench_rotulo41 as R  # noqa: E402

PROG = """#include <stdio.h>
#include <string.h>
int g = 3;
int main(int argc, char *argv[]) {
    int pv = 0;
    if (argc == 2 && strcmp(argv[1], "1") == 0) { %s }
    g = g + 1;
    if (pv) printf("g = %%d\\n", g);
    printf("checksum = %%X\\n", g %s);
    return 0;
}
"""


def trio(a, b):
    return {"sem_arg": a, "arg1": b}


def test_classifica_puro():
    ok = ("rc=0", "x", "rc=0", "x")
    dif = ("rc=0", "x", "rc=0", "y")
    assert R.classifica(True, trio(ok, ok)) == "C0"
    assert R.classifica(False, trio(ok, ok)) == "C1"
    assert R.classifica(False, trio(ok, dif)) == "C2"
    assert R.classifica(False, trio(dif, ok)) == "C3"
    assert R.classifica(False, trio(ok, ("timeout", "", "rc=0", "x"))) == "CX"
    assert R.classifica(False, trio(("sem_exe", "", "sem_exe", ""), ("sem_exe", "", "sem_exe", ""))) == "CX"


@pytest.mark.skipif(not shutil.which("gcc"), reason="sem gcc")
def test_remover_print_hash_value_vira_c2():
    a = PROG % ("pv = 1;", "")
    b = PROG % ("", "")
    r = R.analisa_par(a, b, [], "gcc", "-O0", 20)
    assert r["classe"] == "C2" and "arg1" in r["detalhe"]


@pytest.mark.skipif(not shutil.which("gcc"), reason="sem gcc")
def test_mutacao_em_codigo_morto_e_identidade_e_diferenca_real():
    base = PROG % ("pv = 1;", "")
    morto = PROG % ("pv = 1; g = 77;", "")                 # g = 77 só executa com argv[1]=="1": a saída difere só nesse modo
    assert R.analisa_par(base, base + "\n", [], "gcc", "-O0", 20)["classe"] == "C0"
    assert R.analisa_par(base, PROG % ("pv = 1;", "+ 1"), [], "gcc", "-O0", 20)["classe"] == "C3"   # difere SEM argumento
    assert R.analisa_par(base, morto, [], "gcc", "-O0", 20)["classe"] in ("C2",)
    sem_efeito = (PROG % ("pv = 1;", "")).replace("int g = 3;", "int g = 3; int z = 0;")             # variável nova sem efeito
    assert R.analisa_par(base, sem_efeito, [], "gcc", "-O0", 20)["classe"] == "C1"


@pytest.mark.skipif(not shutil.which("gcc"), reason="sem gcc")
def test_erro_de_compilacao_e_cx():
    assert R.analisa_par("int main(){", "int main(){return 0;}", [], "gcc", "-O0", 5)["classe"] == "CX"
