import { useMemo, useState } from 'react';
import { useAdminApi } from '../api';
import type { SubscriptionRow } from '../api';
import SubscriptionDrawer from './SubscriptionDrawer';
import { Badge, Card, EmptyState, ErrorBox, fmt, Kpi, Loading, PageHeader, statusTone, useAdmin } from '../ui';

const C: Record<number, string> = { 1: 'Mensal', 3: 'Trimestral', 6: 'Semestral', 12: 'Anual' };

export default function Subscriptions() {
  const { lookups } = useAdmin();
  const [status, setStatus] = useState('active');
  const [plan, setPlan] = useState('');
  const [kind, setKind] = useState('kit');
  const [q, setQ] = useState('');
  const [open, setOpen] = useState<number | null>(null);
  const params = new URLSearchParams();
  if (status) params.set('status', status);
  if (plan) params.set('plan', plan);
  if (kind) params.set('kind', kind);
  const { data, error, loading, reload } = useAdminApi<SubscriptionRow[]>(`/admin/subscriptions/?${params}`);

  const rows = useMemo(() => {
    const t = q.trim().toLowerCase();
    return (data || []).filter((s) => !t || `${s.customer} ${s.email} ${s.dog ?? ''} ${s.number}`.toLowerCase().includes(t));
  }, [data, q]);
  const mrr = rows.filter((r) => r.status === 'active').reduce((a, r) => a + r.price_cents, 0);
  const soon = rows.filter((r) => r.commitment_ends_on && new Date(r.commitment_ends_on).getTime() - Date.now() < 30 * 864e5 && new Date(r.commitment_ends_on).getTime() > Date.now()).length;

  return (
    <div>
      <PageHeader title="Assinantes" subtitle="Quem assina, qual box e modalidade, até quando vai a fidelidade e quando é a próxima cobrança. Clique numa assinatura para ver ciclos, cobranças e histórico, e para cancelar, pausar ou retomar." />
      <div className="adm-grid adm-grid--kpi">
        <Kpi label="Assinaturas na lista" value={fmt.num(rows.length)} />
        <Kpi label="Valor mensal (ativas)" value={fmt.money(mrr)} />
        <Kpi label="Fidelidade vence em 30 dias" value={fmt.num(soon)} hint="renovam na mesma modalidade" />
      </div>
      <div className="adm-row adm-section">
        <input className="adm-search" type="search" placeholder="Buscar tutor, e-mail ou cão" value={q} onChange={(e) => setQ(e.target.value)} />
        <select value={kind} onChange={(e) => setKind(e.target.value)} aria-label="Tipo"><option value="kit">Boxes</option><option value="food">Ração recorrente</option><option value="">Todos os tipos</option></select>
        <select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Situação">
          <option value="active">Ativas</option><option value="pending">Pendentes</option><option value="past_due">Inadimplentes</option>
          <option value="paused">Pausadas</option><option value="canceled">Canceladas</option><option value="">Todas</option>
        </select>
        <select value={plan} onChange={(e) => setPlan(e.target.value)} aria-label="Box">
          <option value="">Todos os boxes</option>{lookups?.plans.map((p) => <option key={p.code} value={p.code}>{p.name}</option>)}
        </select>
      </div>
      <Card className="adm-section" flush>
        {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : rows.length === 0 ? <EmptyState title="Nenhuma assinatura neste filtro" /> : (
          <div className="adm-table-wrap" style={{ opacity: loading ? 0.6 : 1 }}>
            <table className="adm-table">
              <thead><tr><th>Assinatura</th><th>Tutor</th><th>Cão</th><th>Box</th><th>Modalidade</th><th className="r">Valor/mês</th><th>Fidelidade até</th><th>Próxima cobrança</th><th>Situação</th></tr></thead>
              <tbody>
                {rows.map((s) => (
                  <tr key={s.id} className="is-click" onClick={() => setOpen(s.id)}>
                    <td className="adm-cell-title">{s.number}<div className="adm-cell-sub">desde {fmt.date(s.started_at)}</div></td>
                    <td>{s.customer}<div className="adm-cell-sub">{s.email}</div></td>
                    <td>{s.dog || '—'}</td><td>{s.plan}</td>
                    <td>{s.commitment_months ? C[s.commitment_months] || `${s.commitment_months} meses` : '—'}</td>
                    <td className="r">{fmt.money(s.price_cents)}</td>
                    <td>{fmt.date(s.commitment_ends_on)}</td><td>{fmt.date(s.next_billing_date)}</td>
                    <td><Badge tone={statusTone(s.status)}>{s.status_label}</Badge>{s.cancel_effective_date && <div className="adm-cell-sub">encerra {fmt.date(s.cancel_effective_date)}</div>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      {open !== null && <SubscriptionDrawer id={open} onClose={() => setOpen(null)} onChange={reload} />}
    </div>
  );
}
