import { useState } from 'react';
import { adminApi, type RoleInfo, type TeamMember, useAdminApi } from '../api';
import AgentKeys from './AgentKeys';
import { Badge, Btn, Card, Drawer, EmptyState, ErrorBox, Field, Loading, PageHeader, useAction, useAdmin } from '../ui';

type Draft = { id?: number; full_name: string; email: string; roles: string[]; is_active: boolean; is_principal?: boolean };
type Created = { name: string; email: string; password: string | null; existing: boolean };

const when = (iso: string | null) => (iso ? new Date(iso).toLocaleDateString('pt-BR', { day: '2-digit', month: 'short', year: 'numeric' }) : 'Nunca');

export default function Team() {
  const { me } = useAdmin();
  const { data, error, reload } = useAdminApi<{ members: TeamMember[]; roles: RoleInfo[] }>('/admin/team/');
  const [draft, setDraft] = useState<Draft | null>(null);
  const [created, setCreated] = useState<Created | null>(null);
  const { busy, run } = useAction();
  const roleLabel = (code: string) => data?.roles.find((r) => r.code === code)?.label ?? code;

  if (!me.can.team_manage) {
    return <EmptyState title="Só o administrador principal gerencia a equipe" />;
  }

  const save = () => draft && run(async () => {
    if (draft.id) {
      await adminApi.patch(`/team/${draft.id}/`, { full_name: draft.full_name, email: draft.email, roles: draft.roles, is_active: draft.is_active });
    } else {
      const r = await adminApi.post<{ member: TeamMember; temp_password: string | null; existing_account: boolean }>('/team/',
        { full_name: draft.full_name, email: draft.email, roles: draft.roles });
      setCreated({ name: r.member.full_name, email: r.member.email, password: r.temp_password, existing: r.existing_account });
    }
    setDraft(null);
    reload();
  }, draft.id ? 'Acesso atualizado' : 'Pessoa adicionada à equipe');

  const resetPassword = (m: TeamMember) => run(async () => {
    const r = await adminApi.post<{ temp_password: string }>(`/team/${m.id}/reset-password/`);
    setCreated({ name: m.full_name, email: m.email, password: r.temp_password, existing: false });
    setDraft(null);
  }, 'Nova senha gerada');

  const toggleRole = (code: string) => draft && setDraft({
    ...draft, roles: draft.roles.includes(code) ? draft.roles.filter((r) => r !== code) : [...draft.roles, code],
  });

  return (
    <div>
      <PageHeader title="Equipe e acessos"
        subtitle="Quem entra no painel e o que cada pessoa pode fazer. Só o administrador principal (conta do domínio PetVila) cadastra e altera acessos."
        actions={<Btn variant="primary" onClick={() => setDraft({ full_name: '', email: '', roles: [], is_active: true })}>Adicionar pessoa</Btn>} />

      {created && (
        <div className="adm-callout adm-section adm-team-created" role="status">
          {created.password ? (
            <>
              <p><strong>Acesso de {created.name} pronto.</strong> Envie para a pessoa o endereço <code>store.petvilaclub.com.br/admin</code>,
                o e-mail <code>{created.email}</code> e a senha provisória abaixo. Ela só aparece agora.</p>
              <div className="adm-row adm-team-pass">
                <code>{created.password}</code>
                <Btn size="sm" onClick={() => navigator.clipboard?.writeText(created.password || '')}>Copiar senha</Btn>
                <Btn size="sm" variant="ghost" onClick={() => setCreated(null)}>Fechar</Btn>
              </div>
            </>
          ) : (
            <>
              <p><strong>{created.name} já tinha conta com esse e-mail</strong> e agora também acessa o painel, com a mesma senha que já usa.</p>
              <div className="adm-row adm-team-pass"><Btn size="sm" variant="ghost" onClick={() => setCreated(null)}>Fechar</Btn></div>
            </>
          )}
        </div>
      )}

      <Card className="adm-section" flush>
        {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : data.members.length === 0 ? <EmptyState title="Ninguém na equipe ainda" /> : (
          <div className="adm-table-wrap">
            <table className="adm-table">
              <thead><tr><th>Pessoa</th><th>Papéis</th><th>Último acesso</th><th>Situação</th></tr></thead>
              <tbody>
                {data.members.map((m) => (
                  <tr key={m.id} className={m.is_principal && m.id !== me.id ? '' : 'is-click'}
                    onClick={() => (!m.is_principal || m.id === me.id) && setDraft({ id: m.id, full_name: m.full_name, email: m.email, roles: m.roles, is_active: m.is_active, is_principal: m.is_principal })}>
                    <td><div className="adm-cell-title">{m.full_name || m.email}{m.id === me.id && <span className="adm-muted"> · você</span>}</div><div className="adm-cell-sub">{m.email}</div></td>
                    <td><div className="adm-row adm-team-roles">
                      {m.is_principal && <Badge tone="info">Administrador principal</Badge>}
                      {m.roles.map((r) => <Badge key={r}>{roleLabel(r)}</Badge>)}
                      {!m.is_principal && m.roles.length === 0 && <span className="adm-muted">Sem papel</span>}
                    </div></td>
                    <td>{when(m.last_login)}</td>
                    <td>{m.is_active ? <Badge tone="ok">Ativo</Badge> : <Badge>Desativado</Badge>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <AgentKeys />

      <Drawer open={!!draft} title={draft?.id ? draft.full_name || draft.email : 'Adicionar pessoa à equipe'} onClose={() => setDraft(null)}
        footer={<>
          {draft?.id && <Btn variant="ghost" busy={busy} onClick={() => data && resetPassword(data.members.find((m) => m.id === draft.id)!)}>Gerar nova senha</Btn>}
          <span className="adm-spacer" />
          <Btn onClick={() => setDraft(null)}>Cancelar</Btn>
          <Btn variant="primary" busy={busy} onClick={save}>{draft?.id ? 'Salvar' : 'Adicionar e gerar senha'}</Btn>
        </>}>
        {draft && (
          <div className="adm-form">
            <Field label="Nome" wide><input value={draft.full_name} onChange={(e) => setDraft({ ...draft, full_name: e.target.value })} /></Field>
            <Field label="E-mail" wide hint={draft.id ? 'É o login no painel e para onde vão os testes de e-mail. Ao trocar, a pessoa entra com o e-mail novo e a mesma senha.' : 'De preferência o e-mail da PetVila. É o login no painel.'}>
              <input type="email" value={draft.email} onChange={(e) => setDraft({ ...draft, email: e.target.value })} />
            </Field>
            {draft.is_principal ? (
              <p className="adm-note adm-field--wide">Você é o administrador principal: tem acesso a tudo, inclusive a esta tela.</p>
            ) : (
              <fieldset className="adm-field--wide adm-team-rolebox">
                <legend className="adm-field__label">Papéis (o que a pessoa vê e pode fazer)</legend>
                {data?.roles.map((r) => (
                  <label key={r.code} className="adm-check adm-team-role">
                    <input type="checkbox" checked={draft.roles.includes(r.code)} onChange={() => toggleRole(r.code)} />
                    <span><strong>{r.label}</strong><small>{r.description}</small></span>
                  </label>
                ))}
              </fieldset>
            )}
            {draft.id && !draft.is_principal && (
              <label className="adm-check adm-field--wide">
                <input type="checkbox" checked={draft.is_active} onChange={(e) => setDraft({ ...draft, is_active: e.target.checked })} />
                Acesso ativo (desmarque para bloquear a entrada no painel sem apagar o histórico)
              </label>
            )}
          </div>
        )}
      </Drawer>
    </div>
  );
}
