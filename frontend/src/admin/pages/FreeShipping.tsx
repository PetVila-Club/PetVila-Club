import { useState } from 'react';
import { adminApi, useAdminApi } from '../api';
import { Badge, Btn, Card, Drawer, EmptyState, ErrorBox, Field, fmt, Loading, MoneyInput, useAction } from '../ui';

export interface FreeShippingRule {
  id: number; name: string; is_active: boolean; max_quote_cents: number | null; min_merchandise_cents: number | null;
  options: 'all' | 'cheapest'; audience: 'all' | 'members'; cep_start: string; cep_end: string;
  starts_on: string | null; ends_on: string | null; summary: string; in_effect: boolean;
  orders_30d: number; absorbed_30d_cents: number;
}

function RuleForm({ rule, onClose, onSaved }: { rule: Partial<FreeShippingRule>; onClose: () => void; onSaved: () => void }) {
  const { busy, run } = useAction();
  const [r, setR] = useState<Partial<FreeShippingRule>>({ is_active: true, options: 'all', audience: 'all', ...rule });
  const set = (patch: Partial<FreeShippingRule>) => setR({ ...r, ...patch });
  const save = () => run(async () => {
    const body = {
      name: r.name, is_active: r.is_active, max_quote_cents: r.max_quote_cents ?? null,
      min_merchandise_cents: r.min_merchandise_cents ?? null, options: r.options, audience: r.audience,
      cep_start: (r.cep_start || '').replace(/\D/g, ''), cep_end: (r.cep_end || '').replace(/\D/g, ''),
      starts_on: r.starts_on || null, ends_on: r.ends_on || null,
    };
    if (r.id) await adminApi.patch(`/free-shipping-rules/${r.id}/`, body); else await adminApi.post('/free-shipping-rules/', body);
    onSaved(); onClose();
  }, 'Regra de frete grátis salva');
  const remove = () => {
    if (!r.id || !window.confirm('Excluir esta regra? Para pausar, desmarque "Ativa" em vez de excluir.')) return;
    run(async () => { await adminApi.del(`/free-shipping-rules/${r.id}/`); onSaved(); onClose(); }, 'Regra excluída');
  };
  return (
    <Drawer open title={r.id ? `Frete grátis · ${r.name}` : 'Nova regra de frete grátis'} onClose={onClose}
      footer={<>{r.id && <Btn variant="danger" onClick={remove}>Excluir</Btn>}<span className="adm-spacer" /><Btn onClick={onClose}>Cancelar</Btn><Btn variant="primary" busy={busy} onClick={save}>Salvar</Btn></>}>
      <div className="adm-form">
        <Field label="Nome" wide><input value={r.name || ''} onChange={(e) => set({ name: e.target.value })} placeholder="Ex.: Frete até R$ 15 grátis" /></Field>
        <Field label="Frete cotado até" hint="A opção de frete sai grátis se custar até este valor. Vazio = qualquer valor.">
          <MoneyInput value={r.max_quote_cents ?? null} onChange={(c) => set({ max_quote_cents: c })} /></Field>
        <Field label="Pedido a partir de" hint="Valor dos produtos (já com preço de membro). Vazio = qualquer pedido.">
          <MoneyInput value={r.min_merchandise_cents ?? null} onChange={(c) => set({ min_merchandise_cents: c })} /></Field>
        <Field label="Vale para">
          <select value={r.options} onChange={(e) => set({ options: e.target.value as FreeShippingRule['options'] })}>
            <option value="all">Todas as opções de frete</option>
            <option value="cheapest">Só a opção mais barata</option>
          </select></Field>
        <Field label="Clientes">
          <select value={r.audience} onChange={(e) => set({ audience: e.target.value as FreeShippingRule['audience'] })}>
            <option value="all">Todos</option>
            <option value="members">Só membros do Club</option>
          </select></Field>
        <Field label="CEP inicial (opcional)"><input value={r.cep_start || ''} maxLength={9} onChange={(e) => set({ cep_start: e.target.value })} /></Field>
        <Field label="CEP final (opcional)"><input value={r.cep_end || ''} maxLength={9} onChange={(e) => set({ cep_end: e.target.value })} /></Field>
        <p className="adm-muted adm-field--wide">CEP vazio = todo o Brasil. Datas vazias = vale sempre.</p>
        <Field label="Válida a partir de (opcional)"><input type="date" value={r.starts_on || ''} onChange={(e) => set({ starts_on: e.target.value || null })} /></Field>
        <Field label="Válida até (opcional)"><input type="date" value={r.ends_on || ''} onChange={(e) => set({ ends_on: e.target.value || null })} /></Field>
        <label className="adm-check adm-field--wide"><input type="checkbox" checked={!!r.is_active} onChange={(e) => set({ is_active: e.target.checked })} /> Ativa</label>
        <p className="adm-muted adm-field--wide">O frete grátis é custo da PetVila: o valor cotado entra no Resultado do mês como frete das entregas da loja. Vale para a loja e para a ração todo mês; os boxes do Club já têm frete grátis.</p>
      </div>
    </Drawer>
  );
}

export function FreeShippingCard() {
  const { data, error, reload } = useAdminApi<{ rules: FreeShippingRule[]; can_edit: boolean }>('/admin/free-shipping-rules/');
  const [open, setOpen] = useState<Partial<FreeShippingRule> | null>(null);
  return (
    <>
      <Card className="adm-section" flush title="Frete grátis" subtitle="Quando o frete sai grátis na loja e na ração todo mês. Basta uma regra ativa valer para o cliente não pagar aquela opção de frete."
        actions={data?.can_edit && <Btn variant="primary" onClick={() => setOpen({})}>Nova regra</Btn>}>
        {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : data.rules.length === 0 ? (
          <EmptyState title="Nenhuma regra de frete grátis">Ex.: frete cotado até R$ 15,00 sai grátis.</EmptyState>
        ) : (
          <div className="adm-table-wrap"><table className="adm-table">
            <thead><tr><th>Regra</th><th>Período</th><th className="r">Pedidos (30 dias)</th><th className="r">Frete absorvido (30 dias)</th><th>Situação</th></tr></thead>
            <tbody>{data.rules.map((r) => (
              <tr key={r.id} className={data.can_edit ? 'is-click' : ''} onClick={() => data.can_edit && setOpen(r)}>
                <td className="adm-cell-title">{r.name}<div className="adm-cell-sub">{r.summary}</div></td>
                <td>{r.starts_on || r.ends_on ? `${r.starts_on ? fmtDate(r.starts_on) : 'já'} a ${r.ends_on ? fmtDate(r.ends_on) : 'sem fim'}` : 'Sempre'}</td>
                <td className="r">{fmt.num(r.orders_30d)}</td>
                <td className="r">{fmt.money(r.absorbed_30d_cents)}</td>
                <td>{r.in_effect ? <Badge tone="ok">Valendo</Badge> : r.is_active ? <Badge tone="warn">Fora do período</Badge> : <Badge>Pausada</Badge>}</td>
              </tr>))}</tbody>
          </table></div>
        )}
      </Card>
      {open && <RuleForm rule={open} onClose={() => setOpen(null)} onSaved={reload} />}
    </>
  );
}

const fmtDate = (iso: string) => iso.split('-').reverse().join('/');
