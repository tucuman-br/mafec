import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import equibench_dead as D  # noqa: E402

pytestmark = pytest.mark.skipif(not (shutil.which("gcc") and shutil.which("gcov")), reason="precisa de gcc e gcov")

BASE = """// comentario
static int g_1 = 4;
static int f(int x) {
  if (x > 100) {
    g_1 = %s;
  }
  return g_1;
}
int main(void) {
  f(1);
  return 0;
}
"""


def test_toks_pos_ignora_comentarios_e_mantem_linhas():
    t = D.toks_pos("// a\nint x;\n/* b\nc */ int y;\n")
    assert t[0] == ("int", 2) and t[3] == ("int", 4)


def test_mutacao_em_codigo_morto():
    r = D.analisar(BASE % "7", BASE % "9", [])           # if (x > 100) nunca é verdadeiro
    assert r["trechos"] == 1 and r["exec"] == 0 and "nunca executado" in r["estado"]


def test_mutacao_em_codigo_executado():
    a = BASE.replace("x > 100", "x > 0") % "7"
    b = BASE.replace("x > 100", "x > 0") % "9"
    r = D.analisar(a, b, [])
    assert r["exec"] == 1 and "executado" in r["estado"] and "nunca" not in r["estado"]


def test_programas_identicos_em_tokens():
    r = D.analisar(BASE % "7", "// outro comentario\n" + (BASE % "7").replace("  ", "      "), [])
    assert r["estado"] == "idênticos"
