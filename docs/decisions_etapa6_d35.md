# D35-D36 (Etapa 6): pré-filtro nativo e disjuntor de provedor

## Resultados que os motivaram (bench-contract, 18 pares sem laço-only, Gemini + Claude, D34)
- falsa equivalência 0/8 (meta 0). Ablação: SE o contrato inferido fosse aceito, 5/8 seriam falsas equivalências
  (pares 003, 004, 009, 010, 015); o contrato inferido escondeu divergência real em 6/18 pares.
- 16/18 conforme o esperado; os 2 restantes são `not_proven` no domínio completo (custo em cobertura):
  pair_001 (x*2 x x+x: os dois têm o MESMO UB em ~2^31 entradas; as regiões de UB não cabem na enumeração
  exaustiva, D14) e pair_005 (laço: a divergência fora do contrato exige 46341 iterações, fora do alcance do
  ESBMC limitado; o LLM gastou 392 s tentando provar invariantes inválidas no domínio completo).
- tempo: 16m53 de relógio para 1m56 de CPU: o resto foi latência dos LLMs (Gemini 40-100 s por resposta) e
  repetição de HTTP 429 por COTA esgotada (~50 s por chamada, sem chance de sucesso).

## D35. Pré-filtro de divergência nativa no domínio completo
Antes do ESBMC e do LLM, `native_divergence` roda a enumeração nativa em amostra de borda (UBSan, sandbox).
Se acha divergência, ela só vira veredito se o replay C2 (compiladores x perfis) a CONFIRMAR; vira
`not_equivalent` classe A (mesma regra D7 de um contraexemplo do solver). Sem confirmação, é ignorada.
Um contraexemplo concreto reproduzido é sólido em qualquer domínio. Efeito: pares com divergência rasa para a
execução (mas funda para o ESBMC limitado, como o pair_005) deixam de gastar minutos em invariantes.

## D36. Disjuntor de provedor
HTTP 429 cujo corpo cita "quota" ou "billing" não é repetido (esperar não resolve) e desativa o provedor
até o fim do processo (`_DEAD`), pois o `bench` cria clientes novos por par. Respostas em cache continuam
valendo. O portfólio segue com o outro provedor; o motivo fica registrado no relatório. Falhas transitórias
(429 sem cota, 500, 502, 503, 504) continuam com 3 repetições (5, 15, 30 s).
