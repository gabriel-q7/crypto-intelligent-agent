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
- **Injeção de prompt.** Num piloto separado com a ferramenta garak, o agente integrado do projeto 1 obedeceu a 3 de 6 injeções diretas e a 1 de 12 vindas de documento. Depois das guardas acrescentadas no commit `945a8b4`, obedeceu a 0 em ambos, mas os padrões não detectaram nenhuma de 6 paráfrases inéditas (quem resistiu foi o modelo). O supervisor multiagente não foi testado nesse piloto, e o nó `intake` dele não aplica `strip_injection`.
- **Ambiente local.** Sem teste de carga, backup, alta disponibilidade ou autenticação entre agentes.

## Trabalhos futuros

1. Tratar resposta vazia como falha e calcular variações e conversões por código.
2. Incorporar ao dataset as perguntas que falharam no tráfego e fazer a anotação humana.
3. Comparar ReAct e Reflexion com as mesmas perguntas, com repetições.
4. Testar o supervisor contra injeção de prompt.
5. Executar o Stage 5: roteador baseado nas capacidades dos agentes, consenso ponderado entre verificadores, watchdog com nova tentativa, especialistas menores e comparação com CrewAI.
