"""Pré-checagem com um 'esbmc' falso: flag inexistente deve ser erro de configuração."""
import os
import stat
import tempfile
from pathlib import Path

from mafec.config import Config
from mafec.solvers.preflight import preflight

FAKE = """#!/usr/bin/env bash
for a in "$@"; do
  if [ "$a" = "--bad" ]; then echo "ERROR: Invalid command line: unrecognised option '--bad'"; exit 1; fi
done
echo "VERIFICATION SUCCESSFUL"
"""


def test_preflight_reports_bad_flag_not_not_proven():
    d = Path(tempfile.mkdtemp())
    fake = d / "esbmc"
    fake.write_text(FAKE)
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    cfg = Config(esbmc=str(fake), work_dir=d / "tmp", log_dir=d / "logs",
                 flags_equiv=["--no-bounds-check"], flags_ub=["--bad"])
    res = {n: (ok, m) for n, ok, m in preflight(cfg)}
    assert res["equiv"][0] is True
    assert res["ub"][0] is False and "unrecognised option" in res["ub"][1]
