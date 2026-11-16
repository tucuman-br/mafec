"""Sandbox real (Etapa 4b, ameaça T9): bubblewrap sem rede, sem acesso ao $HOME e ao resto do disco.

O que o programa não confiável enxerga: /usr, /bin, /lib* somente leitura, um /tmp novo (tmpfs),
/dev e /proc novos, e o diretório de trabalho do par (leitura e escrita). Namespaces separados de
usuário, rede, PID, IPC e UTS (`--unshare-all`), ambiente limpo, nova sessão (sem TIOCSTI) e morte junto
com o processo pai. Os rlimits de CPU, memória e arquivo continuam valendo (aplicados ao bwrap e herdados).

Modo "off" existe só para testes de biblioteca; o CLI lê `[sandbox] mode = "bwrap"` e o preflight
falha (exit 2) se o bwrap não funcionar. Nunca há degradação silenciosa.
LIMITAÇÃO: o kernel é compartilhado (bwrap não é uma VM); uma falha de kernel/namespace escapa.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from mafec.config import Config

_SYS_DIRS = ("/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32")
_ETC_TRY = ("/etc/ld.so.cache", "/etc/ld.so.conf", "/etc/ld.so.conf.d", "/etc/alternatives")


class SandboxError(RuntimeError):
    pass


def enabled(cfg: Config) -> bool:
    return cfg.sandbox_mode == "bwrap"


def bwrap_cmd(cfg: Config, cmd: list[str], workdir: Path, env: dict[str, str] | None = None,
              extra_ro: tuple[str, ...] = ()) -> list[str]:
    a = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--clearenv"]
    base = {"PATH": "/usr/bin:/bin", "HOME": "/tmp", "LC_ALL": "C"}
    for k, v in {**base, **(env or {})}.items():
        a += ["--setenv", k, v]
    a += ["--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp"]
    for d in _SYS_DIRS:
        if os.path.islink(d):
            a += ["--symlink", os.readlink(d), d]
        elif os.path.isdir(d):
            a += ["--ro-bind", d, d]
    for f in _ETC_TRY:
        a += ["--ro-bind-try", f, f]
    for p in extra_ro:
        a += ["--ro-bind", p, p]
    wd = str(Path(workdir).resolve())
    a += ["--bind", wd, wd, "--chdir", wd, "--"]
    return a + [str(c) for c in cmd]


def wrap(cfg: Config, cmd: list[str], workdir: Path, env: dict[str, str] | None = None,
         extra_ro: tuple[str, ...] = ()) -> list[str]:
    """Devolve o comando a executar: embrulhado no bwrap se o sandbox está ligado."""
    if not enabled(cfg):
        return list(cmd)
    if shutil.which("bwrap") is None:
        raise SandboxError("sandbox.mode = 'bwrap', mas o bwrap não está instalado (sudo apt install bubblewrap)")
    Path(workdir).mkdir(parents=True, exist_ok=True)
    return bwrap_cmd(cfg, cmd, workdir, env, extra_ro)


def esbmc_extra_ro(cfg: Config) -> tuple[str, ...]:
    """Para rodar o ESBMC no sandbox: libera (só leitura) o diretório real do binário se estiver fora de /usr."""
    real = Path(cfg.esbmc).resolve()
    if str(real).startswith("/usr/"):
        return ()
    return (str(real.parent),)


def selfcheck(cfg: Config) -> list[tuple[str, bool, str]]:
    """Confere que o sandbox funciona e ISOLA de fato (não só que roda)."""
    out: list[tuple[str, bool, str]] = []
    if not enabled(cfg):
        return [("sandbox", True, "desligado (sandbox.mode = off): NÃO use com código não confiável")]
    if shutil.which("bwrap") is None:
        return [("sandbox", False, "bwrap ausente (sudo apt install bubblewrap)")]
    base = Path(cfg.work_dir) / "sandbox_selfcheck"
    wd = base / "wd"
    wd.mkdir(parents=True, exist_ok=True)
    canary = base / "canary.txt"                      # fora do workdir: não pode ser visto
    canary.write_text("segredo", encoding="utf-8")
    leak = base / "leak.txt"
    leak.unlink(missing_ok=True)

    def sh(script: str, timeout: int = 20) -> subprocess.CompletedProcess:
        return subprocess.run(wrap(cfg, ["/bin/sh", "-c", script], wd), capture_output=True,
                              text=True, timeout=timeout, env={"PATH": "/usr/bin:/bin"})

    try:
        r = sh("echo ok > inside.txt && cat inside.txt")
        out.append(("sandbox: executa e escreve no workdir", r.returncode == 0 and "ok" in r.stdout,
                    r.stderr.strip()[-120:]))
        r = sh(f"cat {canary}")
        out.append(("sandbox: não lê arquivo fora do workdir", r.returncode != 0 and "segredo" not in r.stdout, ""))
        r = sh(f"echo x > {leak}")
        # o bwrap cria as pastas-pai do workdir num tmpfs: escrever ali "funciona" dentro do sandbox, mas
        # some ao sair. O que importa é que NADA chegue ao disco real.
        out.append(("sandbox: nada escrito fora do workdir chega ao disco", not leak.exists(), ""))
        home, wdr = Path.home().resolve(), wd.resolve()
        try:
            expected = {wdr.relative_to(home).parts[0]}      # só o caminho até o workdir (pastas vazias)
        except ValueError:
            expected = set()
        r = sh(f"ls -A {home} 2>/dev/null")
        seen = set(r.stdout.split())
        out.append(("sandbox: conteúdo do $HOME não visível", seen <= expected,
                    "" if seen <= expected else f"visível: {sorted(seen - expected)}"))
        if shutil.which("bash"):
            r = subprocess.run(wrap(cfg, ["/bin/bash", "-c", "exec 3<>/dev/tcp/1.1.1.1/53"], wd),
                               capture_output=True, text=True, timeout=15, env={"PATH": "/usr/bin:/bin"})
            out.append(("sandbox: sem rede", r.returncode != 0, ""))
    except (subprocess.TimeoutExpired, SandboxError, OSError) as e:
        out.append(("sandbox", False, f"falha no teste: {e}"))
    return out
