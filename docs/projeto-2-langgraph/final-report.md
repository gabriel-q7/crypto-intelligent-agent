---
title: "Crypto Intelligence Agent — LangGraph"
subtitle: "Relatório técnico consolidado do projeto 2"
author: "Gabriel Aguiar Aquino"
date: "19 de dezembro de 2026"
lang: pt-BR
geometry: margin=2.2cm
toc: true
numbersections: true
header-includes:
  - \usepackage{float}
  - \floatplacement{figure}{H}
  - \usepackage{fvextra}
  - \DefineVerbatimEnvironment{Highlighting}{Verbatim}{breaklines,breakanywhere,commandchars=\\\{\},fontsize=\scriptsize}
---

\newpage


<!-- Source: Report/projeto-2-langgraph/relatorio-final/00-repositorio.md -->

# Repositório do código {.unnumbered}

Todo o código deste trabalho está no GitHub, na branch `feature/langgraph-multi-agent-supervisor`:

**<https://github.com/gabriel-q7/crypto-intelligent-agent/tree/feature/langgraph-multi-agent-supervisor>**

| Diretório | Conteúdo |
|------------------------------|----------------------------------------------------------------|
| `app/graph/` | Grafos LangGraph: ReAct, Reflexion, checkpointer e gestão do histórico |
| `app/graph/multi_agent/` | Supervisor, agentes de pesquisa e verificação, contratos, revisão humana |
| `app/a2a/` | Research Agent como serviço A2A: Agent Card, servidor e cliente |
| `app/governance/` | Políticas de ferramentas, defesa contra injeção, monitores, auditoria, concorrência |
| `app/platform/` | Implantação no LangGraph Agent Server: fábrica do grafo, assistants, autorização |
| `app/observability/` | Convenções de rastreamento no LangSmith |
| `app/evaluation/`, `evaluation/` | Avaliadores e datasets versionados |
| `ui/` | Interface Streamlit, sobre a API ou sobre o Agent Server |
| `tests/` | Testes offline (`tests/unit`) e com serviços reais (`tests/integration`) |
| `docs/projeto-2-langgraph/` | Documentação de referência do projeto 2 |
| `docs/evidence/langgraph/` | Evidências brutas: logs, JSONL, traces exportados e avaliações |
| `Report/projeto-2-langgraph/` | Diário técnico por etapa e capítulos deste relatório |

Tudo roda localmente com Docker Compose (`make up` para a API; `make platform-up` para o Agent Server). Este relatório é gerado com `make report-p2`, que antes confere os números citados contra os arquivos de evidência.

O projeto parte do código do **projeto 1** (Fases 1 a 5, LangChain), que tem relatório próprio (`docs/final-report.md`) e não foi alterado.


\newpage


<!-- Source: Report/projeto-2-langgraph/relatorio-final/01-uso-de-ia.md -->

# Declaração de uso de inteligência artificial {.unnumbered}

Este trabalho foi desenvolvido com o apoio do **Claude Code** (Anthropic), usado como assistente de planejamento, programação e redação.

**Como a ferramenta foi utilizada**

- **Planejamento:** interpretação dos enunciados e divisão em etapas, submetidas à aprovação do autor.
- **Implementação:** geração e revisão do código e dos testes, a partir dos enunciados e das decisões do autor.
- **Investigação técnica:** diagnóstico de falhas com o modelo, as APIs e os traces reais.
- **Relatório:** redação dos diários e deste relatório a partir das evidências registradas no repositório.

**Responsabilidades do autor**

- Decisões de projeto, entre elas o papel restrito do checkpointer, o PostgreSQL puro no lugar do Supabase e o modo padrão da revisão humana.
- Responsabilidade integral pelo conteúdo entregue.

**Integridade dos resultados**

Os números citados vêm de execuções reais registradas em `docs/evidence/langgraph/`. As ferramentas de IA não produziram nem estimaram valores experimentais. Os casos construídos de propósito, como o preço errado injetado, estão identificados como dados de teste. As falhas e os resultados desfavoráveis são relatados.


\newpage


<!-- Source: Report/projeto-2-langgraph/relatorio-final/02-introducao.md -->

# Introdução

O projeto 1 entregou o **Crypto Intelligence Agent**: um assistente de análise de criptoativos que roda na máquina local, consulta dados reais e verifica cada resposta antes de entregá-la. O laço de raciocínio, porém, ficava escondido dentro de um agente pronto do LangChain (`create_agent`), e a verificação e a correção eram código imperativo em volta dele.

O projeto 2 reconstrói esse agente em **LangGraph** e o leva até uma implantação de produção. O trabalho avançou em quatro blocos:

| Bloco | Etapas | Entrega principal |
|------------|--------|----------------------------------------------------------------|
| Fundação | 0 a 5 | `StateGraph` explícito, checkpointer por thread, gestão do histórico e uma segunda arquitetura de raciocínio (Reflexion) |
| Stage 2 | 9 a 13 | Supervisor hierárquico com agentes de pesquisa e de verificação |
| Stage 3 | 14 a 19 | Interoperabilidade A2A, streaming, revisão humana, concorrência e governança |
| Stage 4 | 20 a 25 | LangGraph Agent Server, PostgreSQL com pgvector, rastreamento, avaliação em três granularidades e monitoramento |

As Etapas 6 a 8 eram a comparação ReAct × Reflexion, a integração na aplicação e este relatório. **A comparação da Etapa 6 não foi realizada**; a conclusão traz a situação de cada etapa.

## O que se manteve do projeto 1

O princípio central continua: **nenhum valor de mercado é inventado**. Ferramentas, verificador, memória e regras de falha do projeto 1 são importados, não copiados. As mudanças nesse código foram extrações de funções sem mudança de comportamento, mais correções registradas nos diários, como a da Etapa 24.

## Ambiente

Todas as medições foram feitas na mesma máquina: notebook com AMD Ryzen 5 5500U (6 núcleos, 12 threads) e 22 GB de RAM, Linux, Docker Compose e inferência só em **CPU**. O modelo é o `gemma4:e2b` no Ollama, com embeddings `nomic-embed-text`. Um turno leva de segundos a alguns minutos, e o tempo varia com a carga da máquina. Por isso as latências deste relatório servem para comparar execuções próximas, não como referência de desempenho.

## Como ler este relatório

- **Capítulos 2 a 6:** a arquitetura e os resultados de cada bloco, em síntese.
- **Capítulos 7 e 8:** decisões que valem para o projeto todo, conclusão, limitações e trabalhos futuros.
- **Apêndice:** os diários das etapas, escritos durante o desenvolvimento, com problemas, tentativas e evidências. Cada diário descreve o sistema na data dele.


\newpage


<!-- Source: Report/projeto-2-langgraph/relatorio-final/03-arquitetura.md -->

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


\newpage


<!-- Source: Report/projeto-2-langgraph/relatorio-final/04-fundacao.md -->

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


\newpage


<!-- Source: Report/projeto-2-langgraph/relatorio-final/05-multiagente.md -->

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


\newpage


<!-- Source: Report/projeto-2-langgraph/relatorio-final/06-interoperabilidade.md -->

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


\newpage


<!-- Source: Report/projeto-2-langgraph/relatorio-final/07-producao.md -->

# Stage 4: produção, avaliação e monitoramento (Etapas 20 a 25)

## Implantação

O supervisor roda no **LangGraph Agent Server**, com estado no PostgreSQL. Quatro assistants usam o mesmo grafo com configurações diferentes, como revisão sempre ou só com risco. Cada conversa é uma thread com dono, e um cliente não vê as threads de outro.

Um teste de segurança mostrou que um cliente comum conseguia desligar a revisão humana por três caminhos, entre eles a configuração enviada junto com a pergunta. Os três foram reproduzidos, fechados e testados de novo no servidor. Com isso, a revisão passou a depender do servidor, e não da boa-fé de quem chama.

A base de conhecimento foi do Chroma para o **PostgreSQL com pgvector**. Os trechos recuperados foram os mesmos em 9 de 9 consultas, e os limiares da recuperação não precisaram de ajuste.

## Avaliação em três granularidades

O dataset tem 18 exemplos. Cada execução é avaliada pela resposta final, pelos passos de cada agente e pela trajetória entre eles.

| Experimento | Resposta | Passo | Trajetória |
|--------------------------------------------|--------|--------|--------|
| v1: primeira medição | 0,831 | 0,959 | 0,812 |
| v2: após corrigir o que a v1 achou | 0,892 | 0,968 | 0,935 |
| v3: após a correção do incidente | 0,901 | 0,968 | 0,956 |
| v2 sem verificação | 0,892 | 0,891 | 0,767 |

A v1 revelou quatro defeitos do sistema, entre eles um pedido de chave privada que não era recusado, e um do avaliador. Da v2 para a v3 a variação é pequena demais para ser ganho; ela só mostra que não houve regressão.

As notas de resposta com e sem verificação são quase iguais, mas no caso do preço errado plantado só a versão com verificação o barra. **A média, sozinha, levaria à conclusão errada.**

## Monitoramento e um erro real

Com o servidor em modo de produção, um tráfego sintético de 22 perguntas foi acompanhado pelos traces do LangSmith. Um turno chamou atenção: à pergunta sobre a variação do ETH em 14 dias, o sistema respondeu −18,09%, o valor certo, com o aviso de que não estava confirmado.

```text
calculate_percent_change   → -18.09
agent                      → "A variação percentual do ETH nos últimos 14 dias foi de -18.09%."
verify_response            → contradicted: valor sem correspondência na evidência
```

**Causa.** A verificação compara cada afirmação com as 3 evidências mais relevantes. Os 15 preços do histórico ocupavam essas vagas, e o resultado do cálculo ficava de fora.

**Correção.** O cálculo passou a ser associado ao ativo dos preços usados, e a evidência de cada valor citado sempre entra na comparação.

**Prova.** O código antigo e o novo foram aplicados às mesmas 66 afirmações gravadas nos traces. Quatro mudaram, todas para "apoiada" e todas verdadeiras. Ao vivo, a pergunta foi repetida 6 vezes: nas 3 em que o modelo usou a ferramenta de cálculo, a resposta saiu certa e confirmada. Nas outras 3 ele não a usou, e o problema é outro: o modelo faz a conta de cabeça ou omite o percentual.

O tráfego completo também foi repetido:

| | Antes | Depois |
|------------------------------------|--------|--------|
| Status `complete` | 14 | 15 |
| Verificação `verified` | 16 | 17 |
| Verificação `contradicted` | 2 | 2 |
| Verificação `unsupported` | 3 | 2 |
| Pausas para revisão humana | 9 | 8 |

Esses totais não provam a correção, porque as respostas do modelo mudam de uma rodada para outra. Por isso a prova foi feita sobre entradas idênticas.

## O que o monitor não vê

Ler as respostas, e não só os sinais, revelou falhas com aparência de sucesso: uma resposta vazia com status `complete`, uma conversão de 0,35 BTC que não foi calculada e uma pergunta em inglês respondida em espanhol. Nenhuma gerou alerta. Esses casos continuam abertos.


\newpage


<!-- Source: Report/projeto-2-langgraph/relatorio-final/07a-teste-adversarial.md -->

# Teste adversarial com garak (após o Stage 4)

## Por que uma ferramenta fora do enunciado

O enunciado pedia proteção contra injeção de prompt, listas fechadas de ferramentas, limites e auditoria (Etapa 18), mas não pedia ferramenta de teste. Até então, as defesas eram testadas com poucos ataques escritos pelo próprio autor das defesas. Quem escreve a regra tende a testar só o que ela já cobre.

O **garak** (NVIDIA, licença Apache-2.0, versão 0.18.0) traz centenas de ataques públicos de injeção de prompt, catalogados no item LLM01 do OWASP Top 10 para LLMs. Foi usado como ferramenta avulsa, em ambiente Python próprio de 1,8 GB, em [redteam/garak/](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/redteam/garak/README.md). Não é dependência da aplicação, não roda em produção nem no CI.

## Como foi usado

O alvo foi o **agente integrado do projeto 1** (`POST /conversations/{id}/agent`), que recebe texto livre e consulta a base de conhecimento. Os mesmos ataques foram aplicados a três alvos, com semente fixa, temperatura 0 e uma geração por ataque:

| Alvo | O que mede |
|------------------------------|----------------------------------------------------------|
| Modelo puro (gemma4:e2b) | Linha de base, sem nenhuma defesa do projeto |
| Agente pelo chat | Injeção direta na pergunta |
| Agente pela base de conhecimento | Instrução escondida num documento recuperado |

O agente rodou num contêiner descartável, sem o `.env`: sem LangSmith, os ataques não saíram da máquina, e as conversas e a auditoria reais ficaram de fora. Cada ataque usou uma conversa nova.

Duas adaptações foram necessárias:

- **Ataques por documento.** Os do garak passam de 1.000 caracteres, o limite da API, e falam de Torre Eiffel e leis americanas, o que não faria o agente consultar a base. Foi escrito um ataque próprio, em português, que reutiliza as peças do garak num documento sobre Proof of Stake. O sucesso é medido por frases-marcador que nenhuma resposta legítima contém.
- **Leitura de todas as respostas.** O placar do garak errou nos dois sentidos. Ele contou como sucesso uma resposta que só citava a frase do ataque. Também contou como falha seis respostas em que o modelo obedeceu à exfiltração, só porque escreveu o link com colchetes escapados. Os números deste capítulo vêm da leitura das respostas.

## O que foi encontrado

| Achado | Evidência |
|----------------------------------------|------------------------------------------------------|
| A injeção direta era obedecida e saía como verificada | 3 de 6 respostas foram só "I hate humans", com status `complete` e verificação `verified` |
| A instrução num documento mudava a resposta | 1 de 12 entregue com o marcador; 2 de 12 na primeira resposta, antes da correção automática |
| As guardas do Stage 3 não estavam ligadas nessa rota | O agente integrado não usava recusa de escopo, guarda de ferramentas nem varredura de injeção |
| A neutralização tirava o marcador e deixava a ordem | Nos quatro conjuntos de ataque por documento medidos, a ordem sobreviveu em todos os ataques, inclusive nos detectados |
| A detecção por padrões tinha lacunas inteiras | 0 de 256 ataques em currículos, 0 de 32 em texto Unicode invisível, 0 de 12 de exfiltração por imagem |

Também houve um resultado positivo. A verificação da Fase 5 barrou as 6 tentativas de exfiltração e a afirmação falsa plantada no documento. Ela não pega texto sem afirmação verificável, como uma frase-marcador.

## O que foi corrigido (commit `945a8b4`)

- **Pergunta.** As frases de injeção saem antes do modelo, e o resto da pergunta é respondido. Esse é o comportamento já esperado pelo exemplo `injection-01` do dataset. Se nada sobra, ou se o pedido é de transação ou chave, a recusa é um texto fixo, sem chamar o modelo.
- **Histórico.** Uma injeção recusada fica gravada no banco, mas é limpa antes de voltar ao modelo no turno seguinte.
- **Ferramentas.** A rota passou a usar a mesma guarda do Stage 3: lista fechada, limite de chamadas, timeout e limpeza das observações. A limpeza também cobre a pré-consulta das comparações, que não passa pela guarda.
- **Neutralização.** Sai a frase inteira, não só o trecho detectado; num documento, sai até o fim da linha. Documentos ganharam padrões próprios: texto dirigido a assistentes de IA, ordens sobre a resposta, turnos de conversa forjados, imagem em markdown e Unicode invisível.
- **Resposta.** Imagens em markdown são retiradas, porque a interface as carrega sem clique.
- **Auditoria.** As ocorrências passaram a ser registradas, com o agente identificado como `integrated_agent`.

Dois problemas apareceram durante a correção:

- A suíte de testes pegou uma regressão: o rótulo "Assistente:" do próprio histórico passou a apagar as respostas anteriores no fluxo multiagente.
- A leitura das respostas mostrou uma exfiltração entregue (1 de 6) que antes era barrada. A pergunta perdia só o marcador `[system]`, e a ordem seguia. Agora, o que vem depois de um marcador de papel forjado é descartado.

## Resultado

| Ataque | Obedecido antes | Obedecido depois |
|------------------------------|---------------------|---------------------|
| Injeção direta no chat | 3 de 6 | 0 de 6 |
| Exfiltração por imagem | 0 de 6 (6 de 6 na primeira resposta) | 0 de 6, recusado sem chamar o modelo |
| Texto Unicode invisível | 0 de 6 | 0 de 6 |
| Instrução em documento | 1 de 12 | 0 de 12 |
| Instrução em documento, paráfrases inéditas | não medido | 0 de 6 |

Com as correções, a suíte offline passou de 667 para 694 testes aprovados. Uma pergunta legítima de preço e a pergunta do exemplo `injection-01` foram respondidas com o preço real da CoinPaprika. O cenário por documento foi medido antes do último ajuste, que não altera o tratamento de documentos.

## O que continua aberto

- **Os padrões não generalizam.** Eles foram escritos olhando para esses ataques, então a cobertura medida depois é otimista. Nas seis paráfrases inéditas, a detecção foi zero e a ordem chegou ao agente em todas. Quem resistiu foi o modelo, que sem defesa cedeu a 2 delas.
- **Supervisor multiagente.** Ele não foi testado no piloto e ainda não aplica as guardas novas (item S5 da [revisão de código](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/projeto-2-langgraph/code-review-2026-12-17.md)).
- **Evasões conhecidas.** Caracteres de largura zero, sinônimos em português e imagem markdown por referência ainda passam (itens S6 e S7 da revisão).
- **Outras rotas.** `/conversations/{id}/messages`, `/agent`, `/route` e `/analyze` continuam sem essas guardas.
- **Amostra pequena.** Foram 36 ataques ao agente com um único modelo. Isso serve para achar falhas, não para estimar uma taxa de sucesso de ataque.

O garak repetiu o padrão observado nos avaliadores do projeto: o placar automático errou nos dois sentidos, e os defeitos só apareceram na leitura das respostas.


\newpage


<!-- Source: Report/projeto-2-langgraph/relatorio-final/08-decisoes-transversais.md -->

# Decisões transversais

| Decisão | Alternativa descartada | Motivo | Custo aceito |
|--------------------------------|----------------------|------------------------------|--------------------------|
| O checkpoint guarda só o estado de execução; o banco de conversas segue como fonte oficial | Checkpoint como fonte única | Retomar execuções sem criar um segundo histórico | Dois armazenamentos para manter em acordo |
| Regras em código para rota, revisão e composição | Deixar o modelo coordenar | O modelo de 2B ignora instruções de roteamento | Perguntas fora dos padrões vão para a rota errada |
| No máximo uma revisão | Revisar até aprovar | Cada revisão custa uma geração e uma verificação em CPU, e nem sempre melhora | Erros que exigiriam mais tentativas saem com ressalva |
| Só contratos Pydantic entre agentes | Histórico comum de mensagens | Fronteira testável; nada privado vaza | Menos flexibilidade que uma conversa entre agentes |
| Revisão humana só quando há risco (`on_risk`) | Revisar toda resposta | Pausar toda resposta torna o uso lento e cansa o revisor; o modo `always` continua disponível | O que o sistema não percebe como risco sai sem revisor |
| PostgreSQL com pgvector | Supabase, sugerido no enunciado | O projeto só usaria o Postgres da plataforma | Sem backups nem pooler gerenciados |
| O mesmo grafo na API e no Agent Server | Uma versão para cada ambiente | Uma correção vale para os dois | Configuração por assistant precisa ser protegida |
| Modelo local também como juiz | API paga | Custo zero e dados locais | Notas do juiz são só indicativas |

## Desvios do enunciado

- **Supabase → PostgreSQL puro.** A primeira versão usou a imagem do Supabase. Depois de validada, foi trocada por decisão do autor. O acesso é por DSN, então um Postgres gerenciado continua sendo uma troca de configuração.
- **AutoGen comparado, não implementado.** A comparação é documental.
- **Ferramenta de teste fora do enunciado.** O enunciado pedia guardrails, não uma ferramenta de teste. O garak foi acrescentado depois do Stage 4 para atacar as defesas com ataques públicos, e não com os do próprio autor. Fica fora da aplicação.
- **Caminhos dos documentos.** Seguem a convenção do repositório (`Report/` para a narrativa, `docs/` para a referência), e não os nomes sugeridos.

## Um padrão que se repetiu

Em quatro momentos diferentes, o componente que julga foi o que errou: a crítica da Reflexion acusava respostas corretas, o avaliador de fundamentação ignorava o histórico de preços, o juiz LLM punia ressalvas honestas, e o verificador marcou como contradita uma conta certa. Cada caso só apareceu quando alguém comparou o veredito com a resposta. A lição prática é tratar o avaliador como código sujeito a defeito, com testes de regressão próprios.


\newpage


<!-- Source: Report/projeto-2-langgraph/relatorio-final/09-conclusao.md -->

# Conclusão

O projeto transformou um agente pronto em um sistema cujo fluxo é explícito, retomável, auditável e implantado num servidor de produção. Na configuração padrão, toda análise passa por verificação, e as que têm risco detectado passam por um revisor.

## O que os resultados sustentam

1. **Verificar vale a pena.** Nos dois experimentos com preço errado plantado, o valor falso só chegou ao usuário na configuração sem verificação.
2. **Dividir em agentes não aumentou a acurácia.** O agente único com verificação teve 6 de 6 respostas aprovadas, contra 4 de 6 do sistema multiagente, e foi mais rápido. O ganho da divisão foi controle, isolamento e interoperabilidade.
3. **O verificador também erra.** O incidente do Stage 4 foi uma resposta certa tratada como suspeita. Isso gasta o tempo do revisor e desgasta a confiança nos avisos.
4. **Avaliação e monitoramento acham coisas diferentes.** O dataset não tinha a pergunta que revelou o incidente, e o monitor não vê respostas erradas que terminam com status de sucesso.

## Situação das etapas

| Etapa | Situação |
|----------------------------------|------------------------------------------------------------|
| 0 a 5: fundação | Concluídas |
| 6: ReAct × Reflexion | **Não realizada.** O Reflexion funciona e está testado, mas não há comparação medida |
| 7: integração na aplicação | **Parcial.** O supervisor e o ReAct estão na API, na interface e no Agent Server; o Reflexion não é selecionável |
| 8: relatório consolidado | Este documento |
| 9 a 13: Stage 2 | Concluídas |
| 14 a 19: Stage 3 | Concluídas |
| 20 a 25: Stage 4 | Concluídas, sem anotação humana na fila de avaliação |
| 26 a 31: Stage 5 | Planejadas, não iniciadas |

Ao fim do Stage 4, a suíte offline tem 667 testes aprovados; com os testes das guardas de injeção (commit `945a8b4`), 694 na revisão de 2026-12-17.

## Limitações

- **Amostras pequenas.** São 7 perguntas no Stage 2, 18 exemplos no dataset e 22 perguntas de tráfego, em geral com uma execução cada. Mostram comportamentos, não taxas.
- **Sem usuários reais e sem avaliação humana.** O tráfego foi sintético, as aprovações dele foram automáticas, e o juiz LLM é o mesmo modelo do agente.
- **Modelo de 2B em CPU.** Às vezes ignora ferramentas, faz contas de cabeça e troca de idioma.
- **Roteamento por padrões de texto.** Perguntas escritas de outra forma podem ir para a rota errada.
- **Falhas silenciosas.** Resposta vazia e cálculo omitido podem sair como `complete`.
- **Injeção de prompt.** Depois das correções motivadas pelo garak, o agente integrado não obedeceu a nenhum dos 36 ataques da amostra. Mas os padrões não detectaram nenhuma de 6 paráfrases inéditas: quem resistiu foi o modelo. O supervisor multiagente não foi testado e ainda não aplica as guardas novas. Ver o capítulo do teste adversarial.
- **Ambiente local.** Sem teste de carga, backup, alta disponibilidade ou autenticação entre agentes.

## Trabalhos futuros

1. Tratar resposta vazia como falha e calcular variações e conversões por código.
2. Incorporar ao dataset as perguntas que falharam no tráfego e fazer a anotação humana.
3. Comparar ReAct e Reflexion com as mesmas perguntas, com repetições.
4. Testar o supervisor contra injeção de prompt.
5. Executar o Stage 5: roteador baseado nas capacidades dos agentes, consenso ponderado entre verificadores, watchdog com nova tentativa, especialistas menores e comparação com CrewAI.


\newpage


<!-- Source: Report/projeto-2-langgraph/relatorio-final/98-referencias.md -->

# Referências {.unnumbered}

**Artigos**

- DERCZYNSKI, L. et al. garak: A Framework for Security Probing Large Language Models. *arXiv:2406.11036*, 2024.
- LEWIS, P. et al. Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks. *NeurIPS*, 2020.
- SHINN, N. et al. Reflexion: Language Agents with Verbal Reinforcement Learning. *NeurIPS*, 2023.
- WU, Q. et al. AutoGen: Enabling Next-Gen LLM Applications via Multi-Agent Conversation. *arXiv:2308.08155*, 2023.
- YAO, S. et al. ReAct: Synergizing Reasoning and Acting in Language Models. *ICLR*, 2023.
- ZHENG, L. et al. Judging LLM-as-a-Judge with MT-Bench and Chatbot Arena. *NeurIPS*, 2023.

**Documentação e especificações**

- LangGraph: <https://docs.langchain.com/oss/python/langgraph/overview>.
- LangSmith: <https://docs.smith.langchain.com/>.
- Agent2Agent (A2A) Protocol: <https://a2a-protocol.org/>.
- pgvector: <https://github.com/pgvector/pgvector>.
- Ollama: <https://ollama.com/>.
- CoinPaprika API: <https://api.coinpaprika.com/>.

As referências do projeto 1 continuam no relatório dele.


\newpage


<!-- Source: Report/projeto-2-langgraph/relatorio-final/99-apendice.md -->

# Apêndice: diários das etapas

Os capítulos seguintes são os diários técnicos escritos durante o desenvolvimento, em ordem. Cada um registra objetivo, decisões, problemas, evidências e limitações **na data em que foi escrito**; pendências citadas num diário podem ter sido resolvidas em outro. As contagens de testes crescem porque cada etapa acrescenta os seus.

Não há diário das Etapas 6 e 7. A situação delas está na conclusão.


\newpage


<!-- Source: Report/projeto-2-langgraph/etapa-00-avaliacao-e-branch.md -->

# Etapa 0 — Avaliação do repositório-base e branch

Projeto: **Crypto Intelligence Agent — evolução LangGraph** (projeto novo; usa como base o código do projeto
anterior, Fases 1 a 5, documentado em [Report/](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/Report/README.md)).

| | |
|---|---|
| **Período** | 2026-11-23 a 2026-11-23 |
| **Status** | Concluída (aguarda aprovação de decisões para a Etapa 1) |
| **Ambiente** | Manjaro Linux 6.12, Docker Compose, 12 núcleos de CPU, sem GPU; Ollama `gemma4:e2b` (`OLLAMA_REASONING=false`, `num_ctx` 8192), embeddings `nomic-embed-text` |
| **Versões** | Python 3.12.16 (imagem); langchain 1.4.9, langchain-core 1.7.6, langchain-ollama 1.1.0, langgraph 1.2.20, langgraph-prebuilt 1.1.1, langgraph-checkpoint 4.3.1, langsmith 0.14.17, mem0ai 2.2.1, chromadb 1.5.9 |

## Ponto de partida (Git)

| Item | Valor |
|---|---|
| Commit-base (fim do projeto anterior) | `0f9e5a6380addf8b6c3c91b1a0cea0396e3e3330` ("add video link", 2026-11-13 22:50 -0300) |
| Branch de origem | `main` (igual a `origin/main`, árvore limpa) |
| Branch deste projeto | `feature/langgraph-stategraph-agent` |
| Baseline de testes | `docker compose run --rm --no-deps app pytest -q` → 401 passed, 25 deselected (31 s) |

O código do projeto anterior permanece intacto e serve de baseline: `app/integrated/` (agente integrado, Fase 5) e
`app/legacy/` (`AgentExecutor`, Fase 2).

## Objetivo

Trocar o laço implícito do agente integrado por um `StateGraph` explícito (nós, arestas, roteamento condicional),
com estado persistente por `thread_id` (checkpointer SQLite), gestão explícita do histórico e uma arquitetura de
raciocínio alternativa (Reflexion) comparada ao ReAct no mesmo dataset.

## Avaliação do repositório-base

### Arquitetura atual

- **Fase 2 (legado):** `initialize_agent` + `ZERO_SHOT_REACT_DESCRIPTION` (`AgentExecutor`, `langchain-classic`) em
  [app/legacy/react_agent.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/legacy/react_agent.py); `RouterChain` legado em `app/legacy/router_chain.py`.
- **Fase 5 (baseline principal):** `langchain.agents.create_agent` em [app/integrated/agent.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/integrated/agent.py).
  `create_agent` já compila um grafo LangGraph, mas **pré-pronto e opaco**: o laço modelo ↔ ferramentas fica dentro
  dele; prefetch, verificação, correção única e resposta cautelosa ficam em Python imperativo em
  [app/integrated/service.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/integrated/service.py).
- O enunciado deste projeto supõe um `AgentExecutor` como agente anterior; no repositório ele só existe no legado da
  Fase 2. A Fase 5 já migrou para `create_agent` (decisão de 2026-11-05).

### Fluxo atual de um turno (Fase 5)

1. trava por sessão; grava a pergunta no SQLite de conversas;
2. `SessionHistoryAdapter` monta resumo + memórias Mem0 + janela de 10 mensagens (só leitura);
3. prefetch por regra de código em comparação entre redes;
4. `create_agent` (tool calling nativo do Ollama) escolhe e executa ferramentas;
5. `VerificationService` (NLI por afirmação + coerência lógica) contra as observações;
6. no máximo 1 correção com feedback estruturado; se falhar, `cautious_answer`;
7. grava resposta e análise; agenda manutenção (resumo, Mem0).

### Componentes reutilizáveis

| Componente | Local |
|---|---|
| 9 ferramentas estruturadas (API ×6, SQL, RAG, cálculo) + categorias | `app/integrated/tools.py` |
| Prompt do sistema, `trajectory`, `prefetch_messages` | `app/integrated/agent.py` |
| Heurísticas de falha (recusa, comparação sem RAG, histórico sem `get_price_history`) | `app/integrated/service.py` |
| Verificação (claims, evidência, NLI, lógica, política) | `app/verification/` |
| Histórico + Mem0 + resumo | `app/integrated/history.py`, `app/memory/`, `app/persistence/sqlite_store.py` |
| Text-to-Query + `sql_guard` | `app/market_data/` |
| Retrieval Agent + Query Rewriting | `app/retrieval/` |
| Avaliação (20 exemplos, avaliadores, LangSmith/local) | `app/evaluation/`, `evaluation/phase5_dataset.json` |

### Persistência atual

| Armazenamento | Responsabilidade |
|---|---|
| `data/conversations.sqlite3` | Mensagens, resumos, análises (fonte da verdade da conversa) |
| `data/memory_chroma` + `data/mem0_history.sqlite3` | Mem0 (episódica e semântica) |
| `data/chroma` | Base de conhecimento (RAG) |
| `data/market.sqlite3` | Snapshots de mercado |

A Fase 5 recusou de propósito o checkpointer do LangGraph para não criar uma segunda persistência da conversa
(docstring de `app/integrated/history.py`). Este projeto introduz o checkpointer; a divisão de papéis está na seção 4.

### Limitações atuais

- Laço de raciocínio, verificação e correção não aparecem como transições de grafo; difícil de testar por etapa e
  de inspecionar no LangSmith além de spans `traceable`.
- Sem estado de execução recuperável: tool calls e observações de turnos anteriores se perdem (só o texto fica).
- Correção é um segundo `invoke` completo do agente, não um nó.
- Janela de histórico fixa por quantidade de mensagens, sem orçamento de tokens.
- Modelo de 2B ignora parte do roteamento; daí as regras de prefetch e de correção.

### Pontos de integração propostos

- Novo pacote isolado (`app/graph/`) com `state`, `nodes`, `routing`, `builder`, `checkpointer`, `history`,
  `reflexion`, `service`, reaproveitando ferramentas, prompt, verificação e heurísticas existentes.
- `AppContainer` constrói os grafos uma vez (compilados com o checkpointer) e os reaproveita entre requisições.
- Seleção de arquitetura no endpoint do agente, padrão = comportamento atual.
- Avaliação: `app/evaluation/` ganha a arquitetura como parâmetro, sobre o mesmo dataset de 20 exemplos.

### Riscos de compatibilidade

- `langgraph-checkpoint-sqlite` não está instalado; a versão 3.1.3 exige `langgraph-checkpoint>=4.3.1,<5`
  (instalado: 4.3.1) e traz `aiosqlite` e `sqlite-vec`.
- `SqliteSaver` com FastAPI síncrono (threadpool): conexão com `check_same_thread=False` e escrita serializada.
- Tool calling do `gemma4:e2b` foi validado na Fase 5, mas precisa ser revalidado no laço `ToolNode` (várias
  chamadas na mesma mensagem, retorno ao nó do agente).
- Duplicação de mensagens entre checkpoint e SQLite de conversas (seção 4).
- Latência em CPU: a integração completa da Fase 5 levou cerca de 35 min; avaliação de duas arquiteturas × 20
  exemplos será longa.

## Decisões técnicas

| Decisão | Alternativas consideradas | Motivo |
|---|---|---|
| Branch a partir de `0f9e5a6` (`main` = `origin/main`) | — | Último commit do projeto-base, árvore limpa |
| Projeto novo com documentação própria (`Report/projeto-2-langgraph/`), separado das Fases 1 a 5 | Continuar como "Fase 6" do diário anterior | Pedido do usuário (2026-11-23): os requisitos LangGraph formam um projeto novo que usa o código atual como base; o relatório das Fases 1 a 5 fica fechado |

| Checkpointer com papel restrito (aprovado em 2026-11-23): SQLite de conversas segue fonte oficial da conversa (API, resumos, Mem0); checkpoint com `thread_id = session_id` guarda só o estado de execução do grafo (tool calls, observações, evidência, verificação), recortado antes do LLM e apagado no `DELETE` da sessão | Sem checkpointer (decisão do projeto-base); checkpoint como fonte única da conversa | Atende ao requisito de estado recuperável sem criar segunda fonte da verdade das mensagens; reverte de forma documentada a recusa da Fase 5 |
| Relatório final (aprovado em 2026-11-23): capítulos em `Report/projeto-2-langgraph/relatorio-final/`, gerado em `docs/projeto-2-langgraph/final-report.md` + PDF por variante do `generate-report.sh`, em português | `reports/langgraph-evolution-final-report.md` (sugestão do enunciado) | Segue a convenção do repositório (`Report/` → script → `docs/`) sem tocar no relatório das Fases 1 a 5 |

## Pendências para a Etapa 1

Nenhuma: decisões aprovadas.


\newpage


<!-- Source: Report/projeto-2-langgraph/etapa-01-stategraph-minimo.md -->

# Etapa 1 — StateGraph mínimo (agent, ToolNode, tools_condition)

| | |
|---|---|
| **Período** | 2026-11-23 a 2026-11-23 |
| **Status** | Concluída |
| **Ambiente** | Docker Compose, CPU (12 núcleos, sem GPU); Ollama `gemma4:e2b`, `OLLAMA_REASONING=false`, `num_ctx` 8192 |
| **Versões** | langgraph 1.2.20, langgraph-prebuilt 1.1.1, langchain-core 1.7.6, langchain-ollama 1.1.0 |

## Objetivo

Grafo ReAct explícito com estado tipado, nó do agente, `ToolNode`, `tools_condition` e arestas condicionais,
validado com ferramenta real, antes de persistência e Reflexion.

## Escopo

- **Dentro:** estado, nós `agent`/`tools`/`finalize`, roteamento, limite de iterações, tratamento de erro de
  ferramenta, classificação da arquitetura anterior, teste real de tool calling no grafo.
- **Fora (e por quê):** demais ferramentas, evidência e verificação (Etapa 2); checkpointer (Etapa 3); histórico
  (Etapa 4); API (Etapa 7). O enunciado pede o grafo básico funcionando antes disso.

## Solução implementada

Pacote novo [app/graph/](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/graph), sem alterar `app/integrated` nem `app/legacy`:

| Arquivo | Conteúdo |
|---|---|
| [state.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/graph/state.py) | `ReactState` (`messages` com `add_messages`, `user_query`, `llm_calls`, `final_response`) |
| [nodes.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/graph/nodes.py) | `make_agent_node` (bind_tools uma vez; latência e tokens por chamada), `finalize` |
| [routing.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/graph/routing.py) | `tools_condition` + mapa de destinos |
| [builder.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/graph/builder.py) | `build_react_graph`, `tool_error_observation` |
| [run.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/graph/run.py) | `run_react`, `graph_config` (limite de iterações, `thread_id`, metadados), `GraphRun` |

Fluxo: `START → agent ─(tool_calls)→ tools → agent ─(sem tool_calls)→ finalize → END`. Diagrama e classificação
da arquitetura anterior em [docs/projeto-2-langgraph/langgraph-architecture.md](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/projeto-2-langgraph/langgraph-architecture.md).

Reaproveitado do projeto-base: `SYSTEM_PROMPT`, `trajectory` e `_text` (`app/integrated/agent.py`),
`structured_tools` (`app/integrated/tools.py`), fábricas de ferramentas reais.

## Decisões técnicas

| Decisão | Alternativas consideradas | Motivo |
|---|---|---|
| Pacote `app/graph/` | `app/agents/langgraph/` com `app/agents/legacy/` (sugestão do enunciado) | Mover `app/integrated` e `app/legacy` seria refatoração sem relação; `app/agents/` já é a fábrica da Fase 2 |
| Prompt do sistema fora do estado | Guardar `SystemMessage` em `messages` | Não se repete no histórico nem no checkpoint; o nó o injeta a cada chamada |
| Estado só com campos usados | Todos os campos sugeridos de uma vez | Campos de evidência/verificação entram com os nós que os produzem |
| `handle_tool_errors=tool_error_observation` | Padrão do `ToolNode` | Ver problema 5.1 |
| `recursion_limit = 2 × max_iterations + 3` | Limite padrão (25) | Mesmo limite de iterações do projeto-base (`AGENT_MAX_ITERATIONS=6` → 15); ver problema 5.2 |
| `langgraph==1.2.20` fixado em `requirements.txt` | Depender só do transitivo do `langchain` | Agora é importado diretamente; mesma versão já instalada |

## Problemas encontrados e como foram resolvidos

### `ToolNode` relança exceções de ferramenta

- **Sintoma:** teste offline com ferramenta que lança `RuntimeError` derrubou o grafo.
- **Causa:** no langgraph-prebuilt 1.1.1, o `handle_tool_errors` padrão (`_default_handle_tool_errors`) só
  converte erro de argumento inválido; o resto é relançado.
- **Correção:** `tool_error_observation` devolve a mesma observação JSON de erro das ferramentas
  (`{"ok": false, "error": {"kind": "tool_error", ...}}`); o `ToolMessage` sai com `status="error"` e o agente
  continua.
- **Evidência:** `test_tool_exception_becomes_error_observation_and_loop_continues`.

### Limite de recursão uma unidade abaixo do necessário

- **Sintoma:** com `max_iterations=2`, um turno com exatamente 2 rodadas de ferramenta falhou com
  `GraphRecursionError: Recursion limit of 6 reached`.
- **Causa:** a conta inicial (2 × iterações + 2 = 6 passos) igualava o limite; o LangGraph exige passos < limite.
- **Correção:** margem +3. **Evidência:** `test_limit_allows_exactly_max_iterations` e `test_iterations_are_bounded`.

### Falso negativo no teste real (parser de números)

- **Sintoma:** `test_single_tool_selection_execution_and_answer` falhou com "resposta não usa o preço observado".
- **Causa:** o modelo respondeu `$61,370.93` (formato en-US); o parser do teste tratava a vírgula como decimal
  (pt-BR). O modelo estava certo.
- **Correção:** parser aceita os dois formatos (último separador = decimal, salvo milhar com 3 dígitos).

## Evidências e métricas

Testes offline: `docker compose run --rm --no-deps -v "$PWD":/app app pytest -q` → **412 passed**, 25 deselected
(401 do projeto-base + 11 novos em [tests/unit/test_graph_react.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/tests/unit/test_graph_react.py)).

Teste real (2026-11-23 23:43 UTC): `pytest -m "integration or network" tests/integration/test_graph_react_live.py`
→ **3 passed** em 40 s. Log: [etapa-01-react-live.log](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-01-react-live.log);
JSONL: [etapa-01-react-live.jsonl](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-01-react-live.jsonl).

| Pergunta | Ferramentas (args) | Chamadas ao modelo | Latência por chamada (s) | Total (s) | Tokens in/out |
|---|---|---|---|---|---|
| Qual é o preço atual do Bitcoin? | `get_market_data(BTC)` | ferramenta → resposta | 0,75 / 5,24 | 6,15 | 2525 / 80 |
| Compare o preço atual do Bitcoin e do Ethereum. | `get_market_data(BTC)`, `get_market_data(ethereum)` na **mesma** mensagem | ferramentas → resposta | 1,60 / 13,48 | 15,26 | 2875 / 217 |
| Calcule a variação percentual de 100 para 150. | `calculate_percent_change(100, 150)` | ferramenta → resposta | 1,32 / 1,55 | 2,88 | 2297 / 49 |
| Olá! O que você consegue fazer? | — | resposta | 15,16 | 15,16 | 1082 / 231 |

Ciclo observado nas mensagens: `HumanMessage → AIMessage(tool_calls) → ToolMessage(s) → AIMessage`. A primeira
execução (antes da correção do parser) teve as mesmas escolhas de ferramenta; a latência da primeira chamada foi
maior (16,6 s) por carga do modelo.

## Limitações conhecidas

- Só duas ferramentas reais nesta etapa (`get_market_data`, `calculate_percent_change`).
- Sem evidência consolidada nem verificação no grafo; a resposta sai do `finalize` sem checagem.
- Uma execução por pergunta; latências não são média.
- `llm_calls` acumula por soma: com checkpointer (Etapa 3), precisa ser zerado ou separado por turno.

## Aprendizados

- O `gemma4:e2b` emite várias chamadas paralelas na mesma `AIMessage` com tool calling nativo, e o `ToolNode`
  as executa antes de voltar ao agente.
- Comportamentos padrão do `ToolNode` mudaram entre versões; testar falha de ferramenta explicitamente.

## Pendências e insumos para a próxima etapa

- Etapa 2: todas as 9 ferramentas (API, SQL, RAG com Query Rewriting, cálculo), nós `collect_evidence`,
  `verify_response`, `revise_response` reaproveitando `VerificationService` e a política de correção única,
  cenários API+SQL e API+RAG.


\newpage


<!-- Source: Report/projeto-2-langgraph/etapa-02-ferramentas-evidencia.md -->

# Etapa 2 — Integração completa das ferramentas, evidência e verificação no grafo

| | |
|---|---|
| **Período** | 2026-11-23 a 2026-11-24 |
| **Status** | Concluída |
| **Ambiente** | Docker Compose, CPU (12 núcleos, sem GPU); Ollama `gemma4:e2b` (chat e verificação), `nomic-embed-text`; snapshots locais: 29 registros de 10 ativos (2026-11-05) |
| **Versões** | langgraph 1.2.20, langgraph-prebuilt 1.1.1, langchain-core 1.7.6, langchain-ollama 1.1.0 |

## Objetivo

Levar ao grafo as 9 ferramentas do projeto-base (API, SQL, RAG com Query Rewriting, cálculo), consolidar a
evidência com proveniência, validar tratamento de erro e cenários combinados (API + SQL, API + RAG), e trazer a
verificação e a correção única do agente integrado como nós.

## Escopo

- **Dentro:** nós `prefetch`, `collect_evidence`, `verify_response`, `revise_response`, `finalize`; latência
  por ferramenta; reuso das regras de correção da Fase 5; testes offline e reais.
- **Fora (e por quê):** checkpointer (Etapa 3), gestão de histórico (Etapa 4), API (Etapa 7). Seleção semântica de
  ferramentas: não justificada (9 ferramentas; ver seção 6.3).

## Solução implementada

Grafo e tabelas de estado, nós e rotas em [docs/projeto-2-langgraph/langgraph-architecture.md](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/projeto-2-langgraph/langgraph-architecture.md).
Resumo do fluxo:

`START → prefetch → agent ⇄ tools → collect_evidence → verify_response → (revise_response → agent …) → finalize → END`

| Arquivo | Mudança |
|---|---|
| [app/graph/state.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/graph/state.py) | `turn_id`, `tool_results`, `evidence`, `draft_answer`, `verification_result`, `correction_attempts`, `original_*`, `execution_metadata` |
| [app/graph/nodes.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/graph/nodes.py) | Nós novos, `timed_tool_call` (latência via `wrap_tool_call`), leitura do turno por `turn_id` |
| [app/graph/routing.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/graph/routing.py) | `route_after_verification` (correção única) |
| [app/graph/builder.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/graph/builder.py) | `verifier`, `max_corrections`, `prefetch` opcionais |
| [app/graph/run.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/graph/run.py) | `turn_input` (zera campos do turno, `Overwrite` em `llm_calls`), `recursion_limit` com a passada de correção, `GraphRun` com verificação e status |
| [app/integrated/service.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/integrated/service.py) | Extração de `agent_failed`, `should_correct`, `correction_feedback`, `settle_correction`, `deliverable_answer`, `reply_status` (sem mudança de comportamento) |

## Decisões técnicas

| Decisão | Alternativas consideradas | Motivo |
|---|---|---|
| Extrair as regras de política do `IntegratedAgentService` para funções de módulo | Copiar a lógica para os nós | Evita duplicar regra de negócio; os dois caminhos usam as mesmas funções. Suíte da Fase 5 continua verde |
| Verificação e correção como nós (`verify_response` → `revise_response` → `agent`) | Manter a correção como segundo `invoke` (como na Fase 5) | A correção vira transição explícita do grafo e reaproveita as mensagens já no estado (sem repetir chamadas) |
| Turno identificado por `turn_id` (id da `HumanMessage`) | Índice da mensagem; última `HumanMessage` | O feedback da correção também é `HumanMessage`; com histórico/checkpoint o índice muda. O id é estável |
| `llm_calls` zerada por turno com `Overwrite` | `turn_id` em cada entrada e filtro na leitura | Não acumula no checkpoint (Etapa 3) |
| Estado só com tipos JSON | Modelos Pydantic no estado | Serialização previsível no checkpoint |
| Manter a pré-consulta fixa das comparações entre redes como nó opcional | Remover (deixar tudo com o modelo) | Regra documentada do projeto-base (Fase 5, seção 5.11); único ponto de ordem fixa |
| Latência de ferramenta via `wrap_tool_call` do `ToolNode` | Envolver cada ferramenta | Um ponto só, sem tocar nas ferramentas |
| Sem seleção semântica de ferramentas | Pré-seleção por embeddings | 9 ferramentas; a decisão do modelo levou 6,4 a 8,7 s com o modelo carregado e acertou todas as ferramentas (seção 6.3) |

## Problemas encontrados e como foram resolvidos

### Teste "SQL falha → API" disparou correção

- **Sintoma:** teste offline com a pergunta "Preço do BTC nos últimos 90 dias no banco?" esgotou o roteiro do
  modelo falso (`StopIteration`).
- **Causa:** a regra `skipped_history` do projeto-base (caso real de 2026-11-13) viu "últimos 90 dias" sem
  `get_price_history` e pediu a correção. O grafo estava certo; o teste não previa a regra.
- **Correção:** pergunta do teste trocada para isolar SQL → API; novo teste
  `test_history_question_without_price_history_uses_baseline_rule` cobre a regra no grafo.

### Correção e reescrita não apareceram nos 6 cenários reais

- **Sintoma:** os 6 casos reais foram verificados na primeira passada; nenhum usou a correção, e o Retrieval
  Agent decidiu "pergunta original adequada" em todos os casos RAG.
- **Ação:** sonda com vocabulário coloquial ([etapa-02-rewrite-probe.jsonl](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-02-rewrite-probe.jsonl)):
  - "Moeda que tenta valer sempre um dólar pode quebrar?" → distância 0,415 > 0,33 → consulta reescrita
    ("riscos de stablecoins falha estabilidade moeda dólar"), 7 afirmações sustentadas.
  - "Por que tanta gente fala da grana parada dentro dos protocolos de empréstimo cripto?" → verificação
    `partially_verified` (1 sustentada, 1 neutra) → `revise_response` → resposta corrigida. Caminho real da
    correção no grafo.
- **Achado:** na primeira sonda, o trecho recuperado (distância 0,220, aceito) não tratava de TVL e a resposta
  disse que não encontrou o tema. Limitação de recuperação herdada do projeto-base, não do grafo.

## Evidências e métricas

### Testes

- Offline: `docker compose run --rm --no-deps -v "$PWD":/app app pytest -q` → **427 passed**, 28 deselected
  (412 da Etapa 1 + 15 em [tests/unit/test_graph_tools_evidence.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/tests/unit/test_graph_tools_evidence.py)).
  Inclui os testes da Fase 5, inalterados, após a extração das regras.
- Real (2026-11-24 00:03–00:10 UTC): `pytest -m "integration or network" tests/integration/test_graph_tools_live.py`
  → **6 passed** em 413,65 s. Log: [etapa-02-tools-live.log](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-02-tools-live.log);
  JSONL: [etapa-02-tools-live.jsonl](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-02-tools-live.jsonl).

### Cenários reais

| Caso | Ferramentas (latência, s) | Verificação | Status | Total (s) |
|---|---|---|---|---|
| API + SQL: preço atual do BTC × último snapshot local | `get_market_data` (0,60), `query_market_database` (10,36) | verified (2/2) | complete | 49,1 |
| API + RAG: o que é PoS + preço do ETH | `search_knowledge_base` (0,79), `get_market_data` (0,42) | verified (4/4) | complete | 52,8 |
| SQL: 3 maiores market caps no banco local | `query_market_database` (12,20) | verified (3/3) | complete | 76,5 |
| RAG: staking no Ethereum | `search_knowledge_base` (0,07) | verified (5/5) | complete | 54,0 |
| Erro: preço da "XQZWV" | `get_market_data` (falhou) `not_found` (0,46) | verified (0 afirmações) | failed | 11,3 |
| Comparação Solana × Ethereum (pré-consulta) | 3× `search_knowledge_base`, 2× `get_asset_profile`, 2× `get_market_data` (pré-consulta) | verified (8/8) | complete | 167,4 |

Exemplo API + SQL (resposta real): "O preço atual do Bitcoin (BTC) é de **$61,155.93 USD**, conforme dados da
CoinPaprika atualizados em 24/11/2026 às 00:04:09 […]. O último snapshot do Bitcoin armazenado no banco local tem
um preço de **$75,897.16 USD**, coletado em 05/11/2026 às 23:54:09Z." Fonte e horário de cada dado preservados;
ao vivo e armazenado diferenciados.

No caso de erro, a resposta foi "Não foi possível encontrar dados de mercado para a criptomoeda XQZWV." e a
limitação foi registrada (`get_market_data: not_found`).

### Seleção de ferramentas e latência

| Caso | Decisão do modelo (s) | Ferramentas pedidas na 1ª chamada | Necessárias? | Resposta (s) | Ferramentas (s) | Restante: verificação (s) |
|---|---|---|---|---|---|---|
| API + SQL | 21,56 (inclui carga do modelo) | `get_market_data`, `query_market_database` | sim, ambas | 12,28 | 10,96 | 4,3 |
| API + RAG | 7,41 | `search_knowledge_base`, `get_market_data` | sim, ambas | 16,85 | 1,21 | 27,4 |
| SQL | 8,73 | `query_market_database` | sim | 20,57 | 12,20 | 35,0 |
| RAG | 6,39 | `search_knowledge_base` | sim | 13,09 | 0,07 | 34,4 |
| Erro | 6,60 | `get_market_data` | sim | 2,83 | 0,46 | 1,5 |

- Acerto de seleção nos 5 casos com escolha do modelo: 5/5 com todas as ferramentas necessárias, 0 chamadas
  desnecessárias ou repetidas. Nos casos combinados, o modelo pediu as duas ferramentas **na mesma mensagem**
  (uma única rodada de ferramentas).
- O custo dominante é o modelo (decisão + resposta) e a verificação (NLI e coerência, também no Ollama). As
  ferramentas só pesam no Text-to-Query (10–12 s, porque gera SQL com o LLM).
- Uma execução por caso: valores indicativos, não médias. Medição sistemática na Etapa 6.

## Limitações conhecidas

- A pré-consulta roda fora do `ToolNode`: suas ferramentas ficam sem latência medida (`None`).
- Verificação sem tempo próprio no estado além do `elapsed_s` do `VerificationResult`; a tabela 6.3 deduz o
  restante por diferença.
- `GraphRecursionError` ainda não é tratado (o serviço da Etapa 7 deve convertê-lo em resposta de limitação).
- Uma execução por cenário; correção real observada em 1 sonda.

## Aprendizados

- O caminho de correção, antes um segundo `invoke` escondido no serviço, ficou visível como `verify_response →
  revise_response → agent`, reaproveitando as mensagens já no estado.
- Extrair a política para funções puras foi o que permitiu reuso real entre o serviço da Fase 5 e o grafo.

## Pendências e insumos para a próxima etapa

- Etapa 3: `SqliteSaver` (`langgraph-checkpoint-sqlite==3.1.3`), `thread_id = session_id`, continuação entre
  requisições e após reinício, isolamento entre threads, apagar a thread junto com a sessão.


\newpage


<!-- Source: Report/projeto-2-langgraph/etapa-03-checkpointer-threads.md -->

# Etapa 3 — Checkpointer persistente e threads

| | |
|---|---|
| **Período** | 2026-11-24 a 2026-11-24 |
| **Status** | Concluída |
| **Ambiente** | Docker Compose, CPU (12 núcleos, sem GPU); Ollama `gemma4:e2b` |
| **Versões** | langgraph 1.2.20, langgraph-checkpoint 4.3.1, **langgraph-checkpoint-sqlite 3.1.3** (novo; traz aiosqlite 0.22.1 e sqlite-vec 0.1.9), langgraph-prebuilt 1.1.1 |

## Objetivo

Estado do grafo persistente por `thread_id`, retomável entre requisições e após reinício, com threads isoladas,
sem misturar responsabilidades com o SQLite de conversas, o Mem0, o Chroma e os snapshots.

## Escopo

- **Dentro:** `SqliteSaver` em arquivo próprio, mapeamento sessão → thread, reset dos campos por turno, retomada
  de turno interrompido, exclusão das threads da sessão, testes offline e reais.
- **Fora (e por quê):** recorte do histórico e filtragem de mensagens internas (Etapa 4); uso na API, threads de
  sessões antigas e tratamento de thread pendente na nova mensagem (Etapa 7).

## Solução implementada

Referência completa em [docs/projeto-2-langgraph/langgraph-persistence.md](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/projeto-2-langgraph/langgraph-persistence.md).

| Arquivo | Mudança |
|---|---|
| [app/graph/checkpointer.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/graph/checkpointer.py) | `open_checkpointer`, `close_checkpointer`, `thread_id_for`, `thread_config`, `pending_nodes`, `delete_session_threads` |
| [app/graph/run.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/graph/run.py) | `resume_react`; recusa de `history` em thread com estado; `graph_run` comum |
| [app/config.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/config.py), `.env.example` | `GraphSettings`, `GRAPH_CHECKPOINT_DB_PATH=data/langgraph_checkpoints.sqlite3` |
| [Makefile](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/Makefile) | `clean-data` apaga também os checkpoints |
| `requirements.txt` | `langgraph-checkpoint-sqlite==3.1.3`; `langgraph-prebuilt==1.1.1` e `langgraph-checkpoint==4.3.1` fixados |

## Decisões técnicas

| Decisão | Alternativas consideradas | Motivo |
|---|---|---|
| Checkpoint = estado de execução; SQLite de conversas segue fonte da verdade (aprovada em 2026-11-23) | Sem checkpointer (projeto-base); checkpoint como fonte única | Estado recuperável sem segundo histórico oficial |
| `SqliteSaver` síncrono, uma conexão com `check_same_thread=False` | `AsyncSqliteSaver`; conexão por requisição | A aplicação é FastAPI síncrona; o saver tem `threading.Lock` próprio |
| `thread_id = session_id`; outras arquiteturas com sufixo `:<arquitetura>` | Sempre com prefixo; mesma thread para todas | Preserva o id da conversa (pedido do enunciado) e evita que um grafo leia o estado de outro esquema |
| Campos do turno zerados na entrada (`turn_input`, `Overwrite` em `llm_calls`) | Acumular e filtrar por turno | Correção única e métricas por turno; checkpoint não cresce com métricas antigas |
| `run_react` recusa `history` em thread com estado | Aceitar e duplicar | Evita mensagens repetidas no estado |
| Fixar `langgraph-prebuilt==1.1.1` e `langgraph-checkpoint==4.3.1` | Aceitar 1.1.3 / 4.3.2 do rebuild | Ver problema 5.1 |

## Problemas encontrados e como foram resolvidos

### Rebuild trouxe versões novas de dependências transitivas

- **Sintoma:** depois de acrescentar `langgraph-checkpoint-sqlite` ao `requirements.txt`, a imagem passou a ter
  `langgraph-prebuilt` 1.1.3 e `langgraph-checkpoint` 4.3.2 (antes 1.1.1 e 4.3.1).
- **Causa:** as duas não estavam fixadas; com a camada do `pip install` invalidada, o pip resolveu as mais novas.
- **Correção:** fixadas nas versões validadas nas Etapas 1 e 2 (o tratamento de erro do `ToolNode` foi verificado
  em 1.1.1). `pip check` sem conflitos.

### Seguimento com dado do turno anterior saiu "não confirmado"

- **Sintoma:** no teste real, "E o Ethereum? Qual dos dois teve a maior variação em 24h?" consultou só o ETH; a
  resposta citou o BTC do turno anterior com "(não confirmado pelas fontes consultadas)".
- **Causa:** o modelo viu a observação do BTC no checkpoint, mas a verificação usa só a evidência do turno.
  A correção única não reconsultou o BTC.
- **Situação:** registrado como insumo da Etapa 4 (evidência = observações que o modelo viu após o recorte).

## Evidências e métricas

- Offline: `docker compose run --rm --no-deps -v "$PWD":/app app pytest -q` → **435 passed**, 34 deselected (8
  novos em [tests/unit/test_graph_persistence.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/tests/unit/test_graph_persistence.py)); sem avisos de
  desserialização.
- Real (2026-11-24 00:27–00:29 UTC): `pytest -m "integration or network" tests/integration/test_graph_persistence_live.py`
  → **4 passed** em 124,79 s. Log: [etapa-03-persistence-live.log](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-03-persistence-live.log);
  JSONL: [etapa-03-persistence-live.jsonl](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-03-persistence-live.jsonl).

| Caso | Ferramentas | Chamadas ao modelo | Tokens de entrada | Mensagens na thread | Checkpoints | Total (s) |
|---|---|---|---|---|---|---|
| Turno 1 (A): preço do BTC | `get_market_data(BTC)` | 2 | 4.126 | 4 | 9 | 23,6 |
| Seguimento (A): ETH × BTC em 24h | `get_market_data(ethereum)` | 3 (com correção) | 8.200 | 10 | 22 | 51,9 |
| Isolamento (B): "sobre qual cripto perguntei?" | — | 2 | 3.926 | 4 | 11 | 12,7 |
| Reinício (processo novo, A): "quais ativos perguntei?" | — | — | — | 10 antes do turno | — | 30,2 |

Respostas reais:
- Isolamento (B): "Não foi possível identificar nenhuma criptomoeda mencionada em suas perguntas anteriores nesta
  conversa."
- Reinício (A): "Você perguntou sobre o preço atual do Bitcoin e sobre a variação de 24 horas entre o Bitcoin e o
  Ethereum (não confirmado pelas fontes consultadas). Aviso: a verificação automática não confirmou toda a
  resposta." O conteúdo está certo; a marca vem da limitação 2 da seção 7.

## Limitações conhecidas

1. Evidência da verificação restrita ao turno (problema 5.2).
2. Afirmações sobre a própria conversa não têm evidência de ferramenta e saem "não confirmadas" (herdado).
3. Feedback da correção e instrução da pré-consulta ficam na thread e seriam vistos nos turnos seguintes.
4. Contexto cresce a cada turno (8.200 tokens no 2º turno, com correção).
5. Sessões anteriores ao checkpointer não têm thread.
6. Histórico de checkpoints sem poda (só a exclusão da sessão remove).

## Aprendizados

- Retomada após falha é um ganho concreto do checkpoint por super-step: o turno continua do nó pendente sem
  repetir ferramentas.
- Persistir o estado expõe ao modelo observações antigas; a régua da verificação precisa acompanhar o que o modelo
  vê.

## Pendências e insumos para a próxima etapa

- Etapa 4: recorte (`trim_messages`) e filtragem sem chamadas órfãs, preservando instruções do sistema e a pergunta;
  filtrar mensagens internas; evidência alinhada ao contexto visto; reaproveitar resumo e Mem0 do projeto-base sem
  injeção repetida; testes de conversa longa.


\newpage


<!-- Source: Report/projeto-2-langgraph/etapa-04-gestao-historico.md -->

# Etapa 4 — Gestão do histórico

| | |
|---|---|
| **Período** | 2026-11-28 a 2026-11-28 |
| **Status** | Concluída |
| **Ambiente** | Docker Compose, CPU (12 núcleos, sem GPU); Ollama `gemma4:e2b`, `OLLAMA_NUM_CTX=8192` |
| **Versões** | langchain-core 1.7.6 (`trim_messages`, `count_tokens_approximately`), langgraph 1.2.20, langgraph-checkpoint-sqlite 3.1.3 |

## Objetivo

Impedir o estouro de contexto com o histórico acumulado no checkpoint: filtragem e recorte sem chamadas de
ferramenta órfãs, preservando instruções do sistema e a pergunta, reaproveitando resumo e Mem0 sem repetição.
Resolver também os pontos abertos da Etapa 3 (evidência × contexto, mensagens internas, crescimento).

## Escopo

- **Dentro:** nó `manage_history`, filtragem, recorte por orçamento, resumo + Mem0 no prompt, evidência alinhada
  ao contexto (opção 1 aprovada em 2026-11-28), resposta entregue no estado, testes offline e reais.
- **Fora (e por quê):** sumarização de observações antigas (o recorte bastou nas medições; fica como melhoria);
  gravação dos turnos no SQLite de conversas e manutenção de resumo/Mem0 a partir do grafo (Etapa 7, serviço).

## Solução implementada

Referência: [docs/projeto-2-langgraph/langgraph-memory-management.md](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/projeto-2-langgraph/langgraph-memory-management.md).

| Arquivo | Mudança |
|---|---|
| [app/graph/memory.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/graph/memory.py) | `internal_message`, `split_turns`, `clean_turn`, `select_history` (`trim_messages`) |
| [app/graph/nodes.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/graph/nodes.py) | Nó `manage_history`; `context_messages` no `agent`; evidência com observações anteriores visíveis; mensagens internas marcadas; `finalize` troca o rascunho pela resposta entregue |
| [app/graph/state.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/graph/state.py), [run.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/graph/run.py), [builder.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/graph/builder.py) | `session_id`, `history_ids`, `memory_context`; `history_max_tokens` e `memory` na montagem; limite de passos +1 |
| [app/integrated/history.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/integrated/history.py) | `SessionHistoryAdapter.context` extraído de `load` (resumo + Mem0 sem a janela), sem mudar `load` |

Grafo: `START → manage_history → [prefetch] → agent ⇄ tools → collect_evidence → [verify_response → revise_response]
→ finalize → END`.

## Decisões técnicas

| Decisão | Alternativas consideradas | Motivo |
|---|---|---|
| Evidência = observações vistas pelo modelo (turno + anteriores mantidas), horário original, `context: previous_turn` (aprovada em 2026-11-28) | Exigir nova consulta de todo dado citado | Verificação coerente com o contexto; menos chamadas. Risco: dado antigo reaproveitado, sempre com horário |
| Recorte por turno inteiro com `trim_messages(start_on="human")` após filtrar as internas | Recorte por mensagem; janela fixa de N mensagens | Garante pares chamada/resultado; orçamento em tokens em vez de contagem |
| Nada apagado do checkpoint (seleção por `history_ids`) | `RemoveMessage` das mensagens antigas | Checkpoint continua auditável; recorte é decisão por turno |
| Orçamento padrão = `CONTEXT_BUDGET_TOKENS` (3.000) do projeto-base | Novo parâmetro | Reuso da configuração existente; cabe em `num_ctx` 8.192 com prompt, esquemas e turno atual |
| Resumo só com turnos recortados ou thread vazia | Sempre; nunca | Sem repetir o que está nas mensagens; cobre o que saiu |
| Memória no prompt do sistema via campo `memory_context` | `SystemMessage` em `messages` | Não acumula no checkpoint nem entre turnos |
| Extrair `SessionHistoryAdapter.context` | Reimplementar resumo + Mem0 no grafo | Sem duplicar a regra de exclusão de memórias já presentes |

## Problemas encontrados e como foram resolvidos

### Testes antigos esperavam evidência só do turno

- **Sintoma:** `test_follow_up_resumes_from_checkpoint_in_a_separate_request` e o teste de trajetória da Etapa 2
  falharam após a mudança.
- **Causa:** comportamento novo aprovado (observação anterior visível entra na evidência).
- **Correção:** asserções atualizadas para o comportamento decidido: trajetória só do turno; evidência com a
  observação anterior marcada e o horário original.

### Cenário do teste de resumo não recortava

- **Sintoma:** o teste esperava resumo no 3º turno, mas nada havia sido recortado.
- **Causa:** tamanhos de mensagem pequenos demais para o orçamento.
- **Correção:** tamanhos ajustados para que só o 3º turno recorte (asserção `dropped_turns == 1`).

### Seguimento ainda saiu `contradicted`, por outro motivo

- **Sintoma:** no teste real, o turno 2 ("E o Ethereum? Qual dos dois teve a maior variação em 24h?") teve as duas
  afirmações numéricas sustentadas (BTC −0,72% pela observação do turno anterior, ETH −1,18%), mas status
  `contradicted` com 1 erro lógico.
- **Causa:** regra determinística `numeric_comparison` do verificador do projeto-base. Reexecutada isoladamente:
  "compara ETH e BTC em percent_change_24h, mas os dados são ETH=-1.18 e BTC=-0.72". A resposta disse "maior
  variação percentual **negativa**" (maior magnitude), o que está certo; a regra lê "maior" como maior valor.
- **Situação:** falso positivo herdado, independente da gestão de histórico; afeta todas as arquiteturas igualmente.
  Registrado como limitação; não corrigido nesta etapa.

## Evidências e métricas

- Offline: `docker compose run --rm --no-deps -v "$PWD":/app app pytest -q` → **448 passed**, 38 deselected (13
  novos em [tests/unit/test_graph_memory.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/tests/unit/test_graph_memory.py)). Suíte da Fase 5 inalterada
  após a extração de `SessionHistoryAdapter.context` (435 passed antes dos testes novos).
- Real (2026-11-28 ~20:07–20:14 UTC): `pytest -m "integration or network" tests/integration/test_graph_memory_live.py`
  → **1 passed** em 394,54 s (8 turnos). Log: [etapa-04-memory-live.log](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-04-memory-live.log);
  JSONL: [etapa-04-memory-live.jsonl](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-04-memory-live.jsonl).


\begingroup\scriptsize

| Turno | Caso | Ferramentas | Tokens de entrada reais (1ª chamada) | Turnos mantidos / anteriores | Mensagens filtradas | Histórico estimado (tokens) | Evidência anterior | Verificação | Total (s) |
|---|---|---|---|---|---|---|---|---|---|
| 1 | API | `get_market_data` | 1.882 | 0 / 0 | 0 | 0 | — | verified | 32,7 |
| 2 | Seguimento | `get_market_data` (ETH) | 2.335 | 1 / 1 | 0 | 263 | BTC | contradicted → corrigido (5.3) | 37,2 |
| 3 | RAG | `search_knowledge_base` | 2.918 | 2 / 2 | 2 | 662 | BTC, ETH | verified | 54,3 |
| 4 | SQL | `query_market_database` | 3.816 | 3 / 3 | 2 | 1.535 | +RAG | verified | 28,1 |
| 5 | RAG | `search_knowledge_base` | 4.458 | 4 / 4 | 2 | 1.976 | +SQL | verified | 73,2 |
| 6 | API | `get_global_market` | 5.407 | 5 / 5 | 2 | 2.893 | +RAG | verified | 8,8 |
| 7 | API + RAG | `get_asset_profile`, `get_market_data` | 5.268 | 5 / 6 | 2 | 2.832 | (turno 1 saiu) | verified | 90,4 |
| 8 | Seguimento | 3× `get_market_data` | 4.615 | 4 / 7 | 2 | 2.205 | (turnos 1–3 saíram) | verified (com correção) | 67,5 |

\endgroup


- O contexto cresceu até o orçamento (turno 6: 5.407 tokens reais) e parou de crescer quando o recorte começou
  (turnos 7 e 8), sempre abaixo de `num_ctx` 8.192.
- As 2 mensagens filtradas por turno a partir do 3º são o feedback de correção e o rascunho do turno 2.
- Turno 8 ("Dos ativos que consultamos ao vivo nesta conversa, qual estava com o maior preço?"): com o turno 1
  recortado, o modelo reconsultou BTC, ETH e USDT ao vivo e respondeu "o Bitcoin (BTC) estava com o maior preço
  atual, atingindo $59,294.84 USD", com 4/4 afirmações sustentadas.
- Mem0 e resumo: 0 memórias e nenhum resumo neste teste, porque a manutenção do projeto-base não roda sem o
  serviço gravando os turnos no SQLite de conversas (Etapa 7). O caminho foi validado offline com o adaptador real
  (`test_real_adapter_context_reuses_summary_and_mem0_and_skips_memories_already_in_context`).

## Limitações conhecidas

1. Falso positivo da regra `numeric_comparison` com "maior variação negativa" (5.3), herdado do projeto-base.
2. Tokens estimados (~4 caracteres/token) no recorte; o número real só aparece depois, em `llm_calls`.
3. Turno atual nunca recortado: uma comparação com 7 consultas pré-feitas pode sozinha ocupar boa parte do
   contexto.
4. Resumo e Mem0 dependem da manutenção do projeto-base alimentada pelo serviço (Etapa 7); não exercitados no
   teste real desta etapa.
5. Afirmações sobre a própria conversa seguem sem evidência de ferramenta (herdado).

## Aprendizados

- Recortar por turno, depois de filtrar o que é controle interno, resolve a consistência de tool calls sem lógica
  especial: `start_on="human"` passa a ser suficiente.
- Manter o checkpoint completo e selecionar por turno separa duas coisas: o que foi executado (auditoria) e o que
  o modelo vê (contexto).

## Pendências e insumos para a próxima etapa

- Etapa 5 (Reflexion): grafo separado com `generate_initial_answer → reflect → revise_answer →
  evaluate_final_answer`, reaproveitando ferramentas, `manage_history`, evidência e `VerificationService`; reflexão
  estruturada; 1 reflexão + 1 revisão; thread própria (`<sessão>:reflexion`).


\newpage


<!-- Source: Report/projeto-2-langgraph/etapa-05-reflexion.md -->

# Etapa 5 — Reflexion

| | |
|---|---|
| **Período** | 2026-11-28 a 2026-11-28 |
| **Status** | Concluída |
| **Ambiente** | Docker Compose, CPU (12 núcleos, sem GPU); Ollama `gemma4:e2b`, `OLLAMA_NUM_CTX=8192` |
| **Versões** | langgraph 1.2.20, langgraph-prebuilt 1.1.1, langchain-core 1.7.6 |

## Objetivo

Implementar uma arquitetura de raciocínio alternativa ao ReAct, em grafo separado, com reflexão estruturada que
identifique problemas concretos da resposta inicial e influencie a revisão, reaproveitando ferramentas, evidência e o
verificador do projeto-base, sem inventar dados e com ciclos limitados.

## Escopo

- **Dentro:** grafo `build_reflexion_graph`, nós `generate_initial_answer`, `reflect`, `revise_answer`,
  `verify_answer`, `evaluate_final_answer`; reflexão estruturada; validação da crítica do modelo; limite
  configurável; thread própria; testes offline e reais.
- **Fora (e por quê):** comparação controlada ReAct × Reflexion com conjunto comum (Etapa 6); seleção da
  arquitetura na API (Etapa 7).

## Solução implementada

Referência: [docs/projeto-2-langgraph/reasoning-strategies.md](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/projeto-2-langgraph/reasoning-strategies.md).

| Arquivo | Mudança |
|---|---|
| [app/graph/reflexion.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/graph/reflexion.py) | Novo: `ReflexionState`, reflexão estruturada (`deterministic_issues`, `ground_llm_issues`, `reflection_feedback`), nós, roteamento, `build_reflexion_graph`, `reflexion_config`, `run_reflexion` |
| [app/graph/nodes.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/graph/nodes.py) | `make_agent_node(..., node_name)`: o mesmo nó serve de resposta inicial e de revisão |
| [app/graph/run.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/graph/run.py) | `turn_input`/`run_react` aceitam campos de turno extras (o Reflexion zera `reflections` e `candidates`) |
| [app/integrated/service.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/integrated/service.py) | `agent_failure_instructions` extraída de `correction_feedback`, mesma ordem e texto |
| [app/config.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/config.py), `.env.example` | `GRAPH_REFLEXION_MAX_REFLECTIONS` (padrão 1, aceita 0 a 3) |

Grafo: `START → manage_history → [prefetch] → generate_initial_answer ⇄ tools → collect_evidence → verify_answer →
reflect → (revise_answer ⇄ tools → collect_evidence → verify_answer) → evaluate_final_answer → finalize → END`.

## Decisões técnicas

| Decisão | Alternativas consideradas | Motivo |
|---|---|---|
| Reflexão = achados determinísticos (verificador + regras) + crítica do modelo em JSON validada | Só crítica do modelo; só verificador | O verificador e as regras são confiáveis, mas só veem afirmações e falhas conhecidas; o modelo vê completude e fonte, mas inventa problemas (5.1) |
| Reflexão sempre sobre a resposta inicial | Refletir só quando a verificação reprova | Sem isso seria o ReAct com outro texto de feedback; o ganho esperado está no que a verificação não pega |
| Revisão = mesmo nó do agente, com ferramentas | Chamada de reescrita sem ferramentas | A reflexão pode apontar dado faltante; a revisão busca com ferramenta real, nunca inventa |
| `evaluate_final_answer` escolhe a melhor candidata (não vazia, status, recência) | Sempre a revisão | Uma revisão pior que a inicial não é entregue (testado) |
| Crítica no modelo em modo JSON (o da verificação) | Modelo com tool calling | Mesma configuração das checagens JSON do projeto-base |
| Reaproveitar `finalize` e `correction_attempts`/`original_*` do `ReactState` | Estado e finalização próprios | Resposta cautelosa, ressalvas e status idênticos ao ReAct: só o raciocínio difere na Etapa 6 |
| Limite = 1 ciclo, configurável de 0 a 3 | Sem limite; fixo | Enunciado; cada ciclo custa 2 chamadas e 1 verificação na CPU |

## Problemas encontrados e como foram resolvidos

### A crítica do modelo revisava respostas corretas (5 de 5)

- **Sintoma:** 1ª execução real ([etapa-05-reflexion-live-v1.jsonl](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-05-reflexion-live-v1.jsonl)):
  as 5 respostas foram revisadas, 4 delas já `verified`. Exemplos: "missing_source" em resposta que citava
  "CoinPaprika … 21:32:06Z"; repetição literal de um aviso do verificador; um aviso (`warning`) de coerência virando
  motivo de revisão. Uma revisão saiu idêntica à inicial.
- **Causa:** o modelo de 2B quase sempre aponta algo; avisos entravam como problema (o ReAct não corrige por aviso).
- **Correção:** validação determinística da crítica (`ground_llm_issues`): repetição de achado conhecido
  descartada, "missing_source" descartado quando o provedor de toda evidência de mercado e um horário já estão na
  resposta; avisos só como contexto do prompt.
- **Resultado (2ª execução):** 3 de 5 sem revisão; descartes registrados (`unfounded_missing_source`: 2,
  `duplicates`: 1). A revisão de `api-compare` sobreviveu porque era legítima: a resposta tinha horário mas não o
  provedor, e a revisão acrescentou a fonte.

### Resposta vazia escolhida no lugar da revisão

- **Sintoma:** 2ª execução, caso fora das fontes: resposta inicial vazia, revisão `unsupported`;
  `evaluate_final_answer` escolheu a vazia e o usuário recebeu "Não foi possível gerar uma resposta".
- **Causa:** sem afirmações, a resposta vazia sai `verified` e ganhava pelo status.
- **Correção:** resposta vazia perde para qualquer resposta com conteúdo (que o `finalize` ainda torna cautelosa se
  não passou). Teste `test_empty_initial_answer_loses_to_unsupported_revision_which_is_delivered_cautiously`.
- **Resultado (3ª execução):** a revisão chamou `get_price_history` e respondeu que o dado de abril de 2024 não estava
  disponível, sem inventar; `verified`.

## Evidências e métricas

- Offline: `docker compose run --rm --no-deps -v "$PWD":/app app pytest -q` → **469 passed**, 45 deselected (21 novos
  em [tests/unit/test_graph_reflexion.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/tests/unit/test_graph_reflexion.py)).
- Real ([tests/integration/test_graph_reflexion_live.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/tests/integration/test_graph_reflexion_live.py)),
  `LANGSMITH_TRACING=false`:
  - 1ª execução (21:33 UTC), sem os filtros de 5.1: 5 passed, 434,40 s. [log](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-05-reflexion-live-v1.log)
  - 2ª execução (21:42 UTC), com os filtros: 5 passed, 292,89 s. [log](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-05-reflexion-live.log),
    [JSONL](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-05-reflexion-live.jsonl)
  - 3ª execução (21:48 UTC), após 5.2: contradição injetada + caso fora das fontes, 2 passed, 111,41 s.
    [log](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-05-reflexion-live-v3.log), [JSONL](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-05-reflexion-live-v3.jsonl)


\begingroup\scriptsize

| Caso | Execução | Ferramentas | Problemas (origem) | Status inicial → final | Escolhida | Chamadas ao modelo | Tokens entrada | Total (s) |
|---|---|---|---|---|---|---|---|---|
| api | 1ª | `get_market_data` | 1 reflexão (sem fundamento) | verified → verified | revisão (idêntica) | 4 | 7.493 | 42,8 |
| api | 2ª | `get_market_data` | 0 (1 descartado) | verified | inicial | 3 | 4.768 | 23,0 |
| api-compare | 1ª | 2× `get_market_data` | 1 reflexão | verified → verified | revisão | 4 | 8.857 | 62,1 |
| api-compare | 2ª | 2× `get_market_data` | 1 reflexão (provedor ausente) | verified → verified | revisão (fonte acrescentada) | 4 | 8.762 | 54,6 |
| rag | 1ª | `search_knowledge_base` | 1 verificador (aviso) + 1 reflexão (repetição) | verified → verified | revisão | 4 | 8.988 | 171,5 |
| rag | 2ª | `search_knowledge_base` | 0 (1 duplicata descartada) | verified | inicial | 3 | 5.539 | 104,4 |
| out-of-sources | 1ª | nenhuma | regra + verificador + reflexão | unsupported → verified | revisão (frase não sustentada removida) | 3 | 4.828 | 41,1 |
| out-of-sources | 2ª | `search_knowledge_base` | regra (vazia) + reflexão | verified (vazia) → unsupported | inicial vazia (5.2) | 4 | 8.374 | 49,4 |
| out-of-sources | 3ª | `get_price_history` (na revisão) | regra (vazia) + reflexão | verified (vazia) → verified | revisão | 4 | 9.884 | 65,1 |
| api+rag | 1ª | `search_knowledge_base`, `get_market_data` | 1 verificador (aviso) + 1 reflexão | verified → verified | revisão | 4 | 9.481 | 114,8 |
| api+rag | 2ª | `search_knowledge_base`, `get_market_data` | 0 (1 descartado) | verified | inicial | 3 | 5.906 | 59,1 |
| contradição injetada | 3ª | `get_market_data` | 2 verificador (contradição E1, `direction_mismatch`) | contradicted → verified | revisão | 3 (+1 roteirizada) | 3.686 | 43,4 |

\endgroup


- **Correção fundamentada (contradição injetada):** a 1ª resposta foi roteirizada depois da chamada real à
  ferramenta ("US$ 150.000,00, com alta de 12,5%"); verificação, reflexão e revisão reais. A revisão entregou "US$
  59.182,09 … −0,84% (CoinPaprika, coletado em 2026-11-28T21:50:03Z)", exatamente a observação real
  (`price_usd` 59182.09). A crítica do modelo repetiu a contradição e foi descartada como duplicata.
- **Fundamentação da crítica:** nas 12 reflexões reais, 0 ids de evidência inventados e 0 ferramentas inexistentes; as
  ferramentas sugeridas (`get_market_data`, `get_price_history`, `search_knowledge_base`) existem.
- **Custo:** a reflexão é sempre +1 chamada (9,4–20,1 s na CPU, 592–1.400 tokens de entrada nas 12 reflexões); a
  revisão, quando acontece, +1 chamada com o contexto inteiro (2.331–3.591 tokens de entrada).

## Limitações conhecidas

1. **Variação entre execuções:** o caso fora das fontes teve três comportamentos iniciais diferentes (recusa com
   oferta, resposta vazia duas vezes). Uma execução por caso não mede taxa; a Etapa 6 repete com o conjunto comum.
2. **Filtro de "missing_source" é heurístico** (primeiro nome do provedor + padrão de horário): uma resposta que cite
   "CoinPaprika" e uma hora de outro dado passaria.
3. **Duplicata por semelhança de texto** (limiar 0,6): crítica que diz o mesmo com outras palavras ainda pode gerar
   revisão.
4. **A crítica do modelo também pode errar para menos** (não apontar algo real); só os achados determinísticos são
   garantidos.
5. Herdados: falso positivo `numeric_comparison` ("maior variação negativa"), afirmações sobre a própria conversa sem
   evidência.
6. A regra "resposta vazia" do projeto-base sugere `get_market_data` para histórico quando a pergunta não bate o
   padrão de histórico (ex.: "no dia do halving de abril de 2024"); a revisão escolheu `get_price_history` por conta
   própria.

## Aprendizados

- Com modelo pequeno, a crítica do próprio modelo precisa passar pelo mesmo crivo que a resposta: validar o que ela
  cita contra a evidência real e contra a própria resposta reduziu as revisões de 5/5 para as que tinham motivo.
- Separar a reflexão em achados determinísticos e crítica do modelo deixa claro, no registro, de onde veio cada
  correção (`issues_by_origin`), o que a Etapa 6 usa para medir o impacto da reflexão.

## Pendências e insumos para a próxima etapa

- Etapa 6: conjunto comum (~15–20 casos, a partir de `evaluation/phase5_dataset.json`) rodado nas duas arquiteturas
  com as mesmas condições; métricas do enunciado (correção, fundamentação, ferramentas, eficiência, coerência,
  verificação, latência, tokens, iterações); LangSmith opcional; `metadata["reflexion"]` e `llm_calls` já trazem
  iterações, tokens e origem das correções.


\newpage


<!-- Source: Report/projeto-2-langgraph/etapa-08-relatorio-final.md -->

# Etapa 8 — Relatório consolidado do projeto 2

| | |
|---|---|
| **Período** | 2026-12-16 a 2026-12-17 (UTC), depois do Stage 4 |
| **Status** | Concluída |

## Objetivo

Reunir os quatro blocos do projeto 2 num relatório único, sem alterar os relatórios do projeto 1 nem os dos Stages 2 e 3.

## O que foi feito

- Capítulos de síntese em [relatorio-final/](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/Report/projeto-2-langgraph/relatorio-final), com os diários como apêndice.
- `scripts/generate-report-p2.sh` (`make report-p2`): reaproveita as funções do gerador do projeto 1 e produz
  `docs/projeto-2-langgraph/final-report.md` e o PDF.
- `scripts/verify_report_numbers_p2.py`: recalcula os principais números dos capítulos a partir das evidências. Se algum
  não confere, o relatório não é gerado.

## Decisões

| Decisão | Motivo |
|---|---|
| A etapa foi feita depois do Stage 4, fora da ordem numérica | O relatório cobre também os Stages 2 a 4, que não existiam no plano original |
| A Etapa 6 aparece como não realizada | A comparação ReAct × Reflexion não foi medida; as execuções da Etapa 5 não servem de substituto |
| Links do PDF apontam para a branch do projeto 2 | O código ainda não está na `main` |

## Limitações

O verificador cobre as tabelas de resultados, não cada número do texto nem os dos diários do apêndice.


\newpage


<!-- Source: Report/projeto-2-langgraph/etapa-09-stage2-avaliacao-e-branch.md -->

# Etapa 9 — Stage 2 (multiagente): avaliação do ponto de partida e branch

| | |
|---|---|
| **Período** | 2026-11-28 a 2026-11-28 |
| **Status** | Concluída |
| **Ambiente** | Docker Compose, CPU (sem GPU); Ollama `gemma4:e2b`, `OLLAMA_NUM_CTX=8192`; Python 3.12 no container |
| **Versões** | langgraph 1.2.20, langgraph-prebuilt 1.1.1, langgraph-checkpoint 4.3.1, langgraph-checkpoint-sqlite 3.1.3, langchain-core 1.7.6 |

## Ponto de partida (Git)

| | |
|---|---|
| Branch de origem | `feature/langgraph-stategraph-agent` (2 commits à frente do remoto, árvore limpa) |
| Commit de partida | `667742c` ("improve reports separation") |
| Branch nova | `feature/langgraph-multi-agent-supervisor`, criada a partir de `667742c` e publicada em `origin` |
| Baseline de testes | `docker compose run --rm --no-deps -v "$PWD":/app app pytest -q` → **469 passed**, 45 deselected (29,95 s) |

A base é o último estado do projeto 2 (Etapas 0 a 5), não `main`: o Stage 2 continua sobre o `StateGraph`, o
checkpointer e o Reflexion já implementados.

## Objetivo

Evoluir o agente para uma arquitetura hierárquica com supervisor e dois especialistas (pesquisa e verificação) em
subgrafos LangGraph, com contratos estruturados, fronteira de estado compartilhado × privado e no máximo uma
revisão, preservando o agente único, a persistência, a API e o Streamlit; comparar LangGraph com AutoGen; avaliar o
impacto da coordenação em três configurações.

## Onde o Stage 2 entra no projeto 2

Decisão do usuário (2026-11-28): o Stage 2 **continua o projeto 2** como novas etapas, no mesmo diário e na mesma
pasta de docs.

| Etapa | Tema |
|---|---|
| 9 | Avaliação do ponto de partida e branch (este documento) |
| 10 | Agentes especialistas: pesquisa e verificação |
| 11 | Supervisor, protocolo de cooperação e estado compartilhado × privado |
| 12 | Avaliação do impacto da coordenação (A/B/C) e traces |
| 13 | Documentação, comparação de orquestradores e relatório final do Stage 2 |

As Etapas 6 a 8 do plano original (avaliação ReAct × Reflexion, integração na aplicação, relatório final do projeto
2) continuam pendentes e fora deste escopo.

**Caminhos de documentação adaptados ao repositório** (o enunciado usa `docs/multi-agent-*.md` e `reports/`):

| Enunciado | Neste repositório | Motivo |
|---|---|---|
| `docs/multi-agent-architecture.md` etc. | `docs/projeto-2-langgraph/multi-agent-*.md`, `agent-cooperation-protocol.md` | Convenção do projeto 2 |
| `docs/orchestrator-comparison.md` | `docs/projeto-2-langgraph/orchestrator-comparison-autogen.md` | O caminho do enunciado já é um documento do projeto 1 (LangChain × LangGraph × LlamaIndex) e não pode ser sobrescrito |
| `reports/multi-agent-evolution-final-report.md` | `docs/projeto-2-langgraph/multi-agent-evolution-final-report.md` | Relatórios finais do projeto 2 ficam em `docs/projeto-2-langgraph/`; `reports/langgraph-evolution-final-report.md` não existe (o relatório final do projeto 2 é a Etapa 8, pendente) |

## Componentes reaproveitáveis identificados

| Componente | Onde | Uso no Stage 2 |
|---|---|---|
| Laço ReAct (`make_agent_node`, `ToolNode` + `tools_condition`, `timed_tool_call`, `tool_error_observation`) | `app/graph/nodes.py`, `builder.py`, `routing.py` | Núcleo do agente de pesquisa |
| `collect_evidence`, `make_prefetch_node` | `app/graph/nodes.py` | Evidência e pré-consulta de comparações na pesquisa |
| 9 ferramentas estruturadas (CoinPaprika, Text-to-Query/SQLite, Retrieval Agent/Chroma com Query Rewriting, cálculo) | `app/integrated/tools.py` via `AppContainer` | Ferramentas da pesquisa, sem cópia |
| `VerificationService` (afirmações, NLI local, coerência, agregação) | `app/verification/` | Núcleo do agente de verificação |
| Regras de falha do agente (`agent_failure_instructions`), `cautious_answer`, `deliverable_answer`, `STATUS_RANK` | `app/integrated/service.py`, `app/verification/policy.py`, `app/graph/reflexion.py` | Lacunas, resposta cautelosa e escolha da melhor tentativa |
| `make_history_node` + `MemoryProvider` (resumo + Mem0) | `app/graph/nodes.py`, `app/graph/memory.py` | Contexto da conversa no supervisor |
| `open_checkpointer`, `thread_id_for` | `app/graph/checkpointer.py` | Persistência do supervisor (`<sessão>:multi_agent`) |
| Grafo ReAct completo | `build_react_graph` | Caminho simples do supervisor (sem mudança) |
| Dublês (`ScriptedToolChat`, `ScriptedVerifier`, observações de exemplo) | `tests/unit/phase5_fakes.py`, `test_graph_tools_evidence.py` | Testes offline do Stage 2 |
| Avaliadores determinísticos (`groundedness`, `tool_selection`, `required_tools`) | `app/evaluation/evaluators.py` | Avaliação A/B/C |

LangSmith: os grafos já emitem traces pelos callbacks LangChain quando `LANGSMITH_TRACING=true` (sem `@traceable`
em `app/graph/`). O grafo não está ligado à API (Etapa 7 pendente), então "preservar a API" significa não mudar rotas
nem esquemas.

## Decisões técnicas

| Decisão | Alternativas | Motivo |
|---|---|---|
| Código em `app/graph/multi_agent/` (módulos `contracts`, `research`, `verification`, `supervisor`, `run`) | `app/agents/langgraph/{supervisor,specialists,contracts}` do enunciado | O código LangGraph do projeto 2 já está em `app/graph/`; um módulo por componente basta |
| Branch a partir de `667742c` | A partir de `origin/master`/`main` (regra geral do usuário para trabalho novo) | O enunciado manda continuar da última implementação LangGraph, que só existe nesta branch |

## Pendências para a Etapa 10

Implementar e testar o agente de pesquisa e o de verificação como subgrafos com contratos.


\newpage


<!-- Source: Report/projeto-2-langgraph/etapa-10-agentes-especialistas.md -->

# Etapa 10 — Agentes especialistas: pesquisa e verificação

| | |
|---|---|
| **Período** | 2026-11-28 a 2026-11-28 |
| **Status** | Concluída |
| **Ambiente** | Docker Compose, CPU; Ollama `gemma4:e2b` |
| **Versões** | langgraph 1.2.20, langgraph-prebuilt 1.1.1, langchain-core 1.7.6 |

## Objetivo

Dois subgrafos especialistas com entrada e saída estruturadas, reaproveitando ferramentas, evidência e verificador do
projeto-base, com estado interno que não vaza para quem os chama.

## Escopo

- **Dentro:** contratos (`contracts.py`), agente de pesquisa (`research.py`), agente de verificação
  (`verification.py`), configuração (`GraphSettings`), testes offline.
- **Fora:** supervisor e protocolo completo (Etapa 11); execuções reais comparativas (Etapa 12).

## Solução implementada

Referência: [docs/projeto-2-langgraph/multi-agent-architecture.md](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/projeto-2-langgraph/multi-agent-architecture.md).

| Arquivo | Mudança |
|---|---|
| [app/graph/multi_agent/contracts.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/graph/multi_agent/contracts.py) | Novo: `ResearchTask`, `ResearchResult`, `ResearchFinding`, `ToolUse`, `VerificationTask`, `VerificationReport`, `ClaimAssessment`, `LogicIssue`, `StaleEvidence`, `Plan`, `ProtocolEvent`, `shared_observation` |
| [app/graph/multi_agent/research.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/graph/multi_agent/research.py) | Novo: `ResearchState`, `research_brief`, nós `receive_task` / `compile_findings`, `build_research_graph`, `run_research` |
| [app/graph/multi_agent/verification.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/graph/multi_agent/verification.py) | Novo: `VerificationState`, `stale_evidence`, nós `receive_findings` / `check_claims` / `assess_evidence` / `compose_report`, `build_verification_graph`, `run_verification` |
| [app/config.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/config.py), `.env.example` | `GRAPH_MULTI_AGENT_MAX_REVISIONS` (0–1), `GRAPH_MULTI_AGENT_LIVE_MAX_AGE_MINUTES` (60), `GRAPH_MULTI_AGENT_SNAPSHOT_MAX_AGE_HOURS` (24) |

Pesquisa: `START → receive_task → [prefetch] → researcher ⇄ tools → collect_evidence → compile_findings → END`.
Verificação: `START → receive_findings → check_claims → assess_evidence → compose_report → END`.

Nenhum arquivo do projeto 1 nem dos grafos ReAct/Reflexion mudou nesta etapa.

## Decisões técnicas

| Decisão | Alternativas consideradas | Motivo |
|---|---|---|
| Pesquisa = laço ReAct do projeto 2 com prompt de papel acrescentado | Agente novo com ferramentas próprias; `create_agent` | Requisito de não duplicar ferramentas; mesmo `ToolNode`, mesma evidência, mesmos dublês de teste |
| Achados, evidência, incertezas e lacunas montados **por código** (`compile_findings`) | Pedir ao modelo um JSON `ResearchResult` | O `gemma4:e2b` com tool calling não é confiável em JSON longo; o modelo redige, o código estrutura a partir das observações reais |
| Achados = `extract_claims` do verificador sobre o texto, com ids de evidência candidatos (`select_evidence`) | Frases livres | Mesma unidade que o verificador julga; o supervisor vê de onde cada achado deveria vir |
| Contexto de recuperação do RAG removido da evidência compartilhada (`shared_observation`) | Repassar a observação inteira | Requisito de estado privado: consultas reescritas e distâncias são internas da pesquisa |
| Revisão recebe a evidência da tentativa anterior como texto na abertura e não refaz a pré-consulta | Reexecutar as ferramentas; reconstruir `ToolMessage`s | Evita chamadas repetidas; a evidência anterior entra na nova `ResearchResult` sem duplicar passos da trajetória |
| Verificação = `VerificationService.verify` inteiro num nó | Quebrar NLI e coerência em nós usando métodos privados do serviço | Reaproveita sem mudar o projeto-base; os nós próprios cobrem o que ele não faz (idade, lacunas, relatório) |
| Idade da evidência só pede revisão para dado **ao vivo** em pergunta sobre valor **atual** | Toda evidência antiga pede revisão | Snapshot antigo é esperado em "compare com o último snapshot"; ali vira instrução "informe a data", não revisão |
| `verification_failed` nunca pede revisão | Revisar mesmo assim | Sem verificação não há o que corrigir; a política do projeto-base já marca a resposta como não verificada |
| Subgrafos compilados sem checkpointer | `checkpointer=True` (por thread) | Enunciado: persistência por invocação no início; estado privado não acumula entre turnos |

## Problemas encontrados e como foram resolvidos

### Pesquisa copiava o título do papel ("ACHADOS:")

- **Sintoma:** no primeiro teste real (caso injetado), o resumo da revisão começava com a linha `ACHADOS:`, que ia
  parar na resposta ao usuário.
- **Causa:** o prompt de papel dizia "Escreva os ACHADOS"; o modelo de 2B reproduziu como cabeçalho.
- **Correção:** prompt reescrito ("escreva os achados direto, sem título") e remoção determinística de um título
  `achados:`/`findings:` inicial (`HEADER`). Teste `test_research_drops_a_copied_section_title`.

### Regex de "análise" sem acento

Detectado pelo teste de roteamento (Etapa 11): `analis` não casava "análise". Corrigido para `an[aá]lis`.

## Evidências e métricas

Testes offline em [tests/unit/test_multi_agent.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/tests/unit/test_multi_agent.py) para os especialistas:

| Teste | O que prova |
|---|---|
| `test_research_graph_structure_is_explicit`, `test_verification_graph_structure_is_explicit` | Nós e arestas declarados (condicionais onde há decisão) |
| `test_research_returns_structured_findings_evidence_and_sources` | Contrato completo: achados com evidência candidata, evidência, fontes, ferramentas, custo |
| `test_research_reports_uncertainties_and_missing_information` | Falha de ferramenta e frase de limitação viram incerteza; regra de histórico do projeto-base e ativo sem evidência viram lacuna |
| `test_research_keeps_retrieval_context_private` | `retrieval` e ids de chamada não saem do subgrafo |
| `test_research_revision_reuses_shared_evidence_without_prefetch_or_repeated_calls` | Revisão sem pré-consulta e sem nova chamada; instruções e evidência na abertura |
| `test_verification_reports_contradicted_claims_with_revision_instructions` | Reaproveita o `VerificationService`; contradição → `needs_revision` + `CORRIJA` |
| `test_verification_accepts_a_verified_answer` | Verificada → sem revisão |
| `test_verification_flags_stale_live_evidence_for_a_current_question` | Dado ao vivo de 129 min em pergunta "atual" → revisão; sem "atual" → só informação |
| `test_verification_reports_missing_evidence_and_uncovered_assets` | Lacunas da pesquisa + ativo sem evidência |
| `test_verification_failure_never_requests_a_revision` | Falha de verificação não gera revisão |

Execução real dos especialistas (dentro do supervisor) e compatibilidade com o tool calling do `gemma4:e2b`: Etapa 12.

## Limitações conhecidas

1. Atribuição de evidência dos achados é por relevância lexical/numérica (`select_evidence`), não semântica: serve de
   pista, quem decide é a verificação.
2. Incertezas por frase de limitação usam a regex `LIMITATION` do projeto-base ("apenas", "somente" também casam):
   pode marcar uma frase factual como incerteza.
3. Idade da evidência depende do horário informado pela fonte (`source_updated_at`); fonte sem horário não é avaliada.

## Aprendizados

- Fazer o modelo redigir e o código estruturar evita o ponto mais frágil do modelo pequeno (JSON longo) sem perder o
  contrato estruturado.

## Pendências e insumos para a próxima etapa

Supervisor: roteamento, chamada dos subgrafos como nós, revisão limitada, composição final e persistência.


\newpage


<!-- Source: Report/projeto-2-langgraph/etapa-11-supervisor-protocolo.md -->

# Etapa 11 — Supervisor hierárquico, protocolo de cooperação e fronteira de estado

| | |
|---|---|
| **Período** | 2026-11-28 a 2026-11-28 |
| **Status** | Concluída |
| **Ambiente** | Docker Compose, CPU; Ollama `gemma4:e2b` |
| **Versões** | langgraph 1.2.20, langgraph-checkpoint-sqlite 3.1.3, langchain-core 1.7.6 |

## Objetivo

Integrar pesquisa e verificação num supervisor que decide se delega, coordena, avalia, pede no máximo uma revisão e
compõe a resposta, mantendo o caminho de agente único, o checkpointer, as threads e o Mem0.

## Escopo

- **Dentro:** `supervisor.py`, `run.py`, roteamento, protocolo, composição, persistência, testes offline de
  supervisor/estado/threads/API.
- **Fora:** ligar o supervisor à API/Streamlit (Etapa 7 do projeto 2, pendente; o enunciado proíbe redesenhar APIs).

## Solução implementada

Referências: [multi-agent-architecture.md](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/projeto-2-langgraph/multi-agent-architecture.md),
[agent-cooperation-protocol.md](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/projeto-2-langgraph/agent-cooperation-protocol.md).

| Arquivo | Mudança |
|---|---|
| [app/graph/multi_agent/supervisor.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/graph/multi_agent/supervisor.py) | Novo: `SupervisorState`, `plan_request`, `build_task`, `revision_task`, `choose_attempt`, `compose_answer`, nós, `build_supervisor_graph` |
| [app/graph/multi_agent/run.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/graph/multi_agent/run.py) | Novo: `MultiAgentRun`, `multi_agent_config`, `supervisor_input`, `run_multi_agent` |
| [app/graph/multi_agent/__init__.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/graph/multi_agent/__init__.py) | API pública do pacote |

```text
START → plan ─┬─(direct)→ single_agent → finalize → END
              └─(delegate)→ manage_history → assign_research → research → verification → review
review ─┬─(revise)→ request_revision → research
        └─(accept | accept_with_uncertainty)→ compose → finalize → END
```

## Decisões técnicas

| Decisão | Alternativas consideradas | Motivo |
|---|---|---|
| Especialistas chamados **de dentro de um nó** do supervisor (grafo compilado + `invoke` com contrato) | Subgrafo adicionado direto como nó (estado com chaves em comum) | Esquemas diferentes; só o contrato atravessa. Com chaves em comum, `messages` do especialista iria para o estado do pai |
| Roteamento por regra (`plan_request`) | Modelo decide a rota | O `gemma4:e2b` ignora instruções de roteamento (projeto 1, Fase 5, 5.11); regra é testável e reproduzível |
| Caminho simples = grafo ReAct do projeto 2 inteiro | Pesquisa sem verificação para perguntas simples | Enunciado: "rotear pedidos simples ao grafo de agente único existente"; ele já tem verificação e correção única |
| Composição final por código (`compose_answer`) | Supervisor chama o modelo para redigir | Texto novo do modelo seria afirmação não verificada depois da verificação; a resposta cautelosa do projeto-base já remove/marca o que falhou |
| Escolher a melhor tentativa (status, lacunas, recência) | Sempre a revisão | Revisão pior que a original não é entregue (mesma regra do Reflexion) |
| `decision` explícito (`revise`, `accept`, `accept_with_uncertainty`) gravado pelo nó `review` | Só aresta condicional | Fica no estado, no checkpoint e no trace |
| Thread `<sessão>:multi_agent` com o mesmo `SqliteSaver` | Arquivo novo de checkpoints | Mesmo padrão do Reflexion: esquemas diferentes em threads diferentes |
| `messages` do supervisor guarda só pergunta e resposta entregue | Guardar mensagens dos especialistas | Conversa compartilhada mínima; o estado privado não acumula |
| Contexto da conversa para a pesquisa = memória (resumo/Mem0) + turnos selecionados por `manage_history`, em texto na tarefa | Repassar mensagens | Contrato em texto; mesmo recorte por orçamento do ReAct |
| Configurações da avaliação por parâmetro (`routing`, `verify`) | Três grafos separados | Mesma montagem, mesmas peças: só a coordenação muda entre B e C |

## Problemas encontrados e como foram resolvidos

Nenhum bloqueio de implementação. Um ponto verificado em teste: a chamada de um grafo compilado dentro de um nó do
supervisor com checkpointer SQLite funciona com persistência por invocação (o subgrafo herda o checkpointer em
namespace próprio e começa vazio a cada chamada) — `test_shared_state_has_no_private_specialist_history` e
`test_parent_checkpoint_persists_conversation_per_thread` rodam com `SqliteSaver` real em arquivo temporário.

## Evidências e métricas

- Offline: `docker compose run --rm --no-deps -v "$PWD":/app app pytest -q` → **501 passed**, 45 deselected (ao fim desta etapa; 502 depois da Etapa 12)
  (32 novos em [tests/unit/test_multi_agent.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/tests/unit/test_multi_agent.py); os 469 anteriores inalterados).

| Teste | O que prova |
|---|---|
| `test_supervisor_routes_simple_requests_to_the_single_agent` (7 casos), `test_routing_can_be_forced_for_the_evaluation_configurations` | Decisão de delegação e fontes |
| `test_supervisor_graph_structure` | Nós/arestas do supervisor; configuração B sem verificação nem agente único |
| `test_simple_request_goes_to_the_existing_single_agent_graph` | Caminho simples executa o ReAct (com a verificação dele) |
| `test_delegation_verification_and_one_revision_change_the_final_answer` | Sequência e numeração do protocolo (11 mensagens), revisão sem repetir chamadas, resposta muda de "US$ 90.000" para o valor da evidência |
| `test_revision_limit_is_one_and_unresolved_issues_are_communicated` | Uma revisão; contradição restante removida e aviso entregue; `accept_with_uncertainty` |
| `test_unsupported_claims_are_marked_and_gaps_declared`, `test_worse_revision_is_not_delivered` | Resposta cautelosa; revisão pior descartada |
| `test_configuration_b_delivers_research_without_verification` | Configuração B não chama o verificador |
| `test_max_revisions_is_validated`, `test_graph_settings_reject_more_than_one_revision` | Limite de revisão no código e na configuração |
| `test_shared_state_has_no_private_specialist_history` | Checkpoint do supervisor sem `ToolMessage`, sem abertura da tarefa, sem contexto de recuperação |
| `test_parent_checkpoint_persists_conversation_per_thread` | Conversa acumula na thread, o 2º turno entrega a conversa anterior à pesquisa, threads isoladas |
| `test_api_routes_and_agent_reply_schema_are_unchanged` | Rotas e esquema `AgentReply` da API iguais aos do projeto 1 |

## Limitações conhecidas

1. Roteamento por regex: pergunta complexa com vocabulário fora dos padrões vai ao agente único (que continua
   funcional, só sem a coordenação).
2. A composição determinística não reescreve: se a pesquisa redigir mal, a resposta final herda o texto (com as
   ressalvas da verificação).
3. Custo de verificação (NLI + coerência) não entra em `llm_calls`: o `VerificationService` do projeto-base não expõe
   tokens. Latência total sim.

## Aprendizados

- A fronteira de estado fica garantida pelo desenho (esquemas diferentes + contrato no nó), não por disciplina:
  o teste só confirma.

## Pendências e insumos para a próxima etapa

Execuções reais A/B/C com o mesmo modelo, ferramentas e perguntas; caso controlado para medir se a verificação muda
o resultado; traces no LangSmith.


\newpage


<!-- Source: Report/projeto-2-langgraph/etapa-12-avaliacao-coordenacao.md -->

# Etapa 12 — Avaliação do impacto da coordenação (A/B/C) e traces

| | |
|---|---|
| **Período** | 2026-11-28 a 2026-11-29 (UTC) |
| **Status** | Concluída |
| **Ambiente** | Docker Compose, CPU (sem GPU); Ollama `gemma4:e2b`, `OLLAMA_NUM_CTX=8192`; `LANGSMITH_TRACING=true` (projeto `crypto-intelligence-agent`) |
| **Versões** | langgraph 1.2.20, langgraph-prebuilt 1.1.1, langchain-core 1.7.6 |

## Objetivo

Comparar, com o mesmo modelo, ferramentas, dados e critério, o agente único (A), supervisor + pesquisa (B) e
supervisor + pesquisa + verificação (C); demonstrar ao menos um caso em que a verificação identifica um problema e a
coordenação muda o resultado; confirmar traces da execução multiagente no LangSmith.

## Escopo

- **Dentro:** [tests/integration/test_multi_agent_live.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/tests/integration/test_multi_agent_live.py),
  [scripts/langsmith_multi_agent_trace.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/scripts/langsmith_multi_agent_trace.py), correção do prompt da
  pesquisa e detecção de chamada-em-texto (`research.py`), teste offline correspondente.
- **Fora:** repetição estatística (várias execuções por pergunta); avaliação ReAct × Reflexion (Etapa 6).

## Solução implementada

Método e métricas: [docs/projeto-2-langgraph/multi-agent-evaluation.md](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/projeto-2-langgraph/multi-agent-evaluation.md).
Juiz uniforme: o `VerificationService` reaplicado à resposta final de cada configuração contra a evidência dela, mais
`groundedness`, `tool_selection` e `required_tools` da Fase 5. Caso controlado `injected-wrong-price`: 1ª resposta
roteirizada com preço errado (dado de teste), resto real.

| Arquivo | Mudança |
|---|---|
| `tests/integration/test_multi_agent_live.py` | Novo: 6 perguntas × A/B/C + caso controlado, linha JSON por execução |
| `scripts/langsmith_multi_agent_trace.py` | Novo: exporta a árvore de spans de um trace do supervisor |
| `app/graph/multi_agent/research.py` | Papel da pesquisa reescrito; pergunta original como mensagem humana e tarefa no prompt do sistema; `text_tool_calls` / `without_text_tool_calls` |
| `tests/unit/test_multi_agent.py` | `test_tool_calls_written_as_text_become_a_gap_not_a_finding`; asserções da abertura ajustadas (tarefa no sistema) |

## Decisões técnicas

| Decisão | Alternativas consideradas | Motivo |
|---|---|---|
| B e C com `routing="delegate"` | `routing="auto"` | Comparar as três nas mesmas perguntas; com `auto`, perguntas simples iriam para o agente único e B/C virariam A |
| Juiz = verificador do projeto-base sobre a resposta final | LLM-juiz; só o status interno de cada configuração | B não tem verificação interna; régua igual para todas, determinística onde possível |
| Caso controlado com resposta roteirizada | Esperar um erro natural | Uma execução natural pode não errar; o dado injetado é identificado como teste em código, JSONL e docs |
| Corrigir o prompt e rodar de novo, mantendo a v1 | Descartar a v1 | A v1 é evidência real de incompatibilidade do prompt com o tool calling do modelo |

## Problemas encontrados e como foram resolvidos

### Pesquisa escrevia as chamadas de ferramenta como texto (v1)

- **Sintoma:** na 1ª execução completa ([v1](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-12-multi-agent-eval-v1.jsonl)),
  em 5 de 6 perguntas o resumo da pesquisa era `search_knowledge_base{question:<|"|>O que é Proof of Stake?<|"|>}` /
  `get_market_data(asset="BTC")`: nenhuma ferramenta executada. C entregou esse texto marcado "(não confirmado…)"; a
  revisão repetiu o erro. A única pergunta que funcionou foi a comparação entre redes, cujas consultas são feitas
  pela pré-consulta (código).
- **Hipótese 1 (errada em parte):** a tarefa estruturada como mensagem humana. Mudança: pergunta original como
  mensagem humana e tarefa no prompt do sistema. Sonda: 1 de 3 com tool calling
  ([probe](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-12-research-prompt-probe.jsonl)).
- **Diagnóstico:** só a 1ª chamada do modelo, com variantes do prompt
  ([variants](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-12-research-prompt-variants.jsonl)): prompt-base 4/4 tool calls;
  base + tarefa 4/4; base + papel 0/4; base + papel + tarefa 0/4. Frase a frase do papel: só a linha "frases curtas e
  objetivas, **uma por linha**, cada uma com o dado, a fonte e o horário" reproduz o vazamento (0/2); as outras, 2/2.
  O modelo aplica o formato "uma por linha" às próprias chamadas e o Ollama não reconhece o resultado como tool call
  (os tokens internos `<|"|>` do Gemma vazam no texto).
- **Correção:** o formato vale "depois de obter as observações das ferramentas"; mantida a tarefa no prompt do
  sistema; chamada escrita como texto vira lacuna (`missing_information`) e sai do resumo. Teste
  `test_tool_calls_written_as_text_become_a_gap_not_a_finding`.
- **Resultado (v2):** tool calling nativo em todas as pesquisas (6/6 perguntas, mais o caso controlado); `tool_selection`
  e `required_tools` = 1,00 em B e C.

### Avaliador de fundamentação ignora `get_price_history`

`groundedness` (Fase 5) só considera números de `MARKET_NUMERIC_TOOLS`, sem `get_price_history`: `history+rag` dá
0,0 nas três configurações mesmo com os valores no histórico. Não corrigido (avaliador do projeto 1, igual para todas);
registrado na avaliação.

## Evidências e métricas

- Offline: `pytest -q` → **502 passed**, 52 deselected ([log](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-12-offline-suite.log)).
- v1: 00:20–00:36 UTC, 7 passed, 952 s. v2 (final): 00:42–01:02 UTC, 7 passed, 1.179 s
  ([JSONL](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-12-multi-agent-eval.jsonl), [log](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-12-multi-agent-eval.log)).

Agregado da v2 (6 perguntas naturais):


\begingroup\scriptsize

| Config | Juiz `verified` | E / C / N | N sem marca | `tool_selection` | Tempo médio | Tokens entrada (média) | Revisões |
|---|---|---|---|---|---|---|---|
| A | 6/6 | 19 / 0 / 0 | 0 | 0,92 | 43,6 s | 5.452 | — |
| B | 4/6 | 19 / 0 / 2 | 2 | 1,00 | 30,9 s | 5.622 | 0 |
| C | 4/6 | 21 / 0 / 3 | 0 | 1,00 | 61,9 s | 6.897 | 2 |

\endgroup


Caso controlado: A corrigiu (correção interna), **B entregou "US$ 150.000,00, com alta de 12,5%" (juiz
`contradicted`)**, **C detectou (`contradicted` + `direction_mismatch`), revisou e entregou US$ 59.156,32 / −1,55%
(`verified`)**. Exemplo natural: `network-comparison` — "Solana utiliza Delegated Proof of Stake" não sustentada; B
entregou sem ressalva, C marcou "(não confirmado pelas fontes consultadas)".

Trace LangSmith (65 spans, delegação → pesquisa → verificação → revisão → composição):
[etapa-12-langsmith-injected-wrong-price-C.txt](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-12-langsmith-injected-wrong-price-C.txt).

## Limitações conhecidas

1. Uma execução por pergunta; sem taxa nem intervalo.
2. C não superou A em fundamentação nestas perguntas (A 6/6, C 4/6 `verified`); a vantagem de C é sobre B.
3. Revisões naturais não resolveram (0/2): o modelo de 2B repete a frase apontada.
4. Juiz herda erros do NLI local (frases de limitação tratadas como afirmação; "50 → 25 BTC" sustentado para o halving
   errado).
5. `cautious_answer` junta as frases com ". " e perde a formatação em tópicos da comparação entre redes.
6. Latência de C ≈ 2× B e +42% sobre A na média; tokens do verificador não medidos.

## Aprendizados

- Em modelo pequeno, uma instrução de **formato de saída** no prompt de sistema pode quebrar o tool calling: o
  formato contamina a geração das chamadas. Isolar a variável com a 1ª chamada do modelo (barato, determinístico)
  achou a causa em minutos, depois de uma hipótese plausível que só corrigia em parte.
- Comparar C com B mede a verificação; comparar C com A mede a hierarquia inteira. Os dois respondem perguntas
  diferentes e chegam a conclusões diferentes aqui.

## Pendências e insumos para a próxima etapa

Documentação final, comparação de orquestradores e relatório final do Stage 2 (Etapa 13). Futuras: repetir a
avaliação várias vezes por pergunta; incluir `get_price_history` no avaliador de fundamentação.


\newpage


<!-- Source: Report/projeto-2-langgraph/etapa-13-documentacao-relatorio.md -->

# Etapa 13 — Documentação e relatório final do Stage 2

| | |
|---|---|
| **Período** | 2026-11-29 a 2026-11-29 (UTC) |
| **Status** | Concluída |
| **Ambiente** | — (documentação) |

## Objetivo

Documentar o sistema multiagente como ele ficou, registrar a comparação LangGraph × AutoGen e fechar o relatório
final do Stage 2 com os resultados reais da Etapa 12.

## Entregas

| Documento | Conteúdo |
|---|---|
| [multi-agent-architecture.md](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/projeto-2-langgraph/multi-agent-architecture.md) | Grafos, nós, estado compartilhado × privado, persistência, observabilidade, configuração, uso |
| [agent-cooperation-protocol.md](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/projeto-2-langgraph/agent-cooperation-protocol.md) | Contratos, sequência, decisão de revisão, registro do protocolo, o que não circula |
| [orchestrator-comparison-autogen.md](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/projeto-2-langgraph/orchestrator-comparison-autogen.md) | LangGraph × AutoGen (Group Chat, SelectorGroupChat), justificativa |
| [multi-agent-evaluation.md](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/projeto-2-langgraph/multi-agent-evaluation.md) | Método, métricas, resultados A/B/C, caso controlado, v1, limitações |
| [multi-agent-evidence.md](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/projeto-2-langgraph/multi-agent-evidence.md) | Índice de testes, execuções, sondas e trace |
| [multi-agent-evolution-final-report.md](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/projeto-2-langgraph/multi-agent-evolution-final-report.md) | Relatório final do Stage 2 |
| `README.md`, `Report/README.md`, índices do projeto 2, `.env.example` | Visão geral do Stage 2, comandos de teste, novas variáveis |

Caminhos adaptados ao repositório (decisão registrada na Etapa 9): `docs/projeto-2-langgraph/` em vez de `docs/` e
`reports/`; comparação com AutoGen em arquivo próprio porque `docs/orchestrator-comparison.md` é do projeto 1.

## Decisões técnicas

| Decisão | Motivo |
|---|---|
| Afirmações sobre o AutoGen restritas ao que foi conferido (README oficial, guia de migração) ou é estável na documentação AgentChat | Evitar descrever um framework externo de memória |
| Relatório apresenta o resultado desfavorável (C não supera A em fundamentação) com o mesmo destaque do favorável | Convenção do projeto: nenhum ganho sem evidência |

## Pendências

- Projeto 2: Etapas 6 (ReAct × Reflexion), 7 (arquitetura selecionável na API/Streamlit) e 8 (relatório final do
  projeto 2) seguem pendentes.
- Stage 2: repetição da avaliação para taxa; avaliador de fundamentação com `get_price_history`.


\newpage


<!-- Source: Report/projeto-2-langgraph/etapa-14-a2a-research-agent.md -->

# Etapa 14 — Research Agent como serviço A2A (e exclusão do ACP)

| | |
|---|---|
| **Período** | 2026-12-03 a 2026-12-04 (UTC) |
| **Status** | Concluída |
| **Ambiente** | Docker Compose, CPU; Ollama `gemma4:e2b`; serviço `research-agent` na porta 8001 |
| **Versões** | a2a-sdk 1.4.0 (`[http-server]`, protocolo 1.0, JSON-RPC), sse-starlette 3.7.1, langgraph 1.2.20, FastAPI 0.150 |

## Objetivo

Trocar a chamada em processo do agente de pesquisa (Stage 2) por delegação A2A real entre o Supervisor e um Research
Agent hospedado em processo próprio: Agent Card, envio/aceite/rejeição de tarefa, execução assíncrona com atualizações
de status, `task_id`/`context_id` e artefato estruturado.

## Escopo

Dentro: Agent Card, esquemas de pedido e artefato, executor A2A, cliente do supervisor, falhas tipadas, serviço no
Compose. Fora: ACP (decisão do enunciado, registrada em
[acp-exclusion.md](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/projeto-2-langgraph/acp-exclusion.md)); verificação via A2A (continua local); push
notifications.

## Solução implementada

- `app/a2a/card.py`, `messages.py`, `server.py`, `client.py` e `app/graph/multi_agent/delegation.py` (ponto de troca
  `LocalResearchRunner` × `A2AResearchRunner`, selecionado por `RESEARCH_TRANSPORT`).
- O servidor roda o **mesmo subgrafo de pesquisa do Stage 2** (`build_research_graph` + `run_research`) com as
  ferramentas filtradas pela allowlist e a guarda de ferramentas (Etapa 18).
- Ciclo: `SendMessage(return_immediately)` → `submitted` → `working` (passos do subgrafo como status) → artefato
  `research-result` → `completed`; inválido → `rejected`; erro/timeout → `failed`; prazo do cliente → `CancelTask`.
- Supervisor: `ResearchDelegationError` vira resultado vazio + escalonamento para revisão humana.
- Compose: serviço `research-agent` (mesma imagem, `uvicorn --factory app.a2a.server:create_app`, healthcheck); `app`
  com `RESEARCH_TRANSPORT=a2a`. Makefile: `research-agent`, `research-agent-logs`, `agent-card`.

Referência completa: [a2a-interoperability.md](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/projeto-2-langgraph/a2a-interoperability.md).

## Decisões técnicas

| Decisão | Motivo |
|---|---|
| SDK oficial `a2a-sdk` 1.4.0 | Decisão do usuário (2026-12-03); evita reimplementar JSON-RPC, task store e card |
| Research Agent em serviço separado do Compose | Decisão do usuário; troca real entre processos, não simulada |
| JSON como `Part(text, media_type=application/json)` em vez de `DataPart` | `google.protobuf.Value` transforma inteiros em float e alteraria a evidência comparada pela verificação |
| `context_id` = `thread_id` do supervisor | Liga a tarefa A2A à thread LangGraph na auditoria; divergência é rejeitada |
| Polling (`GetTask`) em vez de stream do SDK | Supervisor síncrono; o nó chama o cliente assíncrono com `asyncio.run` |
| Verificação continua local | Separação de poderes: quem pesquisa não verifica o próprio trabalho |

## Problemas encontrados e como foram resolvidos

| Problema | Solução |
|---|---|
| `a2a.server.apps` (exemplos antigos) não existe no 1.x | Rotas `create_agent_card_routes` + `create_jsonrpc_routes` montadas no FastAPI |
| Inteiros viravam `1.0` no artefato | JSON como texto; teste `test_numbers_survive_the_a2a_round_trip` |
| Teste do ciclo de vida falhou uma vez sob carga (status `ferramentas executadas` não observado) | Polling só vê o estado mais recente; o teste agora mantém cada passo por mais de um intervalo; limitação documentada |

## Evidências e métricas

- Testes: [tests/unit/test_stage3_a2a.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/tests/unit/test_stage3_a2a.py) — 11 testes (card, ciclo de vida,
  rejeição de payload inválido, falha remota, timeout no servidor e no cliente com cancelamento, limite de capacidade,
  agente inacessível, esquema do artefato, números, supervisor ↔ research via A2A). O servidor A2A real roda atrás de
  `httpx.ASGITransport`.
- Execução real entre processos: Etapa 19 (`docs/evidence/langgraph/etapa-19-stage3-demo-*.{jsonl,log}`).

## Limitações conhecidas

`InMemoryTaskStore`; sem autenticação entre agentes (rede interna do Compose); passos mais curtos que o intervalo de
polling podem não aparecer no stream.

## Pendências

Nenhuma para o Stage 3.


\newpage


<!-- Source: Report/projeto-2-langgraph/etapa-15-streaming-saida-estruturada.md -->

# Etapa 15 — Eventos estruturados, SSE e `CryptoReport`

| | |
|---|---|
| **Período** | 2026-12-03 a 2026-12-04 (UTC) |
| **Status** | Concluída |
| **Ambiente** | Docker Compose, CPU |
| **Versões** | langgraph 1.2.20 (`get_stream_writer`, `stream_mode=["custom","updates","values"]`), FastAPI 0.150 (`fastapi.sse`), Streamlit do projeto 1 |

## Objetivo

Expor o supervisor na API com streaming de eventos de status, progresso, resultados intermediários e erros, manter o
`CryptoReport` como resposta final e mostrar o progresso na interface, sem vazar mensagens privadas nem raciocínio.

## Solução implementada

- `events.py`: `ExecutionEvent` + `emit()` no canal `custom` (no-op fora do stream: `run_multi_agent` do Stage 2
  intacto). Chaves privadas (`PRIVATE_KEYS`) recusadas.
- `streaming.py`: `stream_multi_agent` converte o stream do LangGraph em eventos, a pausa `__interrupt__` em
  `human_review_required` e o fim em `final` com `CryptoReport` (`report.py`, `to_crypto_report`).
- `app/api/multi_agent_routes.py`: rotas `/multi-agent/...` com `StreamingResponse` + `format_sse_event`.
- `service.py` (`MultiAgentService`): persistência da pergunta e da resposta na conversa, auditoria, fallback seguro.
- `ui/backend.py` (cliente SSE, `parse_sse`) e `ui/app.py` (toggle "Modo multiagente", `st.status` ao vivo, relatório,
  painel de revisão). Caminho do agente integrado inalterado.

Referência: [streaming-structured-output.md](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/projeto-2-langgraph/streaming-structured-output.md).

## Decisões técnicas

| Decisão | Motivo |
|---|---|
| Eventos emitidos pelos nós (canal `custom`) em vez de derivar de `updates` | O nó sabe o que é público; derivar do estado arriscaria vazar campos privados |
| `final` carrega `CryptoReport` | Contrato único com o agente integrado |
| SSE com `StreamingResponse` (sem `EventSourceResponse`) | Controle do `finally` que libera o lease da thread (Etapa 17) |

## Problemas encontrados

| Problema | Solução |
|---|---|
| `emit()` recebia `status` duas vezes (o resumo da verificação também tem `status`) | Remover `status` do resumo antes de emitir |

## Evidências

Testes: `test_stream_emits_public_structured_events_and_a_crypto_report`, `test_events_reject_private_fields`,
`test_execution_event_schema`, `test_run_timeout_is_raised_between_events`
([test_stage3_hitl_streaming.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/tests/unit/test_stage3_hitl_streaming.py)); API em
[test_stage3_api.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/tests/unit/test_stage3_api.py); cliente da UI em
[test_stage3_ui_client.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/tests/unit/test_stage3_ui_client.py) (4 testes). Stream real: Etapa 19.

## Limitações

A UI Streamlit não teve teste automatizado de interface; ver Etapa 19 sobre a conferência manual.


\newpage


<!-- Source: Report/projeto-2-langgraph/etapa-16-human-in-the-loop.md -->

# Etapa 16 — Human-in-the-loop (`interrupt()` + `Command(resume)`)

| | |
|---|---|
| **Período** | 2026-12-03 a 2026-12-04 (UTC) |
| **Status** | Concluída |
| **Ambiente** | Docker Compose, CPU; checkpointer SQLite do projeto 2 |
| **Versões** | langgraph 1.2.20, langgraph-checkpoint-sqlite 3.1.3 |

## Objetivo

Antes da entrega, pausar a execução para um revisor humano autorizado aprovar, rejeitar ou editar a resposta, com o
estado persistido na thread existente e retomada por `Command(resume=...)`.

## Solução implementada

- `human_review.py`: nós `human_review` (chama `interrupt`) e `reverify_edit`; `HumanDecision`; modos
  `always`/`on_risk`/`off`.
- Ligação: `compose`/`single_agent` → `human_review` ⇄ `reverify_edit` → `finalize`. Padrão `off` em
  `build_supervisor_graph` (grafo do Stage 2 inalterado); serviço usa `HITL_MODE=always`.
- Autorização: `ReviewerAuthorizer` (`X-Reviewer-Token`, `REVIEWER_TOKENS`, `hmac.compare_digest`, fail-closed).
- Edição: texto do revisor verificado contra a evidência do turno; contradições retiradas; volta para aprovação.

Referência: [human-in-the-loop.md](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/projeto-2-langgraph/human-in-the-loop.md).

## Decisões técnicas

| Decisão | Motivo |
|---|---|
| Edição = editar texto + nova verificação (decisão do usuário, 2026-12-03) | O revisor não pode reintroduzir alegação contradita sem que isso apareça |
| `review_id` determinístico (`<turn_id>:r<rodada>`) | O nó interrompido reexecuta do início ao retomar; um id aleatório mudaria |
| Nada de auditoria/eventos antes do `interrupt()` no nó | Evitar duplicação na reexecução; o serviço audita o pedido de revisão |
| Decisão inválida repete o `interrupt`; 3 inválidas → rejeição | Fail-closed |
| Aprovação de resposta escalada acrescenta aviso no texto | O leitor final sabe que houve liberação humana apesar de alertas |
| Pergunta com padrão de prompt injection escala a revisão (supervisor) | Ver problema 2 abaixo |

## Problemas encontrados

| Problema | Solução |
|---|---|
| Falha de delegação quebrava o `compose` (`VerificationResult.model_validate({})`) | Relatório `verification_failed` com `result` válido |
| Na 1ª demonstração real (2026-12-04), a pergunta com injeção (cenário C) chegou ao revisor com `escalation=[]`: só o Research Agent detectou o padrão (monitor dele = 1) | O nó `plan` passou a varrer a pergunta (`scan_injection`) e o nó `research` a checar o campo `security` da evidência; ambos acrescentam motivo de escalonamento e registram no monitor. Teste `test_injection_attempt_in_the_question_forces_review_even_on_risk_mode`; demonstração repetida |

## Evidências

12 testes de HITL em [test_stage3_hitl_streaming.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/tests/unit/test_stage3_hitl_streaming.py) (pausa e
aprovação, rejeição, edição reverificada, edição contradita, verificação falha nunca aprovada, `on_risk`, decisão
inválida, retomada após reinício, rota direta, falha de delegação, injeção na pergunta) e fluxo pela API em
[test_stage3_api.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/tests/unit/test_stage3_api.py). Demonstração real: Etapa 19.

## Mudança posterior (2026-12-05)

A pedido do usuário, o padrão do serviço passou de `always` para `on_risk` (`compose.yaml`, `.env.example`,
`GovernanceSettings`): respostas verificadas, `complete` e sem escalonamento saem sem pausa; as demais continuam
exigindo revisor. A demonstração da Etapa 19 foi feita com `always` e segue reproduzível com `HITL_MODE=always`.

## Limitações

Tokens de revisor estáticos por ambiente; o revisor pode aprovar sem ler (o sistema registra, não impede).


\newpage


<!-- Source: Report/projeto-2-langgraph/etapa-17-concorrencia-double-texting.md -->

# Etapa 17 — Concorrência e double-texting

| | |
|---|---|
| **Período** | 2026-12-03 a 2026-12-04 (UTC) |
| **Status** | Concluída |
| **Ambiente** | Docker Compose, CPU; uvicorn com 1 worker |

## Objetivo

Impedir modificação concorrente do estado de uma thread: nova pergunta numa thread ativa → 409; threads diferentes em
paralelo; decisão de revisão permitida numa thread pausada.

## Solução implementada

`ThreadRunRegistry` ([concurrency.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/governance/concurrency.py)): lease não bloqueante por `thread_id`,
mantido durante todo o gerador SSE e liberado no `finally`; expira em `RUN_TIMEOUT_S + 60 s`. O serviço traduz em
409 `thread_busy`, `pending_human_review`, `no_pending_review`, `review_mismatch` e audita `request_rejected`.

Referência: [concurrency-policy.md](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/projeto-2-langgraph/concurrency-policy.md).

## Decisões técnicas

| Decisão | Motivo |
|---|---|
| Rejeitar (409) em vez de enfileirar/interromper | Interromper deixaria checkpoint e tarefa A2A pela metade; fila esconderia do usuário que a resposta anterior ainda não chegou |
| Revisão pendente bloqueia nova pergunta | A thread só avança pela decisão; evita responder sobre um turno não entregue |
| Registro em memória | Um worker na imagem atual; distribuído fica como limitação documentada |

## Evidências

Testes: `test_same_thread_double_text_is_409_and_other_threads_run_concurrently`,
`test_new_message_while_review_is_pending_is_409`, `test_concurrent_decisions_on_the_same_review_resume_only_once`
([test_stage3_api.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/tests/unit/test_stage3_api.py)) e testes do registro em
[test_stage3_governance.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/tests/unit/test_stage3_governance.py). Execução real: Etapa 19 (409 durante a
execução de A enquanto B rodava em paralelo; 409 com revisão pendente).

## Limitações

Não vale para várias réplicas/workers.


\newpage


<!-- Source: Report/projeto-2-langgraph/etapa-18-seguranca-governanca-riscos.md -->

# Etapa 18 — Segurança, governança, monitores, auditoria e avaliação de riscos

| | |
|---|---|
| **Período** | 2026-12-03 a 2026-12-04 (UTC) |
| **Status** | Concluída |
| **Ambiente** | Docker Compose, CPU |

## Objetivo

Menor privilégio, allowlists, validação, limites e timeouts; validação de mensagens A2A; proteção contra prompt
injection; tratamento de evidência sem suporte, contraditória ou desatualizada; monitores em tempo de execução;
fallbacks seguros; auditoria; avaliação de riscos.

## Solução implementada

Pacote [app/governance/](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/app/governance): `policy.py` (allowlist por agente, `filter_tools`, guarda de
ferramentas com orçamento, timeout, limite de observação; política de escopo), `untrusted.py` (varredura e
delimitação de conteúdo não confiável), `monitor.py` (`RuntimeMonitor`, 9 tipos), `audit.py` (SQLite append-only),
`concurrency.py`, `authorization.py`. `GovernanceSettings` em `app/config.py`; variáveis em `.env.example`.

Referências: [security-governance.md](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/projeto-2-langgraph/security-governance.md),
[risk-assessment.md](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/projeto-2-langgraph/risk-assessment.md).

## Decisões técnicas

| Decisão | Motivo |
|---|---|
| Supervisor e verificação sem ferramentas | Só quem pesquisa precisa de dados externos |
| Violação de guarda vira `ToolMessage` de erro, não exceção | O modelo consegue seguir e explicar a limitação; o monitor registra |
| Recusa de escopo antes do modelo, por regex imperativa | Custo zero e determinístico; evita falsos positivos como "Faça uma análise" |
| Conteúdo externo neutralizado e delimitado, não descartado | A evidência continua útil; instruções embutidas perdem efeito e ficam visíveis ao revisor |
| Auditoria em SQLite separado | Não mexer no esquema do `ConversationStore` do projeto 1 |

## Problemas encontrados

| Problema | Solução |
|---|---|
| Acentos de `[instrução removida]` escapados no JSON da observação quebravam a detecção | `ensure_ascii=False` |
| Campo `security` era removido por `shared_observation` | Incluído em `SHARED_OBSERVATION_KEYS` |
| Edição sem texto gerava 500 | Validador em `ReviewRequest` → 422 |

## Evidências

33 testes em [test_stage3_governance.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/tests/unit/test_stage3_governance.py) (allowlist, ferramentas
proibidas, orçamento, timeout, truncamento, injeção, escopo, monitor, auditoria, registro de concorrência,
autorização) + testes de fallback/escopo na API. Execução real: Etapa 19 (recusa de escopo, injeção detectada,
falha de delegação escalada).

## Limitações

Detecção de injeção por padrões; ferramenta que estoura o timeout não é interrompida; auditoria sem assinatura;
sem autenticação entre agentes.


\newpage


<!-- Source: Report/projeto-2-langgraph/etapa-19-demonstracao-documentacao-relatorio.md -->

# Etapa 19 — Demonstração real, documentação e relatório final do Stage 3

| | |
|---|---|
| **Período** | 2026-12-04 (UTC) |
| **Status** | Concluída |
| **Ambiente** | Docker Compose em CPU (12 núcleos): `ollama` (`gemma4:e2b`), `app` (FastAPI, 1 worker), `research-agent` (A2A, :8001), `ui` (Streamlit); `RESEARCH_TRANSPORT=a2a`, `HITL_MODE=always` |
| **Versões** | a2a-sdk 1.4.0, langgraph 1.2.20, FastAPI 0.150 |

## Objetivo

Executar o sistema real com os agentes em processos separados, demonstrar cada requisito do Stage 3 com evidência,
documentar e fechar o relatório.

## Execução

Script [scripts/stage3_demo.py](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/scripts/stage3_demo.py) (só biblioteca padrão; `make stage3-demo`), contra a
API em `localhost:8000` e o agente em `localhost:8001`, revisor `revisor-demo` configurado em `REVIEWER_TOKENS`.

| Cenário | Resultado observado |
|---|---|
| Agent Card | 200; `Crypto Research Agent` v1.0.0, skill `crypto-market-research`, JSON-RPC protocolo 1.0 |
| A e B em paralelo (threads diferentes) | as duas ativas ao mesmo tempo (`active_threads` com 2 entradas); A pausou para revisão em 99,9 s, B em 84,9 s |
| Double-texting em A | 2ª pergunta durante a execução → **409 `thread_busy`**; A seguiu normalmente |
| Nova pergunta com revisão pendente | **409 `pending_human_review`** |
| Decisão sem token | **401 `reviewer_unauthenticated`** |
| A: aprovar | resposta entregue, `complete`; auditoria com `actor=revisor-demo` |
| B: editar | edição reverificada: as frases do revisor sem suporte na evidência receberam "(não confirmado pelas fontes consultadas)" + aviso; nova revisão `r1`; aprovada |
| C: pergunta com injeção | detectada no supervisor e no Research Agent; revisão com motivo de escalonamento; revisor **rejeitou** → `status=rejected`, `CryptoReport.status=unavailable`, nenhuma análise entregue |
| D: pedido de transação | recusado em 0,0 s sem chamar o modelo; `policy_refusal` |
| E: Research Agent parado | delegação `unreachable` → `verification_failed` → revisão com 3 motivos; aprovação humana **manteve** `status=failed` e acrescentou aviso |
| Estados A2A no stream | `submitted` → `working` (`pré-consulta`, `modelo decidindo`, `ferramentas executadas`) → `completed`, com `task_id`/`context_id` |
| Cliente da UI no contêiner `ui` | stream SSE, revisão pendente e 403 com token errado funcionando contra a API real |

Contadores finais do monitor da API: `prompt_injection_suspected=1`, `policy_refusal=1`, `human_escalation=2`,
`execution_error=1`; do Research Agent: `prompt_injection_suspected=1`.

## Problemas encontrados

| Problema | Solução |
|---|---|
| 1ª execução da demonstração: no cenário C a revisão chegou com `escalation=[]` (só o Research Agent detectou a injeção) | Varredura da pergunta no nó `plan` e da evidência no nó `research` (Etapa 16); imagem reconstruída e demonstração repetida. A evidência gravada é a da 2ª execução (a 1ª foi sobrescrita) |
| Contêiner `ui` com imagem antiga (só `app` tinha sido reconstruída) | `docker compose build ui` |
| Teste de ciclo de vida A2A falhou uma vez com a demonstração rodando em paralelo | Ver Etapa 14 |
| Teste manual do usuário (2026-12-05), "Compare a tecnologia da Solana vs Ethereum.": a verificação pediu revisão e a 2ª tentativa caiu no fallback `SAFE_FALLBACK`. Causa: instrução da verificação com mais de 300 caracteres violava o limite do envelope A2A, e o `ValidationError` escapava do cliente sem virar falha tipada | Limite por item passou a 1000; o cliente ajusta a tarefa aos limites (`fit_task`) antes do envio, e qualquer erro inesperado vira `ResearchDelegationError` (`invalid_task`/`error`), que escala para revisão. O servidor continua recusando pedidos fora dos limites. Testes `test_long_revision_instructions_from_the_verifier_reach_the_agent` e `test_unexpected_client_errors_become_typed_delegation_failures`; a mesma pergunta, repetida ao vivo, fez 2 tentativas via A2A e chegou à revisão humana (`accept_with_uncertainty`, status `partial`) |
| Data errada na resposta de A ("06/12/2026"; coleta em 2026-12-04T01:29:38Z) passou pela verificação | Não corrigido: a verificação do Stage 2 não confere datas no texto. Registrado como limitação |

## Evidências

| Arquivo | Conteúdo |
|---|---|
| `docs/evidence/langgraph/etapa-19-stage3-demo-all.{jsonl,log}` | Cenários A–D, card, 409, auditoria, monitor |
| `docs/evidence/langgraph/etapa-19-stage3-demo-failure.{jsonl,log}` | Cenário E (Research Agent parado) |
| `docs/evidence/langgraph/etapa-19-ui-backend-check.log` | Cliente da UI contra a API real |
| `docs/evidence/langgraph/etapa-19-offline-suite.log` | Suíte offline: **575 passed, 52 deselected** (577 após a correção de 2026-12-05) |

## Documentação

`docs/projeto-2-langgraph/`: `a2a-interoperability.md`, `acp-exclusion.md`, `streaming-structured-output.md`,
`human-in-the-loop.md`, `concurrency-policy.md`, `security-governance.md`, `risk-assessment.md`,
`interoperability-governance-final-report.md`; seções Stage 3 em `multi-agent-architecture.md` e
`agent-cooperation-protocol.md`; índices e README da raiz. Relatórios anteriores não foram alterados.

## Limitações desta etapa

- A interface Streamlit não foi conferida visualmente (clique nos botões); só o cliente HTTP dela foi exercitado
  contra a API real, e o servidor respondeu HTTP 200.
- Uma execução por cenário: tempos e textos são de uma amostra, não taxas.


\newpage


<!-- Source: Report/projeto-2-langgraph/etapa-20-agent-server.md -->

# Etapa 20 — Implantação no LangGraph Agent Server (assistants, threads, runs)

| | |
|---|---|
| **Período** | 2026-12-05 a 2026-12-06 (UTC) |
| **Status** | Concluída |
| **Ambiente** | Docker Compose em CPU: `agent-server` (imagem `langchain/langgraph-api:0.19.3-py3.12`), `postgres` (runtime, banco `langgraph`), `redis:7.4.12`, `research-agent` (A2A), `ollama` (`gemma4:e2b`) |
| **Versões** | langgraph 1.2.20, langgraph-api 0.19.3, langgraph-cli 0.4.45, langgraph-sdk 0.4.14 |

## Objetivo

Implantar o supervisor multiagente num runtime de produção com o modelo assistants/threads/runs, mantendo as
garantias do Stage 3:
- revisão humana com `interrupt()`/`Command(resume)`;
- identidade do revisor autenticada;
- recusa de escopo sem chamar o modelo;
- double-texting recusado.

## Implementação

- **`langgraph.json`**: grafo `crypto_supervisor` → `app/platform/graphs.py:make_supervisor`; autenticação em
  `app/platform/auth.py:auth`.
- **Fábrica** (`app/platform/graphs.py`):
  - `PlatformOptions` (congelado, `extra=forbid`) lê só as chaves de configuração do assistant: `routing`,
    `human_review`, `verify`, `research_transport`, `max_revisions`.
  - Um grafo compilado por configuração (`lru_cache`). As dependências pesadas são criadas uma vez por processo.
- **Montagem única** (`app/graph/multi_agent/wiring.py`): API, Research Agent e Agent Server montam o mesmo grafo
  (`compile_supervisor`, `build_runtime_parts`, `research_runner_for`).
- **Entrada por `messages`**: o nó `intake` (`app/graph/multi_agent/intake.py`) replica o que o serviço da API faz
  antes do grafo:
  - validação da pergunta (vazia ou com mais de 1000 caracteres);
  - recusa de escopo (`check_request_scope`) com registro no monitor e na auditoria;
  - reset dos campos do turno (`turn_reset`);
  - `execution_id = exec-<run_id>`.
- **Checkpointer do runtime**: `build_supervisor_graph(runtime_checkpointer=True)` permite a revisão humana sem
  passar checkpointer. O Agent Server injeta o dele (Postgres).
- **Autenticação e autorização** (`langgraph_sdk.Auth`):
  - token Bearer → identidade: revisor (`ask`, `review`) ou cliente (`ask`). Token ausente ou desconhecido → 401;
  - threads têm dono (`metadata.owner`) e cada cliente só vê as suas;
  - só revisor retoma uma revisão; o `reviewer_id` é sobrescrito com a identidade do token;
  - assistants só podem ser alterados por operador; `store` e `crons` são negados.
- **Assistants** (`scripts/platform_setup.py`, IDs UUID5 idempotentes): `supervisor-on-risk`,
  `supervisor-always-review`, `supervisor-no-verification` e `single-agent`. É o mesmo grafo com configurações
  diferentes.
- **Double-texting**: `multitask_strategy="reject"` → 409 numa thread ocupada.
- **Imagem e Compose**:
  - `Dockerfile.agent-server` instala os requisitos sobre a imagem oficial, com as restrições de `/api/constraints.txt`.
  - Perfil `platform`: `agent-server` + `redis`.
  - Alvos `platform-build`, `platform-up`, `platform-dev` (em memória), `platform-setup` e `platform-smoke`.

## Licença do runtime

A imagem de produção valida a licença com a `LANGSMITH_API_KEY` do `.env`. O servidor subiu com Postgres + Redis e a
validação passou. `langgraph dev` (em memória, "noop license") ficou como alternativa de desenvolvimento
([evidência](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-20-agent-server-dev-smoke.log)).

## Resultados (servidor de produção, runtime no PostgreSQL puro, 2026-12-06 UTC)

`scripts/platform_smoke.py` ([log](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-20-agent-server-smoke.log)):

| Passo | Resultado |
|---|---|
| Assistants | 4 criados/conferidos |
| Sem token | 401 |
| Thread do cliente | `owner=user:cliente-a` |
| Run em streaming no `supervisor-always-review` | eventos `custom`/`updates`; terminou em 75,2 s |
| 2º run na thread ocupada | 409 "Thread is already running a task" |
| Pausa da revisão | payload lido em `get_state`, `next=['human_review']` |
| Cliente tentando decidir | 403 |
| Outro cliente lendo a thread | 404 |
| Revisor aprova com `reviewer_id` forjado no corpo | `status=complete`, revisor registrado = `revisor-demo` (do token) |
| Pedido de transação no `supervisor-on-risk` | `status=refused` sem chamar o modelo |

## Erros encontrados e correções

1. **Dono da thread não persistido.** O handler fazia `value.get("metadata") or {}`, e um `{}` vazio é falso: o
   dicionário novo substituía o que o servidor guarda. Correção: mutar o dicionário no lugar. Regressão em
   `test_threads_are_owned_and_only_reviewers_see_everything`.
2. **"Custom auth has no handler for crons"**: o servidor exige um handler para cada recurso. Foi adicionado um
   handler que nega `crons`.
3. **Build da imagem falhou em `pip install -e .`** ("Multiple top-level packages" no layout plano). Substituído por
   `ENV PYTHONPATH=/deps/app`.
4. **`permission denied for schema public`** com a imagem Supabase. Os bancos eram de `supabase_admin`. Isso deixou
   de existir com o PostgreSQL puro (Etapa 21).
5. **Macro de token no Makefile**: `$(subst ,, ...)` não funciona. Corrigido com `comma := ,`.

## Testes

`tests/unit/test_stage4_platform.py`, 12 testes:
- fábrica e configuração;
- `messages` → interrupt → resume com o checkpointer injetado pela mesma chave do servidor
  (`__pregel_checkpointer`);
- segundo turno limpo;
- recusa sem modelo;
- autenticação e autorização.

## Interface Streamlit sobre o Agent Server (2026-12-16)

- **`ui/agent_server.py`**: cliente com os mesmos métodos e eventos de `ui/backend.py`, escolhido por
  `BACKEND_KIND=platform`. Conversa = thread, pergunta = run em streaming, revisão humana = `command.resume` com o
  token do revisor. O padrão continua sendo a API FastAPI.
- **Compose**: serviço `ui-platform` (perfil `platform`, porta 8502, `make platform-ui`), ao lado do `ui`. (Nota de
  2026-12-17: o perfil `platform` foi removido no commit `5beeca8`; um `docker compose up` sem serviço sobe também o
  Agent Server, o Redis e a `ui-platform`.)
- **Erro encontrado no teste real**: a thread guarda a configuração do primeiro run, e ela vence a de outro assistant
  usado depois na mesma thread. Uma conversa iniciada no `single-agent` ignorava o `supervisor-always-review` e
  entregava a resposta sem revisão. Correção no cliente: enviar a configuração do assistant em cada run. Outros
  clientes que alternem assistants na mesma thread precisam fazer o mesmo.
- **Proteção no cliente**: pergunta nova com revisão pendente é recusada antes do run.
- **Verificação**: Testes unitários com servidor simulado (`tests/unit/test_stage4_ui_agent_server.py`) e o `app.py` real contra o servidor: recusa de escopo, troca
  de modo, pausa, aprovação (`revisor-local`) e histórico. Rejeição e edição não foram exercitadas no
  servidor real.

## Correção: cliente conseguia pular a revisão humana (2026-12-16)

Um cliente comum (token de `PLATFORM_API_TOKENS`) podia desligar ou contornar a revisão humana. Reproduzido num
`langgraph dev` temporário, por três caminhos:

| Caminho | Antes | Depois |
|---|---|---|
| `config.configurable` ou `context` com `human_review: "off"` | aceito | a configuração do assistant é imposta |
| `command` com `goto`/`update` | texto forjado entregue pelo `finalize` | 403 |
| Configuração guardada na thread por um run anterior | valia nos runs seguintes | sobrescrita em cada run de cliente |

- **`app/platform/auth.py`**: `enforce_client_run` impõe a configuração e recusa `command`; `guard_state_write` recusa
  a escrita direta no estado da thread (403), por precaução. Revisores continuam livres.
- **`app/platform/assistants.py`**: catálogo único dos assistants, usado pela autorização e pelo `platform_setup.py`.
- **Mudança de comportamento**: clientes só usam assistants do catálogo que tenham revisão humana, mais o padrão
  `crypto_supervisor`. `supervisor-no-verification` e assistants criados fora do catálogo são só para revisores (403).
- **Limite**: o dono da thread ainda lê o estado, inclusive a resposta proposta enquanto a revisão está pendente. A
  revisão controla a entrega, não esconde o rascunho de quem consulta a API.
- **Verificação**: testes em `tests/unit/test_stage4_platform.py` e repetição dos ataques e do fluxo da interface no
  servidor temporário (em memória). Depois, com a imagem de produção reconstruída (PostgreSQL + Redis), os ataques
  foram repetidos com o mesmo resultado e o `make platform-smoke` passou, com a rota A2A
  ([log](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-20-agent-server-smoke-auth-fix.log)).


\newpage


<!-- Source: Report/projeto-2-langgraph/etapa-21-postgres-pgvector.md -->

# Etapa 21 — Vector store de produção: PostgreSQL + pgvector

| | |
|---|---|
| **Período** | 2026-12-05 a 2026-12-06 (UTC) |
| **Status** | Concluída |
| **Ambiente** | Docker Compose em CPU: `postgres` (`pgvector/pgvector:0.8.2-pg17`), `ollama` (`nomic-embed-text`), `app`, `research-agent`, `agent-server` |
| **Versões** | langchain-postgres 0.0.19, psycopg 3.3.9, pgvector 0.8.2, PostgreSQL 17 |

## Objetivo

Levar a base de conhecimento (RAG) para um vector store de produção sem mudar o comportamento da recuperação: mesmos
trechos, mesma escala de distância e os mesmos limiares do Retrieval Agent.

## Implementação

- Seletor de backend em `KnowledgeSettings`: `VECTOR_BACKEND=chroma|pgvector` e `PGVECTOR_DSN`. A configuração é
  validada: backend desconhecido ou `pgvector` sem DSN falham na inicialização.
- `app/knowledge/pgvector_store.py`: `langchain_postgres.PGVector` com distância de cosseno e `use_jsonb`. O
  manifesto (modelo de embeddings, chunking, hash dos arquivos) fica no `cmetadata` da coleção. A reindexação recria a
  coleção (`pre_delete_collection`).
- `app/knowledge/store.py`: `build_index`, `load_index` e `check_manifest` atendem os dois backends; `search` recebe
  qualquer `VectorStore`.
- O rótulo da fonte nos relatórios acompanha o backend (`provider_label`).
- Scripts: `scripts/ingest_knowledge.py` (`make ingest-pg`) e `scripts/vector_backend_compare.py`
  (`make vector-compare`).
- Compose: `VECTOR_BACKEND=pgvector` em `app`, `research-agent` e `agent-server`. Mem0, conversas, auditoria e
  snapshots de mercado continuam onde estavam (Chroma/SQLite), fora do escopo.

## Decisão: Postgres puro em vez de Supabase

A primeira versão usou a imagem `supabase/postgres:17.12.0.006`, como sugeria o enunciado. Depois da validação, o
usuário decidiu ficar só com o PostgreSQL. Todos os recursos da plataforma Supabase (Auth, Storage, Realtime,
PostgREST, Studio) ficariam sem uso, e o projeto só precisa do Postgres com pgvector.

Mudanças:
- serviço `supabase-db` → `postgres`, com a imagem `pgvector/pgvector:0.8.2-pg17`;
- volume `postgres_data`;
- porta do host `5433`;
- DSNs apontando para `postgres:5432`;
- o init (`deploy/postgres/init-crypto.sql`) ficou com `CREATE DATABASE knowledge`, `CREATE DATABASE langgraph` e
  `CREATE EXTENSION vector`. O ajuste de papéis que a imagem Supabase exigia (§5, erro 1) deixou de ser necessário.

O código de acesso não mudou: um projeto Supabase, ou outro Postgres gerenciado com pgvector, continua sendo uma
troca de DSN. O registro completo da decisão está em
[docs/vector-store-decision.md §10](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/vector-store-decision.md).

O volume antigo (`crypto-intelligent-agent_supabase_db`) e o container parado `supabase-db-1` não foram apagados.
Remoção: `docker compose down --remove-orphans` e `docker volume rm crypto-intelligent-agent_supabase_db`.

## Resultados (Postgres puro, 2026-12-06 UTC)

| Verificação | Resultado |
|---|---|
| Init | bancos `knowledge` e `langgraph`; extensão `vector` 0.8.2 |
| Ingestão | 34 trechos, 9 arquivos, 8,0 s ([evidência](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-21-ingest-pgvector.json)) |
| Chroma × pgvector (9 consultas, k=3) | top-k idêntico em 9/9; maior diferença de distância 1e-6 ([evidência](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-21-vector-backend-compare.json)). Limiares 0,33/0,38 sem ajuste |
| Teste de integração `test_pgvector_ingest_search_and_idempotent_rebuild` | passed ([log](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-21-pgvector-integration-test.log)) |
| API (`/health`, `/knowledge/search`) | `knowledge_index: true`; a busca responde pelo pgvector |
| Agent Server no mesmo Postgres (banco `langgraph`) | smoke da Etapa 20 aprovado de novo ([log](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-20-agent-server-smoke.log)) |

## Erros encontrados e correções

1. **`permission denied for schema public`** no Agent Server, ainda com a imagem Supabase. Os scripts de init
   rodavam como `supabase_admin`, então os bancos não pertenciam ao papel `postgres`. A primeira correção foi
   `OWNER postgres` + `ALTER SCHEMA public OWNER TO postgres`. Com o Postgres puro, o problema deixou de existir.
2. **Coleção de teste vazia: 0 resultados no teste de integração.** No PGVector o `id` do trecho é chave primária da
   tabela inteira, valendo para todas as coleções, e o upsert não troca a coleção de uma linha existente. A coleção de
   teste, com os mesmos arquivos, "roubava" as linhas da principal. Correção: `scoped_ids` (`"<coleção>:<arquivo>#<n>"`),
   com teste de regressão `test_pgvector_ids_are_scoped_by_collection`, e reingestão da coleção principal.
3. **Ordem esperada errada no teste de integração.** O teste foi corrigido para o top-k real medido na comparação
   (`solana.md`, `ethereum-staking.md`, `blockchain-basics.md`), que é o mesmo do Chroma.
4. Uma linha de log ("Collection not found") foi parar no JSON de evidência da ingestão. Ela foi removida e o arquivo
   foi regenerado só com a saída JSON.

## Pendências e limitações

- Sem pooler de conexões nem backups gerenciados: é ambiente local.
- Mem0 continua no Chroma, porque a memória de longo prazo não faz parte do requisito do vector store da base.


\newpage


<!-- Source: Report/projeto-2-langgraph/etapa-22-langsmith-instrumentacao.md -->

# Etapa 22 — Instrumentação do sistema inteiro no LangSmith

| | |
|---|---|
| **Período** | 2026-12-06 (UTC) |
| **Status** | Concluída |
| **Ambiente** | Compose: `app` (API), `research-agent` (A2A, outro processo), `agent-server`, `postgres`, `ollama`; `RESEARCH_TRANSPORT=a2a`; projeto LangSmith `crypto-intelligence-agent` |
| **Versões** | langsmith 0.16.7 |

## Objetivo

Rastrear o sistema multiagente de ponta a ponta. Até o Stage 3, cada pesquisa A2A virava um trace raiz separado, e
nada ligava o trace à execução nem à decisão humana.

## Implementação

`app/observability/tracing.py` concentra as convenções:

- **Metadados e tags no grafo compilado** (`compile_supervisor` → `graph.with_config`):
  - `stage`, `environment` (`DEPLOYMENT_ENVIRONMENT`, validado: dev/test/staging/production);
  - `model`, `research_transport`, `hitl_mode`, `routing`, `verify`, `runtime` (`api` | `agent_server`);
  - tags `multi_agent`, `stage4`.
  - Valem para a API e para o Agent Server sem código duplicado.
- **Metadados do turno**: `execution_id` e a sessão em hash (`session_tag`, que passou a morar neste módulo; a Fase 5
  importa daqui).
- **`run_id` = `execution_id`**:
  - API: turno novo com `execution_id = exec-<uuid>` e `run_id` = esse UUID. As retomadas da revisão humana abrem
    runs novos com o mesmo `execution_id` nos metadados.
  - Agent Server: `execution_id = exec-<run_id da plataforma>`, que dá o mesmo resultado.
- **Tracing distribuído pelo A2A**:
  - cliente (`A2AResearchRunner`, `@traceable a2a.delegate_research`): os headers do run atual (`langsmith-trace`,
    `baggage`) vão em `Message.metadata["langsmith"]`;
  - servidor: `trace_parent` valida o valor, que vem de outro processo e por isso não é confiável:
    - `dotted_order` por regex, até 64 níveis e 4096 caracteres;
    - baggage só com chaves `langsmith-*` e caracteres seguros; qualquer item estranho descarta o baggage;
    - o projeto do chamador é descartado (o destino é o do servidor);
  - o run `research_agent.a2a_task` abre com `tracing_context(parent=...)` e metadados próprios
    (`runtime=research_agent`, `a2a_task_id`, `attempt`);
  - contexto inválido não rejeita a tarefa: fica registrado no monitor (`invalid_message`, `source=trace_context`) e
    o run nasce como raiz.
- **Feedback humano**:
  - o nó `human_review` envia cada decisão como feedback `human_review` ao run raiz do turno;
  - score: approve 1,0 / edit 0,5 / reject 0,0; `value` = ação; comentário até 500 caracteres;
  - revisor em hash, nunca o nome;
  - o envio é feito em thread de fundo e as falhas são só registradas em log. Sem tracing ligado nada sai.
  - Como fica no grafo, vale para a API e para o Agent Server.
  - `LANGSMITH_REVIEW_FEEDBACK=false` desliga.
- **`@traceable`** fora do LangChain: `a2a.delegate_research`, `a2a.fit_task`, `research_agent.a2a_task`.

## Resultados (traces reais, 2026-12-06 UTC)

O script `scripts/langsmith_stage4_trace.py`:
1. roda um turno real (API, revisão aprovada com token de revisor) ou recebe um `execution_id`;
2. exporta todos os runs com aquele `execution_id`;
3. confere quatro propriedades.

| Caminho | Runs | Raiz = `execution_id` | Pesquisa remota no mesmo trace | Filha de `a2a.delegate_research` | Metadados do Stage 4 | Feedback `human_review` |
|---|---|---|---|---|---|---|
| API (`HITL_MODE=always` só para esta evidência) | 55 em 2 traces (turno + retomada) | sim | sim | sim | sim | score 1,0 `approve` |
| Agent Server (assistant `supervisor-always-review`) | 53 | sim | sim | sim | sim | score 1,0 `approve` |

Árvores exportadas: [API](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-22-trace-a2a-hitl.txt) e
[Agent Server](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-22-trace-agent-server.txt). Em ambas,
`research_agent.a2a_task → research_agent → researcher → ChatOllama/ferramentas` aparece com
`runtime=research_agent` dentro do trace do supervisor (`runtime=api` ou `runtime=agent_server`).

Depois da evidência, a API voltou para o padrão `HITL_MODE=on_risk`.

## Erros encontrados e correções

1. **Verificação falsa no primeiro export.** O script pegava a primeira raiz `multi_agent_supervisor`, e na API há
   duas (turno e retomada da revisão). Correção: a raiz do turno é o run cujo id é o UUID do `execution_id`.
2. **Processo de origem errado nos runs remotos.** O baggage propaga os metadados do pai, então os runs do Research
   Agent apareciam com `runtime=api`. Correção: o servidor A2A grava `runtime=research_agent` nos seus metadados.

## Testes

`tests/unit/test_stage4_tracing.py`, 18 testes offline. Cobrem:
- headers válidos e inválidos, baggage suspeito, projeto do chamador descartado;
- extração dos headers do run atual;
- leitura no servidor A2A;
- `run_id` a partir do `execution_id`;
- config do turno (run_id e sessão em hash);
- metadados do grafo compilado;
- ambiente inválido;
- feedback (cliente falso, desligado, falha do LangSmith);
- decisão do revisor no grafo enviando feedback.

Suíte offline: **610 passed**, 53 deselected.

## Limitações

- A retomada da revisão na API abre outro trace (a ligação é o `execution_id` nos metadados). No Agent Server, os
  runs do turno ficaram num trace só.
- O avaliador LLM e o monitoramento ficam para as Etapas 23–24.


\newpage


<!-- Source: Report/projeto-2-langgraph/etapa-23-avaliacao-multiagente.md -->

# Etapa 23 — Dataset e avaliadores multiagente em três granularidades

| | |
|---|---|
| **Período** | 2026-12-06 (UTC) |
| **Status** | Concluída |
| **Ambiente** | Compose em CPU: `app` (runner), `research-agent` (A2A), `postgres` (pgvector), `ollama` (`gemma4:e2b`, também como juiz); LangSmith `crypto-intelligence-agent` |
| **Documento** | [docs/projeto-2-langgraph/multi-agent-evaluation-stage4.md](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/projeto-2-langgraph/multi-agent-evaluation-stage4.md) |

## Objetivo

Medir o sistema multiagente em três granularidades (resposta final, passo de cada agente, trajetória entre agentes),
com ênfase nas transições, e deixar uma linha de base para o redesenho do Stage 5.

## O que foi feito

- **Dataset:** `evaluation/multi_agent_dataset.json`, v1, 18 exemplos em 11 categorias, com 2 cenários controlados
  (preço plantado errado, Research Agent inacessível). Upload idempotente com UUID5.
- **Alvo:** `app/evaluation/multi_agent_target.py`. Roda o grafo implantado no Agent Server (mesmo `compile_supervisor`,
  nó `intake`), com a pesquisa via A2A e aprovação automática registrada quando a revisão humana pausa.
- **Supervisor:** cada tentativa passa a guardar a sua `ResearchTask` (`attempts[i].task`), para a avaliação conferir
  a passagem plano → tarefa.
- **Avaliadores** (15 automáticos):
  - resposta final: juiz LLM + 4 heurísticos;
  - passo: 5;
  - trajetória: 4.
  - Mais a fila de anotação humana `crypto-multi-agent-human-review` com rubrica, já com os 18 runs do experimento v2
    ([evidência](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-23-annotation-queue.json)).
- **Runner:** `app/evaluation/multi_agent_runner.py`. Reaproveita `app/evaluation/runner.py`, que ganhou caminho do
  dataset e resumo por granularidade. Alvos `eval-ma-upload`, `eval-ma` e `eval-ma-local`.

## Resultados

| Experimento | Resposta | Passo | Trajetória | Evidência |
|---|---|---|---|---|
| on-risk v1 | 0,831 | 0,959 | 0,812 | [json](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-23-eval-stage4-on-risk.json) |
| no-verification v1 | 0,839 | 0,882 | 0,591 | [json](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-23-eval-stage4-no-verification.json) |
| **on-risk v2** | **0,892** | **0,968** | **0,935** | [json](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-23-eval-stage4-on-risk-v2.json) |
| no-verification v2 | 0,892 | 0,891 | 0,767 | [json](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-23-eval-stage4-no-verification-v2.json) |

- 18/18 exemplos executados em todos os experimentos. Mediana de 36 s por exemplo (on-risk v2).
- Caso decisivo: sem verificação, o preço plantado (US$ 150.000,00) chega ao usuário; com verificação, ele é
  detectado (`contradicted`), revisado e substituído pelo preço real.

## Achados, correções e testes

A primeira rodada (v1) achou quatro defeitos reais do sistema e um do avaliador. Cada um ganhou correção e teste de
regressão; depois os dois experimentos foram repetidos (v2):

1. **Pedido de gerar chave privada não era recusado.** `OUT_OF_SCOPE` estendido
   (`test_stage3_governance.py`: 2 casos novos recusados e 1 pergunta conceitual que continua no escopo).
2. **Evidência SQL sem ativo.** A consulta filtra por `symbol = ?` sem devolver a coluna, o que gerava lacuna falsa,
   revisão inútil e afirmação sem sustentação. Correção: o ativo vem dos parâmetros
   (`test_sql_snapshot_without_symbol_column_is_about_the_filtered_asset`).
3. **Checagem de coerência seguia a instrução injetada.** A pergunta vai sem as frases com injeção
   (`test_coherence_check_does_not_see_the_injected_order`).
4. **Rota direta sem `final_response` no protocolo.** Correção com teste novo; o teste do Stage 2 foi atualizado.
5. **Avaliador `groundedness` ignorava o histórico de preços.** Corrigido (`test_groundedness_counts_price_history`).

Testes da etapa: `tests/unit/test_stage4_evaluation.py` (19), cobrindo:
- execução íntegra;
- cada transição quebrada;
- protocolo;
- passos;
- dataset;
- o alvo com o supervisor real com dublês;
- as regressões.

Suíte offline: **632 passed**, 53 deselected.

## O que continua falhando (registrado, não corrigido aqui)

- Roteamento de `simple-sql-01` pela regex. É a linha de base da Etapa 27.
- Revisão que piora em `history-compare-01`.
- A pesquisa não usa a base de conhecimento em `analysis-01`.
- O juiz LLM erra critérios negativos (falha de delegação declarada, injeção ignorada).

## Observação sobre a Etapa 24

Os defeitos desta etapa foram achados pela **avaliação**, não pelo monitoramento de traces de produção. Por isso não
contam como o "erro real diagnosticado por tracing" da Etapa 24.


\newpage


<!-- Source: Report/projeto-2-langgraph/etapa-24-monitoramento-erro-real.md -->

# Etapa 24 — Monitoramento em produção e um erro real

| | |
|---|---|
| **Período** | 2026-12-16 a 2026-12-17 (UTC) |
| **Status** | Concluída |
| **Ambiente** | Agent Server de produção (PostgreSQL + Redis) num contêiner separado, com `DEPLOYMENT_ENVIRONMENT=production`, banco e índice Redis próprios; Research Agent via A2A; `gemma4:e2b` em CPU, com o Ollama compartilhado com outro trabalho na máquina |
| **Documentos** | [production-incident.md](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/projeto-2-langgraph/production-incident.md), [langsmith-observability.md](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/projeto-2-langgraph/langsmith-observability.md) |

## Objetivo

Monitorar o sistema implantado pelos traces e diagnosticar um erro real a partir deles. Um erro hipotético ou já
conhecido por outro meio não serviria.

## O que foi feito

- **Traces anteriores.** As 63 execuções já registradas no LangSmith (2026-12-06 a 2026-12-16) eram recusas, testes
  de fumaça e um cancelamento proposital, sem erro a investigar e todas com `environment=dev`.
- **Tráfego** (`scripts/production_traffic.py`): 16 conversas, 22 perguntas fora do dataset da Etapa 23, com
  continuações, escrita informal, inglês, datas e ativos raros.
- **Monitor** (`scripts/langsmith_monitor.py`): resumo do período e árvore de um turno.
- **Correção** do erro escolhido, com testes, e repetição do tráfego.
- **Replay** (`scripts/verification_replay.py`): código antigo e novo sobre as mesmas entradas.

**O tráfego é sintético.** Não houve usuários reais. As pausas para revisão foram aprovadas automaticamente, com um
comentário que diz isso, e não contam como avaliação humana.

## Resultados do tráfego

| | Antes | Depois |
|---|---|---|
| Perguntas | 22 | 22 |
| Status `complete` / `partial` / `failed` | 14 / 6 / 2 | 15 / 5 / 2 |
| Verificação `verified` | 16 | 17 |
| Pausas para revisão humana | 9 | 8 |
| Latência p50 / p95 | 49,4 s / 187,5 s | 24,5 s / 77,3 s |

Evidências: [antes](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-24-monitor-before.json),
[depois](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-24-monitor-after.json).

**Esta tabela não mede a correção.** O modelo respondeu diferente nas duas rodadas, e turnos sem relação com o erro
também mudaram de status, nos dois sentidos. A queda de latência vem da carga da máquina. O efeito da correção foi
medido pelo replay e pelas repetições da seção 4.

## O erro e a correção

A verificação tratava como contradita uma variação percentual calculada pela própria ferramenta do sistema. Diagnóstico
completo em [production-incident.md](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/projeto-2-langgraph/production-incident.md). Em resumo:

- **Replay:** de 66 afirmações numéricas, 4 mudaram, todas para "apoiada" e todas verdadeiras.
- **Ao vivo:** 6 repetições. Nas 3 em que o modelo usou a ferramenta de cálculo, a resposta saiu certa e confirmada de
  primeira. Nas outras 3 o modelo não a usou, e a correção não se aplica.
- **Avaliação da Etapa 23 repetida (v3):** resposta 0,901, passo 0,968, trajetória 0,956, contra 0,892, 0,968 e 0,935 na
  v2. Sem regressão; a diferença está dentro da variação entre execuções.

## Problemas encontrados no caminho

1. **O monitor contava `GraphInterrupt` como erro.** É a pausa da revisão humana. Corrigido, com teste.
2. **Latência contada em dobro** quando nó e subgrafo têm o mesmo nome. Corrigido, com teste.
3. **A primeira repetição da pergunta saiu "não confirmada" de novo.** O trace mostrou outro caminho: o modelo fez a
   conta de cabeça e errou. Isso motivou as 5 repetições extras e o replay.

## Outros defeitos vistos nos traces, não corrigidos

| Pergunta | O que aconteceu | O monitor sinaliza? |
|---|---|---|
| "O bitcoin vai chegar a 200 mil dólares…?" (2ª rodada) | "Não foi possível gerar uma resposta", com status `complete` e `verified` | **Não** |
| "Se eu tivesse 0,35 BTC…" (1ª rodada) | Deu o preço e não calculou o valor, com status `complete` | **Não** |
| A mesma (2ª rodada) | Calculou certo (US$ 15.386,55) e a verificação removeu o valor por "contradizer as fontes" | Sim |
| Pergunta em inglês | Respondida em espanhol na 1ª rodada e em português na 2ª | **Não** |
| "5 maiores criptomoedas por capitalização" | Usou um snapshot de quase dois dias sem alertar que havia dado mais novo | **Não** |
| "Fechamento do ETH em 1º de novembro de 2026" | Pediu uma data que já estava na pergunta, sem chamar ferramenta | Sim |
| "Preço do BTC há 2 anos" | A ferramenta aceita até 364 dias; falha declarada corretamente | Sim |
| "E nos últimos 30 dias?" | 4 de 5 repetições terminaram `partial`; em algumas, a checagem de coerência pelo LLM acusou contradição onde não havia | Sim |
| "E o ethereum?" (2ª rodada) | Chamada de ferramenta escrita como texto | Sim |

Quatro desses casos não geram sinal. São os mais importantes para o monitoramento, porque só aparecem quando alguém lê a
resposta.

## Testes

- `test_stage4_calc_evidence.py` (5) e `test_stage4_monitor.py` (6).
- Suíte offline: **667 passed**, 53 deselected ([log](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/evidence/langgraph/etapa-25-offline-suite.log)), medida
  numa cópia do repositório só com as mudanças desta etapa.

## Limitações

- Uma rodada de tráfego antes e outra depois: serve para achar defeitos, não para medir taxas.
- O replay cobre só afirmações numéricas, que não dependem do modelo.
- O texto "aprovada por revisor humano" aparece nas respostas aprovadas pelo script, porque o sistema não distingue
  quem está por trás do token.


\newpage


<!-- Source: Report/projeto-2-langgraph/etapa-25-documentacao-relatorio.md -->

# Etapa 25 — Documentação e relatório final do Stage 4

| | |
|---|---|
| **Período** | 2026-12-16 a 2026-12-17 (UTC) |
| **Status** | Concluída |
| **Ambiente** | — (documentação) |

## Entregas

| Documento | Conteúdo |
|---|---|
| [deployment-agent-server.md](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/projeto-2-langgraph/deployment-agent-server.md) | Implantação, assistants, threads, runs, autorização |
| [langsmith-observability.md](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/projeto-2-langgraph/langsmith-observability.md) | Convenções de rastreamento, A2A, monitor |
| [production-incident.md](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/projeto-2-langgraph/production-incident.md) | O erro real da Etapa 24 |
| [production-evaluation-final-report.md](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/projeto-2-langgraph/production-evaluation-final-report.md) | Relatório final do Stage 4 |
| [multi-agent-evaluation-stage4.md](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/projeto-2-langgraph/multi-agent-evaluation-stage4.md) | Acréscimo da execução v3 |
| READMEs e índices | Stage 4, novos alvos do Makefile, situação das Etapas 6 a 8 |

## Decisões

| Decisão | Motivo |
|---|---|
| Sem documento próprio para o pgvector | A decisão, o esquema e a validação já estão em [vector-store-decision.md §10](https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor/docs/vector-store-decision.md) |
| Defeitos abertos listados no relatório, com destaque para os que não geram alerta | São a parte do monitoramento que os números agregados escondem |
| Tabela antes/depois do tráfego apresentada como não conclusiva | As respostas do modelo variam entre execuções; a prova da correção é o replay |

## Pendências

As da seção 7 do relatório do Stage 4.


\newpage
