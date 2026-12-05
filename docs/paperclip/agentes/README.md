# Paperclip: estrutura de agentes da PetVila Club

Registro da implantação de 05/12/2026 em https://agents.petvilaclub.com.br (empresa PetVila Club, prefixo PET). Pedido do Felipe; executado pelo Claude pela API do Paperclip, com a sessão do fundador. Sem segredos neste arquivo.

## Organograma configurado

```
Founder & CEO (humano, Felipe)
└── Chief Of Staff (claude_local, Claude Sonnet 5.5) — preservado, sem alteração
    ├── CFO — Chief Financial Officer (codex_local, gpt-6.2-sol)
    ├── COO — Chief Operating Officer (codex_local, gpt-6.2-sol)
    ├── CMO — Chief Marketing Officer (claude_local, claude-sonnet-5-5)
    ├── CCO — Chief Commercial Officer (claude_local, claude-sonnet-5-5)
    └── Market Intelligence — Head of Market Intelligence (codex_local, gpt-6.2-sol)
```

A hierarquia usa o campo nativo `reportsTo` (todos apontam para o Chief Of Staff). O Founder não é um agente.

## Agentes

| Agente | ID | Link | Papel (role) | Adapter / runner | Modelo | Conexão de IA |
|---|---|---|---|---|---|---|
| CFO | `bc49c366-7cd1-49fc-ad93-0b391d387dee` | `/PET/agents/cfo` | cfo | codex_local / legacy (ACP) | gpt-6.2-sol | My OpenAI subscription |
| COO | `82786365-85b2-4adc-9809-a2e7232ea46c` | `/PET/agents/coo` | general | codex_local / legacy (ACP) | gpt-6.2-sol | My OpenAI subscription |
| CMO | `bccc5405-258f-4f63-bf7f-dcf60a3c29be` | `/PET/agents/cmo` | cmo | claude_local / legacy (ACP) | claude-sonnet-5-5 | My Claude subscription |
| CCO | `d9959282-b7a1-4255-a9ee-f15fcf34b89f` | `/PET/agents/cco` | general | claude_local / legacy (ACP) | claude-sonnet-5-5 | My Claude subscription |
| Market Intelligence | `0f95fa10-2560-4211-8531-7856ab27c1f7` | `/PET/agents/market-intelligence` | researcher | codex_local / legacy (ACP) | gpt-6.2-sol | My OpenAI subscription |
| Chief Of Staff (já existia) | `ac3713b9-5a96-4fac-afd7-e7020c13b290` | `/PET/agents/chief-of-staff` | general | claude_local | claude-sonnet-5-5 | My Claude subscription |

O Paperclip não tem papel nativo COO ou CCO; os dois ficaram como `general`, com o cargo no título.

### Modelos

- "GPT-6.2" existe em duas variantes no Codex instalado: `gpt-6.2-sol` e `gpt-6.2-astra`. Foi usada a `gpt-6.2-sol` (mesma família Sol do padrão do Paperclip, `gpt-6.1-sol`). O CLI Codex do servidor é 0.172.0, acima do mínimo 0.169.1 que o GPT-6.2 exige.
- "Claude Sonnet" = `claude-sonnet-5-5` (Claude Sonnet 5.5), o mesmo do Chief Of Staff.
- Os IDs foram lidos do catálogo do próprio servidor (`/api/companies/<id>/adapters/<tipo>/models`), não inventados. O histórico de cada execução confirma o modelo usado e a cobrança `subscription_included`.

### Parâmetros

| Parâmetro | Configuração | Observação |
|---|---|---|
| Thinking / esforço | vazio (padrão do modelo) | equivalente a "automático" |
| Max turns | 50 nos agentes Claude | o motor ACP ignora esse campo; ele só vale no motor CLI |
| Heartbeat | `enabled: false`, `wakeOnDemand: true` | só acordam quando recebem tarefa ou menção; nenhuma rotina criada |
| Navegação (Chrome) | desligada nos agentes Claude; `search: false` no Codex | |
| Fast mode (Codex) | desligado | |
| `canCreateAgents` / `canCreateSkills` | `false` / `false` | o Chief Of Staff mantém `true` |
| Orçamento mensal | 0 (sem teto definido) | uso vai pelas assinaturas |
| Ambiente | o mesmo do Chief Of Staff (`8f58d0e9-…`) | container `paperclip` na VPS |

**Modo de execução (aprovado pelo Felipe em 05/12/2026):** os CLIs rodam no modo padrão do Paperclip, sem o sandbox interno do próprio CLI (`dangerouslyBypassApprovalsAndSandbox: true` no Codex; o Claude ACP já usa `approve-all`, igual ao Chief Of Staff). Com o sandbox interno ligado, o Codex falha até no teste "hello" dentro do container. O isolamento real fica no container da VPS (seccomp e AppArmor), nas permissões do Paperclip e no controle de acesso por tarefa.

## Identidade individual

Cada agente tem o próprio `AGENTS.md` no bundle gerenciado do Paperclip:
`/paperclip/instances/default/companies/8e15a241-218d-4dc5-8da1-374d15d9f358/agents/<id do agente>/instructions/AGENTS.md`

A cópia versionada está nesta pasta: [cfo.md](cfo.md), [coo.md](coo.md), [cmo.md](cmo.md), [cco.md](cco.md), [market-intelligence.md](market-intelligence.md). Cada arquivo é a identidade do cargo mais as [diretrizes compartilhadas](_diretrizes-compartilhadas.md) (governança, base de conhecimento, comunicação, segurança, memória e eficiência). O conteúdo enviado ao Paperclip foi conferido por SHA-256 contra estes arquivos. Para mudar uma identidade, edite aqui e no Paperclip (aba Instructions do agente).

## Skills

Cada um dos cinco recebeu só:

- `paperclipai/paperclip/paperclip`: ler tarefas e documentos, comentar e concluir tarefas.
- `paperclipai/paperclip/para-memory-files`: memória individual.

Não foram dadas: `paperclip-create-agent`, `paperclip-board`, `agentmail`, `slack`, `complain`, `suggestion-box`, `first-task`, `paperclip-converting-plans-to-tasks`. Não existe skill nativa de finanças, marketing, compras ou pesquisa de mercado; isso fica como pendência.

## Acesso à base corporativa

| Tarefa | Visibilidade | Quem acessa |
|---|---|---|
| PET-1 (Base de Conhecimento) | aberta | todos |
| PET-2 (Financeiro) | privada | Founder, Chief Of Staff e **CFO** (concessão explícita) |
| PET-3 (Contratos e negociações) | privada | Founder, Chief Of Staff e **CCO** (concessão explícita) |

Concessões feitas com `POST /api/issues/<id>/access-grants` (registradas no log de auditoria). Para revogar: aba de compartilhamento da tarefa, ou `POST /api/issues/<id>/access-grants/<grantId>/revoke`.

Validação efetiva (testes individuais, leitura pela própria identidade de cada agente):

| Agente | PET-2 | PET-3 |
|---|---|---|
| CFO | permitido | negado |
| CCO | negado | permitido |
| COO, CMO, Market Intelligence | negado | negado |

## Testes

Tarefa de acompanhamento: **PET-5**. Validações individuais, rodadas uma de cada vez:

| Agente | Tarefa | Execução | Modelo registrado | Resultado |
|---|---|---|---|---|
| CMO | PET-6 | ok, 29 s | sonnet (anthropic, assinatura) | aprovado |
| CCO | PET-7 | ok, 21 s | sonnet (anthropic, assinatura) | aprovado |
| CFO | PET-8 | ok, 33 s | gpt-6.2-sol (openai, assinatura) | aprovado |
| COO | PET-9 | ok, 31 s | gpt-6.2-sol (openai, assinatura) | aprovado |
| Market Intelligence | PET-10 | ok, 30 s | gpt-6.2-sol (openai, assinatura) | aprovado |

Todos responderam identificação, missão, responsabilidades, superior, documentos, ações que exigem autorização e limites; leram um documento de PET-1 com a classificação; comentaram e encerraram a tarefa.

Falha encontrada e corrigida: com `dangerouslyBypassApprovalsAndSandbox: false`, os três agentes Codex ficaram pausados na verificação inicial (o "hello" do Codex falha com o sandbox interno no container). Corrigido para o padrão da plataforma após aprovação do Felipe.

### Exercício de colaboração

Tarefa **PET-11**, atribuída ao Chief Of Staff, com o cenário "viabilidade inicial de uma futura coleção PetVila Active". O Chief Of Staff criou uma subtarefa para cada área e consolidou:

| Subtarefa | Agente | Entrega |
|---|---|---|
| PET-12 | Market Intelligence | hipóteses de mercado e necessidades de pesquisa |
| PET-13 | CCO | critérios de avaliação de fornecedores |
| PET-14 | COO | requisitos operacionais |
| PET-15 | CFO | variáveis da análise financeira |
| PET-16 | CMO | direcionamentos preliminares de posicionamento |

Resultado: todas as execuções terminaram com sucesso, uma contribuição por área e uma consolidação, sem compras, contatos, publicações nem alteração da base. A PetVila Active segue como [Hipótese]. Riscos apontados: segurança animal e conformidade dos produtos, demanda não validada e capacidade operacional para itens volumosos. Decisões que o Chief Of Staff deixou para o fundador: avançar ou não além da pesquisa interna (ele recomenda só uma validação de baixo custo), a vocação do conceito (coleção própria, box temático ou extensão da Outdoor Collection) e o orçamento e a margem-alvo de um eventual piloto.

Observação: o Chief Of Staff criou as subtarefas como irmãs de PET-11 (filhas de PET-5), não como filhas de PET-11. Não afetou o fluxo.

## Pendências e próximos passos

1. **Skills especializadas:** não há skills nativas para finanças, marketing, compras ou pesquisa. Avaliar skills de fonte confiável, uma por vez, antes de instalar.
2. **Pesquisa na web:** o Market Intelligence está com `search: false`. Ligar só se o Felipe autorizar pesquisa externa.
3. **Rotinas e heartbeats:** nenhum agente novo tem heartbeat. Definir depois quais rotinas fazem sentido (por exemplo, relatório financeiro mensal do CFO) e ligar uma por vez.
4. **Objetivos e indicadores:** os indicadores estão nas identidades; falta definir metas numéricas por agente.
5. **Ativação operacional:** começar com tarefas reais pequenas delegadas pelo Chief Of Staff e acompanhar o consumo das assinaturas (a OpenAI já bateu limite antes, quando o Chief Of Staff usava Codex).
6. **Registro na base:** o Chief Of Staff deve atualizar PET-1 (`governanca-organizacao` e `registro-decisoes`), que ainda tratam a estrutura como [Proposto], e registrar a regra de acesso CFO→PET-2 e CCO→PET-3.
