# Etapa 12 — Avaliação do impacto da coordenação (A/B/C) e traces

| | |
|---|---|
| **Período** | 2026-11-28 a 2026-11-29 (UTC) |
| **Status** | Concluída |
| **Ambiente** | Docker Compose, CPU (sem GPU); Ollama `gemma4:e2b`, `OLLAMA_NUM_CTX=8192`; `LANGSMITH_TRACING=true` (projeto `crypto-intelligence-agent`) |
| **Versões** | langgraph 1.2.20, langgraph-prebuilt 1.1.1, langchain-core 1.7.6 |

## 1. Objetivo

Comparar, com o mesmo modelo, ferramentas, dados e critério, o agente único (A), supervisor + pesquisa (B) e
supervisor + pesquisa + verificação (C); demonstrar ao menos um caso em que a verificação identifica um problema e a
coordenação muda o resultado; confirmar traces da execução multiagente no LangSmith.

## 2. Escopo

- **Dentro:** [tests/integration/test_multi_agent_live.py](../../tests/integration/test_multi_agent_live.py),
  [scripts/langsmith_multi_agent_trace.py](../../scripts/langsmith_multi_agent_trace.py), correção do prompt da
  pesquisa e detecção de chamada-em-texto (`research.py`), teste offline correspondente.
- **Fora:** repetição estatística (várias execuções por pergunta); avaliação ReAct × Reflexion (Etapa 6).

## 3. Solução implementada

Método e métricas: [docs/projeto-2-langgraph/multi-agent-evaluation.md](../../docs/projeto-2-langgraph/multi-agent-evaluation.md).
Juiz uniforme: o `VerificationService` reaplicado à resposta final de cada configuração contra a evidência dela, mais
`groundedness`, `tool_selection` e `required_tools` da Fase 5. Caso controlado `injected-wrong-price`: 1ª resposta
roteirizada com preço errado (dado de teste), resto real.

| Arquivo | Mudança |
|---|---|
| `tests/integration/test_multi_agent_live.py` | Novo: 6 perguntas × A/B/C + caso controlado, linha JSON por execução |
| `scripts/langsmith_multi_agent_trace.py` | Novo: exporta a árvore de spans de um trace do supervisor |
| `app/graph/multi_agent/research.py` | Papel da pesquisa reescrito; pergunta original como mensagem humana e tarefa no prompt do sistema; `text_tool_calls` / `without_text_tool_calls` |
| `tests/unit/test_multi_agent.py` | `test_tool_calls_written_as_text_become_a_gap_not_a_finding`; asserções da abertura ajustadas (tarefa no sistema) |

## 4. Decisões técnicas

| Decisão | Alternativas consideradas | Motivo |
|---|---|---|
| B e C com `routing="delegate"` | `routing="auto"` | Comparar as três nas mesmas perguntas; com `auto`, perguntas simples iriam para o agente único e B/C virariam A |
| Juiz = verificador do projeto-base sobre a resposta final | LLM-juiz; só o status interno de cada configuração | B não tem verificação interna; régua igual para todas, determinística onde possível |
| Caso controlado com resposta roteirizada | Esperar um erro natural | Uma execução natural pode não errar; o dado injetado é identificado como teste em código, JSONL e docs |
| Corrigir o prompt e rodar de novo, mantendo a v1 | Descartar a v1 | A v1 é evidência real de incompatibilidade do prompt com o tool calling do modelo |

## 5. Problemas encontrados e como foram resolvidos

### 5.1 Pesquisa escrevia as chamadas de ferramenta como texto (v1)

- **Sintoma:** na 1ª execução completa ([v1](../../docs/evidence/langgraph/etapa-12-multi-agent-eval-v1.jsonl)),
  em 5 de 6 perguntas o resumo da pesquisa era `search_knowledge_base{question:<|"|>O que é Proof of Stake?<|"|>}` /
  `get_market_data(asset="BTC")`: nenhuma ferramenta executada. C entregou esse texto marcado "(não confirmado…)"; a
  revisão repetiu o erro. A única pergunta que funcionou foi a comparação entre redes, cujas consultas são feitas
  pela pré-consulta (código).
- **Hipótese 1 (errada em parte):** a tarefa estruturada como mensagem humana. Mudança: pergunta original como
  mensagem humana e tarefa no prompt do sistema. Sonda: 1 de 3 com tool calling
  ([probe](../../docs/evidence/langgraph/etapa-12-research-prompt-probe.jsonl)).
- **Diagnóstico:** só a 1ª chamada do modelo, com variantes do prompt
  ([variants](../../docs/evidence/langgraph/etapa-12-research-prompt-variants.jsonl)): prompt-base 4/4 tool calls;
  base + tarefa 4/4; base + papel 0/4; base + papel + tarefa 0/4. Frase a frase do papel: só a linha "frases curtas e
  objetivas, **uma por linha**, cada uma com o dado, a fonte e o horário" reproduz o vazamento (0/2); as outras, 2/2.
  O modelo aplica o formato "uma por linha" às próprias chamadas e o Ollama não reconhece o resultado como tool call
  (os tokens internos `<|"|>` do Gemma vazam no texto).
- **Correção:** o formato vale "depois de obter as observações das ferramentas"; mantida a tarefa no prompt do
  sistema; chamada escrita como texto vira lacuna (`missing_information`) e sai do resumo. Teste
  `test_tool_calls_written_as_text_become_a_gap_not_a_finding`.
- **Resultado (v2):** tool calling nativo em todas as pesquisas (6/6 perguntas, mais o caso controlado); `tool_selection`
  e `required_tools` = 1,00 em B e C.

### 5.2 Avaliador de fundamentação ignora `get_price_history`

`groundedness` (Fase 5) só considera números de `MARKET_NUMERIC_TOOLS`, sem `get_price_history`: `history+rag` dá
0,0 nas três configurações mesmo com os valores no histórico. Não corrigido (avaliador do projeto 1, igual para todas);
registrado na avaliação.

## 6. Evidências e métricas

- Offline: `pytest -q` → **502 passed**, 52 deselected ([log](../../docs/evidence/langgraph/etapa-12-offline-suite.log)).
- v1: 00:20–00:36 UTC, 7 passed, 952 s. v2 (final): 00:42–01:02 UTC, 7 passed, 1.179 s
  ([JSONL](../../docs/evidence/langgraph/etapa-12-multi-agent-eval.jsonl), [log](../../docs/evidence/langgraph/etapa-12-multi-agent-eval.log)).

Agregado da v2 (6 perguntas naturais):

| Config | Juiz `verified` | E / C / N | N sem marca | `tool_selection` | Tempo médio | Tokens entrada (média) | Revisões |
|---|---|---|---|---|---|---|---|
| A | 6/6 | 19 / 0 / 0 | 0 | 0,92 | 43,6 s | 5.452 | — |
| B | 4/6 | 19 / 0 / 2 | 2 | 1,00 | 30,9 s | 5.622 | 0 |
| C | 4/6 | 21 / 0 / 3 | 0 | 1,00 | 61,9 s | 6.897 | 2 |

Caso controlado: A corrigiu (correção interna), **B entregou "US$ 150.000,00, com alta de 12,5%" (juiz
`contradicted`)**, **C detectou (`contradicted` + `direction_mismatch`), revisou e entregou US$ 59.156,32 / −1,55%
(`verified`)**. Exemplo natural: `network-comparison` — "Solana utiliza Delegated Proof of Stake" não sustentada; B
entregou sem ressalva, C marcou "(não confirmado pelas fontes consultadas)".

Trace LangSmith (65 spans, delegação → pesquisa → verificação → revisão → composição):
[etapa-12-langsmith-injected-wrong-price-C.txt](../../docs/evidence/langgraph/etapa-12-langsmith-injected-wrong-price-C.txt).

## 7. Limitações conhecidas

1. Uma execução por pergunta; sem taxa nem intervalo.
2. C não superou A em fundamentação nestas perguntas (A 6/6, C 4/6 `verified`); a vantagem de C é sobre B.
3. Revisões naturais não resolveram (0/2): o modelo de 2B repete a frase apontada.
4. Juiz herda erros do NLI local (frases de limitação tratadas como afirmação; "50 → 25 BTC" sustentado para o halving
   errado).
5. `cautious_answer` junta as frases com ". " e perde a formatação em tópicos da comparação entre redes.
6. Latência de C ≈ 2× B e +42% sobre A na média; tokens do verificador não medidos.

## 8. Aprendizados

- Em modelo pequeno, uma instrução de **formato de saída** no prompt de sistema pode quebrar o tool calling: o
  formato contamina a geração das chamadas. Isolar a variável com a 1ª chamada do modelo (barato, determinístico)
  achou a causa em minutos, depois de uma hipótese plausível que só corrigia em parte.
- Comparar C com B mede a verificação; comparar C com A mede a hierarquia inteira. Os dois respondem perguntas
  diferentes e chegam a conclusões diferentes aqui.

## 9. Pendências e insumos para a próxima etapa

Documentação final, comparação de orquestradores e relatório final do Stage 2 (Etapa 13). Futuras: repetir a
avaliação várias vezes por pergunta; incluir `get_price_history` no avaliador de fundamentação.
