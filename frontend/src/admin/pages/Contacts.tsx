import { useEffect, useState } from 'react';
import { adminApi, useAdminApi } from '../api';
import { Badge, Btn, Card, ErrorBox, Loading, PageHeader, useAction } from '../ui';

interface Department { key: string; label: string; description: string; email: string; default: string; customized: boolean; public: boolean }
interface ReplyRow { kind: string; label: string; department: string; default: string; email: string }
interface ContactsData {
  departments: Department[]; reply_to: ReplyRow[]; sender: string; can_edit: boolean;
  updated_at: string | null; updated_by: string | null;
}

/** Configurações › E-mails de contato: endereço de cada departamento e quem recebe a resposta de cada aviso. */
export default function Contacts() {
  const { data, error, reload, setData } = useAdminApi<ContactsData>('/admin/contacts/');
  const [emails, setEmails] = useState<Record<string, string>>({});
  const [reply, setReply] = useState<Record<string, string>>({});
  const { busy, run } = useAction();

  useEffect(() => {
    if (!data) return;
    setEmails(Object.fromEntries(data.departments.map((d) => [d.key, d.email])));
    setReply(Object.fromEntries(data.reply_to.map((r) => [r.kind, r.department])));
  }, [data]);

  if (error) return <ErrorBox error={error} retry={reload} />;
  if (!data) return <Loading />;
  const edit = data.can_edit;
  const changed = data.departments.some((d) => (emails[d.key] ?? d.email).trim().toLowerCase() !== d.email)
    || data.reply_to.some((r) => (reply[r.kind] ?? r.department) !== r.department);
  const label = (key: string) => data.departments.find((d) => d.key === key)?.label || key;
  const save = () => run(async () => {
    setData(await adminApi.patch<ContactsData>('/contacts/', { emails, reply_to: reply }));
  }, 'E-mails de contato salvos');

  return (
    <div>
      <PageHeader title="E-mails de contato"
        subtitle="O endereço de cada departamento e para onde vai a resposta do cliente em cada aviso automático. A loja (Ajuda, rodapé, termos e privacidade) e os e-mails usam o que estiver aqui." />
      <div className="adm-callout adm-section">
        Os avisos saem de <strong>{data.sender}</strong> (domínio verificado no provedor de envio, não recebe resposta).
        Quando o cliente clica em Responder, a mensagem vai para o departamento escolhido abaixo.
        Use endereços <strong>@petvilaclub.com</strong>: o petvilaclub.com.br não tem caixa de entrada.
      </div>

      <Card title="Departamentos" subtitle="Deixe em branco para voltar ao endereço padrão." className="adm-section" flush>
        <div className="adm-table-wrap"><table className="adm-table">
          <thead><tr><th>Departamento</th><th>E-mail</th><th /></tr></thead>
          <tbody>{data.departments.map((d) => (
            <tr key={d.key}>
              <td className="adm-cell-title">{d.label}<div className="adm-cell-sub">{d.description}</div></td>
              <td>{edit
                ? <input type="email" value={emails[d.key] ?? ''} placeholder={d.default} aria-label={`E-mail de ${d.label}`}
                    onChange={(e) => setEmails({ ...emails, [d.key]: e.target.value })} style={{ minWidth: '16rem' }} />
                : <a href={`mailto:${d.email}`}>{d.email}</a>}</td>
              <td className="r">{d.public ? <Badge tone="info">aparece na loja</Badge> : <Badge>interno</Badge>}{' '}
                {d.customized && <Badge tone="warn">ajustado</Badge>}</td>
            </tr>))}</tbody>
        </table></div>
      </Card>

      <Card title="Respostas dos avisos automáticos" subtitle="Quem recebe quando o cliente responde cada e-mail. O mesmo endereço aparece no rodapé do aviso." className="adm-section" flush>
        <div className="adm-table-wrap"><table className="adm-table">
          <thead><tr><th>Aviso</th><th>Resposta vai para</th><th /></tr></thead>
          <tbody>{data.reply_to.map((r) => (
            <tr key={r.kind}>
              <td className="adm-cell-title">{r.label}</td>
              <td>{edit
                ? <select value={reply[r.kind] ?? r.department} onChange={(e) => setReply({ ...reply, [r.kind]: e.target.value })} aria-label={`Resposta de ${r.label}`}>
                    {data.departments.map((d) => <option key={d.key} value={d.key}>{d.label} · {emails[d.key] || d.default}</option>)}
                  </select>
                : <>{label(r.department)} · {r.email}</>}</td>
              <td className="r">{r.department !== r.default && <Badge tone="warn">padrão: {label(r.default)}</Badge>}</td>
            </tr>))}</tbody>
        </table></div>
      </Card>

      {edit && (
        <div className="adm-row adm-section">
          <Btn variant="primary" busy={busy} disabled={!changed} onClick={save}>Salvar</Btn>
          {data.updated_at && <span className="adm-muted">Última alteração {new Date(data.updated_at).toLocaleString('pt-BR')}{data.updated_by && ` por ${data.updated_by}`}</span>}
        </div>
      )}
    </div>
  );
}
