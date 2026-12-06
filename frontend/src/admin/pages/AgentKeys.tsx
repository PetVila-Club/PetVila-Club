import { useState } from 'react';
import { adminApi, type AgentApiKey, type RoleInfo, useAdminApi } from '../api';
import { Badge, Btn, Card, Drawer, EmptyState, ErrorBox, Field, Loading, useAction } from '../ui';

type Draft = { name: string; roles: string[]; can_write_catalog: boolean };

const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString('pt-BR', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }) : 'Nunca');

/** Chaves de API dos agentes de IA (Paperclip). Só o administrador principal vê esta seção. */
export default function AgentKeys() {
  const { data, error, reload } = useAdminApi<{ keys: AgentApiKey[]; roles: RoleInfo[] }>('/admin/api-keys/');
  const [draft, setDraft] = useState<Draft | null>(null);
  const [created, setCreated] = useState<{ name: string; key: string } | null>(null);
  const { busy, run } = useAction();
  const roleLabel = (code: string) => data?.roles.find((r) => r.code === code)?.label ?? code;

  const save = () => draft && run(async () => {
    const r = await adminApi.post<{ key: AgentApiKey; api_key: string }>('/api-keys/', draft);
    setCreated({ name: r.key.name, key: r.api_key });
    setDraft(null);
    reload();
  }, 'Chave criada');

  const revoke = (k: AgentApiKey) => run(async () => {
    await adminApi.post(`/api-keys/${k.id}/revoke/`);
    reload();
  }, 'Chave revogada');

  const toggleRole = (code: string) => draft && setDraft({
    ...draft, roles: draft.roles.includes(code) ? draft.roles.filter((r) => r !== code) : [...draft.roles, code],
  });

  return (
    <>
      <Card className="adm-section" flush title="Chaves de API dos agentes"
        subtitle="Acesso dos agentes de IA (Paperclip) à API deste painel. A chave lê o que os papéis permitem. Escrita só se marcada, e apenas para cadastrar produtos ocultos: publicar continua com a equipe."
        actions={<Btn variant="primary" onClick={() => setDraft({ name: '', roles: [], can_write_catalog: false })}>Nova chave</Btn>}>
        {created && (
          <div className="adm-callout adm-team-created" role="status">
            <p><strong>Chave de {created.name} criada.</strong> Copie agora: ela não aparece de novo. Grave como segredo no Paperclip
              (variável <code>PETVILA_ADMIN_API_KEY</code> do agente). Não cole em tarefas, comentários ou documentos.</p>
            <div className="adm-row adm-team-pass">
              <code>{created.key}</code>
              <Btn size="sm" onClick={() => navigator.clipboard?.writeText(created.key)}>Copiar chave</Btn>
              <Btn size="sm" variant="ghost" onClick={() => setCreated(null)}>Fechar</Btn>
            </div>
          </div>
        )}
        {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : data.keys.length === 0 ? <EmptyState title="Nenhuma chave criada" /> : (
          <div className="adm-table-wrap">
            <table className="adm-table">
              <thead><tr><th>Agente</th><th>Papéis</th><th>Escrita</th><th>Último uso</th><th>Situação</th><th /></tr></thead>
              <tbody>
                {data.keys.map((k) => (
                  <tr key={k.id}>
                    <td><div className="adm-cell-title">{k.name}</div><div className="adm-cell-sub"><code>{k.key_hint}</code></div></td>
                    <td><div className="adm-row adm-team-roles">{k.roles.map((r) => <Badge key={r}>{roleLabel(r)}</Badge>)}</div></td>
                    <td>{k.can_write_catalog ? <Badge tone="warn">Produtos ocultos</Badge> : <span className="adm-muted">Só leitura</span>}</td>
                    <td>{when(k.last_used_at)}</td>
                    <td>{k.is_active ? <Badge tone="ok">Ativa</Badge> : <Badge>Revogada</Badge>}</td>
                    <td>{k.is_active && <Btn size="sm" variant="ghost" busy={busy} onClick={() => revoke(k)}>Revogar</Btn>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Drawer open={!!draft} title="Nova chave de agente" onClose={() => setDraft(null)}
        footer={<>
          <span className="adm-spacer" />
          <Btn onClick={() => setDraft(null)}>Cancelar</Btn>
          <Btn variant="primary" busy={busy} onClick={save}>Criar chave</Btn>
        </>}>
        {draft && (
          <div className="adm-form">
            <Field label="Agente" wide hint="Nome do agente no Paperclip, por exemplo COO ou CFO. Uma chave por agente.">
              <input value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} />
            </Field>
            <fieldset className="adm-field--wide adm-team-rolebox">
              <legend className="adm-field__label">Papéis (o que a chave pode ler)</legend>
              {data?.roles.map((r) => (
                <label key={r.code} className="adm-check adm-team-role">
                  <input type="checkbox" checked={draft.roles.includes(r.code)} onChange={() => toggleRole(r.code)} />
                  <span><strong>{r.label}</strong><small>{r.description}</small></span>
                </label>
              ))}
            </fieldset>
            <label className="adm-check adm-field--wide">
              <input type="checkbox" checked={draft.can_write_catalog} onChange={(e) => setDraft({ ...draft, can_write_catalog: e.target.checked })} />
              Pode cadastrar produtos ocultos (criar e editar produto, SKU e fotos enquanto o produto estiver oculto; exige papel Curadoria, Operação ou Gestor)
            </label>
          </div>
        )}
      </Drawer>
    </>
  );
}
