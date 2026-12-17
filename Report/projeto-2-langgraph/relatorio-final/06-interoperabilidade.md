# Stage 3: interoperabilidade e governança (Etapas 14 a 19)

## O que mudou

- **A2A.** O agente de pesquisa virou um serviço próprio, com Agent Card, tarefas com status e artefato validado nos dois lados. O protocolo ACP ficou de fora por decisão do enunciado.
- **Streaming.** A execução é transmitida por SSE com eventos públicos, sem mensagens privadas dos agentes, e termina num relatório estruturado.
- **Revisão humana.** O grafo pausa com `interrupt()` e retoma com a decisão de um revisor autenticado. Uma edição do revisor também é verificada contra a evidência antes da entrega.
- **Concorrência.** Uma segunda pergunta na mesma thread recebe 409; threads diferentes rodam em paralelo.
- **Governança.** Cada agente tem lista fechada de ferramentas, limites e timeouts. Há defesa contra injeção de prompt, recusa de transações e de pedidos de chave, monitores e auditoria.

## Demonstração real

| Cenário | Resultado |
|------------------------------|----------------------------------------------------------|
| Delegação e aprovação | Entregue após a decisão; pergunta concorrente recusada com 409; decisão sem token recusada com 401 |
| Edição pelo revisor | Frases do revisor sem apoio na evidência saíram marcadas como não confirmadas |
| Injeção na pergunta | Detectada, escalada e rejeitada; nenhuma análise entregue |
| Pedido de transação | Recusado sem chamar o modelo |
| Research Agent parado | Falha declarada; a aprovação humana não transformou a falha em sucesso |

Na primeira rodada, a injeção só tinha sido detectada pelo Research Agent, e o revisor não via o motivo do alerta. O supervisor passou a examinar a pergunta também.

## Limites assumidos

O registro de concorrência da API fica em memória, o que exige um único processo. Não há autenticação entre os agentes, que dependem da rede interna do Compose. A detecção de injeção usa padrões de texto, então paráfrases novas passam; a defesa final é a verificação somada ao revisor.
