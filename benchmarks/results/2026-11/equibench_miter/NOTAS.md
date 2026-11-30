# EquiBench DCE: miter de programa completo no ESBMC

- ESBMC 8.6.0 nao define `__ESBMC__`. O script usa `-D__EQB_VERIF__`. Rodadas anteriores a essa correcao verificaram o main nativo e foram descartadas.
- Custo medido (pares 0 e 7, unwind 500/2000): cerca de 1 s por par.
- Par 7 (nao equivalente): refutado na sequencia de escritas em csmith_sink_, igual a execucao nativa.
- Par 0 (equivalente): falsa diferenca em g_75. Causa isolada em /scripts/s0_bitfield_memcmp.c: memcmp de structs com bitfields falha no ESBMC (V0 e V1); volatile e padding nao influenciam (V2 e V3 passam).
- Limitacao: globais ptr/ign nao sao comparadas no ESBMC; um SUCCESSFUL cobre o sink e as globais comparadas.
- Proximo passo: comparar structs campo a campo em vez de memcmp.
