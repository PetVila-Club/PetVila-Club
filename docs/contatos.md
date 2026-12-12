# E-mails de contato por departamento

Desde 12/12/2026 a PetVila usa uma caixa por departamento, todas em **@petvilaclub.com** (sem `.br`; é o domínio com
e-mail Microsoft 365). O `petvilaclub.com.br` não recebe e-mail: lá fica só o remetente dos avisos automáticos,
`nao-responda@petvilaclub.com.br`, verificado no Resend. Nada de DNS mudou.

| Endereço | Departamento | Responsabilidade | Aparece na loja |
|---|---|---|---|
| contato@ | Institucional | Contatos gerais e assuntos sem departamento definido | sim |
| felipe@ | Diretoria | Comunicação executiva, decisões estratégicas, relacionamento institucional | não |
| financeiro@ | Financeiro | Pagamentos, cobranças, contabilidade, notas fiscais, certificados digitais | sim |
| comercial@ | Comercial | Vendas, oportunidades B2B, negociações com clientes | sim |
| compras@ | Compras | Fornecedores, fabricantes, cotações, aquisição de produtos | não |
| atendimento@ | Atendimento | Produtos, assinaturas, pedidos, entregas, trocas e cancelamentos | sim |
| suporte@ | Suporte | Acesso, erros no checkout, problemas na conta, uso da plataforma | sim |
| parcerias@ | Parcerias | Influenciadores, embaixadores, colaborações | sim |
| marketing@ | Marketing | Campanhas, publicidade, conteúdo, agências | sim |
| operacoes@ | Operações | Estoque, curadoria, montagem dos boxes, logística, transportadoras | não |
| tecnologia@ | Tecnologia | Infraestrutura, desenvolvimento, integrações, APIs | não |

## Onde mudar

**/admin → Configurações → E-mails de contato** (só gestor edita). Lá ficam:

- o endereço de cada departamento (em branco = volta ao padrão; `@petvilaclub.com.br` é recusado);
- para onde vai a resposta de cada aviso automático.

A loja lê os canais públicos em `GET /api/v1/store/contacts/` (Ajuda, rodapé, Termos, Privacidade). O código fica em
`backend/apps/core/contacts.py` (padrões) e `ContactDirectory` (só o que foi ajustado no /admin).

## Resposta de cada aviso (padrão)

| Aviso | Resposta vai para |
|---|---|
| Confirmação de e-mail, Conta criada no checkout, Recuperação de senha | suporte@ |
| Boas-vindas, Pedido confirmado, Pedido cancelado, Assinatura ativada, Pedido enviado, Assinatura cancelada | atendimento@ |
| Mensalidade confirmada, Cobrança não aprovada | financeiro@ |
| Testes enviados pelo /admin sem aviso definido | atendimento@ |

O mesmo endereço aparece no rodapé do e-mail ("Dúvidas? Responda este e-mail ou escreva para …").

## Fora do /admin

- **LP (petvilaclub.com.br, Astro)**: `src/config/site.ts`. Rodapé com contato@ e parcerias@; pedidos de exclusão e
  privacidade dos cadastros vão para atendimento@.
- **Melhor Envio**: o e-mail técnico enviado na identificação das chamadas passou a ser tecnologia@ (padrão de
  `MELHOR_ENVIO_CONTACT_EMAIL`; se o `.env` da VPS tiver outro valor, ele vale).
