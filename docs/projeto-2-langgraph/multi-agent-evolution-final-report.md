# Relatório final — Crypto Intelligence Agent, Stage 2: composição multiagente

| | |
|---|---|
| **Projeto** | Projeto 2 (LangGraph), Stage 2 — Etapas 9 a 13 |
| **Período** | 2026-11-28 a 2026-11-29 (UTC) |
| **Branch** | `feature/langgraph-multi-agent-supervisor`, a partir de `667742c` (`feature/langgraph-stategraph-agent`) |
| **Ambiente** | Docker Compose, CPU sem GPU; Ollama `gemma4:e2b` (`OLLAMA_NUM_CTX=8192`); langgraph 1.2.20, langgraph-prebuilt 1.1.1, langgraph-checkpoint-sqlite 3.1.3, langchain-core 1.7.6 |
| **Diário** | [Report/projeto-2-langgraph/](../../Report/projeto-2-langgraph/) (Etapas 9 a 13) |

Este relatório é separado do relatório final do projeto 2 (Etapa 8, `final-report.md`, pendente quando este foi
escrito; concluída em 2026-12-16) e não o substitui.

## 1. Resumo

O agente de criptoativos ganhou uma arquitetura hierárquica em LangGraph: um **supervisor** (grafo pai com
checkpointer) que decide se a pergunta precisa de especialistas, delega a um **agente de pesquisa** e a um **agente de
verificação** (subgrafos com estado privado), pede no máximo **uma revisão** e compõe a resposta por código. Perguntas
simples continuam no grafo ReAct de agente único do projeto 2, sem mudança. Nada foi duplicado: ferramentas,
verificador NLI local, memória Mem0, checkpointer e regras de falha do projeto-base são reaproveitados.

Resultados reais (uma execução por pergunta, `gemma4:e2b` em CPU):

- **Caso controlado** (primeira resposta com preço errado, dado de teste): sem verificação (B) o erro é entregue; com
  verificação (C) a contradição é detectada, a pesquisa revisa e a resposta entregue passa a ser o valor da
  observação real.
- **Perguntas naturais:** C eliminou as afirmações não sustentadas entregues sem ressalva (B: 2, C: 0) e usou as
  ferramentas esperadas em todos os casos (1,00 × 0,92 do agente único). **C não superou o agente único (A) em
  fundamentação** (A 6/6 respostas verificadas pelo juiz, C 4/6) e custou mais tempo (61,9 s × 43,6 s em média).
- Um problema de compatibilidade real foi encontrado e corrigido: uma instrução de formato no prompt da pesquisa
  fazia o modelo escrever as chamadas de ferramenta como texto.

## 2. Arquitetura

```text
pergunta → plan ─┬─(direct)→ single_agent (grafo ReAct do projeto 2) ───────────────────────────→ finalize
                 └─(delegate)→ manage_history → assign_research → research → verification → review
                     review ─┬─(revise, máx. 1)→ request_revision → research
                             └─(accept | accept_with_uncertainty)→ compose → finalize
research     = subgrafo: receive_task → [prefetch] → researcher ⇄ tools → collect_evidence → compile_findings
verification = subgrafo: receive_findings → check_claims → assess_evidence → compose_report
```

Código em [app/graph/multi_agent/](../../app/graph/multi_agent/) (`contracts.py`, `research.py`,
`verification.py`, `supervisor.py`, `run.py`). Detalhes: [multi-agent-architecture.md](multi-agent-architecture.md).

**Estado.** Compartilhado (`SupervisorState`, no checkpoint da thread `<sessão>:multi_agent`): pergunta, plano,
tarefa e restrições, resultado da pesquisa (achados + evidência compartilhada), relatório da verificação, contador de
revisões, decisão, resposta final, registro do protocolo e custo. Privado (`ResearchState`, `VerificationState`, só
durante a invocação): mensagens do especialista, chamadas de ferramenta com argumentos e saídas, contexto de
recuperação do RAG. A fronteira vem do desenho: cada especialista é chamado de dentro de um nó do supervisor e só o
contrato volta.

**Persistência.** O supervisor usa o `SqliteSaver` do projeto 2; os subgrafos não têm checkpointer próprio
(persistência por invocação, herdando o do pai no turno). Conversa da thread = pergunta + resposta entregue. SQLite de
conversas e Mem0 continuam com os papéis do projeto-base.

## 3. Responsabilidades dos agentes

| Agente | Faz | Não faz |
|---|---|---|
| Supervisor | Decide a rota por regra; monta a tarefa e as restrições; chama os especialistas; decide a revisão; escolhe a melhor tentativa; compõe a resposta (verificada como está; não verificada com frases contraditas removidas, não sustentadas marcadas e lacunas declaradas) | Não chama o modelo para redigir (texto novo seria afirmação não verificada) |
| Pesquisa | Laço ReAct com as 9 ferramentas do projeto-base (CoinPaprika, SQLite/Text-to-Query, Chroma/Retrieval Agent com Query Rewriting, cálculo); devolve achados com evidência candidata, evidência, fontes, incertezas e lacunas | Não vê o relatório da verificação, só as instruções que o supervisor repassa |
| Verificação | `VerificationService` do projeto-base (afirmações, checagem numérica e de consenso, NLI local, coerência lógica) + idade da evidência + lacunas; devolve afirmações sustentadas/contraditas/não sustentadas, achados lógicos, instruções acionáveis e `needs_revision` | Não reescreve a resposta |
| Agente único | O grafo ReAct do projeto 2, para perguntas simples | — |

## 4. Protocolo de cooperação

Contratos Pydantic: `ResearchTask` → `ResearchResult` → `VerificationTask` → `VerificationReport`, com `Plan` e
`ProtocolEvent`. Sequência com revisão: `route`, `research_task`, `research_result`, `verification_task`,
`verification_report`, `revision_request`, `research_task`, `research_result`, `verification_task`,
`verification_report`, `final_response`. Decisão do `review`: `accept`, `revise` (só se `revision_count` = 0) ou
`accept_with_uncertainty`. Na revisão, a pesquisa recebe as instruções, os achados anteriores e a evidência já
coletada, sem refazer a pré-consulta. Detalhes: [agent-cooperation-protocol.md](agent-cooperation-protocol.md).

## 5. Comparação de orquestradores

LangGraph foi mantido; AutoGen não foi implementado. Resumo de
[orchestrator-comparison-autogen.md](orchestrator-comparison-autogen.md):

- `SelectorGroupChat` escolhe o próximo agente com um modelo; o `gemma4:e2b` já falhava em seguir roteamento por
  instrução, e garantir a ordem exigiria um `selector_func` determinístico (o grafo reescrito numa função).
- O histórico comum do group chat exporia as observações brutas da pesquisa a todos, contra o requisito de estado
  privado; o limite de uma revisão viraria contagem de mensagens.
- LangGraph reaproveita o `StateGraph`, o checkpointer por thread, os subgrafos, os componentes e os traces do
  LangSmith já existentes. AutoGen está em modo de manutenção desde outubro de 2025 (sucessor: Microsoft Agent
  Framework).
- Custo aceito: colaboração menos dinâmica que um group chat.

## 6. Avaliação

**Método** ([multi-agent-evaluation.md](multi-agent-evaluation.md)): A = agente único (com verificação e correção
próprias), B = supervisor + pesquisa, C = supervisor + pesquisa + verificação; B e C com delegação forçada. Mesmo
modelo, ferramentas, dados e limite de iterações. Juiz igual para todos: o verificador do projeto-base reaplicado à
resposta final contra a evidência daquela configuração, mais `groundedness`, `tool_selection` e `required_tools` da
Fase 5. Seis perguntas combinando API, histórico, SQLite e base de conhecimento, e um caso controlado identificado como
dado de teste.

**Resultados (execução final, 2026-11-29 00:42–01:02 UTC):**

| Config | Juiz `verified` | Sustentadas / contraditas / não sustentadas | Não sustentadas sem marca | `tool_selection` | Tempo médio (mediana) | Tokens de entrada (média) | Revisões |
|---|---|---|---|---|---|---|---|
| A | 6/6 | 19 / 0 / 0 | 0 | 0,92 | 43,6 s (33,7) | 5.452 | — |
| B | 4/6 | 19 / 0 / 2 | 2 | 1,00 | 30,9 s (26,5) | 5.622 | 0 |
| C | 4/6 | 21 / 0 / 3 | 0 | 1,00 | 61,9 s (40,6) | 6.897 | 2 |

| Caso controlado | Resposta entregue | Juiz |
|---|---|---|
| A | US$ 59.156,32, −1,55% (corrigida pela correção única do agente) | verified |
| B | US$ 150.000,00, alta de 12,5% (erro injetado) | contradicted |
| C | US$ 59.156,32, −1,55% (verificação → revisão) | verified |

**Leitura:**

1. **Verificação (C × B):** detecta e corrige o erro controlado; nas perguntas naturais, transforma afirmações não
   sustentadas em afirmações marcadas (2 → 0 sem ressalva). Exemplo natural: "Solana utiliza Delegated Proof of Stake"
   na comparação entre redes — B entrega, C marca como não confirmado. Custo: 2× o tempo.
2. **Hierarquia inteira (C × A):** sem ganho de fundamentação nestas perguntas; o agente único já verifica e corrige,
   e responde de forma mais curta. Ganho de seleção de ferramentas (em `history+rag`, A não consultou a base de
   conhecimento; a tarefa delegada com fontes esperadas levou a pesquisa até ela). Perda de latência (+42%).
3. **Revisão:** resolveu o caso controlado (`contradicted` → `verified`); nas perguntas naturais, 0 de 2 (o modelo
   repetiu a frase apontada). Em `out-of-sources` a revisão ficou pior e a escolha da melhor tentativa entregou a
   primeira.
4. **Não há evidência, nestes dados, de que a coordenação melhore a correção factual em relação ao agente único.** O
   que ela comprovadamente acrescenta é controle explícito sobre o que é entregue sem verificação.

**Observabilidade.** Com `LANGSMITH_TRACING=true`, o trace do supervisor mostra delegação, os subgrafos
`research_agent` e `verification_agent` com tentativa, a revisão e a composição (árvore de 65 spans exportada em
[etapa-12-langsmith-injected-wrong-price-C.txt](../evidence/langgraph/etapa-12-langsmith-injected-wrong-price-C.txt)).
Sem LangSmith, o registro `protocol` dá a mesma sequência e a execução não muda.

## 7. Desafios de implementação

| Desafio | Solução | Evidência |
|---|---|---|
| Pesquisa escrevia chamadas de ferramenta como texto (5 de 6 perguntas na 1ª execução) | Diagnóstico por variantes do prompt: a linha "frases curtas, **uma por linha**" causava 10/10 vazamentos (0/20 sem ela). Formato só para a resposta depois das observações; pergunta original como mensagem humana; chamada-em-texto vira lacuna | [Etapa 12, 5.1](../../Report/projeto-2-langgraph/etapa-12-avaliacao-coordenacao.md), [variants](../evidence/langgraph/etapa-12-research-prompt-variants.jsonl) |
| Isolar estado privado sem disciplina manual | Especialistas como grafos compilados chamados dentro de nós, esquemas diferentes, contrato na fronteira, contexto do RAG removido da observação compartilhada | `test_shared_state_has_no_private_specialist_history` |
| Modelo pequeno não é confiável em JSON longo | Modelo redige; código estrutura achados, evidência, incertezas e lacunas a partir das observações | [Etapa 10, decisões](../../Report/projeto-2-langgraph/etapa-10-agentes-especialistas.md) |
| Resposta final não pode introduzir afirmação nova | Composição determinística com `cautious_answer` do projeto-base e escolha da melhor tentativa | `test_revision_limit_is_one_and_unresolved_issues_are_communicated`, `test_worse_revision_is_not_delivered` |
| Título "ACHADOS:" copiado do prompt para a resposta | Prompt reescrito + remoção determinística | `test_research_drops_a_copied_section_title` |

## 8. Testes

- Offline: **502 passed**, 52 deselected (baseline 469; 33 novos em
  [tests/unit/test_multi_agent.py](../../tests/unit/test_multi_agent.py); os 469 anteriores sem alteração), cobrindo
  roteamento e delegação, saídas dos especialistas, protocolo, limite de revisão, isolamento do estado privado,
  persistência do pai e threads, configuração B, regressões do agente único/ReAct e compatibilidade da API.
- Integração: [tests/integration/test_multi_agent_live.py](../../tests/integration/test_multi_agent_live.py), 7 passed
  na execução final (1.179 s).

## 9. Limitações

1. **Amostra pequena:** uma execução por pergunta (7 perguntas). Comportamento, não taxa.
2. **Juiz = verificador do projeto-base:** herda os erros do NLI local (frases de limitação tratadas como afirmação;
   uma afirmação sobre o halving errado foi sustentada pela base).
3. **Roteamento por regex:** perguntas complexas fora dos padrões vão ao agente único.
4. **Revisão pouco eficaz com o modelo de 2B** em erros naturais (0/2).
5. **Latência:** C ≈ 2× B e +42% sobre A; tokens do verificador não medidos.
6. **Composição cautelosa perde formatação** (tópicos viram frases corridas).
7. **Avaliador `groundedness` não conta `get_price_history`.**
8. **Supervisor fora da API e do Streamlit:** a seleção da arquitetura na aplicação é a Etapa 7 do projeto 2, fora do
   escopo do Stage 2; endpoints e esquemas ficaram inalterados. (Nota de 2026-12-17: resolvido no Stage 3, rotas
   `/multi-agent/...`, e no Stage 4, Agent Server.)

## 10. Conclusão

O Stage 2 entrega a arquitetura pedida — supervisor, pesquisa e verificação em grafos separados, contratos
estruturados, fronteira de estado testada, revisão limitada a uma, persistência preservada, agente único intacto e
traces no LangSmith — sobre os componentes existentes. A avaliação real mostra que a verificação coordenada muda o
resultado quando há erro (caso controlado) e torna explícito o que não foi confirmado, mas, com o `gemma4:e2b` e
estas perguntas, não melhora a fundamentação em relação ao agente único verificado, e custa mais tempo. A escolha
entre os dois caminhos é, portanto, de controle e auditabilidade, não de acurácia.

## Referências

- Arquitetura: [multi-agent-architecture.md](multi-agent-architecture.md)
- Protocolo: [agent-cooperation-protocol.md](agent-cooperation-protocol.md)
- Orquestradores: [orchestrator-comparison-autogen.md](orchestrator-comparison-autogen.md)
- Avaliação: [multi-agent-evaluation.md](multi-agent-evaluation.md)
- Evidências: [multi-agent-evidence.md](multi-agent-evidence.md)
- Diário: Etapas [9](../../Report/projeto-2-langgraph/etapa-09-stage2-avaliacao-e-branch.md),
  [10](../../Report/projeto-2-langgraph/etapa-10-agentes-especialistas.md),
  [11](../../Report/projeto-2-langgraph/etapa-11-supervisor-protocolo.md),
  [12](../../Report/projeto-2-langgraph/etapa-12-avaliacao-coordenacao.md),
  [13](../../Report/projeto-2-langgraph/etapa-13-documentacao-relatorio.md)
