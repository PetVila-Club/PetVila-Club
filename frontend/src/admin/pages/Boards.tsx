import { useMemo, useState, type ReactNode } from 'react';
import { useApi } from '../../lib/useApi';
import { adminApi, type KitCard, type OrderCard, type ShipmentCard } from '../api';
import { Badge, Btn, ErrorBox, fmt, Loading, PageHeader, useAction, useAdmin } from '../ui';

type Kind = 'orders' | 'curation' | 'shipping';
interface Column { key: string; title: string; statuses: string[]; color: string }

const COLUMNS: Record<Kind, Column[]> = {
  orders: [
    { key: 'pending', title: 'Aguardando pagamento', statuses: ['pending_payment'], color: '#c98500' },
    { key: 'paid', title: 'Pago', statuses: ['paid'], color: 'var(--s1)' },
    { key: 'fulfilling', title: 'Em separação', statuses: ['fulfilling'], color: 'var(--s5)' },
    { key: 'shipped', title: 'Expedido', statuses: ['shipped'], color: 'var(--s2)' },
    { key: 'delivered', title: 'Entregue', statuses: ['delivered'], color: 'var(--s3)' },
    { key: 'closed', title: 'Cancelado ou estornado', statuses: ['canceled', 'refunded'], color: '#a99582' },
  ],
  curation: [
    { key: 'suggested', title: 'Sugestão pronta', statuses: ['suggested'], color: 'var(--s1)' },
    { key: 'review', title: 'Exige revisão', statuses: ['needs_review'], color: '#c98500' },
    { key: 'approved', title: 'Aprovado: fechar', statuses: ['approved'], color: 'var(--s5)' },
    { key: 'closed', title: 'Fechado e reservado', statuses: ['closed'], color: 'var(--s3)' },
    { key: 'rejected', title: 'Rejeitado', statuses: ['rejected'], color: 'var(--a-danger)' },
  ],
  shipping: [
    { key: 'pending', title: 'Aguardando separação', statuses: ['pending'], color: '#c98500' },
    { key: 'picking', title: 'Em separação', statuses: ['picking', 'divergent'], color: 'var(--s5)' },
    { key: 'checked', title: 'Conferido', statuses: ['checked'], color: 'var(--s1)' },
    { key: 'shipped', title: 'Expedido', statuses: ['shipped'], color: 'var(--s2)' },
    { key: 'delivered', title: 'Entregue', statuses: ['delivered'], color: 'var(--s3)' },
    { key: 'exception', title: 'Ocorrência', statuses: ['exception', 'canceled'], color: 'var(--a-danger)' },
  ],
};

const META: Record<Kind, { title: string; subtitle: string; path: string }> = {
  orders: { title: 'Pedidos da loja', subtitle: 'Pedidos avulsos dos últimos 45 dias, por etapa. A separação e o envio andam no board de Expedição.', path: '/admin/boards/orders/' },
  curation: { title: 'Curadoria dos boxes', subtitle: 'Kits sugeridos pela regra, revisão da curadoria e fechamento (reserva o estoque e libera para expedição).', path: '/admin/boards/curation/' },
  shipping: { title: 'Expedição', subtitle: 'Separação, conferência, etiqueta, envio e entrega de boxes, pedidos e ração.', path: '/admin/boards/shipping/' },
};

type Card = OrderCard | KitCard | ShipmentCard;

export default function Boards({ kind }: { kind: Kind }) {
  const { data, error, loading, reload } = useApi<Card[]>(META[kind].path);
  const [q, setQ] = useState('');
  const { busy, run } = useAction();
  const { me } = useAdmin();
  const canAct = me.can.operations;

  const filtered = useMemo(() => {
    const term = q.trim().toLowerCase();
    if (!term) return data || [];
    return (data || []).filter((c) => JSON.stringify(c).toLowerCase().includes(term));
  }, [data, q]);

  const act = (path: string, body: unknown, ok: string) => run(async () => { await adminApi.post(path, body); await reload(); }, ok);

  const renderCard = (c: Card): ReactNode => {
    if (kind === 'orders') {
      const o = c as OrderCard;
      return (
        <article key={o.id} className="adm-tile">
          <div className="adm-tile__top"><strong>{o.number}</strong><span className="adm-num">{fmt.money(o.total_cents)}</span></div>
          <div>{o.customer}</div>
          <div className="adm-tile__meta">
            <span>{fmt.date(o.created_at)}</span><span>{o.items} {o.items === 1 ? 'item' : 'itens'}</span>
            <span>{o.billing_type === 'PIX' ? 'Pix' : 'Cartão'}</span>
            {o.member_pricing && <Badge tone="info">membro</Badge>}{o.coupon_code && <Badge>{o.coupon_code}</Badge>}
          </div>
          {o.shipment && <div className="adm-tile__meta"><span>{o.shipment.number}</span>{o.shipment.tracking_code && <span>rastreio {o.shipment.tracking_code}</span>}</div>}
          {canAct && o.status === 'pending_payment' && (
            <div className="adm-tile__actions">
              <Btn size="sm" variant="ghost" busy={busy} onClick={() => {
                const reason = window.prompt('Motivo do cancelamento', 'Cliente desistiu');
                if (reason) act(`/orders/${o.id}/cancel/`, { reason }, 'Pedido cancelado');
              }}>Cancelar</Btn>
            </div>
          )}
        </article>
      );
    }
    if (kind === 'curation') {
      const k = c as KitCard;
      const over = k.max_cost_cents !== null && k.cost_cents > k.max_cost_cents;
      return (
        <article key={k.id} className="adm-tile">
          <div className="adm-tile__top"><strong>{k.dog}</strong><Badge>{k.plan}</Badge></div>
          <div className="adm-tile__meta"><span>{k.code}</span><span>{k.customer}</span></div>
          <ul>{k.lines.slice(0, 6).map((l) => <li key={l.sku_code}>{l.quantity}× {l.name}</li>)}{k.lines.length > 6 && <li>+{k.lines.length - 6}</li>}</ul>
          <div className="adm-tile__meta">
            <span className={over ? 'adm-neg' : ''}>custo {fmt.money(k.cost_cents)}{k.max_cost_cents ? ` / teto ${fmt.money(k.max_cost_cents)}` : ''}</span>
          </div>
          {k.review_reasons?.length > 0 && <div className="adm-callout adm-callout--warn" style={{ fontSize: '0.78rem', padding: '0.4rem 0.55rem' }}>{k.review_reasons.join(' · ')}</div>}
          {canAct && (
            <div className="adm-tile__actions">
              {(k.status === 'suggested' || k.status === 'needs_review') && (
                <Btn size="sm" variant="primary" busy={busy} onClick={() => {
                  const needs = k.status === 'needs_review' || over;
                  const note = needs ? window.prompt('Justificativa da aprovação (obrigatória neste kit)') : '';
                  if (needs && !note) return;
                  act(`/kits/${k.id}/approve/`, { note }, 'Kit aprovado');
                }}>Aprovar</Btn>
              )}
              {k.status === 'approved' && <Btn size="sm" variant="primary" busy={busy} onClick={() => act(`/kits/${k.id}/close/`, {}, 'Kit fechado e estoque reservado')}>Fechar e reservar</Btn>}
              {k.status !== 'closed' && k.status !== 'rejected' && (
                <Btn size="sm" variant="ghost" onClick={() => {
                  const note = window.prompt('Motivo da rejeição');
                  if (note) act(`/kits/${k.id}/reject/`, { note }, 'Kit rejeitado');
                }}>Rejeitar</Btn>
              )}
              {k.status === 'rejected' && <Btn size="sm" busy={busy} onClick={() => act(`/kits/${k.id}/regenerate/`, {}, 'Nova sugestão gerada')}>Gerar nova sugestão</Btn>}
              <a className="adm-btn adm-btn--sm adm-btn--ghost" href={`/painel/curation/cyclekit/${k.id}/change/`}>Trocar itens ↗</a>
            </div>
          )}
        </article>
      );
    }
    const s = c as ShipmentCard;
    return (
      <article key={s.id} className="adm-tile">
        <div className="adm-tile__top"><strong>{s.number}</strong><Badge tone={s.kind === 'kit' ? 'info' : ''}>{s.kind_label}</Badge></div>
        <div>{s.customer}</div>
        <div className="adm-tile__meta"><span>{s.reference}</span><span>{s.items} {s.items === 1 ? 'item' : 'itens'}</span>{s.city && <span>{s.city}</span>}</div>
        {s.tracking_code && <div className="adm-tile__meta"><span>{s.carrier} · {s.tracking_code}</span></div>}
        {s.status === 'divergent' && <div className="adm-callout adm-callout--warn" style={{ fontSize: '0.78rem', padding: '0.4rem 0.55rem' }}>
          Divergência: {s.divergences.map((d) => `${d.sku} ${d.kind} (${d.counted}/${d.expected})`).join(', ')}</div>}
        {canAct && (
          <div className="adm-tile__actions">
            {s.status === 'pending' && <Btn size="sm" busy={busy} onClick={() => act(`/shipments/${s.id}/start/`, {}, 'Separação iniciada')}>Iniciar separação</Btn>}
            {(s.status === 'picking' || s.status === 'divergent') && (
              <Btn size="sm" busy={busy} onClick={() => window.confirm('Confirma que conferiu todos os itens e quantidades?') && act(`/shipments/${s.id}/check/`, {}, 'Conferência registrada')}>Conferido, tudo certo</Btn>
            )}
            {s.status === 'checked' && !s.tracking_code && (
              <Btn size="sm" busy={busy} onClick={() => {
                const carrier = window.prompt('Transportador', 'Correios');
                if (!carrier) return;
                const tracking = window.prompt('Código de rastreio');
                if (tracking) act(`/shipments/${s.id}/label/`, { carrier, tracking_code: tracking }, 'Etiqueta registrada');
              }}>Registrar etiqueta</Btn>
            )}
            {s.status === 'checked' && s.tracking_code && <Btn size="sm" variant="primary" busy={busy} onClick={() => act(`/shipments/${s.id}/ship/`, {}, 'Expedido')}>Expedir</Btn>}
            {(s.status === 'shipped' || s.status === 'exception') && <Btn size="sm" busy={busy} onClick={() => act(`/shipments/${s.id}/deliver/`, {}, 'Marcado como entregue')}>Marcar entregue</Btn>}
            <a className="adm-btn adm-btn--sm adm-btn--ghost" href={`/painel/logistics/shipment/${s.id}/change/`}>Detalhes ↗</a>
          </div>
        )}
      </article>
    );
  };

  return (
    <div>
      <PageHeader title={META[kind].title} subtitle={META[kind].subtitle}
        actions={<><input className="adm-search" type="search" placeholder="Buscar cliente, número, cão…" value={q} onChange={(e) => setQ(e.target.value)} />
          <Btn onClick={reload} busy={loading}>Atualizar</Btn></>} />
      {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : (
        <div className="adm-board" style={{ opacity: loading ? 0.6 : 1 }}>
          {COLUMNS[kind].map((col) => {
            const cards = filtered.filter((c) => col.statuses.includes(c.status));
            return (
              <section key={col.key} className="adm-col" aria-label={col.title}>
                <div className="adm-col__head"><h3><span className="adm-col__dot" style={{ background: col.color }} />{col.title}</h3><span className="adm-col__count">{cards.length}</span></div>
                {cards.length === 0 ? <div className="adm-col__empty">Nada aqui</div> : cards.map(renderCard)}
              </section>
            );
          })}
        </div>
      )}
    </div>
  );
}
