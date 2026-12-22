# Bot do WhatsApp

O bot responde às dúvidas de clientes e leads no WhatsApp e passa a conversa para a equipe quando precisa. A equipe lê,
assume e responde em **/admin › Atendimento › WhatsApp**, no computador ou no navegador do celular.

Código em `backend/apps/whatsapp/`. Substitui a integração da LP antiga (`docs/whatsapp.md`), que deve ficar com
`WHATSAPP_ENABLED=false`.

## Regras

- A PetVila só inicia conversa com quem marcou o aceite de WhatsApp: uma mensagem de boas-vindas por número, com o
  template aprovado pela Meta. Não há envio em massa.
- Texto livre só nas 24 horas depois da última mensagem do cliente (regra da Meta).
- Quando alguém da equipe assume ou responde, o bot para naquela conversa até ela ser devolvida a ele.
- Quem escreve "sair", "parar" ou pede para não receber mais mensagens perde o aceite de WhatsApp no CRM.
- O bot só usa informação pública (boxes, preços, vagas, formas de pagamento) e o texto de "Informações para o bot".
  Ele não consulta pedidos nem dados de clientes: esses assuntos vão para a equipe.
- Áudio, foto e arquivo não são abertos: o bot pede para a pessoa escrever.
- Se a IA falhar, a conversa vai para a equipe, com aviso por e-mail ao Atendimento.

## O que liga o quê

| Chave | Onde | Efeito |
| --- | --- | --- |
| `WHATSAPP_BOT_ENABLED` | `.env` da VPS | Libera qualquer envio. Desligado, as mensagens recebidas só ficam guardadas |
| O bot responde sozinho | /admin › WhatsApp › Configurar | Respostas automáticas |
| Mandar boas-vindas | /admin › WhatsApp › Configurar | Template a cada cadastro novo do site com aceite |

As três começam desligadas. Boas-vindas a quem já estava no CRM são enviadas uma a uma, na ficha do contato.

## Configurar a Meta

1. **Empresa:** [business.facebook.com/settings](https://business.facebook.com/settings) › Central de Segurança ›
   verificação da empresa, com os dados do CNPJ.
2. **Número:** apagar a conta do WhatsApp desse número no celular (Configurações › Conta › Apagar conta). Depois, em
   [developers.facebook.com/apps](https://developers.facebook.com/apps) › app da PetVila › WhatsApp › Configuração da
   API, adicionar o número e confirmar o código por SMS ou ligação.
3. **Pagamento:** cadastrar a forma de pagamento na conta do WhatsApp Business.
4. **Token:** nas configurações da empresa › Usuários do sistema, criar um usuário, dar acesso ao app e à conta do
   WhatsApp e gerar um token sem validade com `whatsapp_business_messaging` e `whatsapp_business_management`.
5. **Webhook:** no app › WhatsApp › Configuração, URL `https://store.petvilaclub.com.br/api/v1/whatsapp/webhook/`
   (com a barra no fim), o mesmo valor de `WHATSAPP_VERIFY_TOKEN`, e assinar o campo `messages`.
6. **Template:** no Gerenciador do WhatsApp › Modelos de mensagem, criar as boas-vindas em português (BR), com uma
   variável para o primeiro nome.

Os nomes das telas mudam com frequência; confira no painel.

## Variáveis no `.env` da VPS

`WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID` (ID do número, não o número), `WHATSAPP_BUSINESS_ACCOUNT_ID`,
`WHATSAPP_API_VERSION` (como aparece no painel, `vNN.N`), `WHATSAPP_VERIFY_TOKEN`, `WHATSAPP_APP_SECRET`, `WHATSAPP_WELCOME_TEMPLATE_NAME` e
`ANTHROPIC_API_KEY`. Se o template usar variável com nome, preencher `WHATSAPP_WELCOME_TEMPLATE_PARAM_NAME`.
O modelo da IA pode ser trocado em `WHATSAPP_BOT_MODEL`.

## Ativar o número (uma vez)

Com as variáveis preenchidas e o backend recriado, na VPS:

```
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec backend python manage.py whatsapp_setup
```

O comando pede um PIN de 6 dígitos (escolhido por vocês; guardem, a Meta pede de novo se o número mudar de lugar), ativa
o número na API e liga os avisos ao app. A Meta limita as tentativas de ativação, então não repita em sequência.

## Texto proposto para as boas-vindas

> Oi, {{1}}! Aqui é a PetVila Club. 🐾
>
> Você se cadastrou no nosso site e aceitou receber novidades por aqui. Se tiver alguma dúvida sobre o Club ou a loja,
> é só responder esta mensagem.
>
> Para não receber mais, responda SAIR.
