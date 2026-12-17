# Relatório final do Stage 4 — Produção, avaliação e monitoramento

Projeto 2 (LangGraph), Etapas 20 a 25, branch `feature/langgraph-multi-agent-supervisor`, 2026-12-05 a 2026-12-17 (UTC).
Os relatórios dos Stages 2 e 3 não foram alterados.

## 1. Resumo

O sistema multiagente passou a rodar num servidor de produção, com base de conhecimento no PostgreSQL, rastreamento de
ponta a ponta, avaliação reproduzível e monitoramento.

- A **avaliação** achou 4 defeitos no sistema e 1 no avaliador, todos corrigidos.
- O **monitoramento** achou um erro que a avaliação não via: respostas certas entregues como não confirmadas. Foi
  diagnosticado pelo trace e corrigido.
- Os mesmos traces mostraram **outros defeitos, ainda abertos**. Alguns terminam com status de sucesso e não geram alerta.

## 2. O que foi entregue

| Requisito | Entrega | Documento |
|---|---|---|
| Implantação com assistants, threads e runs | LangGraph Agent Server com PostgreSQL e Redis; 4 assistants do mesmo grafo | [deployment-agent-server.md](deployment-agent-server.md) |
| Autorização | Dono por thread; só revisor decide revisões; o cliente não desliga a revisão humana | idem |
| Vector store de produção | PostgreSQL + pgvector, mesmo top-k do Chroma em 9 de 9 consultas | [vector-store-decision.md §10](../vector-store-decision.md) |
| Rastreamento | Um trace por execução, atravessando o A2A; decisão humana como feedback | [langsmith-observability.md](langsmith-observability.md) |
| Avaliação em três granularidades | 18 exemplos, 15 avaliadores automáticos | [multi-agent-evaluation-stage4.md](multi-agent-evaluation-stage4.md) |
| Monitoramento e erro real | Monitor por traces; incidente com causa, correção e prova | [production-incident.md](production-incident.md) |

## 3. Avaliação

| Experimento | Resposta | Passo | Trajetória |
|---|---|---|---|
| Com verificação, v1 | 0,831 | 0,959 | 0,812 |
| Com verificação, v2 (após as correções da Etapa 23) | 0,892 | 0,968 | 0,935 |
| Com verificação, v3 (após a correção da Etapa 24) | 0,901 | 0,968 | 0,956 |
| Sem verificação, v2 | 0,892 | 0,891 | 0,767 |

Com e sem verificação, a nota média da resposta é quase a mesma. A diferença está no caso com preço errado plantado: sem
verificação, o valor falso chega ao usuário. A média esconde justamente o caso que mais importa.

## 4. O incidente

O usuário perguntava a variação do ETH em 14 dias, a ferramenta calculava −18,09%, e a verificação dizia que o número não
tinha apoio. O cálculo ficava fora das evidências comparadas. Depois da correção, o replay das mesmas entradas mudou 4 de
66 afirmações, todas verdadeiras. Ao vivo, as 3 execuções que usaram a ferramenta de cálculo saíram certas e confirmadas.

O dataset da Etapa 23 não pegava esse erro porque não tem pergunta que peça uma variação calculada sobre um histórico
longo.

## 5. Segurança da revisão humana

Um cliente comum conseguia desligar a revisão humana por três caminhos: configuração do run, `command` e configuração
guardada na thread. Os três foram reproduzidos, fechados e testados de novo no servidor de produção.

## 6. Limitações

- **Tráfego sintético.** Não houve usuários reais, e as aprovações do tráfego foram automáticas.
- **Sem anotação humana.** A fila foi criada com 18 execuções, e nenhuma foi anotada.
- **Juiz igual ao agente.** As notas do LLM são indicativas.
- **Amostras pequenas.** Diferenças de centésimos não são significativas.
- **Falhas silenciosas.** Resposta vazia e conta não feita podem sair como `complete`.
- **Monitor sob demanda.** Sem alerta automático.
- **Ambiente local.** Sem alta disponibilidade, backup ou teste de carga.

## 7. Próximos passos

1. Marcar resposta vazia como falha, não como `complete`.
2. Calcular variações e conversões de valor por código.
3. Levar as perguntas do incidente e da seção 6 do [diário](../../Report/projeto-2-langgraph/etapa-24-monitoramento-erro-real.md)
   para o dataset de avaliação.
4. Fazer a anotação humana da fila já criada.
5. Stage 5: roteador, consenso entre verificadores, watchdog e especialistas menores.
