#!/usr/bin/env bash
# Confere se as flags usadas em configs/mafec.toml existem no seu ESBMC.
H="$(esbmc --help 2>&1)"
for f in --unwind --timeout --z3 --bitwuzla --overflow-check --unsigned-overflow-check \
         --ub-shift-check --no-bounds-check --no-pointer-check --no-div-by-zero-check \
         --no-unwinding-assertions --partial-loops; do
  if grep -q -- "$f\b" <<<"$H"; then echo "OK        $f"; else echo "AUSENTE   $f"; fi
done
echo
echo "== linhas de ajuda sobre unwind e loops =="
grep -iE "unwind|partial-loops" <<<"$H" | head -12
echo
echo "== pré-checagem das flags da configuração =="
mafec preflight
