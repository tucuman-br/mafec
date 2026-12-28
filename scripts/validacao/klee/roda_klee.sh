#!/bin/bash
# uso: ./roda_klee.sh <tag>   ex.: 241B_claude_t1_step
T="$1"; D="$HOME/caicsc/compara/valida/klee"; P="$HOME/caicsc/compara/valida/phi"
[ -f "$P/${T}_sea.c.i" ] || { echo "sem $P/${T}_sea.c.i"; exit 2; }
cat "$P/${T}_sea.c.i" "$D/prelude_klee.c" > "$D/$T.i"
rm -rf "$D/out_$T"
timeout 900 docker run --rm --ulimit='stack=-1:-1' -v "$D":/w -w /w klee/klee:latest bash -lc \
  "clang -emit-llvm -c -g -O0 -Xclang -disable-O0-optnone -m64 -w $T.i -o $T.bc && klee --solver-backend=stp --silent-klee-assume --max-time=600s --max-memory=4000 --exit-on-error-type=Assert --output-dir=out_$T $T.bc" \
  > "$D/$T.klee.log" 2>&1
L="$D/$T.klee.log"
echo "== $T (rc docker=$?)"
grep -E '^KLEE: done: (completed|partially|generated)' "$L"
grep -Ei 'halt|killing|concretiz|undefined reference|error:|out of memory' "$L" | sort | uniq -c | sort -rn | head -8
ls "$D/out_$T" 2>/dev/null | grep -E '\.err$'
C=$(grep -E '^KLEE: done: completed paths' "$L" | grep -oE '[0-9]+$')
if grep -q 'KLEE: ERROR: .*phi violada' "$L"; then V=FALSE
elif grep -Eqi 'halting execution|HaltTimer|killing [0-9]+ states|KLEE: ERROR:|error:' "$L"; then V=INCONCLUSIVO
elif [ "${C:-0}" -gt 0 ]; then V=TRUE_CANDIDATO
else V=VAZIO_OU_ERRO; fi
echo "VEREDITO_KLEE=$V"
