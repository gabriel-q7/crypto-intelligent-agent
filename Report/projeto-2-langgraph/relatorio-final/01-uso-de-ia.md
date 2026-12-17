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
