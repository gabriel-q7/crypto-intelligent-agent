# Pós-Stage 4 — revisão da interface multiagente e revisão humana com pergunta e opções

| | |
|---|---|
| **Data** | 2026-12-19 |
| **Branch** | `feature/langgraph-multi-agent-supervisor` |
| **Ambiente** | Python 3.12.16, LangGraph 1.2.20, Streamlit 1.65.0 (imagens `app` e `ui` do Compose) |

Registro de uma revisão de usabilidade da interface depois do Stage 4. Não é uma etapa do enunciado.

## 1. Ponto de partida

A revisão foi feita lendo o código da interface ([ui/app.py](../../ui/app.py), [ui/backend.py](../../ui/backend.py),
[ui/agent_server.py](../../ui/agent_server.py)) e do nó de revisão. A stack estava parada, então não houve teste com o
modelo real. Problemas encontrados:

1. **Revisão pendente sumia.** O modo multiagente era um toggle global na barra lateral. Com o backend `api` e o toggle
   desligado, a interface não consultava a revisão pendente: o painel sumia e a pergunta seguinte ia para o agente
   único.
2. **O progresso se perdia.** O progresso era desenhado num `st.empty()` e apagado pelo `st.rerun()` seguinte, então
   não dava para rever o que os agentes fizeram.
3. **Eventos em formato técnico.** Nomes de agente em inglês, status crus (`started`) e chaves cruas
   (`findings: 3; tools: ...`).
4. **Resultado com códigos internos.** O resultado final mostrava "Relatório: `complete` · modo
   `multi_agent:delegate`" e não trazia o tempo de resposta.
5. **Aviso de aprovação colado na resposta.** O aviso "aprovada por revisor humano apesar de" ficava no meio do texto.
6. **Decisão invisível no chat.** A decisão humana não aparecia na conversa.
7. **Exemplos pouco úteis.** Só apareciam sem conversa aberta e não eram clicáveis.
8. **Revisão humana sem pergunta.** O painel mostrava a proposta, códigos (status, rota, rodada) e os motivos em
   vermelho no fim, com os botões Aprovar, Rejeitar e Editar. O revisor precisava deduzir qual era a dúvida. Nenhuma
   das ações resolvia o problema: com dado desatualizado, por exemplo, não havia como pedir uma nova busca.

## 2. O que mudou

**Pergunta com opções definidas** ([review_question.py](../../app/graph/multi_agent/review_question.py)). Na pausa, o
supervisor classifica a dúvida principal a partir dos motivos de escalonamento: injeção na pergunta, falha da pesquisa,
verificação não concluída, contradição, dado desatualizado, injeção na evidência, afirmações sem sustentação, resposta
parcial, edição verificada ou confirmação simples. Com isso ele monta `review_question`: a pergunta, os trechos que a
causaram (por exemplo, a afirmação contradita), de 2 a 4 opções com a recomendada marcada e, quando permitido, uma
instrução livre. A tabela completa está em
[human-in-the-loop.md](../../docs/projeto-2-langgraph/human-in-the-loop.md), seção 2.

**"Pesquisar de novo" é uma ação do grafo** (`retry`, nó `human_retry`). Na rota delegada, vira uma nova tentativa da
mesma tarefa, com a instrução no bloco de revisão (dado não confiável). Para dado desatualizado, falha da pesquisa e
injeção na evidência, a nova tentativa começa sem a evidência anterior. Na rota direta, o turno passa para os
especialistas, e a instrução vai no contexto da conversa, nunca nas restrições do supervisor. O limite é
`HITL_MAX_RETRIES` (padrão 1). A decisão anterior fica em `review.earlier` e no `decision_summary`. A ação
`approve`/`reject`/`edit` por nome continua aceita (avaliação e smoke do Agent Server não mudaram).

**Interface.**
- O modo é escolhido por conversa, no cabeçalho.
- A revisão pendente aparece em qualquer modo, e o campo de pergunta fica desabilitado até a decisão.
- O progresso mostra a etapa atual em português e fica guardado na resposta, inclusive o trecho anterior à pausa.
- O resultado mostra uma linha com situação, rota, decisão humana e tempo.
- O aviso de aprovação humana aparece destacado, fora do corpo da resposta.
- A decisão vira mensagem na conversa.
- Os exemplos são clicáveis; os do modo multiagente abrem a conversa nesse modo.
- Editar o texto à mão ficou num expander, como ação secundária.

## 3. Verificação

- `make test ARGS="-q tests/unit"`: **712 aprovados**, 1 desmarcado. Entre eles estão os 7 casos novos de
  [test_hitl_question_options.py](../../tests/unit/test_hitl_question_options.py): pergunta por tipo, decisão por
  opção, nova pesquisa nas rotas delegada e direta, limite por turno, injeção e opção inválida. Também entraram 1 caso
  de API (`option_id`, 422/409, auditoria) e 3 casos do cliente do Agent Server.
- Interface: dois cenários com `streamlit.testing.v1.AppTest` e backend falso, rodados na imagem `ui`.
  - Painel de decisão: opção recomendada pré-selecionada, campo de pergunta desabilitado, instrução livre enviada como
    `option_id=instruction`, decisão registrada no chat, aviso de aprovação destacado e linha de resultado.
  - Tela inicial: o exemplo multiagente cria a conversa no modo multiagente e o registro "Como os agentes trabalharam"
    fica na resposta.
- **Não verificado:** um turno real com o Ollama e o Agent Server (stack parada). A opção "pesquisar de novo" contra o
  modelo real ainda precisa de um teste ponta a ponta.

## 4. O que continua aberto

- Ao reabrir uma conversa, a interface volta só com o texto das mensagens: o relatório, a verificação e o registro dos
  agentes ficam só na sessão do navegador. O histórico da API não devolve esses metadados.
- Continua aberto o defeito de 2026-12-17 "rascunho HITL visível ao solicitante"
  ([code-review-2026-12-17.md](../../docs/projeto-2-langgraph/code-review-2026-12-17.md)). Na interface, quem pergunta
  também decide; separar os dois papéis segue pendente.
