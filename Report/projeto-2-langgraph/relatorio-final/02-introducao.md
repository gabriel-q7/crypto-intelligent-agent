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
