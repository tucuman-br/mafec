#!/usr/bin/env bash
echo "== sistema ==";     lsb_release -ds 2>/dev/null; uname -m
echo "== python ==";      python --version; which python
echo "== compiladores =="; gcc --version | head -1; clang --version | head -1
echo "== esbmc ==";       esbmc --version 2>&1 | head -1
echo "== pacotes python =="
python - <<'PY'
import importlib
for m in ("z3", "pydantic", "typer", "clang.cindex"):
    try:
        mod = importlib.import_module(m)
        extra = mod.get_version_string() if m == "z3" else ""
        print(m, "OK", extra)
    except Exception as e:
        print(m, "FALHOU:", e)
PY
