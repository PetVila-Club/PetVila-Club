import { useState } from 'react';
import { adminApi, useAdminApi } from '../api';
import { Btn, Drawer, ErrorBox, Field, Loading, useAction, useAdmin } from '../ui';

interface CleanupPreview {
  title: string;
  groups: { key: string; label: string; count: number; examples: string[] }[];
  blockers: string[]; notes: string[]; confirm_word: string; asaas_env: string; can_delete: boolean; can_archive: boolean;
}

/** Excluir de vez um pedido ou kit de teste (só gestor), com prévia do que sai junto e confirmação digitada. */
export function DeleteTestDrawer({ kind, id, onClose, onDone }: {
  kind: 'orders' | 'kits'; id: number; onClose: () => void; onDone: () => void;
}) {
  const { toast } = useAdmin();
  const { data, error, reload } = useAdminApi<CleanupPreview>(`/admin/${kind}/${id}/delete-preview/`);
  const { busy, run } = useAction();
  const [word, setWord] = useState('');
  const typed = !!data && word.trim().toUpperCase() === data.confirm_word;
  const what = kind === 'orders' ? 'pedido' : 'kit';
  const remove = () => run(async () => {
    const r = await adminApi.post<{ message: string }>(`/${kind}/${id}/delete/`, { confirm: word });
    toast(r.message); onDone();
  });
  return (
    <Drawer open wide title={`Excluir ${what} de teste`} onClose={onClose}
      footer={<>
        <span className="adm-spacer" />
        <Btn onClick={onClose}>Cancelar</Btn>
        {data?.can_delete && <Btn variant="danger" busy={busy} disabled={!typed} onClick={remove}>Excluir de vez</Btn>}
      </>}>
      {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : <>
        <div className="adm-callout adm-callout--warn">
          Apaga <strong>{data.title}</strong> e tudo o que só existe por causa dele (cobranças, créditos, envios e notas).
          Cobranças em aberto saem do Asaas, etiqueta do Melhor Envio não postada é cancelada e o estoque reservado volta
          a ficar disponível. Cliente, cães, assinatura e produtos ficam. Uma cópia fica guardada e a ação vai para a
          auditoria. Use só para dados de teste; para tirar do board algo real, use “Tirar do board”.
        </div>
        {data.blockers.map((b) => <div key={b} className="adm-callout adm-callout--danger adm-section">{b}</div>)}
        {data.notes.map((n) => <p key={n} className="adm-muted">{n}</p>)}
        <div className="adm-section">
          <h3 style={{ margin: '0 0 0.5rem' }}>O que vai ser apagado</h3>
          <table className="adm-table"><tbody>
            {data.groups.map((g) => (
              <tr key={g.key}>
                <td>{g.label}{g.examples.length > 0 && <div className="adm-cell-sub">{g.examples.join(' · ')}{g.count > g.examples.length ? ' …' : ''}</div>}</td>
                <td className="r"><strong>{g.count}</strong></td>
              </tr>
            ))}
          </tbody></table>
        </div>
        {data.can_delete && (
          <div className="adm-section">
            <Field label={`Para confirmar, digite ${data.confirm_word}`} wide>
              <input value={word} onChange={(e) => setWord(e.target.value)} placeholder={data.confirm_word} autoComplete="off" />
            </Field>
          </div>
        )}
      </>}
    </Drawer>
  );
}
