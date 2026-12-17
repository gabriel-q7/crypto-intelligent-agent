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
