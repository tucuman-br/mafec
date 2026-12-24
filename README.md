# MAFEC

**MAFEC** (*Multi-Agent Formal Equivalence Checking*) é um protótipo de **verificação formal da equivalência computacional entre programas C**, orientado à **segurança da conclusão**. Os grandes modelos de linguagem (LLMs) atuam apenas como **proponentes não confiáveis**: toda decisão relevante para o veredito cabe a uma base confiável reduzida, composta por um codificador determinístico (*miter* em C), pelo **ESBMC** com os *solvers* **Z3** e **Bitwuzla** e pela **execução nativa** em ambiente isolado (*sandbox*).

Este projeto acompanha a pesquisa desenvolvida no Programa de Pós-Graduação em Engenharia Elétrica (PPGEE) da Universidade Federal do Amazonas (UFAM).

---

## Motivação

O erro mais grave em um verificador de equivalência é o **falso positivo**: declarar equivalentes dois programas que divergem. Estudos recentes mostram que de 19% a 35% das refatorações geradas por LLMs não são equivalentes às originais, e a concordância entre modelos não constitui prova. O MAFEC parte do princípio de projeto **"os agentes propõem e os verificadores decidem"**: nenhuma conclusão sobre a corretude depende exclusivamente do julgamento de uma LLM.

---

## Principais funcionalidades

- *Miter* determinístico em C e verificação limitada de modelos com o ESBMC, em dois *solvers* (Z3 e Bitwuzla);
- Tratamento do comportamento indefinido (*undefined behavior*, UB) como **evento observável**;
- Reprodução concreta de contraexemplos e execução nativa sob UBSan/ASan, em *sandbox* (`bubblewrap`);
- Dois modos: **modo função** e **modo de programa inteiro** (compara o estado final das globais e a sequência de escritas observáveis);
- **Certificado de divergência**: uma LLM propõe uma pré-condição φ para um laço que não termina; a proposta só vale após filtros dinâmicos e prova pelo ESBMC em dois *solvers*;
- Política de decisão conservadora, com classes de confiança (A, B e C);
- Veredito em quatro valores:
  - `equivalent`
  - `not_equivalent`
  - `inconclusive`
  - `not_proven`

---

## Estrutura do projeto

```text
.
├── configs/                 configurações (mafec.toml, policy.toml, certificados)
├── docs/
│   ├── REPRODUCIBILITY.md   como reproduzir o experimento e a validação externa
│   ├── decisions*.md        decisões de projeto
│   └── proposta/            proposta de pesquisa
├── results/equibench/       tabelas finais do experimento (EquiBench DCE)
├── scripts/
│   ├── equibench_*.py       execução, comparação e consolidação no EquiBench
│   └── validacao/           auditoria e validação externa (independentes do MAFEC)
├── src/mafec/               implementação (agents, auditor, encoder, ir, llm,
│                            replay, solvers, baselines, benchmark, groundtruth)
└── tests/                   testes unitários e de integração
```

---

## Requisitos

- Python 3.10 ou superior (os experimentos usaram 3.14.4);
- ESBMC 8.6.0, com os *solvers* Z3 e Bitwuzla;
- gcc, clang e `bubblewrap`;
- Para a comparação e a validação externa: CPAchecker 4.2.2, UAutomizer e CBMC 6.6.0;
- Chaves de API dos provedores de LLM (Claude, Gemini e OpenAI), apenas para o agente de divergência.

Configuração das chaves: copie `.env.example` para `.env` e preencha. **O `.env` nunca deve ser versionado.**

---

## Instalação

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
pip install -e ".[llm]"
pip install -e ".[dev]"
```

O núcleo instala `z3-solver`, `pydantic`, `typer` e `libclang`; a extra `llm` instala o provedor Gemini (`google-genai`) e a extra `dev`, o `pytest`. Depois da instalação, o comando `mafec` fica disponível no ambiente virtual.

---

## Uso

A interface de linha de comando é o `mafec`; `mafec --help` lista os comandos e `mafec COMANDO --help` descreve as opções de cada um. Principais comandos:

| Comando | Função |
|---|---|
| `preflight` | confere se o ESBMC aceita as flags e se o *replay* (compiladores e UBSan) funciona |
| `check` | verifica um par de programas (ESBMC sobre o *miter* e reprodução C2), ou o auditor completo com `--audit` |
| `c1` | verificação estrutural (AST e pré-processador) dos dois programas, sem *solver* |
| `run` | auditor no domínio completo, com relatório condicional do contrato inferido |
| `loopcheck` | auditor com prova de laço por invariante (a LLM ou a mineração propõe; o ESBMC decide) |
| `bench`, `bench-loops` | rodam o *benchmark* de pares e de pares que exigem invariante de laço |
| `truth-all`, `verify-labels`, `mutate`, `label-mutants` | verdade-terreno por enumeração e geração de mutantes |
| `llm-check` | chamada mínima a cada provedor configurado (confere chave, modelo e rede) |

O modo de programa inteiro e a avaliação no EquiBench usam os scripts `scripts/equibench_*.py`, descritos em [`docs/REPRODUCIBILITY.md`](docs/REPRODUCIBILITY.md).

---

## Testes

```bash
pytest
```

---

## Avaliação experimental (EquiBench DCE)

A avaliação foi conduzida no modo de programa inteiro sobre os **400 pares** da categoria DCE (*dead code elimination*) do EquiBench (programas gerados pelo Csmith). A referência é a **execução nativa** do *miter*, e não o rótulo do *benchmark*: 228 pares com observáveis iguais, 143 com observáveis diferentes e 29 sem referência (a execução nativa não termina).

| Sistema | Acertos (371 pares com referência) | FP | FN | Sem veredito |
|---|---|---|---|---|
| MAFEC com LLM | 368 (99,2%) | 0 | 0 | 3 |
| MAFEC sem LLM | 368 | 0 | 0 | 3 |
| CPAchecker (120 s) | 12 (3,2%) | 0 | 1 | 358 |
| UAutomizer (120 s) | 1 (0,3%) | 0 | 0 | 370 |

FP: falso positivo (programas que divergem declarados equivalentes); FN: falso negativo (programas de observáveis iguais declarados não equivalentes).

- A contribuição das LLMs concentra-se nos programas que não terminam: o certificado de divergência reduziu os pares sem resposta de 29 para 7, sem introduzir erro mensurável.
- **Validação externa:** dos 148 vereditos `not_equivalent`, 145 foram confirmados por ferramentas externas ao MAFEC, 2 por inspeção e 1 permanece pendente. As φ certificadas foram revalidadas pelo CBMC (35 de 35), e em subconjunto pelo CPAchecker e pelo UAutomizer, sem discordância.
- O CPAchecker e o UAutomizer não verificam equivalência; receberam o mesmo *miter* de programa inteiro, e a diferença se deve sobretudo à taxa de decisão.

Detalhes, comandos e a lista de limitações estão em [`docs/REPRODUCIBILITY.md`](docs/REPRODUCIBILITY.md).

---

## Limitações e pendências

- Pares 138 e 139: a consulta de UB aborta no ESBMC 8.6.0 e o veredito fica `not_proven`;
- Par 281: UB no programa B não apontado pelo estágio de UB do MAFEC (pendente, possível correção futura);
- 41 pares com rótulo `not_equivalent` e observáveis iguais na execução nativa: os resultados são reportados com e sem eles;
- A contribuição das LLMs medida é, na prática, a do Claude (Gemini e OpenAI com cota esgotada);
- A evidência cobre uma categoria (DCE) de um *benchmark*; as demais categorias e programas escritos por humanos não foram avaliados.

---

## Publicações

Caso utilize este projeto em trabalhos acadêmicos, cite:

```bibtex
@misc{teixeira2026mafec,
  title  = {Verificação Formal da Equivalência Computacional entre Programas C
            Assistida por Grandes Modelos de Linguagem como Proponentes Não Confiáveis},
  author = {Teixeira, Wesley Vitorino},
  school = {PPGEE -- Universidade Federal do Amazonas},
  year   = {2026},
  url    = {https://github.com/tucuman-br/mafec}
}
```

---

## DOI

O DOI desta versão ainda não foi registrado.

---

## Licença

Este projeto é distribuído sob a licença **MIT**.

Consulte o arquivo **LICENSE** para mais informações.

---

## Autor

- **Wesley Vitorino Teixeira**

---

## Como contribuir

Contribuições são bem-vindas: relatos de problemas (*Issues*), correções, melhorias na documentação e novos casos de teste.

---

## Agradecimentos

Este projeto foi desenvolvido no âmbito do **Programa de Pós-Graduação em Engenharia Elétrica (PPGEE)** da **Universidade Federal do Amazonas (UFAM)**, como parte da pesquisa em Aplicações de Controle Automático, Inteligência Computacional e Segurança Cibernética em especial na verificação formal de programas C com apoio de LLMs.

## Contato

Em caso de dúvidas, sugestões ou relatos de problemas, utilize a área de **Issues** deste repositório no GitHub.
