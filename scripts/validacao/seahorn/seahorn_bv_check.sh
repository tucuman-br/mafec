#!/bin/bash
# Verifica no SeaHorn (imagem Docker local): (a) o padrao NAO gera BitVec e --bv-chc gera;
# (b) -m32 / -m64 mudam a largura dos bit-vectors (o harness exige -m64).
# Programas de teste: wrap2.c e wrap3.c (neste diretorio).
IMG=${SEA_IMAGE:-seahorn-builder}
AQUI="$(cd "$(dirname "$0")" && pwd)"
D=$(mktemp -d)
cp "$AQUI/wrap2.c" "$AQUI/wrap3.c" "$D/"
chmod -R a+rwx "$D"
docker run --rm -v "$D":/bench "$IMG" bash -lc '
cd /bench
sea fe wrap2.c -o wrap2.o.bc >/dev/null 2>&1
sea horn wrap2.o.bc -o wrap2_padrao.smt2 >/dev/null 2>&1
sea horn --bv-chc wrap2.o.bc -o wrap2_bv.smt2 >/dev/null 2>&1
for f in wrap2_padrao wrap2_bv; do echo -n "$f  ocorrencias de BitVec: "; grep -c BitVec $f.smt2; done
for m in 32 64; do
  sea fe -m$m wrap3.c -o wrap3_$m.o.bc >/dev/null 2>&1
  sea horn --bv-chc wrap3_$m.o.bc -o wrap3_$m.smt2 >/dev/null 2>&1
  echo "== -m$m (--bv-chc)"; grep -o -E "_ BitVec [0-9]+" wrap3_$m.smt2 | sort | uniq -c
done'
echo "arquivos em: $D"
