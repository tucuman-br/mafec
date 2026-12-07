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


# ---------- etapa de UB (MAFEC ub_a / ub_b no programa inteiro) ----------
@pytest.mark.parametrize("z3,bw,nat,esperado", [
    ("SUCCESSFUL", "SUCCESSFUL", "limpo", "limpo"),
    ("SUCCESSFUL", None, "limpo", "limpo_B"),                  # 2º solver ausente
    ("SUCCESSFUL", "timeout", "limpo", "limpo_B"),
    ("SUCCESSFUL", "SUCCESSFUL", "timeout", "limpo_B"),        # sanitizer sem resposta
    ("SUCCESSFUL", "FAILED", "limpo", "conflito"),             # solvers discordam
    ("SUCCESSFUL", "SUCCESSFUL", "ub", "conflito"),            # UB nativo que o ESBMC não vê (caso do par 250)
    ("FAILED", None, "ub", "UB"),
    ("FAILED", None, "limpo", "conflito"),                     # SAT do ESBMC não reproduzido
    ("FAILED", None, "timeout", "conflito"),
    ("timeout", None, "limpo", "silencio"),
    ("UNWIND", None, "timeout", "silencio"),
    ("ERRO", None, "erro", "silencio"),
    ("timeout", None, "ub", "UB_nativo"),                      # só o sanitizer viu
    ("UNWIND", None, "ub", "UB_nativo"),
])
def test_estado_ub(z3, bw, nat, esperado):
    assert B.estado_ub(z3, bw, nat) == esperado


EQ_A = ("equivalent", "A", "ESBMC prova nos dois solvers; nativo igual")


@pytest.mark.parametrize("sa,sb,eq,esperado", [
    ("limpo", "limpo", EQ_A, ("equivalent", "A")),
    ("limpo_B", "limpo", EQ_A, ("equivalent", "B")),           # UB não totalmente confirmado rebaixa a classe
    ("limpo", "limpo", ("not_equivalent", "A", "x"), ("not_equivalent", "A")),
    ("limpo", "limpo", ("not_proven", "", "x"), ("not_proven", "")),
    ("UB", "limpo", None, ("not_equivalent", "A")),            # assimetria confirmada
    ("limpo", "UB", None, ("not_equivalent", "A")),
    ("UB", "limpo_B", None, ("inconclusive", "")),             # outro lado sem confirmação completa
    ("UB", "UB", EQ_A, ("equivalent", "A")),                   # UB nos dois + saídas iguais provadas
    ("UB", "UB", ("not_equivalent", "A", "x"), ("inconclusive", "")),
    ("UB", "UB", ("inconclusive", "", "x"), ("inconclusive", "")),
    ("UB", "UB", ("not_proven", "", "x"), ("not_proven", "")),
    ("conflito", "limpo", None, ("inconclusive", "")),
    ("UB_nativo", "limpo", None, ("inconclusive", "")),
    ("silencio", "limpo", None, ("not_proven", "")),
    ("silencio", "UB", None, ("not_proven", "")),
    ("conflito", "silencio", None, ("inconclusive", "")),      # conflito tem precedência sobre silêncio
])
def test_compor_ub(sa, sb, eq, esperado):
    v, c, _ = B.compor_ub(sa, sb, eq)
    assert (v, c) == esperado


@pytest.mark.parametrize("sa,sb,esperado", [
    ("limpo", "limpo_B", True), ("UB", "UB", True), ("UB", "limpo", False),
    ("silencio", "limpo", False), ("conflito", "UB", False),
])
def test_precisa_equiv(sa, sb, esperado):
    assert B.precisa_equiv(sa, sb) is esperado


def test_ub_nao_cria_equivalencia_nova():
    """Sem fase de equivalência provada, nenhuma combinação de UB devolve 'equivalent'."""
    estados = ["UB", "limpo", "limpo_B", "conflito", "UB_nativo", "silencio"]
    for sa in estados:
        for sb in estados:
            if B.precisa_equiv(sa, sb):
                continue
            v, _, _ = B.compor_ub(sa, sb, None)
            assert v != "equivalent"


def test_miter_solo_roda_so_um_programa():
    M = B.M
    a = "#include \"csmith.h\"\nstatic int g_1 = 0;\nint main(int argc, char **argv) { g_1 = 1; return 0; }\n"
    sa, _, _ = M.build(a, a, solo="A")
    sb, _, _ = M.build(a, a, solo="B")
    assert "main_A(1, 0);" in sa and "main_B(1, 0);" not in sa and "g_1_B" not in sa
    assert "main_B(1, 0);" in sb and "main_A(1, 0);" not in sb and "g_1_A" not in sb
    assert "memcmp" not in sa and "MITER" not in sa


def _args(tmp_path, **kw):
    import argparse
    base = dict(rt=str(tmp_path), gen=str(tmp_path), workdir=tmp_path, unwind=500, timeout=5, timeout_nat=10, opt_nat="-O0",
                so_nativo=False, segundo=True, ub=True)
    base.update(kw)
    return argparse.Namespace(**base)


def _integra(monkeypatch, tmp_path, ub_resp: dict, san: dict, eq_resp="SUCCESSFUL"):
    """Roda um_par com ESBMC e sanitizer simulados. ub_resp/san: {'A': ..., 'B': ...}. Devolve (linha, consultas de equivalência feitas)."""
    import shutil
    if not shutil.which("clang"):
        pytest.skip("precisa de clang")
    miter_ok = '#include <stdio.h>\nint main(void){ puts("MITER igual"); return 0; }\n'
    monkeypatch.setattr(B.M, "build", lambda *a, **k: (miter_ok, [], []))
    chamadas = {"eq": 0}

    def fake_esbmc(f, inc, solver, unwind, timeout, log=None, flags=B.BASE_FLAGS):
        if flags == B.UB_FLAGS:
            return ub_resp["A" if "ubA" in f.name else "B"], []
        chamadas["eq"] += 1
        return eq_resp, []
    monkeypatch.setattr(B, "esbmc", fake_esbmc)
    fila = list(san["fila"])
    monkeypatch.setattr(B, "san_nativo", lambda src, inc, t, o="-O0": fila.pop(0))
    r = {"pair_id": 7, "truth_label": True, "program_1_code": "int a;", "program_2_code": "int b;"}
    return B.um_par(r, _args(tmp_path)), chamadas


def test_integracao_sem_ub_segue_para_equivalencia(monkeypatch, tmp_path):
    row, ch = _integra(monkeypatch, tmp_path, {"A": "SUCCESSFUL", "B": "SUCCESSFUL"}, {"fila": ["limpo", "limpo"]})
    assert (row["veredito"], row["classe"]) == ("equivalent", "A") and ch["eq"] >= 1 and row["ub_estado"] == "A=limpo B=limpo"


def test_integracao_assimetria_dispensa_equivalencia(monkeypatch, tmp_path):
    row, ch = _integra(monkeypatch, tmp_path, {"A": "FAILED", "B": "SUCCESSFUL"}, {"fila": ["ub", "limpo"]})
    assert (row["veredito"], row["classe"]) == ("not_equivalent", "A") and ch["eq"] == 0
    assert "assimetria de UB" in row["motivo"]


def test_integracao_ub_nativo_que_o_esbmc_nao_ve_e_inconclusive(monkeypatch, tmp_path):
    row, ch = _integra(monkeypatch, tmp_path, {"A": "SUCCESSFUL", "B": "SUCCESSFUL"}, {"fila": ["ub", "limpo"]})
    assert row["veredito"] == "inconclusive" and ch["eq"] == 0


def test_integracao_consulta_de_ub_sem_resposta_e_not_proven(monkeypatch, tmp_path):
    row, _ = _integra(monkeypatch, tmp_path, {"A": "timeout", "B": "SUCCESSFUL"}, {"fila": ["limpo", "limpo"]})
    assert row["veredito"] == "not_proven"


def test_integracao_ub_nos_dois_com_saidas_iguais_e_equivalent(monkeypatch, tmp_path):
    row, ch = _integra(monkeypatch, tmp_path, {"A": "FAILED", "B": "FAILED"}, {"fila": ["ub", "ub"]})
    assert row["veredito"] == "equivalent" and "UB nos dois" in row["motivo"] and ch["eq"] >= 1


def test_integracao_sem_a_opcao_ub_nada_muda(monkeypatch, tmp_path):
    import shutil
    if not shutil.which("clang"):
        pytest.skip("precisa de clang")
    monkeypatch.setattr(B.M, "build", lambda *a, **k: ('#include <stdio.h>\nint main(void){ puts("MITER igual"); return 0; }\n', [], []))
    monkeypatch.setattr(B, "esbmc", lambda *a, **k: ("SUCCESSFUL", []))
    r = {"pair_id": 7, "truth_label": True, "program_1_code": "int a;", "program_2_code": "int b;"}
    row = B.um_par(r, _args(tmp_path, ub=False))
    assert "ub_estado" not in row and row["veredito"] == "equivalent"


def _sanitizer_ok() -> bool:
    import shutil
    import subprocess
    import tempfile
    if not shutil.which("clang"):
        return False
    d = Path(tempfile.mkdtemp()); (d / "t.c").write_text("int main(void){return 0;}\n")
    return subprocess.run(["clang", "-fsanitize=undefined,address", "-o", str(d / "t"), str(d / "t.c")], capture_output=True).returncode == 0


@pytest.mark.skipif(not _sanitizer_ok(), reason="precisa de clang com o runtime de UBSan e ASan")
def test_san_nativo_limpo_ub_e_timeout():
    limpo = "int main(void){ return 0; }\n"
    ub = "#include <limits.h>\nint main(int argc, char **v){ int x = INT_MAX; x += argc; return x == 0; }\n"
    laco = "#include <limits.h>\nint main(int argc, char **v){ for(;;){} return 0; }\n"
    assert B.san_nativo(limpo, [], 10) == "limpo"
    assert B.san_nativo(ub, [], 10) == "ub"
    assert B.san_nativo(laco, [], 2) == "timeout"


def test_san_com_retry_so_aproveita_ub_do_o2(monkeypatch):
    chamadas = []

    def falso(resp):
        def f(src, inc, timeout, opt="-O0"):
            chamadas.append(opt)
            return resp[opt]
        return f
    monkeypatch.setattr(B, "san_nativo", falso({"-O0": "timeout", "-O2": "ub"}))
    assert B.san_com_retry("x", [], 5, "-O0", True) == "ub" and chamadas == ["-O0", "-O2"]
    chamadas.clear()
    monkeypatch.setattr(B, "san_nativo", falso({"-O0": "timeout", "-O2": "limpo"}))
    assert B.san_com_retry("x", [], 5, "-O0", True) == "timeout"        # limpo a -O2 não vale como limpo
    chamadas.clear()
    assert B.san_com_retry("x", [], 5, "-O0", False) == "timeout" and chamadas == ["-O0"]   # sem a opção, sem repetição
    monkeypatch.setattr(B, "san_nativo", falso({"-O0": "limpo", "-O2": "ub"}))
    chamadas.clear()
    assert B.san_com_retry("x", [], 5, "-O0", True) == "limpo" and chamadas == ["-O0"]       # só repete em timeout


def test_limite_de_memoria_do_esbmc(monkeypatch):
    f = Path("x.c")
    monkeypatch.setattr(B, "MEM_MB", 0)
    sem = B.cmd_esbmc(f, ["-Ia"], "--z3", 500, 30)
    assert sem[0] == "esbmc" and "prlimit" not in sem
    monkeypatch.setattr(B, "MEM_MB", 2000)
    monkeypatch.setattr(B.shutil, "which", lambda n: "/usr/bin/" + n)
    com = B.cmd_esbmc(f, ["-Ia"], "--z3", 500, 30, B.UB_FLAGS)
    assert com[:2] == ["prlimit", f"--as={2000 * 1024 * 1024}"] and com[2] == "esbmc" and "--overflow-check" in com
    monkeypatch.setattr(B.shutil, "which", lambda n: None)          # sem prlimit: não quebra, só não limita
    assert B.cmd_esbmc(f, [], "--z3", 5, 5)[0] == "esbmc"
