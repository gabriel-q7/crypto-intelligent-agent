# Etapa 24 — Monitoramento em produção e um erro real

| | |
|---|---|
| **Período** | 2026-12-16 a 2026-12-17 (UTC) |
| **Status** | Concluída |
| **Ambiente** | Agent Server de produção (PostgreSQL + Redis) num contêiner separado, com `DEPLOYMENT_ENVIRONMENT=production`, banco e índice Redis próprios; Research Agent via A2A; `gemma4:e2b` em CPU, com o Ollama compartilhado com outro trabalho na máquina |
| **Documentos** | [production-incident.md](../../docs/projeto-2-langgraph/production-incident.md), [langsmith-observability.md](../../docs/projeto-2-langgraph/langsmith-observability.md) |

## 1. Objetivo

Monitorar o sistema implantado pelos traces e diagnosticar um erro real a partir deles. Um erro hipotético ou já
conhecido por outro meio não serviria.

## 2. O que foi feito

- **Traces anteriores.** As 63 execuções já registradas no LangSmith (2026-12-06 a 2026-12-16) eram recusas, testes
  de fumaça e um cancelamento proposital, sem erro a investigar e todas com `environment=dev`.
- **Tráfego** (`scripts/production_traffic.py`): 16 conversas, 22 perguntas fora do dataset da Etapa 23, com
  continuações, escrita informal, inglês, datas e ativos raros.
- **Monitor** (`scripts/langsmith_monitor.py`): resumo do período e árvore de um turno.
- **Correção** do erro escolhido, com testes, e repetição do tráfego.
- **Replay** (`scripts/verification_replay.py`): código antigo e novo sobre as mesmas entradas.

**O tráfego é sintético.** Não houve usuários reais. As pausas para revisão foram aprovadas automaticamente, com um
comentário que diz isso, e não contam como avaliação humana.

## 3. Resultados do tráfego

| | Antes | Depois |
|---|---|---|
| Perguntas | 22 | 22 |
| Status `complete` / `partial` / `failed` | 14 / 6 / 2 | 15 / 5 / 2 |
| Verificação `verified` | 16 | 17 |
| Pausas para revisão humana | 9 | 8 |
| Latência p50 / p95 | 49,4 s / 187,5 s | 24,5 s / 77,3 s |

Evidências: [antes](../../docs/evidence/langgraph/etapa-24-monitor-before.json),
[depois](../../docs/evidence/langgraph/etapa-24-monitor-after.json).

**Esta tabela não mede a correção.** O modelo respondeu diferente nas duas rodadas, e turnos sem relação com o erro
também mudaram de status, nos dois sentidos. A queda de latência vem da carga da máquina. O efeito da correção foi
medido pelo replay e pelas repetições da seção 4.

## 4. O erro e a correção

A verificação tratava como contradita uma variação percentual calculada pela própria ferramenta do sistema. Diagnóstico
completo em [production-incident.md](../../docs/projeto-2-langgraph/production-incident.md). Em resumo:

- **Replay:** de 66 afirmações numéricas, 4 mudaram, todas para "apoiada" e todas verdadeiras.
- **Ao vivo:** 6 repetições. Nas 3 em que o modelo usou a ferramenta de cálculo, a resposta saiu certa e confirmada de
  primeira. Nas outras 3 o modelo não a usou, e a correção não se aplica.
- **Avaliação da Etapa 23 repetida (v3):** resposta 0,901, passo 0,968, trajetória 0,956, contra 0,892, 0,968 e 0,935 na
  v2. Sem regressão; a diferença está dentro da variação entre execuções.

## 5. Problemas encontrados no caminho

1. **O monitor contava `GraphInterrupt` como erro.** É a pausa da revisão humana. Corrigido, com teste.
2. **Latência contada em dobro** quando nó e subgrafo têm o mesmo nome. Corrigido, com teste.
3. **A primeira repetição da pergunta saiu "não confirmada" de novo.** O trace mostrou outro caminho: o modelo fez a
   conta de cabeça e errou. Isso motivou as 5 repetições extras e o replay.

## 6. Outros defeitos vistos nos traces, não corrigidos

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

## 7. Testes

- `test_stage4_calc_evidence.py` (5) e `test_stage4_monitor.py` (6).
- Suíte offline: **667 passed**, 53 deselected ([log](../../docs/evidence/langgraph/etapa-25-offline-suite.log)), medida
  numa cópia do repositório só com as mudanças desta etapa.

## 8. Limitações

- Uma rodada de tráfego antes e outra depois: serve para achar defeitos, não para medir taxas.
- O replay cobre só afirmações numéricas, que não dependem do modelo.
- O texto "aprovada por revisor humano" aparece nas respostas aprovadas pelo script, porque o sistema não distingue
  quem está por trás do token.
