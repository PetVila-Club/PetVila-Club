# Acesso dos agentes ao /admin da loja (chaves de API com aprovação)

Decisões do Felipe (05/12/2026): os agentes do Paperclip acessam a API do painel (`/api/v1/admin/`) por **chave de API por agente** (não por senha nem pelo /painel/), e **toda edição feita por chave depende da aprovação dele numa fila no /admin**.

## Como funciona

- Só o administrador principal cria e revoga chaves, em **/admin → Equipe → Chaves de API dos agentes**.
- Cada chave tem uma conta de serviço própria (`<nome>@agentes.petvilaclub.com.br`), sem senha, que não aparece na lista da equipe e não entra no painel pelo navegador.
- Ao criar, escolhe-se os **papéis** (os mesmos da equipe: Gestor, Financeiro, Operação, Curadoria, Atendimento). A chave lê o que esses papéis leem.
- **Leitura** é direta. **Escrita** (POST, PUT, PATCH, DELETE) nunca chega à loja direto: vira um **pedido de alteração** pendente e a API responde `202` com o número do pedido. Só chaves com "Pode propor alterações" conseguem pedir.
- Os pedidos ficam em **/admin → Aprovações dos agentes**. Aprovar executa a chamada na hora, em nome da conta do agente e com os papéis dele (se o papel não permite, o pedido fica como "falhou"). Recusar não muda nada. Cada decisão fica registrada no pedido e no log de auditoria.
- O agente pode acompanhar os próprios pedidos em `GET /api/v1/admin/change-requests/` e enviar o motivo no cabeçalho `X-Change-Reason`.
- Uma chave nunca acessa: login, equipe, chaves de API; e nunca pede alteração nas aprovações.
- A chave não vale na loja. Revogar é imediato e recusa os pedidos pendentes dela.
- Guardamos só o hash. O valor aparece uma vez, na criação.

Uso: `Authorization: Api-Key pvk_<id>_<segredo>` em `https://store.petvilaclub.com.br/api/v1/admin/...`.

## Sugestão de chaves por agente

| Agente | Papéis | Propor alterações |
|---|---|---|
| COO | Operação | sim (produtos, estoque, expedição) |
| CFO | Financeiro | sim (custos e cenários) |
| CMO | Atendimento (campanhas e cupons) | sim |
| CCO | Curadoria | sim (cadastro de produtos) |
| Market Intelligence | nenhuma por enquanto | — |

Atenção: Operação e Atendimento leem dados de clientes (nome, e-mail, endereço) em pedidos e assinaturas. Dê esses papéis só a quem precisa.

## No Paperclip

A chave vai como **segredo** na variável `PETVILA_ADMIN_API_KEY` do agente, cadastrada pelo Felipe (o Claude não digita credenciais). Nunca em AGENTS.md, tarefa, comentário ou documento.

Código: `backend/apps/backoffice/agent_auth.py` (autenticação e captura das escritas), `backend/apps/backoffice/api_keys.py` (chaves e aprovações), testes em `backend/tests/test_agent_api_keys.py`; telas `frontend/src/admin/pages/AgentKeys.tsx` e `AgentApprovals.tsx`.
