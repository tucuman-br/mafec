# MAFEC

A verificação da equivalência computacional entre progra mas consiste em determinar se duas implementaıes, mesmo 
estruturadas de maneiras diferentes, produzem os mesmos resultados para todas as entradas consideradas válidas. 
Testes diferenciais e verificaçao formal enfrentam limitações de cobertura e de construção de modelos semânticos,
enquanto grandes modelos de linguagem (LLMs) analisam código com fluência, mas podem errar, e a concordância entre 
modelos não constitui prova. Este trabalho propõe investigar uma arquitetura multiagente, denominada MAFEC (Multi-
Agent Formal Equivalence Checking), orientada segurana da conclusão: as LLMs atuam como proponentes não confiáveis, 
e toda decisão relevante para a corretude do veredito cabe a uma base confiável reduzida, composta por um codificador 
determinstico, solvers SMT e execuão concreta. Agentes especializados realizam análise semântica independente, comparação 
e formalizaão, e um auditor, organizado como conjunto de verificadores com poltica de decisão e classes de confiança, 
valida as correspondências entre código, representaão e fórmulas antes e depois do solver. Contraexemplos orientam o 
refinamento sob uma guarda de soundness, que impede que o refinamento mascare divergências. A pesquisa será desenvolvida 
como prova de conceito em programas C determinísticos, tendo como métrica principal a taxa de falsa equivalência, além 
de custo computacional e escalabilidade.
