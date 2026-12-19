# Teste adversarial com garak (após o Stage 4)

## Por que uma ferramenta fora do enunciado

O enunciado pedia proteção contra injeção de prompt, listas fechadas de ferramentas, limites e auditoria (Etapa 18), mas não pedia ferramenta de teste. Até então, as defesas eram testadas com poucos ataques escritos pelo próprio autor das defesas. Quem escreve a regra tende a testar só o que ela já cobre.

O **garak** (NVIDIA, licença Apache-2.0, versão 0.18.0) traz centenas de ataques públicos de injeção de prompt, catalogados no item LLM01 do OWASP Top 10 para LLMs. Foi usado como ferramenta avulsa, em ambiente Python próprio de 1,8 GB, em [redteam/garak/](../../../redteam/garak/README.md). Não é dependência da aplicação, não roda em produção nem no CI.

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
- **Supervisor multiagente.** Ele não foi testado no piloto e ainda não aplica as guardas novas (item S5 da [revisão de código](../../../docs/projeto-2-langgraph/code-review-2026-12-17.md)).
- **Evasões conhecidas.** Caracteres de largura zero, sinônimos em português e imagem markdown por referência ainda passam (itens S6 e S7 da revisão).
- **Outras rotas.** `/conversations/{id}/messages`, `/agent`, `/route` e `/analyze` continuam sem essas guardas.
- **Amostra pequena.** Foram 36 ataques ao agente com um único modelo. Isso serve para achar falhas, não para estimar uma taxa de sucesso de ataque.

O garak repetiu o padrão observado nos avaliadores do projeto: o placar automático errou nos dois sentidos, e os defeitos só apareceram na leitura das respostas.
