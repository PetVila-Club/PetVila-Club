import { useState } from 'react';
import { Link } from 'react-router-dom';
import { type AbandonedCart, type FunnelStep, type SiteFunnel as FunnelData, useAdminApi } from '../api';
import { BarChart, ShareBar } from '../charts';
import { downloadBlob } from '../qrArt';
import { Badge, Btn, Card, Drawer, EmptyState, ErrorBox, fmt, Kpi, Loading, PageHeader } from '../ui';

const PERIODS = [[1, 'Hoje'], [7, '7 dias'], [30, '30 dias'], [90, '90 dias']] as const;
const DEVICE: Record<string, { name: string; color: string }> = {
  celular: { name: 'Celular', color: 'var(--s1)' }, computador: { name: 'Computador', color: 'var(--s2)' }, outro: { name: 'Outro', color: 'var(--s3)' },
};
const PAGE_NAME: Record<string, string> = {
  '/': 'Página inicial', '/store': 'Store (endereço antigo)', '/loja': 'Catálogo da loja', '/club': 'Club', '/sobre': 'Sobre', '/carrinho': 'Carrinho', '/checkout': 'Checkout',
  '/promocoes': 'Promoções', '/minha-vila': 'Minha Vila', '/pedido': 'Pedido confirmado', '/entrar': 'Entrar', '/cadastro': 'Cadastro', '/ajuda': 'Ajuda',
  '/assinatura/confirmada': 'Assinatura confirmada', '/pagamento/concluido': 'Volta do pagamento',
};
const pageName = (path: string) => PAGE_NAME[path] || (path.startsWith('/assinar/') ? `Assinar Vila ${path.charAt(9).toUpperCase()}${path.slice(10)}` : path);
const FIRST_CARTS = 10;
const plural = (n: number, one: string, many: string) => `${fmt.num(n)} ${n === 1 ? one : many}`;

/** Visão geral › Visitas e funil: quantas pessoas entram, até onde vão e o que ficou no carrinho. */
export default function SiteFunnel() {
  const [days, setDays] = useState<number>(7);
  const [open, setOpen] = useState<AbandonedCart | null>(null);
  const [allCarts, setAllCarts] = useState(false);
  const { data, error, loading, reload } = useAdminApi<FunnelData>(`/admin/site-funnel/?days=${days}`);

  if (error) return <ErrorBox error={error} retry={reload} />;
  if (!data) return <Loading />;
  const { kpis: k, carts } = data;
  const delta = k.people_before ? k.people / k.people_before - 1 : null;

  return (
    <div style={{ opacity: loading ? 0.6 : 1, transition: 'opacity 150ms' }}>
      <PageHeader title="Visitas e funil"
        subtitle={data.measuring_since ? `Medindo desde ${fmt.dateTime(data.measuring_since)}. Conta pessoas (navegadores), sem robôs nem a equipe.` : 'Quantas pessoas entram no site, até onde vão e o que fica no carrinho.'}
        actions={<>
          <div className="adm-chips" role="group" aria-label="Período">
            {PERIODS.map(([v, t]) => <button key={v} type="button" aria-pressed={days === v} className={`adm-chip${days === v ? ' is-active' : ''}`} onClick={() => setDays(v)}>{t}</button>)}
          </div>
          <Btn onClick={reload}>Atualizar</Btn>
        </>} />

      {!data.enabled && <p className="adm-callout adm-callout--warn" style={{ marginBottom: '1rem' }}>A medição está desligada em <Link to="/admin/configuracoes">Configurações</Link>. Nenhuma visita nova é registrada.</p>}

      <div className="adm-grid adm-grid--kpi">
        <Kpi label="Pessoas que entraram" value={fmt.num(k.people)} delta={delta} deltaLabel="vs. período anterior" hint={`${plural(k.visits, 'visita', 'visitas')} · ${plural(k.page_views, 'página vista', 'páginas vistas')}`} />
        <Kpi label="Compraram ou assinaram" value={fmt.num(k.buyers)} hint={k.conversion !== null ? `${fmt.pct(k.conversion)} de quem entrou` : undefined} />
        <Kpi label="Carrinhos abandonados" value={fmt.num(carts.count)} tone={carts.count ? 'warn' : undefined} hint={carts.rate !== null ? `${fmt.pct(carts.rate, 0)} dos carrinhos` : undefined} />
        <Kpi label="Valor abandonado" value={fmt.money(carts.value_cents)} hint={`${fmt.num(carts.with_contact)} com contato`} />
        <Kpi label="Com carrinho agora" value={fmt.num(carts.active_now)} hint="atividade na última hora" />
      </div>

      <div className="adm-grid adm-grid--2 adm-section">
        <Card title="Funil da loja" subtitle="Da visita ao pagamento de produtos."><Funnel steps={data.store_funnel} /></Card>
        <Card title="Funil do Club" subtitle="Da visita à assinatura de um box."><Funnel steps={data.club_funnel} /></Card>
      </div>
      {data.sales.unlinked > 0 && <p className="adm-note" style={{ marginTop: '0.6rem' }}>
        {plural(data.sales.unlinked, 'venda paga', 'vendas pagas')} do período não {data.sales.unlinked === 1 ? 'aparece' : 'aparecem'} no funil: navegador com bloqueador, compra da equipe ou feita antes da medição. O total certo de vendas está em <Link to="/admin/cobrancas">Vendas e cobranças</Link>.</p>}

      {days > 1 && <Card className="adm-section" title="Pessoas por dia">
        <BarChart labels={data.daily.map((d) => d.day)} xFormat={fmt.day} format={(v) => (Number.isInteger(v) ? fmt.num(v) : '')}
          series={[{ key: 'people', name: 'Pessoas', color: 'var(--s1)', values: data.daily.map((d) => d.people) }]} />
      </Card>}

      <Card className="adm-section" flush title="Carrinhos abandonados"
        subtitle="Com itens e parados há mais de 1 hora, do mais recente ao mais antigo. O contato aparece quando a pessoa entrou na conta, se identificou no checkout ou deixou o contato numa campanha. Valor pelo preço atual da loja."
        actions={<Btn size="sm" disabled={!carts.rows.length} onClick={() => exportCarts(carts.rows)}>⤓ Exportar</Btn>}>
        {!carts.rows.length ? <EmptyState title="Nenhum carrinho abandonado no período" /> : (
          <div className="adm-table-wrap"><table className="adm-table">
            <thead><tr><th>Última atividade</th><th>Produtos</th><th className="r">Valor</th><th>Parou em</th><th>Contato</th></tr></thead>
            <tbody>{(allCarts ? carts.rows : carts.rows.slice(0, FIRST_CARTS)).map((c) => (
              <tr key={c.id} className="is-click" onClick={() => setOpen(c)}>
                <td><button type="button" className="adm-link" onClick={(e) => { e.stopPropagation(); setOpen(c); }}>{fmt.dateTime(c.active_at)}</button></td>
                <td>{itemsText(c)}</td>
                <td className="r">{fmt.money(c.value_cents)}</td>
                <td><Badge tone={c.reached_checkout ? 'warn' : ''}>{c.reached_checkout ? 'Checkout' : 'Carrinho'}</Badge></td>
                <td>{c.contact ? <>{c.contact.name || c.contact.email}<br /><span className="adm-muted">{c.contact.email}</span></> : <span className="adm-muted">Não se identificou</span>}</td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
        {carts.rows.length > FIRST_CARTS && <p style={{ padding: '0.75rem 1rem' }}><Btn size="sm" onClick={() => setAllCarts(!allCarts)}>{allCarts ? 'Mostrar menos' : `Ver todos (${fmt.num(carts.rows.length)})`}</Btn></p>}
        {allCarts && carts.count > carts.rows.length && <p className="adm-note" style={{ padding: '0.75rem 1rem' }}>Mostrando os {carts.rows.length} mais recentes de {carts.count}.</p>}
      </Card>

      <div className="adm-grid adm-grid--2 adm-section">
        <Card flush title="De onde vieram" subtitle="Cada pessoa conta uma vez, pela primeira origem conhecida.">
          {!data.sources.length ? <EmptyState title="Sem visitas no período" /> : <div className="adm-table-wrap"><table className="adm-table">
            <thead><tr><th>Origem</th><th className="r">Pessoas</th><th className="r">Carrinho</th><th className="r">Compraram</th><th className="r">Vendas</th></tr></thead>
            <tbody>{data.sources.map((s) => <tr key={s.source}><td>{s.source}</td><td className="r">{fmt.num(s.people)}</td><td className="r">{fmt.num(s.cart)}</td><td className="r">{fmt.num(s.buyers)}</td><td className="r">{fmt.money(s.revenue_cents)}</td></tr>)}</tbody>
          </table></div>}
        </Card>
        <Card flush title="Produtos mais vistos">
          {!data.products.length ? <EmptyState title="Nenhum produto visto no período" /> : <div className="adm-table-wrap"><table className="adm-table">
            <thead><tr><th>Produto</th><th className="r">Pessoas</th><th className="r">Puseram no carrinho</th></tr></thead>
            <tbody>{data.products.map((p) => <tr key={p.id}><td>{p.name}</td><td className="r">{fmt.num(p.people)}</td><td className="r">{fmt.num(p.cart)}</td></tr>)}</tbody>
          </table></div>}
        </Card>
        <Card flush title="Páginas mais vistas" subtitle="Sem as páginas de produto.">
          {!data.pages.length ? <EmptyState title="Sem visitas no período" /> : <div className="adm-table-wrap"><table className="adm-table">
            <thead><tr><th>Página</th><th className="r">Pessoas</th><th className="r">Vezes vista</th></tr></thead>
            <tbody>{data.pages.map((p) => <tr key={p.path}><td title={p.path}>{pageName(p.path)}</td><td className="r">{fmt.num(p.people)}</td><td className="r">{fmt.num(p.views)}</td></tr>)}</tbody>
          </table></div>}
        </Card>
        <Card title="Aparelho">
          <ShareBar items={data.devices.map((d) => ({ ...(DEVICE[d.device] || DEVICE.outro), value: d.people }))} />
        </Card>
      </div>
      <CartDrawer cart={open} onClose={() => setOpen(null)} />
    </div>
  );
}

function Funnel({ steps }: { steps: FunnelStep[] }) {
  const top = steps[0]?.people || 0;
  return (
    <ol className="adm-funnel">
      {steps.map((s, i) => (
        <li key={s.key}>
          <span className="adm-funnel__label">{s.label}</span>
          <strong className="adm-funnel__value">{fmt.num(s.people)}</strong>
          <span className="adm-funnel__track"><span style={{ width: `${top ? (s.people / top) * 100 : 0}%` }} /></span>
          <span className="adm-funnel__rate">{i > 0 && s.rate != null ? `${fmt.pct(s.rate, 0)} do passo anterior` : ''}</span>
        </li>
      ))}
    </ol>
  );
}

const itemsText = (c: AbandonedCart) => c.items.map((i) => `${i.quantity} × ${i.name}`).join(', ') || 'Produto fora do catálogo';

function CartDrawer({ cart, onClose }: { cart: AbandonedCart | null; onClose: () => void }) {
  if (!cart) return null;
  const c = cart.contact;
  const digits = (c?.phone || '').replace(/\D/g, '');
  const whatsapp = digits.length >= 10 ? `https://wa.me/${digits.length <= 11 ? '55' : ''}${digits}` : '';
  return (
    <Drawer open title={`Carrinho de ${fmt.dateTime(cart.active_at)}`} onClose={onClose}>
      <div className="adm-list">
        {cart.items.map((i, n) => <div className="adm-list__item" key={n}><span>{i.quantity} × {i.name}{i.recurring && <> <Badge tone="info">recorrente</Badge></>}</span><span>{fmt.money(i.total_cents)}</span></div>)}
        <div className="adm-list__item"><strong>Total sem frete</strong><strong>{fmt.money(cart.value_cents)}</strong></div>
        <div className="adm-list__item"><span>Começou em</span><span>{fmt.dateTime(cart.created_at)}</span></div>
        <div className="adm-list__item"><span>Parou em</span><span>{cart.reached_checkout ? 'Checkout' : 'Carrinho'}</span></div>
        {c && <>
          <div className="adm-list__item"><span>Nome</span><span>{c.name || '—'}</span></div>
          <div className="adm-list__item"><span>E-mail</span><a className="adm-link" href={`mailto:${c.email}`}>{c.email}</a></div>
          <div className="adm-list__item"><span>WhatsApp</span>{whatsapp ? <a className="adm-link" href={whatsapp} target="_blank" rel="noreferrer">{c.phone}</a> : <span>{c.phone || '—'}</span>}</div>
          <div className="adm-list__item"><span>Aceita ofertas</span><Badge tone={c.marketing_opt_in ? 'ok' : 'warn'}>{c.marketing_opt_in ? 'Sim' : 'Não'}</Badge></div>
        </>}
      </div>
      <p className="adm-note" style={{ marginTop: '0.75rem' }}>
        {!c ? 'Esta pessoa não se identificou, então não há contato.' : c.marketing_opt_in ? 'Aceitou receber ofertas da PetVila.' : 'Não aceitou receber ofertas: fale só para ajudar com esta compra, sem promoção.'}
      </p>
    </Drawer>
  );
}

function csvCell(v: string | number): string {
  // Nome digitado pelo cliente não pode virar fórmula na planilha.
  const s = String(v ?? '').replace(/^([=+\-@\t\r])/, "'$1");
  return /[";\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}

function exportCarts(rows: AbandonedCart[]) {
  const head = ['Última atividade', 'Produtos', 'Valor', 'Parou em', 'Nome', 'E-mail', 'WhatsApp', 'Aceita ofertas'];
  const lines = rows.map((c) => [new Date(c.active_at).toLocaleString('pt-BR'), itemsText(c), (c.value_cents / 100).toFixed(2).replace('.', ','),
    c.reached_checkout ? 'Checkout' : 'Carrinho', c.contact?.name || '', c.contact?.email || '', c.contact?.phone || '',
    c.contact ? (c.contact.marketing_opt_in ? 'sim' : 'não') : ''].map(csvCell).join(';'));
  downloadBlob(new Blob(['\uFEFF' + [head.join(';'), ...lines].join('\r\n')], { type: 'text/csv;charset=utf-8' }),
    `carrinhos-abandonados-${new Date().toISOString().slice(0, 10)}.csv`);
}
