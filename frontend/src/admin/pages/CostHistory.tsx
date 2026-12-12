import { useMemo, useState } from 'react';
import { type CostChange, useAdminApi } from '../api';
import { Badge, Card, EmptyState, ErrorBox, fmt, Loading, PageHeader, useAdmin } from '../ui';

export const COST_FIELD_LABEL: Record<string, string> = {
  name: 'Nome', description: 'Descrição', category: 'Categoria', kind: 'Incidência', operation: 'Operação',
  value_format: 'Formato', amount_cents: 'Valor', rate_bp: 'Percentual', payment_method: 'Meio de pagamento',
  included_quantity: 'Franquia', is_optional: 'Opcional', plan: 'Box', starts_on: 'Início', ends_on: 'Fim',
  notes: 'Observações', is_active: 'Ativo', allocation_method: 'Rateio', allocation_subscriptions_bp: 'Parte das Assinaturas',
};

const ACTION_TONE: Record<string, 'ok' | 'warn' | 'danger' | 'info' | ''> = {
  created: 'ok', changed: 'info', new_value: 'info', deactivated: 'warn', reactivated: 'ok', deleted: 'danger',
};

/** Valor de um campo do histórico em português (centavos em R$, bp em %, datas). */
export function useCostValueFormatter() {
  const { lookups } = useAdmin();
  return useMemo(() => {
    const label = (list: { value: string; label: string }[] | undefined, v: unknown) =>
      list?.find((o) => o.value === v)?.label ?? String(v ?? '—');
    return (field: string, v: unknown): string => {
      if (v === null || v === undefined || v === '') return '—';
      switch (field) {
        case 'amount_cents': return fmt.money(Number(v));
        case 'rate_bp': case 'allocation_subscriptions_bp': return fmt.pct(Number(v) / 10000, 2);
        case 'allocation_method': return label(lookups?.cost_allocations, v);
        case 'starts_on': case 'ends_on': return fmt.date(String(v));
        case 'is_active': case 'is_optional': return v ? 'sim' : 'não';
        case 'category': return label(lookups?.cost_categories, v);
        case 'kind': return label(lookups?.cost_kinds, v);
        case 'operation': return label(lookups?.cost_operations, v);
        case 'value_format': return label(lookups?.cost_formats, v);
        case 'payment_method': return label(lookups?.cost_payment_methods, v);
        case 'plan': return lookups?.plans.find((p) => p.id === v)?.name ?? String(v);
        default: return String(v);
      }
    };
  }, [lookups]);
}

export function ChangeSummary({ change }: { change: CostChange }) {
  const show = useCostValueFormatter();
  if (change.action === 'created' || change.action === 'deleted') {
    const snap = (change.after || change.before || {}) as Record<string, unknown>;
    const value = snap.value_format === 'percent' ? show('rate_bp', snap.rate_bp)
      : snap.value_format === 'composite' ? `${show('rate_bp', snap.rate_bp)} + ${show('amount_cents', snap.amount_cents)}`
        : show('amount_cents', snap.amount_cents);
    return <span>{value}</span>;
  }
  const fields = change.changed_fields.filter((f) => f !== 'notes' && f !== 'description');
  if (!fields.length) return <span className="adm-cell-sub">só textos</span>;
  return (
    <span>
      {fields.map((f) => (
        <span key={f} style={{ display: 'block' }}>
          {COST_FIELD_LABEL[f] || f}: <s className="adm-cell-sub">{show(f, change.before?.[f])}</s> → <strong>{show(f, change.after?.[f])}</strong>
        </span>
      ))}
    </span>
  );
}

export function ChangeTable({ rows, showName = true }: { rows: CostChange[]; showName?: boolean }) {
  return (
    <div className="adm-table-wrap">
      <table className="adm-table">
        <thead><tr><th>Quando</th>{showName && <th>Custo</th>}<th>Ação</th><th>O que mudou</th><th>Vale a partir de</th><th>Justificativa</th><th>Quem</th></tr></thead>
        <tbody>
          {rows.map((c) => (
            <tr key={c.id}>
              <td className="adm-cell-sub">{new Date(c.created_at).toLocaleString('pt-BR', { timeZone: 'America/Sao_Paulo', day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' })}</td>
              {showName && <td><div className="adm-cell-title">{c.cost_name}</div></td>}
              <td><Badge tone={ACTION_TONE[c.action] ?? ''}>{c.action_label}</Badge></td>
              <td><ChangeSummary change={c} /></td>
              <td className="adm-cell-sub">{fmt.date(c.effective_from)}</td>
              <td className="adm-cell-sub">{c.reason || '—'}</td>
              <td className="adm-cell-sub">{c.actor_name || 'sistema'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function CostHistory() {
  const { data, error, reload } = useAdminApi<CostChange[]>('/admin/costs/changes/');
  const [q, setQ] = useState('');
  const rows = useMemo(() => (data || []).filter((c) => !q || c.cost_name.toLowerCase().includes(q.toLowerCase())), [data, q]);
  return (
    <div>
      <PageHeader title="Histórico financeiro"
        subtitle="Toda alteração de custo e taxa: valor anterior, novo valor, quem fez, quando, justificativa e vigência. Preços e composições entram aqui nas próximas etapas."
        actions={<input type="search" placeholder="Buscar custo" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Buscar custo" />} />
      <Card flush>
        {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : rows.length === 0 ? (
          <EmptyState title="Nenhuma alteração registrada">As alterações aparecem aqui assim que um custo é cadastrado ou editado.</EmptyState>
        ) : <ChangeTable rows={rows} />}
      </Card>
    </div>
  );
}
