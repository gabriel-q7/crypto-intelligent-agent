# Stage 2: composição multiagente (Etapas 9 a 13)

## Desenho

Um supervisor decide se a pergunta precisa de especialistas. Se precisar, delega a um agente de pesquisa, passa o resultado a um agente de verificação, pede no máximo uma revisão e compõe a resposta. Os especialistas são subgrafos com estado privado, e só contratos estruturados cruzam a fronteira.

LangGraph foi comparado com AutoGen em documento próprio. Pesou contra o group chat o histórico comum entre agentes, que exporia observações privadas, e a escolha do próximo agente por um modelo que já falhava em seguir roteamento por instrução.

## Resultado

Três configurações responderam às mesmas perguntas: agente único (A), supervisor com pesquisa (B) e supervisor com pesquisa e verificação (C). São 6 perguntas naturais, uma execução cada, e um caso controlado em que a primeira resposta traz um preço errado plantado.

| | A: agente único | B: sem verificação | C: com verificação |
|------------------------------------------|----------------|----------------|----------------|
| Respostas aprovadas pelo juiz | 6/6 | 4/6 | 4/6 |
| Afirmações sem apoio, sem ressalva | 0 | 2 | 0 |
| Seleção de ferramentas | 0,92 | 1,00 | 1,00 |
| Tempo médio | 43,6 s | 30,9 s | 61,9 s |
| Preço errado plantado | corrigido | **entregue** | corrigido |

- **A verificação faz diferença.** Sem ela, o preço errado chega ao usuário.
- **A hierarquia não melhorou a fundamentação.** O agente único já verificava as próprias respostas e foi mais rápido. O que o supervisor acrescenta é controle explícito sobre o que sai sem confirmação, e não acurácia.

Por isso as perguntas simples continuam no agente único.

## Um problema que valeu registrar

Na primeira execução, a pesquisa escrevia as chamadas de ferramenta como texto em 5 de 6 perguntas. Variações controladas do prompt isolaram a causa numa única instrução, "frases curtas, uma por linha": 10 falhas em 10 execuções com ela, 0 em 20 sem ela. Com modelo pequeno, uma instrução de formato pode desligar uma capacidade que não parece relacionada.
