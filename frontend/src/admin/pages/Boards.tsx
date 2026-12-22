import { useLiveRefresh } from '../../lib/useLiveRefresh';
import FulfillmentDrawer from './FulfillmentDrawer';
import KitDrawer from './KitDrawer';
import { DeleteTestDrawer } from './CleanupDrawer';
import { useMemo, useState, type MouseEvent, type ReactNode } from 'react';
import { adminApi, type KitCard, type OrderCard, type ShipmentCard, useAdminApi } from '../api';
import { Badge, BulkBar, Btn, ErrorBox, fmt, Loading, PageHeader, SelectBox, useAction, useAdmin, useBulk, useSelection } from '../ui';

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
  orders: { title: 'Pedidos da loja', subtitle: 'Abra um pedido para ver os itens, conferir a separação e acompanhar o envio. Pedidos pagos em andamento continuam visíveis até a conclusão.', path: '/admin/boards/orders/' },
  curation: { title: 'Curadoria dos boxes', subtitle: 'Kits sugeridos pela regra, revisão da curadoria e fechamento (reserva o estoque e libera para expedição).', path: '/admin/boards/curation/' },
  shipping: { title: 'Expedição', subtitle: 'Separação, conferência, etiqueta, envio e entrega de boxes, pedidos e ração.', path: '/admin/boards/shipping/' },
};

type Card = OrderCard | KitCard | ShipmentCard;

/** Dia de receber do assinante: quando postar para chegar no dia escolhido. */
function ShipOn({ shipOn, delivery }: { shipOn?: string | null; delivery?: string | null }) {
  if (!shipOn) return null;
  const today = new Date().toISOString().slice(0, 10);
  const tone = shipOn < today ? 'danger' : shipOn === today ? 'warn' : 'info';
  const label = shipOn < today ? 'atrasado: postar até' : shipOn === today ? 'postar hoje' : 'postar até';
  return (
    <div className="adm-tile__meta">
      <Badge tone={tone}>{label} {fmt.date(shipOn)}</Badge>
      {delivery && <span>cliente recebe até {fmt.date(delivery)}</span>}
    </div>
  );
}

export default function Boards({ kind }: { kind: Kind }) {
  const [archived, setArchived] = useState(false);
  const { data, error, loading, reload } = useAdminApi<Card[]>(META[kind].path + (archived ? '?archived=1' : ''));
  useLiveRefresh(reload);
  const [q, setQ] = useState('');
  const [selected, setSelected] = useState<number | null>(null);
  const [deleting, setDeleting] = useState<number | null>(null);
  const { busy, run } = useAction();
  const { me } = useAdmin();
  const canAct = me.can.operations;
  const canPurge = !!me.can.test_purge;

  const filtered = useMemo(() => {
    const term = q.trim().toLowerCase();
    if (!term) return data || [];
    return (data || []).filter((c) => JSON.stringify(c).toLowerCase().includes(term));
  }, [data, q]);

  const act = (path: string, body: unknown, ok: string) => run(async () => { await adminApi.post(path, body); await reload(); }, ok);
  const base = kind === 'orders' ? 'orders' : kind === 'curation' ? 'kits' : 'shipments';

  // Seleção em lote: tirar do board, devolver e, na curadoria, aprovar e fechar vários kits de uma vez.
  const sel = useSelection(canAct ? filtered.map((c) => c.id) : []);
  const bulk = useBulk();
  const picked = filtered.filter((c) => sel.has(c.id));
  const kitOver = (k: KitCard) => !!k.max_cost_cents && k.cost_cents > k.max_cost_cents;
  const bulkPost = async (cards: Card[], path: (c: Card) => string, done: string) => {
    await bulk.run(cards.map((c) => c.id), (id) => adminApi.post(path(cards.find((c) => c.id === id)!), {}), done);
    sel.clear();
    reload();
  };
  const toApprove = kind === 'curation' ? (picked as KitCard[]).filter((k) => k.status === 'suggested' && !kitOver(k) && !k.value?.missing_cents) : [];
  const toClose = kind === 'curation' ? (picked as KitCard[]).filter((k) => k.status === 'approved') : [];
  const toArchive = picked.filter((c) => (archived ? c.archived : c.can_archive && !c.archived));
  const pick = (c: Card) => canAct && <span onClick={(e) => e.stopPropagation()}><SelectBox sel={sel} id={c.id} /></span>;
  /** Tirar do board (só o que terminou) ou devolver. Não apaga nada. */
  const archiveBtn = (c: Card) => {
    if (!canAct) return null;
    const stop = (e: MouseEvent) => e.stopPropagation();
    if (c.archived) return <Btn size="sm" variant="ghost" busy={busy} onClick={(e) => { stop(e); act(`/${base}/${c.id}/unarchive/`, {}, 'De volta ao board'); }}>Voltar ao board</Btn>;
    if (!c.can_archive) return null;
    return <Btn size="sm" variant="ghost" busy={busy} title="Some do board, mas continua no histórico, nos relatórios e na ficha do cliente"
      onClick={(e) => { stop(e); act(`/${base}/${c.id}/archive/`, {}, 'Tirado do board (fica em Arquivados)'); }}>Tirar do board</Btn>;
  };

  const renderCard = (c: Card): ReactNode => {
    if (kind === 'orders') {
      const o = c as OrderCard;
      return (
        <article key={o.id} className="adm-tile" onClick={() => setSelected(o.id)} style={{ cursor: 'pointer' }}>
          <div className="adm-tile__top"><strong>{pick(o)} {o.number}</strong><span className="adm-num">{fmt.money(o.total_cents)}</span></div>
          <div>{o.customer}</div>
          <div className="adm-tile__meta">
            <span>{fmt.date(o.created_at)}</span><span>{o.items} {o.items === 1 ? 'item' : 'itens'}</span>
            <span>{o.billing_type === 'PIX' ? 'Pix' : 'Cartão'}</span>
            {o.member_pricing && <Badge tone="info">membro</Badge>}{o.coupon_code && <Badge>{o.coupon_code}</Badge>}
          </div>
          {o.shipment && <div className="adm-tile__meta"><span>{o.shipment.number}</span>{o.shipment.tracking_code && <span>rastreio {o.shipment.tracking_code}</span>}</div>}
          <div className="adm-tile__actions">
            <Btn size="sm" onClick={() => setSelected(o.id)}>Abrir pedido e operar</Btn>
            {archiveBtn(o)}
          </div>
        </article>
      );
    }
    if (kind === 'curation') {
      const k = c as KitCard;
      const over = !!k.max_cost_cents && k.cost_cents > k.max_cost_cents;
      return (
        <article key={k.id} className="adm-tile">
          <div className="adm-tile__top"><strong>{pick(k)} {k.dog}</strong><Badge>{k.plan}</Badge></div>
          <div className="adm-tile__meta"><span>{k.code}</span><span>{k.customer}</span></div>
          <ShipOn shipOn={k.ship_on} delivery={k.expected_delivery_on} />
          <ul>{k.lines.slice(0, 6).map((l) => <li key={l.sku_code}>{l.quantity}× {l.name}</li>)}{k.lines.length > 6 && <li>+{k.lines.length - 6}</li>}</ul>
          <div className="adm-tile__meta">
            <span className={over ? 'adm-neg' : ''}>custo {fmt.money(k.cost_cents)}{k.max_cost_cents ? ` / teto ${fmt.money(k.max_cost_cents)}` : ''}</span>
            {k.value?.target_cents != null && <span className={k.value.missing_cents ? 'adm-neg' : ''}
              title="Soma dos itens comprados avulso na loja / quanto o box precisa valer (preço do Mensal)">na loja {fmt.money(k.value.value_cents)} / mínimo {fmt.money(k.value.target_cents)}</span>}
          </div>
          {k.review_reasons?.length > 0 && <div className="adm-callout adm-callout--warn" style={{ fontSize: '0.78rem', padding: '0.4rem 0.55rem' }}>{k.review_reasons.map((r) => <div key={r} style={{ marginBottom: '0.35rem' }}>{r}</div>)}</div>}
          {canAct && (
            <div className="adm-tile__actions">
              {(k.status === 'suggested' || k.status === 'needs_review') && (
                <Btn size="sm" variant="primary" busy={busy} onClick={() => {
                  const needs = k.status === 'needs_review' || over || !!k.value?.missing_cents;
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
              {(k.status === 'rejected' || k.status === 'needs_review') && <Btn size="sm" busy={busy} onClick={() => act(`/kits/${k.id}/regenerate/`, {}, 'Nova sugestão gerada')}>Gerar nova sugestão</Btn>}
              <Btn size="sm" variant="ghost" onClick={() => setSelected(k.id)}>Ver e trocar itens</Btn>
              {archiveBtn(k)}
              {canPurge && <Btn size="sm" variant="ghost" onClick={() => setDeleting(k.id)}>Excluir…</Btn>}
            </div>
          )}
        </article>
      );
    }
    const s = c as ShipmentCard;
    return (
      <article key={s.id} className="adm-tile" onClick={() => setSelected(s.id)} style={{ cursor: 'pointer' }}>
        <div className="adm-tile__top"><strong>{pick(s)} {s.number}</strong><Badge tone={s.kind === 'kit' ? 'info' : ''}>{s.kind_label}</Badge></div>
        <div>{s.customer}</div>
        <div className="adm-tile__meta"><span>{s.reference}</span><span>{s.items} {s.items === 1 ? 'item' : 'itens'}</span>{s.city && <span>{s.city}</span>}</div>
        {!['shipped', 'delivered', 'canceled'].includes(s.status) && <ShipOn shipOn={s.ship_on} delivery={s.expected_delivery_on} />}
        {s.box_refunded && <div className="adm-tile__meta"><Badge tone="danger">Box estornado: não enviar</Badge></div>}
        {s.tracking_code && <div className="adm-tile__meta"><span>{s.carrier} · {s.tracking_code}</span></div>}
        {s.status === 'divergent' && <div className="adm-callout adm-callout--warn" style={{ fontSize: '0.78rem', padding: '0.4rem 0.55rem' }}>
          Divergência: {s.divergences.map((d) => `${d.sku} ${d.kind} (${d.counted}/${d.expected})`).join(', ')}</div>}
        <div className="adm-tile__actions">
          <Btn size="sm" onClick={() => setSelected(s.id)}>Abrir expedição e conferir itens</Btn>
          {archiveBtn(s)}
        </div>
      </article>
    );
  };

  return (
    <div>
      {selected !== null && kind !== 'curation' && <FulfillmentDrawer key={`${kind}-${selected}`} kind={kind} id={selected}
        onClose={() => setSelected(null)} onChange={reload} />}
      {selected !== null && kind === 'curation' && <KitDrawer key={`kit-${selected}`} id={selected} onClose={() => setSelected(null)} onChange={reload} />}
      {deleting !== null && <DeleteTestDrawer kind="kits" id={deleting} onClose={() => setDeleting(null)}
        onDone={() => { setDeleting(null); reload(); }} />}
      <PageHeader title={archived ? `${META[kind].title} · arquivados` : META[kind].title}
        subtitle={archived ? 'Fora do board, mas guardados no histórico. “Voltar ao board” devolve o card.' : META[kind].subtitle}
        actions={<><input className="adm-search" type="search" placeholder="Buscar cliente, número, cão…" value={q} onChange={(e) => setQ(e.target.value)} />
          <Btn onClick={reload} busy={loading}>Atualizar</Btn>
          <Btn variant="ghost" onClick={() => setArchived((v) => !v)}>{archived ? 'Voltar ao board' : 'Ver arquivados'}</Btn></>} />
      <BulkBar sel={sel}>
        {kind === 'curation' && <Btn size="sm" variant="primary" busy={bulk.busy} disabled={!toApprove.length}
          title="Só sugestões dentro do teto. Kit que exige revisão ou passou do teto pede justificativa: aprove um a um."
          onClick={() => bulkPost(toApprove, (c) => `/kits/${c.id}/approve/`, 'Kits aprovados')}>Aprovar ({toApprove.length})</Btn>}
        {kind === 'curation' && <Btn size="sm" busy={bulk.busy} disabled={!toClose.length}
          onClick={() => bulkPost(toClose, (c) => `/kits/${c.id}/close/`, 'Kits fechados e estoque reservado')}>Fechar e reservar ({toClose.length})</Btn>}
        <Btn size="sm" variant="ghost" busy={bulk.busy} disabled={!toArchive.length}
          onClick={() => bulkPost(toArchive, (c) => `/${base}/${c.id}/${archived ? 'unarchive' : 'archive'}/`, archived ? 'De volta ao board' : 'Tirados do board')}>
          {archived ? 'Voltar ao board' : 'Tirar do board'} ({toArchive.length})</Btn>
      </BulkBar>
      {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : (
        <div className="adm-board" style={{ opacity: loading ? 0.6 : 1 }}>
          {COLUMNS[kind].map((col) => {
            const cards = filtered.filter((c) => col.statuses.includes(c.status));
            return (
              <section key={col.key} className="adm-col" aria-label={col.title}>
                <div className="adm-col__head"><h3>{canAct && cards.length > 0 && <input type="checkbox" aria-label={`Selecionar todos em ${col.title}`}
                  checked={cards.every((c) => sel.has(c.id))} onChange={(e) => sel.setMany(cards.map((c) => c.id), e.target.checked)} />}{' '}
                  <span className="adm-col__dot" style={{ background: col.color }} />{col.title}</h3><span className="adm-col__count">{cards.length}</span></div>
                {cards.length === 0 ? <div className="adm-col__empty">Nada aqui</div> : cards.map(renderCard)}
              </section>
            );
          })}
        </div>
      )}
    </div>
  );
}
