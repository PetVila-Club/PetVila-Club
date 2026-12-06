# Acesso dos agentes ao /admin da loja (chaves de API)

Decisão do Felipe (05/12/2026): os agentes do Paperclip acessam a API do painel (`/api/v1/admin/`) por **chave de API por agente**, não por login com senha nem pelo /painel/.

## Como funciona

- Só o administrador principal cria e revoga chaves, em **/admin → Equipe → Chaves de API dos agentes**.
- Cada chave tem uma conta de serviço própria (`<nome>@agentes.petvilaclub.com.br`), sem senha, que não aparece na lista da equipe e não entra no painel pelo navegador.
- Ao criar, escolhe-se os **papéis** (os mesmos da equipe: Gestor, Financeiro, Operação, Curadoria, Atendimento). A chave lê o que esses papéis leem.
- Por padrão a chave **só lê**. A opção **"Pode cadastrar produtos ocultos"** libera apenas:
  - criar produto (sempre nasce oculto, mesmo que o pedido diga o contrário);
  - editar produto, SKU e fotos **enquanto o produto estiver oculto**.
- Uma chave nunca: publica produto, apaga, mexe em estoque, altera produto/SKU visível (inclusive preço), cria cupom ou campanha, mexe em pedidos, pagamentos, estornos, e-mails, equipe, configurações ou nas próprias chaves.
- A chave não vale na loja (só em `/api/v1/admin/`). Revogar é imediato.
- Guardamos só o hash. O valor aparece uma vez, na criação. Toda alteração fica no log de auditoria em nome da conta do agente; o último uso aparece na tela.

Uso: `Authorization: Api-Key pvk_<id>_<segredo>` em `https://store.petvilaclub.com.br/api/v1/admin/...`.

## Sugestão de chaves por agente

| Agente | Papéis | Escrita |
|---|---|---|
| COO | Operação | Produtos ocultos |
| CFO | Financeiro | Só leitura |
| CMO | Atendimento (campanhas e cupons, só leitura) | Só leitura |
| CCO | Curadoria | Só leitura |
| Market Intelligence | nenhuma por enquanto | — |

Atenção: os papéis Operação e Atendimento leem dados de clientes (nome, e-mail, endereço) em pedidos e assinaturas. Dê esses papéis só a agentes que precisam disso.

## No Paperclip

A chave vai como **segredo** na variável `PETVILA_ADMIN_API_KEY` do agente, cadastrada pelo Felipe (o Claude não digita credenciais). Nunca em AGENTS.md, tarefa, comentário ou documento.

Código: `backend/apps/backoffice/agent_auth.py` (autenticação e regras), `backend/apps/backoffice/api_keys.py` (criar/revogar), testes em `backend/tests/test_agent_api_keys.py`.
