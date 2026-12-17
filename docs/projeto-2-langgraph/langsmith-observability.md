# Observabilidade no LangSmith (Stage 4)

Como o sistema multiagente é rastreado, o que cada trace contém e como o uso em produção é monitorado. Diários:
[Etapa 22](../../Report/projeto-2-langgraph/etapa-22-langsmith-instrumentacao.md) (instrumentação) e
[Etapa 24](../../Report/projeto-2-langgraph/etapa-24-monitoramento-erro-real.md) (monitoramento).

## 1. Como ligar

```bash
LANGSMITH_TRACING=true
LANGSMITH_API_KEY=...                       # só no .env
LANGSMITH_PROJECT=crypto-intelligence-agent
DEPLOYMENT_ENVIRONMENT=production           # dev | test | staging | production
```

Sem `LANGSMITH_TRACING`, o sistema funciona igual e nada é enviado. O registro `protocol` do estado e a auditoria local
continuam disponíveis.

## 2. Convenções

Ficam em [app/observability/tracing.py](../../app/observability/tracing.py) e valem para a API e para o Agent Server.

| Item | Valor |
|---|---|
| Run raiz | `multi_agent_supervisor` |
| `run_id` | o UUID do `execution_id` (`exec-<uuid>`): do identificador mostrado ao usuário chega-se ao trace |
| Metadados do grafo | `stage`, `environment`, `model`, `research_transport`, `hitl_mode`, `routing`, `verify`, `runtime` (`api` ou `agent_server`) |
| Metadados do turno | `execution_id` e a sessão em hash |
| Tags | `multi_agent`, `stage4` |
| Feedback | `human_review`: aprovar 1,0, editar 0,5, rejeitar 0,0, com comentário e revisor em hash |

**Retomada da revisão humana.** Na API, a retomada abre outro trace com o mesmo `execution_id` nos metadados. Quem
analisa um turno precisa juntar os dois; o monitor da seção 4 faz isso.

## 3. Trace distribuído pelo A2A

O Research Agent roda em outro processo. O cliente envia os headers do run atual em `Message.metadata["langsmith"]`, e
o servidor abre o run `research_agent.a2a_task` como filho de `a2a.delegate_research`. O contexto recebido não é
confiável: o servidor valida formato e tamanho, descarta baggage suspeito e ignora o projeto pedido pelo chamador. Um
contexto inválido não rejeita a tarefa; o run só nasce como raiz.

```text
multi_agent_supervisor                       (runtime=agent_server)
  plan
  research → a2a.delegate_research
    research_agent.a2a_task                  (runtime=research_agent, outro processo)
      research_agent → researcher ⇄ ferramentas
  verification → verification_agent
  review → compose → human_review
```

## 4. Monitor

[scripts/langsmith_monitor.py](../../scripts/langsmith_monitor.py) lê os traces de um período e resume o uso:

```bash
make monitor ARGS="--environment production --hours 24 --name meu-resumo"
make monitor ARGS="--trace exec-<uuid> --name meu-trace"      # árvore de um turno em .txt
```

| Grupo | Métricas |
|---|---|
| Resultado | status, rota, status da verificação |
| Revisão humana | fração de turnos pausados, decisões registradas |
| Latência (p50 e p95) | turno, agente, modelo, ferramenta. A espera pelo revisor não entra |
| Erros | por ferramenta e por span |
| Sinais | motivos para abrir um trace: `span_error`, `tool_error:*`, `status:*`, `verification:*`, `no_tool_called`, `escalated`, `rejected_by_human` |

Três cuidados na leitura dos traces, que o monitor já trata:

- **A maioria das falhas de ferramenta não é exceção.** A ferramenta devolve a falha como observação (`ok: false`) e o
  span termina com sucesso. O filtro de erro do LangSmith não mostra esses casos.
- **`GraphInterrupt` não é erro.** É a pausa da revisão humana, embora o span apareça como falho.
- **Nó e subgrafo com o mesmo nome** geram spans aninhados que, somados, contariam a latência duas vezes.

## 5. Limites

- O monitor só enxerga o que o sistema já marca. Uma resposta errada com status `complete` e verificação `verified`
  não gera sinal. A Etapa 24 encontrou casos assim lendo as respostas.
- É um script executado sob demanda. Não há alerta automático nem avaliador online configurado no LangSmith.
- Perguntas e respostas são enviadas ao LangSmith em texto puro. Só a sessão e o revisor vão em hash.
