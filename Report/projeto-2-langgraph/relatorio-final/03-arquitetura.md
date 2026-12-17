# Arquitetura geral

## Visão do sistema

```text
 Streamlit (:8501) ──SSE──▶ API FastAPI (:8000) ─────────┐
                                                         ├─▶ supervisor (o mesmo grafo)
 Streamlit (:8502) ──SDK──▶ LangGraph Agent Server (:8123) ┘        │
                            assistants · threads · runs            │ A2A
                                                                   ▼
 PostgreSQL + pgvector ◀── base de conhecimento ──── Research Agent (:8001)
 Redis                  ◀── fila do Agent Server               │
 SQLite                 ◀── conversas, snapshots, auditoria    └─▶ CoinPaprika
 Ollama                 ◀── modelo e embeddings
 LangSmith              ◀── traces, avaliações, feedback
```

A API e o Agent Server montam o supervisor pela mesma função (`compile_supervisor`). O que muda é quem guarda o estado: SQLite na API, PostgreSQL no Agent Server.

## O grafo

```text
pergunta → intake/plan ─┬─ direta   → agente único (ReAct com verificação própria) ─────────────┐
                        └─ delegada → pesquisa (A2A) → verificação → revisão (no máximo 1)      │
                                                                     → composição ──────────────┤
                                                                                                ▼
                                              entrega ◀─ aprovar/editar/rejeitar ◀─ revisão humana
                                                                                  (interrupt, se houver risco)
```

| Componente | Papel |
|----------------------|------------------------------------------------------------------|
| Supervisor | Decide a rota por regra, delega, decide a revisão e compõe a resposta por código |
| Agente único | Grafo ReAct para perguntas simples: ferramentas, evidência, verificação e uma correção |
| Research Agent | Coleta evidência com ferramentas, em processo separado, e devolve achados estruturados |
| Verification Agent | Compara cada afirmação com a evidência, confere a lógica, a idade dos dados e as lacunas |
| Revisão humana | Pausa a execução quando há risco; o revisor aprova, rejeita ou edita |

## Duas ideias que organizam o desenho

**O modelo redige; o código decide.** Com um modelo de 2B, o roteamento, o limite de revisões, a composição final e o escalonamento são regras em código. O modelo escolhe ferramentas, escreve respostas e julga afirmações em linguagem natural.

**Estado compartilhado mínimo.** Os agentes trocam só contratos Pydantic. Mensagens internas, chamadas de ferramenta e contexto de recuperação ficam no agente que os produziu.
