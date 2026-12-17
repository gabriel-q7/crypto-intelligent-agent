# Gestão do histórico do grafo

**Projeto 2** — Crypto Intelligence Agent (LangGraph) (Etapa 4). Código em
[app/graph/memory.py](../../app/graph/memory.py) e no nó `manage_history` ([app/graph/nodes.py](../../app/graph/nodes.py)).

## 1. Problema

Com o checkpointer ([langgraph-persistence.md](langgraph-persistence.md)), `messages` acumula todos os turnos da
thread, com chamadas de ferramenta, observações (até 4.000 caracteres cada), feedback de correção e respostas
superadas. Na Etapa 3, o 2º turno já usava 8.200 tokens de entrada; o contexto do `gemma4:e2b` é
`OLLAMA_NUM_CTX=8192`.

## 2. Estratégia: filtragem + recorte por turno + memória do projeto-base

Nada é apagado do checkpoint. O que vai ao modelo é montado a cada turno:

```mermaid
flowchart LR
    M[messages da thread] --> S[split_turns]
    S --> F["clean_turn (filtragem)"]
    F --> T["trim_messages (recorte)<br/>strategy=last, start_on=human"]
    T --> C[turnos anteriores mantidos]
    Q[turno atual inteiro] --> X
    C --> X["contexto do modelo"]
    P["prompt do sistema<br/>+ resumo + Mem0"] --> X
```

| Etapa | O que faz | Utilitário |
|---|---|---|
| Filtragem (`clean_turn`) | Tira dos turnos anteriores: mensagens internas do grafo (feedback da correção, instrução da pré-consulta), respostas superadas por uma correção, `SystemMessage`, chamadas de ferramenta sem resultado e resultados sem chamada. Fica: pergunta, chamadas com resultado, resposta entregue | próprio (regras do grafo) |
| Recorte (`select_history`) | Mantém os turnos mais recentes que cabem em `history_max_tokens` (padrão: `CONTEXT_BUDGET_TOKENS` do projeto-base, 3.000) | `trim_messages` + `count_tokens_approximately` (langchain-core 1.7.6) |
| Turno atual | Nunca recortado: tem a pergunta original e as observações que a resposta usa | — |
| Memória | Resumo da sessão + memórias Mem0 (`SessionHistoryAdapter.context`, projeto-base) no prompt do sistema | reuso |

### Por que o recorte não quebra chamadas de ferramenta

Depois da filtragem, toda `HumanMessage` é início de turno (as internas saíram). `trim_messages` com
`strategy="last"` e `start_on="human"` descarta o começo até achar uma `HumanMessage`, então o resultado sempre começa
num turno inteiro. Dentro de um turno filtrado, cada `AIMessage` com `tool_calls` tem todos os seus `ToolMessage`
(chamadas órfãs, como as de um turno interrompido, já foram removidas ou podadas). Logo, o contexto não tem
chamada sem resultado nem resultado sem chamada. Testado com 25 turnos e com chamadas órfãs.

### Mensagens internas e resposta entregue

- `internal_message` marca o feedback da correção e a instrução da pré-consulta (`additional_kwargs.graph_internal`).
  Elas valem no turno em que nascem e ficam no checkpoint para auditoria, mas não vão ao modelo depois.
- O `finalize` substitui, no estado, o texto bruto da última resposta pela resposta entregue (mesmo `id`, redutor
  `add_messages`). Nos turnos seguintes, o modelo vê o que o usuário recebeu (com ressalvas e avisos), não o
  rascunho corrigido.

### Resumo e Mem0 sem repetição

- O texto de memória vai no campo `memory_context` do estado (sobrescrito a cada turno) e é somado ao prompt do
  sistema pelo nó `agent`. Não entra em `messages`, então não se acumula entre turnos.
- Memórias Mem0 já presentes nas mensagens mantidas não são injetadas de novo (mesma regra do projeto-base, agora
  aplicada ao texto do histórico recortado).
- O resumo da sessão entra só quando houve turnos recortados (ele cobre o que saiu) ou quando a thread não tem
  turnos anteriores (sessão antiga, sem checkpoint). Assim não repete o que ainda está nas mensagens.
- Falha do Mem0 vira limitação da resposta, como no projeto-base.

O resumo e as memórias continuam produzidos pela manutenção do projeto-base (Fase 3) a partir do SQLite de
conversas; o grafo só lê. Isso depende do serviço da aplicação gravar os turnos (Etapa 7, parcial): a API
`/multi-agent` grava os turnos no SQLite, mas o supervisor servido (`compile_supervisor`, usado pela API e pelo Agent
Server) não recebe Mem0.

## 3. Evidência alinhada ao contexto (decisão de 2026-11-28)

A evidência da verificação é o que o modelo viu: observações do turno atual + observações de turnos anteriores que
ficaram no contexto após o recorte. As anteriores mantêm o horário de coleta original (`source.retrieved_at`,
`source_updated_at`) e ganham `"context": "previous_turn"`. A trajetória (`tool_results`) continua só com as
chamadas do turno. Turnos recortados saem do contexto e da evidência juntos.

Alternativa rejeitada: exigir nova consulta para todo dado citado (sempre atual, mas mais chamadas). Risco
aceito: uma resposta pode reaproveitar um preço de turnos anteriores; ele aparece com o horário original, e o
prompt do projeto-base continua pedindo nova consulta quando o usuário pede dado atual.

## 4. Trade-offs

| Escolha | Ganho | Custo |
|---|---|---|
| Recorte por turno inteiro | Nunca quebra pares chamada/resultado | Pode sobrar orçamento sem uso; um turno grande sai inteiro |
| Orçamento em tokens estimados (~4 caracteres/token) | Rápido, sem chamar o modelo | Aproximado; o número real vem do Ollama em `llm_calls.input_tokens` |
| Turno atual nunca recortado | Pergunta e observações sempre presentes | Um turno muito grande (ex.: comparação com 7 consultas) pode sozinho chegar perto do contexto |
| Observações antigas completas no contexto | Evidência verificável | Ocupam o orçamento; resumir observações antigas fica como melhoria |
| Resumo só quando há recorte | Sem repetição | Depende de a manutenção do projeto-base já ter gerado o resumo |

## 5. Testes

Offline ([tests/unit/test_graph_memory.py](../../tests/unit/test_graph_memory.py), 13 testes): filtragem (internas,
rascunho, órfãs), fronteira de turno, recorte dentro do orçamento, conversa de 25 turnos (contexto limitado,
pergunta sempre presente, checkpoint completo), evidência dos turnos mantidos/recortados, feedback e rascunho fora do
turno seguinte, chamada órfã de turno interrompido, memória no prompt uma vez por turno e resumo só com recorte,
adaptador real (resumo + Mem0 em memória), falha do Mem0, reinício com recorte.

Real ([tests/integration/test_graph_memory_live.py](../../tests/integration/test_graph_memory_live.py)): conversa de 8
turnos com API, SQL e RAG. Evidência: [etapa-04-memory-live.jsonl](../evidence/langgraph/etapa-04-memory-live.jsonl).
Resultados no diário da Etapa 4.
