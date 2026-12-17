# Fundação: do agente pronto ao grafo explícito (Etapas 0 a 5)

## StateGraph e ferramentas

O laço ReAct passou a ser um `StateGraph` com nós e arestas declarados. As 9 ferramentas do projeto 1 entraram pelo `ToolNode`, e a verificação e a correção única viraram nós. Antes, a correção era uma segunda execução completa do agente; agora é uma transição que reaproveita as mensagens do estado.

```text
manage_history → [prefetch] → agent ⇄ tools → collect_evidence → verify_response ─┬→ finalize
                                ▲                                                 │
                                └──────────────── revise_response ◀───────────────┘  (no máximo 1)
```

Nos 6 cenários reais da Etapa 2, o modelo escolheu todas as ferramentas necessárias nos 5 casos em que a escolha era dele, sem chamadas desnecessárias. Dois padrões do LangGraph exigiram ajuste: o `ToolNode` relança exceções de ferramenta, e o limite de recursão conta um passo a mais que o esperado.

## Checkpointer e threads

O estado do grafo é salvo por `thread_id` em SQLite. Uma execução interrompida continua do nó pendente, inclusive após reinício do processo, sem repetir ferramentas. Threads diferentes são isoladas. O banco de conversas do projeto 1 continua sendo a fonte oficial da conversa; o checkpoint guarda só o estado de execução.

## Gestão do histórico

Com o estado persistente, o contexto crescia a cada turno. O nó `manage_history` escolhe, dentro de um orçamento de 3.000 tokens, quais turnos anteriores o modelo vê. O recorte é por turno inteiro, o que evita chamadas de ferramenta sem resultado, e nada é apagado do checkpoint. Na conversa real de 8 turnos, a entrada chegou a 5.407 tokens e parou de crescer, abaixo do limite de 8.192.

A evidência usada na verificação passou a ser a mesma que o modelo vê. Antes, um dado correto do turno anterior saía como "não confirmado".

## Reflexion

A segunda arquitetura critica a própria resposta antes de entregá-la. A reflexão junta achados do verificador com uma crítica do modelo, e o grafo escolhe a melhor das respostas.

O resultado mais útil foi negativo: na primeira execução, a crítica do modelo pediu revisão em **5 de 5** respostas, 4 delas já corretas. A solução foi submeter a crítica a uma validação por código, que descarta repetições e acusações sem fundamento. Com ela, 3 das 5 respostas ficaram sem revisão, e a revisão que sobrou em resposta já verificada acrescentou uma fonte que faltava.

**O que ficou de fora.** A comparação controlada entre ReAct e Reflexion, com as mesmas perguntas e métricas, não foi feita. Os números acima mostram que a arquitetura funciona, não que ela é melhor. O grafo Reflexion está testado, mas não é selecionável pela API.
