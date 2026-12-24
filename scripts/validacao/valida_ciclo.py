#!/usr/bin/env python3
"""Validação concreta de divergência: prova de não terminação por repetição do estado completo (ptrace).
Programa determinístico (sem entrada além de argv): se registradores e memória gravável se repetem, ele não termina.
Script separado: não importa nada do MAFEC."""
import argparse, csv, ctypes, hashlib, os, signal, subprocess, sys, time

BASE = os.environ.get("MAFEC_WORKSPACE", os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")))
PARQ = f"{BASE}/equibench/DCE_0000.parquet"
INC = [f"-I{BASE}/equibench/csmith_rt/runtime", f"-I{BASE}/equibench/csmith_gen"]
OUT = os.environ.get("VAL_OUT", f"{BASE}/compara/valida")

libc = ctypes.CDLL(None, use_errno=True)
libc.ptrace.argtypes = [ctypes.c_long, ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p]
libc.ptrace.restype = ctypes.c_long
TRACEME, CONT, KILL, SINGLESTEP, GETREGS, GETFPREGS = 0, 7, 8, 9, 12, 14
ADDR_NO_RANDOMIZE = 0x0040000

def compila(fonte, binario, otim="-O0"):
    p = subprocess.run(["gcc", otim, "-w", "-static", *INC, fonte, "-o", binario], capture_output=True, text=True)
    return None if p.returncode == 0 else p.stderr[-300:]

def snapshot(pid, memfd):
    """Hash de registradores, FP/SIMD e de todas as regiões gravaveis (pilha, heap, dados)."""
    regs = ctypes.create_string_buffer(27 * 8)
    fp = ctypes.create_string_buffer(512)
    libc.ptrace(GETREGS, pid, None, ctypes.addressof(regs))
    libc.ptrace(GETFPREGS, pid, None, ctypes.addressof(fp))
    h = hashlib.blake2b(digest_size=16)
    h.update(regs.raw); h.update(fp.raw)
    for ln in open(f"/proc/{pid}/maps"):
        campos = ln.split()
        ini, fim = (int(x, 16) for x in campos[0].split("-"))
        nome = campos[5] if len(campos) > 5 else ""
        if campos[1][:2] != "rw" or nome in ("[vvar]", "[vvar_vclock]", "[vdso]", "[vsyscall]"):
            continue
        h.update(campos[0].encode())
        try:
            h.update(os.pread(memfd, fim - ini, ini))
        except OSError:
            h.update(b"?")
    return h.digest(), regs.raw

def regs_atual(pid):
    regs = ctypes.create_string_buffer(27 * 8)
    libc.ptrace(GETREGS, pid, None, ctypes.addressof(regs))
    return regs.raw

def espera(pid):
    _, st = os.waitpid(pid, 0)
    return st

def ciclo(binario, livre_s, janela):
    """('CICLO', periodo) | ('TERMINOU', rc) | ('SEM_CICLO', passos)"""
    pid = os.fork()
    if pid == 0:
        libc.ptrace(TRACEME, 0, None, None)
        libc.personality(ADDR_NO_RANDOMIZE)
        dn = os.open(os.devnull, os.O_WRONLY)
        os.dup2(dn, 1); os.dup2(dn, 2)
        os.execv(binario, [binario])
        os._exit(127)
    st = espera(pid)                              # parada no exec
    libc.ptrace(CONT, pid, None, None)
    t0 = time.time()
    # execucao livre por livre_s segundos, depois SIGSTOP
    while True:
        pr, _ = os.waitpid(pid, os.WNOHANG)
        if pr == pid:
            st = _
            if os.WIFEXITED(st):
                return "TERMINOU", os.WEXITSTATUS(st)
            if os.WIFSIGNALED(st):
                return "TERMINOU", f"sinal{os.WTERMSIG(st)}"
            libc.ptrace(CONT, pid, None, None)
        if time.time() - t0 >= livre_s:
            break
        time.sleep(0.01)
    os.kill(pid, signal.SIGSTOP)
    while True:                                    # espera a parada por SIGSTOP
        st = espera(pid)
        if os.WIFEXITED(st):
            return "TERMINOU", os.WEXITSTATUS(st)
        if os.WIFSIGNALED(st):
            return "TERMINOU", f"sinal{os.WTERMSIG(st)}"
        if os.WSTOPSIG(st) == signal.SIGSTOP:
            break
        libc.ptrace(CONT, pid, None, None)         # outra parada: segue
    memfd = os.open(f"/proc/{pid}/mem", os.O_RDONLY)
    h0, r0 = snapshot(pid, memfd)
    rip0 = r0[16 * 8:17 * 8]                       # rip em user_regs_struct (indice 16)
    achado = None
    for passo in range(1, janela + 1):
        libc.ptrace(SINGLESTEP, pid, None, None)
        st = espera(pid)
        if os.WIFEXITED(st):
            os.close(memfd)
            return "TERMINOU", os.WEXITSTATUS(st)
        if os.WIFSIGNALED(st):
            os.close(memfd)
            return "TERMINOU", f"sinal{os.WTERMSIG(st)}"
        r = regs_atual(pid)
        if r[16 * 8:17 * 8] == rip0 and r == r0:
            h, _ = snapshot(pid, memfd)
            if h == h0:
                achado = passo
                break
    os.close(memfd)
    try:
        os.kill(pid, signal.SIGKILL); os.waitpid(pid, 0)
    except Exception:
        pass
    return ("CICLO", achado) if achado else ("SEM_CICLO", janela)

def lado_do_certificado(par):
    """Lado que diverge segundo o certificado do MAFEC (coluna certificados_llm, ex.: 'A:claude')."""
    for r in csv.DictReader(open(f"{BASE}/equibench/mafec_llm_oficial_pares.csv")):
        if r["pair"] == str(par):
            c = r["certificados_llm"].strip()
            return c[0] if c[:1] in ("A", "B") else "A"
    return "A"

def termina(binario, limite):
    t0 = time.time()
    try:
        p = subprocess.run([binario], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=limite)
        return f"TERMINA(rc={p.returncode})", time.time() - t0
    except subprocess.TimeoutExpired:
        return f"NAO_TERMINOU_EM_{limite}s", time.time() - t0

def teste(a):
    d = f"{OUT}/_teste_ciclo"
    os.makedirs(d, exist_ok=True)
    casos = {
        "laco_infinito": "volatile int g; int main(void){ int i=0; for(;;){ i=(i+1)%7; g=i; } return 0; }",
        "termina": "volatile int g; int main(void){ for(int i=0;i<1000;i++) g=i; return 0; }",
        "contador_32bits": "volatile unsigned g; int main(void){ unsigned i=0; for(;;){ i+=1; g=i; } return 0; }",
    }
    esperado = {"laco_infinito": "CICLO", "termina": "TERMINOU", "contador_32bits": "SEM_CICLO"}
    ok = True
    for nome, src in casos.items():
        f = f"{d}/{nome}.c"; open(f, "w").write(src + "\n")
        e = compila(f, f"{d}/{nome}")
        if e:
            print(nome, "ERRO DE COMPILACAO", e); ok = False; continue
        r = ciclo(f"{d}/{nome}", a.livre, a.janela)
        print(f"{nome}: {r}  (esperado {esperado[nome]})")
        ok &= r[0] == esperado[nome]
    print("AUTOTESTE:", "OK" if ok else "FALHOU")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pares", nargs="*", type=int)
    ap.add_argument("--teste", action="store_true")
    ap.add_argument("--lado", default="auto", help="programa que deve divergir: A, B ou auto (le certificados_llm do CSV oficial)")
    ap.add_argument("--livre", type=float, default=3.0)
    ap.add_argument("--janela", type=int, default=2000000)
    ap.add_argument("--b-timeout", type=int, default=60)
    ap.add_argument("--otim", default="-O0")
    a = ap.parse_args()
    if a.teste:
        return teste(a)
    import pyarrow.parquet as pq
    linhas = {r["pair_id"]: r for r in pq.read_table(PARQ).to_pylist()}
    caminho = f"{OUT}/valida_ciclo.csv"
    novo = not os.path.exists(caminho)
    fh = open(caminho, "a", newline=""); w = csv.writer(fh)
    if novo:
        w.writerow(["pair", "lado_diverge", "div", "div_detalhe", "outro", "outro_s", "conclusao"])
    for par in a.pares:
        d = f"{OUT}/pair_{par}"; os.makedirs(d, exist_ok=True)
        bins = {}
        for lado, col in (("A", "program_1_code"), ("B", "program_2_code")):
            open(f"{d}/{lado}.c", "w").write(linhas[par][col])
            e = compila(f"{d}/{lado}.c", f"{d}/{lado}.bin", a.otim)
            if e:
                print(f"pair {par} {lado}: ERRO DE COMPILACAO\n{e}"); bins[lado] = None
            else:
                bins[lado] = f"{d}/{lado}.bin"
        dv = a.lado if a.lado in ("A", "B") else lado_do_certificado(par)
        ou = "B" if dv == "A" else "A"
        if not bins[dv] or not bins[ou]:
            w.writerow([par, dv, "ERRO_COMPILACAO", "", "", "", "NAO CONFIRMADO"]); fh.flush(); continue
        r, det = ciclo(bins[dv], a.livre, a.janela)
        print(f"pair {par} {dv}: {r} {det}", flush=True)
        o, ot = termina(bins[ou], a.b_timeout)
        print(f"pair {par} {ou}: {o} ({ot:.1f} s)", flush=True)
        if r == "CICLO" and o.startswith("TERMINA"):
            con = "CONFIRMADO: ciclo de estado em um lado e terminacao no outro"
        elif r == "TERMINOU":
            con = "REFUTADO: o programa que deveria divergir terminou"
        elif r == "CICLO":
            con = "PARCIAL: ciclo provado; o outro lado nao terminou no limite"
        else:
            con = "INCONCLUSIVO: sem ciclo na janela"
        print(f"pair {par}: {con}", flush=True)
        w.writerow([par, dv, r, det, o, f"{ot:.1f}", con]); fh.flush()

main()
