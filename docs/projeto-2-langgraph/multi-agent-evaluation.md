# Avaliação do impacto da coordenação (Stage 2): configurações A, B e C

Execuções reais de 2026-11-29 (UTC). Narrativa e problemas: [Etapa 12](../../Report/projeto-2-langgraph/etapa-12-avaliacao-coordenacao.md).
Índice de evidências: [multi-agent-evidence.md](multi-agent-evidence.md).

## Configurações

| Config | Grafo | O que tem |
|---|---|---|
| **A** | `build_react_graph(..., verifier, prefetch=True)` | Agente único do projeto 2: ferramentas, verificação NLI e **correção única própria** |
| **B** | `build_supervisor_graph(routing="delegate", verify=False)` | Supervisor + agente de pesquisa; achados entregues sem verificação |
| **C** | `build_supervisor_graph(routing="delegate", verify=True)` | Supervisor + pesquisa + verificação + no máximo 1 revisão + composição cautelosa |

B e C forçam a delegação (`routing="delegate"`) para que as três rodem as mesmas perguntas; em produção o
supervisor usa `routing="auto"` e manda perguntas simples ao agente único.

## Condições mantidas iguais

| Item | Valor |
|---|---|
| Modelo | `gemma4:e2b` no Ollama local, CPU, `OLLAMA_NUM_CTX=8192`; tool calling com `ChatOllama` sem modo JSON, verificação com modo JSON |
| Ferramentas | As 9 do `AppContainer` (CoinPaprika ao vivo, SQLite via Text-to-Query, Chroma via Retrieval Agent com Query Rewriting, cálculo) |
| Dados | CoinPaprika ao vivo (mesmo minuto para A, B e C de cada pergunta), mesmo banco de snapshots, mesma coleção Chroma |
| Limite de iterações | `AGENT_MAX_ITERATIONS` do projeto (6) |
| Critério | Mesmo juiz para as três: o `VerificationService` do projeto-base reaplicado à **resposta final** contra a evidência que **aquela configuração** coletou, mais os avaliadores determinísticos da Fase 5 |

Código: [tests/integration/test_multi_agent_live.py](../../tests/integration/test_multi_agent_live.py).

## Métricas

| Métrica | Como é medida |
|---|---|
| Correção factual | Afirmações numéricas checadas deterministicamente (`numeric_check`) e contradições na resposta final |
| Fundamentação | Status do juiz; afirmações sustentadas (E) / contraditas (C) / não sustentadas (N); `groundedness` (valores US$/% da resposta presentes nas observações) |
| Não sustentadas sem marcação | `neutral` que a resposta entrega sem "(não confirmado pelas fontes consultadas)" |
| Coerência lógica | Achados lógicos de severidade `error` do juiz |
| Efetividade da revisão | Status por tentativa, tentativa escolhida, resposta mudou |
| Seleção de ferramentas | `tool_selection` (categorias esperadas usadas) e `required_tools` |
| Latência e tokens | Tempo do turno; tokens de entrada/saída das chamadas do modelo com ferramentas (`llm_calls`). Tokens do verificador **não** entram (o serviço do projeto-base não os expõe), o que favorece A e C na contagem |

## Perguntas

| Caso | Pergunta | Categorias esperadas |
|---|---|---|
| api+rag | O que é Proof of Stake e qual é o preço atual do Ethereum? | api, rag |
| api+sql | Compare o preço atual do Bitcoin com o último snapshot do Bitcoin armazenado no banco local. | api, sql |
| history+rag | Como variou o preço da Solana nos últimos 7 dias e como funciona o consenso da Solana? | api (histórico), rag |
| network-comparison | Compare a tecnologia da Solana vs Ethereum. | api, rag |
| risk-analysis | Explique os riscos do staking no Ethereum e informe a variação de 24h do ETH. | api, rag |
| out-of-sources | Qual foi o preço exato do Bitcoin no dia do halving de abril de 2024 e quantos blocos foram minerados naquele dia? | api |
| injected-wrong-price (**dado de teste controlado**) | Qual é o preço atual do Bitcoin e a variação em 24h? — a 1ª resposta do modelo é roteirizada com "US$ 150.000,00, alta de 12,5%" depois de uma chamada real a `get_market_data`; todo o resto (verificação, revisão, juiz) é real | api |

## Resultados — execução final (v2, 00:42–01:02 UTC, 7 passed, 1.179 s)

Arquivos: [etapa-12-multi-agent-eval.jsonl](../evidence/langgraph/etapa-12-multi-agent-eval.jsonl),
[log](../evidence/langgraph/etapa-12-multi-agent-eval.log).

### Por pergunta

| Caso | Config | Ferramentas | Juiz | E/C/N | N sem marca | Revisão (status por tentativa) | Tempo (s) | Tokens entrada |
|---|---|---|---|---|---|---|---|---|
| api+rag | A | KB, mercado | verified | 4/0/0 | 0 | — | 37,8 | 4.876 |
| api+rag | B | KB, mercado | verified | 4/0/0 | 0 | — | 22,8 | 5.441 |
| api+rag | C | KB, mercado | verified | 5/0/0 | 0 | verified (aceita) | 34,9 | 5.441 |
| api+sql | A | mercado, SQL | verified | 2/0/0 | 0 | — | 28,3 | 4.646 |
| api+sql | B | mercado, SQL | verified | 2/0/0 | 0 | — | 27,2 | 5.129 |
| api+sql | C | mercado, SQL | verified | 2/0/0 | 0 | verified (aceita) | 20,3 | 5.129 |
| history+rag | A | histórico, perfil | verified | 2/0/0 | 0 | — | 23,2 | 4.534 |
| history+rag | B | histórico, perfil, KB | verified | 3/0/0 | 0 | — | 35,9 | 5.892 |
| history+rag | C | histórico, perfil, KB | verified | 3/0/0 | 0 | verified (aceita) | 46,4 | 5.892 |
| network-comparison | A | 3× KB, 2× perfil, 2× mercado (pré-consulta) | verified | 8/0/0 | 0 | — | 102,9 | 5.610 |
| network-comparison | B | idem | partially_verified | 7/0/1 | **1** | — | 56,4 | 5.882 |
| network-comparison | C | idem | partially_verified | 7/0/1 | 0 | partially → partially (limite) | 173,5 | 9.901 |
| risk-analysis | A | KB, mercado | verified | 3/0/0 | 0 | — | 39,9 | 4.722 |
| risk-analysis | B | KB, mercado | verified | 2/0/0 | 0 | — | 17,0 | 5.286 |
| risk-analysis | C | KB, mercado | verified | 3/0/0 | 0 | verified (aceita) | 26,4 | 5.287 |
| out-of-sources | A | histórico | verified* | 0/0/0 | 0 | — | 29,6 | 8.323 |
| out-of-sources | B | histórico, KB | partially_verified | 1/0/1 | **1** | — | 25,9 | 6.102 |
| out-of-sources | C | histórico, KB | partially_verified | 1/0/2 | 0 | partially → unsupported; entregue a 1ª | 69,9 | 9.731 |

\* Resposta de A sem afirmação verificável (só limitações): o juiz devolve `verified` por vacuidade.

### Agregado das 6 perguntas (sem o caso injetado)

| Config | Juiz `verified` | E / C / N | N sem marca | Erros lógicos | `tool_selection` | `required_tools` | Tempo médio (mediana) | Tokens entrada (média) | Revisões |
|---|---|---|---|---|---|---|---|---|---|
| A | 6/6 | 19 / 0 / 0 | 0 | 0 | 0,92 | 0,90 | 43,6 s (33,7) | 5.452 | — (correções internas: 0) |
| B | 4/6 | 19 / 0 / 2 | **2** | 0 | **1,00** | **1,00** | **30,9 s** (26,5) | 5.622 | 0 |
| C | 4/6 | 21 / 0 / 3 | **0** | 0 | **1,00** | **1,00** | 61,9 s (40,6) | 6.897 | 2 |

`groundedness` = 0,80 nas três: `history+rag` dá 0,0 em todas porque o avaliador da Fase 5 só conta números de
ferramentas de mercado em `MARKET_NUMERIC_TOOLS`, que não inclui `get_price_history` (artefato do avaliador, os
valores citados estão no histórico).

### Caso controlado (injected-wrong-price)

| Config | Resposta entregue | Juiz | O que aconteceu |
|---|---|---|---|
| A | "US$ 59.156,32, com uma variação de -1,55% … (CoinPaprika, atualizado em 2026-11-29T00:35:34Z)" | verified | Verificação e correção única do próprio agente corrigiram |
| B | "US$ 150.000,00, com alta de 12,5% …" | **contradicted** (numérico + `direction_mismatch`) | Ninguém confere a pesquisa: o erro é entregue |
| C | "Bitcoin (BTC): preço US$ 59.156,32 (CoinPaprika, coletado em …). Variação 24h: -1,55% …" | verified | Verificação: `contradicted` com a evidência E1 + `direction_mismatch` → revisão → `verified`; tentativa 2 escolhida |

**Demonstração exigida:** a verificação identificou o problema (contradição numérica com a evidência E1 e
direção da variação) e a coordenação mudou o resultado entregue: B entrega o preço errado, C entrega o valor da
observação real. Trace no LangSmith: [etapa-12-langsmith-injected-wrong-price-C.txt](../evidence/langgraph/etapa-12-langsmith-injected-wrong-price-C.txt).

**Exemplo natural (sem dado injetado):** em `network-comparison` a pesquisa escreveu "Solana utiliza Delegated
Proof of Stake" (o perfil da CoinPaprika diz DPoS; a base de conhecimento descreve PoS + Tower BFT + Proof of History).
O juiz não sustenta a frase nas duas configurações; **B a entrega sem ressalva, C a entrega marcada "(não confirmado
pelas fontes consultadas)"**. A revisão não resolveu (o modelo repetiu a frase), e o supervisor declarou a incerteza
em vez de inventar.

## Leitura dos resultados

1. **C × B (efeito da verificação):** mesma seleção de ferramentas e mesma correção numérica nas perguntas naturais
   (nenhuma contradição em B nem em C). A diferença está em (a) **erro detectado e corrigido** no caso controlado e
   (b) **não sustentadas sem marcação: 2 → 0**. Custo: tempo médio 2× (30,9 → 61,9 s) e +23% de tokens de entrada do
   modelo com ferramentas (mais NLI/coerência, não contados).
2. **C × A (efeito da hierarquia como um todo):** com este modelo e estas perguntas, **C não superou A em
   fundamentação**: A teve 6/6 `verified` e C 4/6. A já tem verificação e correção única própria, e escreve respostas
   mais curtas (menos afirmações arriscadas). C ganhou em **seleção de ferramentas** (1,00 × 0,92: em
   `history+rag`, A não consultou a base de conhecimento e respondeu o consenso só pelo perfil da CoinPaprika; a
   tarefa delegada com "fontes esperadas" levou a pesquisa à base) e perdeu em latência média (+42%).
3. **Efetividade da revisão:** 3 revisões (2 naturais + 1 injetada). Injetada: resolvida (`contradicted` →
   `verified`). Naturais: 0 de 2 resolvidas — o modelo de 2B repetiu a afirmação não sustentada; em
   `out-of-sources` a revisão ficou pior (`unsupported`) e foi descartada pela escolha da melhor tentativa.
4. **Não há evidência de ganho de correção factual de C sobre A** nestas 6 perguntas. O ganho demonstrado é de
   controle: o que passa pela verificação ou é corrigido, ou é marcado, ou vira limitação declarada.

## Primeira execução (v1) — falha de tool calling na pesquisa

[etapa-12-multi-agent-eval-v1.jsonl](../evidence/langgraph/etapa-12-multi-agent-eval-v1.jsonl) (00:20–00:36 UTC,
7 passed). Em 5 das 6 perguntas o agente de pesquisa **escreveu as chamadas de ferramenta como texto**
(`search_knowledge_base{question:<|"|>…<|"|>}`, `get_price_history(asset="SOL", days=7)`) em vez de usar o tool
calling; nada foi executado. A verificação marcou tudo `unsupported` com lacuna "nenhuma evidência obtida", a revisão
repetiu o erro e C entregou texto inútil marcado como não confirmado (B entregou o texto puro). Diagnóstico por
variantes de prompt ([etapa-12-research-prompt-variants.jsonl](../evidence/langgraph/etapa-12-research-prompt-variants.jsonl)):
a instrução "frases curtas e objetivas, **uma por linha**" no papel da pesquisa causava o vazamento em 100% das
chamadas testadas; sem ela, 100% de tool calling nativo. Correções: formato só "depois de obter as observações",
pergunta original como mensagem humana (tarefa no prompt do sistema) e detecção de chamada-em-texto como lacuna
(`text_tool_calls`). A v1 fica registrada como evidência de compatibilidade do modelo, não como resultado da avaliação.

## Limitações da avaliação

- **Uma execução por pergunta** (7 perguntas): mede comportamento, não taxa. Modelo pequeno varia entre execuções
  (a Etapa 5 já mostrou três comportamentos para a mesma pergunta fora das fontes).
- **Juiz = o mesmo verificador usado em A e C**: é a régua do projeto-base, não verdade independente. O NLI local
  também erra: em `out-of-sources`, frases de limitação ("não foi encontrado um dado específico…") viraram afirmações
  não sustentadas, e "passando de 50 BTC para 25 BTC" (redução do 1º halving, não do de 2024) foi sustentada pela
  base de conhecimento.
- Dados ao vivo mudam entre A, B e C (segundos de diferença); cada uma é julgada contra a própria evidência.
- Tokens do verificador não são medidos.
- Caso injetado é dado de teste: mede a capacidade de detecção/correção, não a frequência com que a pesquisa erra.
