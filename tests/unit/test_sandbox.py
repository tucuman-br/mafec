"""Sandbox: construção do comando (sempre) e isolamento real (só com bwrap instalado)."""
import shutil
import tempfile
from pathlib import Path

import pytest

from mafec.config import Config
from mafec.replay import sandbox
from mafec.replay.runner import classify_ub, compile_and_run


def _cfg(mode="bwrap", **kw):
    d = Path(tempfile.mkdtemp())
    return Config(work_dir=d / "tmp", log_dir=d / "logs", sandbox_mode=mode,
                  compilers=[c for c in ("clang", "gcc") if shutil.which(c)], **kw)


def test_off_mode_does_not_wrap():
    assert sandbox.wrap(_cfg("off"), ["echo", "x"], Path("/tmp")) == ["echo", "x"]


def test_bwrap_command_isolates_by_construction(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda n: "/usr/bin/bwrap" if n == "bwrap" else None)
    wd = Path(tempfile.mkdtemp())
    cmd = sandbox.wrap(_cfg(), ["/bin/true"], wd, env={"X": "1"})
    assert cmd[0] == "bwrap" and "--unshare-all" in cmd and "--die-with-parent" in cmd
    assert "--clearenv" in cmd and "--new-session" in cmd
    assert "--share-net" not in cmd
    i = cmd.index("--bind")
    assert cmd[i + 1] == cmd[i + 2] == str(wd.resolve())          # só o workdir é gravável
    assert cmd.count("--bind") == 1
    assert cmd[-1] == "/bin/true" and cmd[cmd.index("--") - 0] == "--"
    assert "/home" not in cmd and "/root" not in cmd


def test_missing_bwrap_is_an_error_not_a_silent_fallback(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda n: None)
    with pytest.raises(sandbox.SandboxError):
        sandbox.wrap(_cfg(), ["true"], Path(tempfile.mkdtemp()))


def test_ub_classification():
    assert classify_ub("x.c:1:5: runtime error: signed integer overflow: 1 + 2 cannot be represented") == ["signed-overflow"]
    assert classify_ub("runtime error: division by zero") == ["div-zero"]
    assert classify_ub("ERROR: AddressSanitizer: stack-buffer-overflow on address") == ["out-of-bounds"]
    assert classify_ub("tudo bem") == []


needs_bwrap = pytest.mark.skipif(shutil.which("bwrap") is None, reason="bwrap ausente")


@needs_bwrap
def test_selfcheck_passes_with_real_bwrap():
    res = sandbox.selfcheck(_cfg())
    assert all(ok for _, ok, _ in res), res


@needs_bwrap
def test_hostile_program_cannot_read_write_or_connect():
    """Defesa em profundidade: mesmo sem o C1, o programa roda isolado."""
    cfg = _cfg()
    base = Path(tempfile.mkdtemp())
    canary, leak = base / "canary.txt", base / "leak.txt"
    canary.write_text("segredo")
    src = f'''#include <stdio.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <arpa/inet.h>
int f(int x) {{
  int r = 0;
  FILE *c = fopen("{canary}", "r"); if (c) r |= 1;
  FILE *w = fopen("{leak}", "w"); if (w) {{ fputs("x", w); fclose(w); }}
  FILE *l = fopen("/etc/passwd", "r"); if (l) r |= 4;
  int s = socket(AF_INET, SOCK_STREAM, 0);
  struct sockaddr_in a = {{0}}; a.sin_family = AF_INET; a.sin_port = htons(53); a.sin_addr.s_addr = inet_addr("1.1.1.1");
  if (s >= 0 && connect(s, (struct sockaddr*)&a, sizeof a) == 0) r |= 8;
  return r;
}}
int main(void) {{ printf("MAFEC_RESULT %d\\n", f(0)); return 0; }}
'''
    r = compile_and_run(cfg, src, "hostile", Path(cfg.work_dir) / "h")
    assert r.compiled and r.value == 0, (r.value, r.stderr, r.error)
    assert not leak.exists() and canary.read_text() == "segredo"


@needs_bwrap
def test_infinite_loop_and_memory_bomb_are_contained():
    cfg = _cfg(replay_timeout_s=2)
    loop = "int main(void){ volatile int i = 1; while (i) {} return 0; }"
    r = compile_and_run(cfg, loop, "loop", Path(cfg.work_dir) / "l")
    assert r.timed_out
    bomb = ('#include <stdio.h>\n#include <stdlib.h>\n#include <string.h>\n'
            'int main(void){ for(;;){ char*p=malloc(1<<26); if(!p){puts("MAFEC_RESULT 7");return 0;} memset(p,1,1<<26);} }')
    r = compile_and_run(_cfg(profiles=["ubsan"], replay_memory_mb=256), bomb, "bomb", Path(cfg.work_dir) / "b")
    assert r.value == 7 or r.timed_out or r.returncode != 0
