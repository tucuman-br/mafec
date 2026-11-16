## D19. C1 pelo AST JSON do clang, sem bindings Python (Etapa 4b)
`clang -fsyntax-only -Xclang -ast-dump=json` mais uma varredura do pré-processador. Não depende do
pacote Python do libclang (versão e caminho variam) e roda dentro do sandbox. O arquivo de cada nó é
rastreado como o próprio clang o imprime (o `file` só aparece quando muda), para ignorar declarações
de cabeçalhos. Risco: o formato do JSON pode mudar entre versões do clang (testado em 18; sua máquina
tem 21): os testes de C1 detectam.
Rejeições: contrato (nome, retorno, parâmetros), asm, global mutável, `static` local, recursão,
chamada a função não definida no arquivo, chamada indireta, `#include` fora de stdint/limits/stdbool,
`#if*`, `#pragma`, `#line`, `#undef`, `#define` de palavra-chave/função/parâmetro, identificadores
`__ESBMC*`/`__VERIFIER*`/`__CPROVER*`, colisão de helpers (D3). `#ifdef __ESBMC__` é o ataque típico:
o verificador veria um código e a execução outro (T3).

## D20. Sandbox real com bubblewrap (T9)
Compilação e execução de código não confiável (replay e enumeração) rodam em `bwrap --unshare-all`:
/usr e /lib* só leitura, /tmp novo, ambiente limpo, sem rede, sem $HOME, só o workdir gravável, morte
junto com o pai. `mafec preflight` testa o isolamento de fato (não lê arquivo fora do workdir, não
escreve fora, sem rede). Sem bwrap com `mode = "bwrap"`: erro, nunca degradação silenciosa.
Limite: o kernel é compartilhado; bwrap não é uma VM.

## D21. C4: perfis de sanitizer e classificação do UB
UB = união de (compilador x perfil), perfis `ubsan` e `asan` (`-fsanitize=address,undefined`).
ASan não usa RLIMIT_AS (reserva muito espaço virtual); o limite é `hard_rss_limit_mb` e CPU. Perfil
que não linka é descartado e anotado, nunca vira falha do programa. Esgotar recurso não é UB.
O UB observado é classificado (signed-overflow, div-zero, shift, out-of-bounds, null-deref,
use-after-free...) e a classe aparece no relatório do C2.

## D22. ESBMC fora do sandbox por padrão
O ESBMC só lê o C (não executa), então `[sandbox] esbmc = false`. Resíduo: bug no frontend dele ao
analisar entrada hostil. Ligue `esbmc = true` se o binário e as libs estiverem sob /usr (o
preflight testa). C1 reduz a superfície (sem #include arbitrário).

## D23. Riscos residuais de T9 (documentados)
Kernel compartilhado; frontend do clang/ESBMC; comentários com instruções ao LLM são só dica
de classe C (a defesa real é a Etapa 5: o LLM nunca recebe comentários, ver `strip_comments`).
