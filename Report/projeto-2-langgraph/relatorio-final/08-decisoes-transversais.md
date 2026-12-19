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
