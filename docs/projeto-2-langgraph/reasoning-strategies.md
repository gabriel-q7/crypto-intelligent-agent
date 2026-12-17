# Estratégias de raciocínio: ReAct e Reflexion

**Projeto 2** — Crypto Intelligence Agent (LangGraph) (Etapa 5). Arquitetura geral em
[langgraph-architecture.md](langgraph-architecture.md). A comparação controlada entre as duas (Etapa 6) **não foi realizada**; o grafo Reflexion está implementado e testado,
mas não é selecionável pela API.

## 1. As duas arquiteturas

As duas usam as mesmas peças: modelo (`gemma4:e2b` via Ollama), 9 ferramentas, prompt do sistema, pré-consulta de
comparações, gestão do histórico (`manage_history`), coleta de evidência, `VerificationService` (NLI + coerência do
projeto-base) e `finalize` (resposta cautelosa, ressalvas). Só o raciocínio muda.

| | ReAct ([builder.py](../../app/graph/builder.py)) | Reflexion ([reflexion.py](../../app/graph/reflexion.py)) |
|---|---|---|
| Laço principal | `agent ⇄ tools` | `generate_initial_answer ⇄ tools` |
| Depois da 1ª resposta | Verificação; corrige só se reprovar (`should_correct`) | Verificação **e** reflexão sempre |
| Feedback da correção | Instruções fixas da política (`correction_feedback`) | Reflexão estruturada: achados determinísticos + crítica do modelo validada |
| O que pega além da verificação | Regras de falha do agente | Regras + parte da pergunta sem resposta, dado sem fonte/horário, dado faltante que uma ferramenta traria |
| Escolha da resposta | A corrigida (ou a cautelosa) | A melhor candidata verificada (não vazia, melhor status, empate → a mais recente) |
| Limite | 1 correção (`MAX_CORRECTIONS`) | `max_reflections` ciclos (padrão 1, `GRAPH_REFLEXION_MAX_REFLECTIONS`, 0 a 3) |
| Thread | `<sessão>` | `<sessão>:reflexion` |
| Chamadas ao modelo (sem ferramentas extras) | 1 resposta (+1 se corrigir) | 1 resposta + 1 reflexão (+1 se revisar) |

## 2. Grafo Reflexion

```mermaid
flowchart TD
    S([START]) --> H[manage_history] --> P["prefetch (opcional)"] --> G[generate_initial_answer]
    G -- tool_calls --> T[tools]
    T -- "1ª resposta" --> G
    T -- revisão --> R[revise_answer]
    G -- resposta --> C[collect_evidence]
    R -- tool_calls --> T
    R -- resposta --> C
    C --> V[verify_answer]
    V -- "1ª resposta / revisão não verificada com ciclo restante" --> F[reflect]
    V -- "limite ou revisão verificada" --> E[evaluate_final_answer]
    F -- problemas --> R
    F -- "nada a corrigir" --> E
    E --> Z[finalize] --> X([END])
```

| Nó | Função | Reuso |
|---|---|---|
| `generate_initial_answer` / `revise_answer` | O mesmo nó do agente do ReAct (`make_agent_node`), com nomes distintos em `llm_calls` | ReAct |
| `tools` | `ToolNode` com erro virando observação; volta a quem pediu (`route_after_tools`) | ReAct |
| `collect_evidence` | Trajetória do turno + evidência visível (incluindo turnos anteriores mantidos) | ReAct (Etapa 4) |
| `verify_answer` | `VerificationService.verify`; cada resposta vira candidata | Projeto-base |
| `reflect` | Reflexão estruturada (seção 3) | Regras e verificação do projeto-base |
| `evaluate_final_answer` | Escolhe a candidata e registra o efeito da reflexão em `metadata["reflexion"]` | — |
| `finalize` | Resposta cautelosa se a escolhida não passou, ressalvas, status | ReAct |

## 3. Reflexão estruturada

Cada problema é um `ReflectionIssue` com `kind`, `origin`, `problem`, `fix`, `evidence_ids` e `tool`:

| Origem | De onde vem | Tipos |
|---|---|---|
| `verifier` | Afirmações `contradiction`/`neutral` e achados lógicos `error` do `VerificationService` | `contradicted` (com a evidência que contradiz), `unsupported`, `logic` |
| `rule` | `agent_failure_instructions` do projeto-base (resposta vazia, recusa sem consulta, comparação sem a base, histórico sem `get_price_history`) | `agent_failure` |
| `reflection` | Crítica do modelo em JSON (`REFLECTION_PROMPT`), com pergunta, resposta, achados já conhecidos, avisos e evidências (id, fonte, horário) | `incomplete`, `missing_source`, `unsupported`, `contradicted`, `logic`, `needs_data` |

A crítica do modelo é validada contra a evidência e a resposta (`ground_llm_issues`) antes de virar problema:

| Regra | Por quê |
|---|---|
| Id de evidência inexistente é descartado | O modelo não cria evidência |
| `contradicted` sem evidência válida vira `unsupported` | Contradição exige um dado real; sem ele é falta de sustentação |
| Ferramenta fora das 9 é anulada | Não pedir ferramenta que não existe |
| Repetição de achado já conhecido (semelhança ≥ 0,6) é descartada | Não revisar duas vezes pelo mesmo motivo |
| `missing_source` com o provedor de toda evidência de mercado e um horário já na resposta é descartado | Crítica sem fundamento (medido: seção 5) |
| Avisos (`warning`) do verificador não viram problema; vão ao prompt como contexto | Mesma política do ReAct: aviso não pede correção |
| Máximo de 3 problemas do modelo; textos cortados em 400 caracteres | Saída limitada |

Saída inválida ou Ollama fora do ar: a reflexão segue só com os achados determinísticos e o erro fica em
`metadata["reflexion"]["llm_errors"]`.

A revisão recebe a reflexão como mensagem interna (`graph_internal: "reflection"`, fora do contexto dos turnos
seguintes), com cada problema, a evidência real citada (fonte e horário) e a ação. As regras da revisão separam
contradito (corrigir com o valor da evidência ou remover) de não sustentado (remover, marcar como não confirmado ou
buscar o dado com a ferramenta indicada) e proíbem inventar preços, registros históricos ou trechos de documentos.

## 4. Política de iteração

- Toda resposta inicial passa por **uma** reflexão (é o que distingue a arquitetura).
- Sem problemas → `evaluate_final_answer` sem revisão.
- Com problemas → **uma** revisão (padrão). Com `max_reflections > 1`, nova reflexão só se a revisão não saiu
  `verified`.
- `evaluate_final_answer` nunca entrega uma revisão pior que a resposta inicial; resposta vazia perde para qualquer
  resposta com conteúdo.
- Limite de passos (`reflexion_config`): o do ReAct com `max_reflections` no lugar das correções, +1 para
  `evaluate_final_answer`. Laços de ferramenta completos cabem nas duas passadas; além disso, `GraphRecursionError`.

## 5. Medições reais

Ver [Report/projeto-2-langgraph/etapa-05-reflexion.md](../../Report/projeto-2-langgraph/etapa-05-reflexion.md), seção 6.
