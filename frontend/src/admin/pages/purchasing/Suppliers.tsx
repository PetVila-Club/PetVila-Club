import { useState } from 'react';
import { adminApi, useAdminApi } from '../../api';
import { Badge, Btn, Card, Drawer, EmptyState, ErrorBox, Field, fmt, Loading, PageHeader, useAction } from '../../ui';
import type { InvoiceRow, Payable } from './types';

interface SupplierRow {
  id: number; name: string; legal_name: string; trade_name: string; cnpj: string | null; cpf: string; city: string; state: string;
  is_active: boolean; invoices: number; purchased_cents: number; open_payables_cents: number; payment_terms: string;
}
interface SupplierFull extends Omit<SupplierRow, 'invoices'> {
  state_registration: string; street: string; number: string; complement: string; district: string; zip_code: string;
  phone: string; email: string; contact_name: string; notes: string;
  links?: { id: number; supplier_code: string; gtin: string; description: string; sku_id: number; sku_code: string; sku_name: string; conversion_factor: string; last_cost_cents: number }[];
  invoices?: InvoiceRow[]; payables?: Payable[]; can_edit?: boolean;
}

const cnpjFmt = (v: string | null) => (v || '').replace(/^(\d{2})(\d{3})(\d{3})(\d{4})(\d{2})$/, '$1.$2.$3/$4-$5');

/** Compras › Fornecedores: cadastro, vínculos de código do fornecedor e histórico de compras. */
export default function Suppliers() {
  const [q, setQ] = useState('');
  const [editing, setEditing] = useState<number | 'new' | null>(null);
  const { data, error, loading, reload } = useAdminApi<{ suppliers: SupplierRow[]; can_edit: boolean }>(`/admin/purchasing/suppliers/?q=${encodeURIComponent(q)}`);
  return (
    <div className="adm-purchasing">
      <PageHeader title="Fornecedores" subtitle="Criados pelo CNPJ da nota ou à mão. Guardam o vínculo entre o código do fornecedor e o produto PetVila."
        actions={data?.can_edit && <Btn variant="primary" onClick={() => setEditing('new')}>Novo fornecedor</Btn>} />
      <div className="adm-row adm-section"><input className="adm-search" type="search" placeholder="Nome ou CNPJ" value={q} onChange={(e) => setQ(e.target.value)} /></div>
      <Card className="adm-section" flush>
        {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : !data.suppliers.length ? <EmptyState title="Nenhum fornecedor ainda">Eles aparecem aqui quando você aprova a primeira nota.</EmptyState> : (
          <div className="adm-table-wrap" style={{ opacity: loading ? 0.6 : 1 }}><table className="adm-table">
            <thead><tr><th>Fornecedor</th><th>CNPJ</th><th>Cidade</th><th className="r">Notas</th><th className="r">Comprado</th><th className="r">A pagar</th><th>Prazo</th></tr></thead>
            <tbody>{data.suppliers.map((s) => (
              <tr key={s.id} className="adm-tr-link" onClick={() => setEditing(s.id)}>
                <td><span className="adm-cell-title">{s.name}</span>{s.trade_name && s.legal_name !== s.name && <span className="adm-cell-sub">{s.legal_name}</span>}
                  {!s.is_active && <Badge>Inativo</Badge>}</td>
                <td className="adm-nowrap">{cnpjFmt(s.cnpj) || s.cpf || '—'}</td><td>{s.city}{s.state ? `/${s.state}` : ''}</td>
                <td className="r">{s.invoices}</td><td className="r adm-num">{fmt.money(s.purchased_cents)}</td>
                <td className="r adm-num">{s.open_payables_cents ? fmt.money(s.open_payables_cents) : '—'}</td><td>{s.payment_terms || '—'}</td>
              </tr>))}</tbody>
          </table></div>)}
      </Card>
      {editing !== null && <SupplierDrawer id={editing} onClose={() => { setEditing(null); reload(); }} />}
    </div>
  );
}

const FIELDS: [keyof SupplierFull, string, boolean?][] = [
  ['legal_name', 'Razão social', true], ['trade_name', 'Nome fantasia'], ['cnpj', 'CNPJ'], ['state_registration', 'Inscrição estadual'],
  ['contact_name', 'Contato'], ['phone', 'Telefone'], ['email', 'E-mail'], ['payment_terms', 'Condição de pagamento'],
  ['street', 'Endereço', true], ['number', 'Número'], ['complement', 'Complemento'], ['district', 'Bairro'],
  ['city', 'Cidade'], ['state', 'UF'], ['zip_code', 'CEP'], ['notes', 'Observações', true],
];

function SupplierDrawer({ id, onClose }: { id: number | 'new'; onClose: () => void }) {
  const { data, error, reload } = useAdminApi<SupplierFull>(id === 'new' ? null : `/admin/purchasing/suppliers/${id}/`);
  const [f, setF] = useState<Partial<SupplierFull> | null>(id === 'new' ? { is_active: true } : null);
  const { busy, run } = useAction();
  const form = f ?? data ?? null;
  const canEdit = id === 'new' || !!data?.can_edit;
  const save = () => run(async () => {
    if (id === 'new') await adminApi.post('/purchasing/suppliers/', f); else await adminApi.patch(`/purchasing/suppliers/${id}/`, f);
    onClose();
  }, 'Fornecedor salvo');
  return (
    <Drawer open wide title={id === 'new' ? 'Novo fornecedor' : data?.name || 'Fornecedor'} onClose={onClose}
      footer={canEdit ? <><span className="adm-spacer" /><Btn variant="primary" busy={busy} disabled={!f} onClick={save}>Salvar</Btn></> : undefined}>
      {error ? <ErrorBox error={error} retry={reload} /> : !form ? <Loading /> : (
        <div className="adm-grid">
          <div className="adm-form">
            {FIELDS.map(([k, label, wide]) => (
              <Field key={k} label={label} wide={wide}>
                <input disabled={!canEdit} value={String(form[k] ?? '')} onChange={(e) => setF({ ...(f ?? data), [k]: e.target.value })} />
              </Field>))}
            <label className="adm-check"><input type="checkbox" disabled={!canEdit} checked={form.is_active !== false} onChange={(e) => setF({ ...(f ?? data), is_active: e.target.checked })} /> Ativo</label>
          </div>
          {data?.links && data.links.length > 0 && <>
            <strong>Produtos vinculados (código do fornecedor → SKU)</strong>
            <div className="adm-table-wrap"><table className="adm-table adm-table--dense">
              <thead><tr><th>Código</th><th>EAN</th><th>Descrição na nota</th><th>SKU PetVila</th><th className="r">Fator</th><th className="r">Último custo</th><th /></tr></thead>
              <tbody>{data.links.map((l) => <tr key={l.id}><td>{l.supplier_code || '—'}</td><td>{l.gtin || '—'}</td><td>{l.description}</td>
                <td>{l.sku_code} · {l.sku_name}</td><td className="r">{l.conversion_factor}</td><td className="r">{fmt.money(l.last_cost_cents)}</td>
                <td>{data.can_edit && <Btn size="sm" variant="ghost" busy={busy} onClick={() => run(async () => { await adminApi.del(`/purchasing/supplier-links/${l.id}/`); reload(); }, 'Vínculo removido')}>Remover</Btn>}</td></tr>)}</tbody>
            </table></div></>}
          {data?.invoices && data.invoices.length > 0 && <>
            <strong>Notas</strong>
            <div className="adm-table-wrap"><table className="adm-table adm-table--dense">
              <thead><tr><th>NF-e</th><th>Emissão</th><th className="r">Total</th><th>Situação</th></tr></thead>
              <tbody>{data.invoices.map((i) => <tr key={i.id}><td><a className="adm-link" href={`/admin/compras?nota=${i.id}`}>{i.number}</a></td><td>{fmt.date(i.issued_at)}</td><td className="r">{fmt.money(i.total_cents)}</td><td>{i.status_label}</td></tr>)}</tbody>
            </table></div></>}
          {data?.payables && data.payables.length > 0 && <>
            <strong>Contas a pagar</strong>
            {data.payables.map((p) => <span key={p.id} className="adm-muted">{fmt.date(p.due_date)} · {fmt.money(p.amount_cents)} · {p.status_label}{p.invoice_number ? ` · NF-e ${p.invoice_number}` : ''}</span>)}</>}
        </div>)}
    </Drawer>
  );
}
