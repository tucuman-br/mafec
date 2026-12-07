import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import equibench_miter as M  # noqa: E402


@pytest.mark.parametrize("ent,esp", [
    ("(*l_164) = (p_10.f6 , g_37[p_10.f3]);", "(*l_164) = (g_37[p_10.f3]);"),   # par 396: membro de struct à esquerda
    ("f((g_4 , &g_12), g_8)", "f((&g_12), g_8)"),                               # pares 10 e 11
    ("x = (g_195[3] , p_10.f2) & 1;", "x = (p_10.f2) & 1;"),
    ("x = (a->b , &c);", "x = (&c);"),
    ("x = (a[i] , &c);", "x = (&c);"),
    ("x = (7 , &c);", "x = (&c);"),
    ("x = (a.b.c , (d.e , &g));", "x = ((&g));"),                                # aninhado
    # o que NÃO pode ser tocado
    ("foo(a.b, c)", "foo(a.b, c)"),
    ("int f (int a, int b) {", "int f (int a, int b) {"),
    ("if (a.b, c) {", "if (a.b, c) {"),
    ("for (g_40.f5 = 0; (g_40.f5 == 31); g_40.f5 = 1) {", "for (g_40.f5 = 0; (g_40.f5 == 31); g_40.f5 = 1) {"),
    ("x = ((*p) , &c);", "x = ((*p) , &c);"),                                     # esquerda que pode ter efeito
    ("x = (f(1) , &c);", "x = (f(1) , &c);"),
    ("x = (a++ , &c);", "x = (a++ , &c);"),
])
def test_sem_virgula(ent, esp):
    assert M.sem_virgula(ent)[0] == esp
