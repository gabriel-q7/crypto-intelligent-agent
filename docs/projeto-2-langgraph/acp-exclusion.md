# ACP: decisão de não implementar (Stage 3)

## Decisão

O **Agent Commerce Protocol (ACP)** não é implementado neste projeto. Nenhum código, dependência, rota ou
configuração de ACP foi adicionado no Stage 3. A decisão faz parte do enunciado do Stage 3 e não é reavaliada aqui.

## Justificativa

- **Não há comércio entre agentes.** O Supervisor, o Research Agent e a verificação são agentes internos do mesmo
  sistema, operados pela mesma equipe. Nenhum deles compra, vende, contrata ou cobra serviços de outro agente.
- **Não há pagamentos, escrow nem liquidação.** O sistema produz análises informativas sobre criptoativos com dados
  públicos e somente leitura. Ele não tem carteiras, chaves privadas nem capacidade de assinar ou enviar transações
  (ver [security-governance.md](security-governance.md)). Um protocolo voltado a negociação e pagamento entre agentes
  não teria fluxo para suportar.
- **Interoperabilidade já coberta pelo A2A.** A necessidade real do Stage 3, delegar tarefas entre agentes com
  identidade, ciclo de vida e artefatos estruturados, é atendida pelo A2A
  ([a2a-interoperability.md](a2a-interoperability.md)).
- **Superfície de risco menor.** Adicionar um protocolo de comércio introduziria fluxos financeiros que contrariam a
  política de menor privilégio do projeto.

## Consequência

Pedidos de transação, transferência ou uso de carteira continuam recusados pela política de escopo
(`check_request_scope`) antes de qualquer chamada ao modelo, com registro `policy_refusal` na auditoria.
