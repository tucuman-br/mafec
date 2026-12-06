# Experimento: invariantes erradas de propósito (portão dinâmico)

Cada arquivo propõe, para o par 019, uma invariante ou variante errada, via `--oracle`:

| arquivo | defeito | com portão | sem portão |
|---|---|---|---|
| extra_falso.json | invariante correta + conjunto falso `i <= 3` | o conjunto é descartado e a prova fecha | espera-se falha de STEP no ESBMC |
| toda_falsa.json | todos os conjuntos relevantes falsos | rejeitada sem chamar o ESBMC | espera-se falha de INIT no ESBMC |
| variante_ruim.json | invariante correta, variante `i` (não decresce) | rejeitada sem chamar o ESBMC | espera-se falha de TERM |

Comandos (na raiz do repositório):

    mafec loopcheck benchmarks/pairs/pair_019 --sem-base --oracle experimentos/invariante_errada/CASO.json
    mafec loopcheck benchmarks/pairs/pair_019 --sem-base --sem-portao --oracle experimentos/invariante_errada/CASO.json
