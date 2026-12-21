import { useState } from 'react';
import { adminApi, type Campaign, type Coupon, useAdminApi } from '../api';
import { Badge, BulkBar, Btn, Card, Drawer, EmptyState, ErrorBox, Field, fmt, Kpi, Loading, MoneyInput, PageHeader, SelectAllBox, SelectBox, statusTone, Tabs, useAction, useAdmin, useBulk, useSelection } from '../ui';

import { LeadsList, QrDrawer, ReportDrawer } from './CampaignQr';
import ClubAdvantage from './ClubAdvantage';
import RecurringFood from './RecurringFood';

type Tab = 'campaigns' | 'leads' | 'coupons' | 'recurring' | 'club';

export default function Campaigns() {
  const { me } = useAdmin();
  const [tab, setTab] = useState<Tab>('campaigns');
  const campaigns = useAdminApi<Campaign[]>('/admin/campaigns/');
  const coupons = useAdminApi<Coupon[]>('/admin/coupons/');
  const couponSel = useSelection((coupons.data ?? []).map((c) => c.id));
  const bulk = useBulk();
  const setCouponsActive = async (active: boolean) => {
    await bulk.run(couponSel.selected, (id) => adminApi.patch(`/coupons/${id}/`, { is_active: active }), active ? 'Cupons ativados' : 'Cupons desativados');
    couponSel.clear();
    coupons.reload();
  };
  const [camp, setCamp] = useState<Partial<Campaign> | null>(null);
  const [coupon, setCoupon] = useState<Partial<Coupon> | null>(null);
  const [qrFor, setQrFor] = useState<Campaign | null>(null);
  const [reportFor, setReportFor] = useState<Campaign | null>(null);
  const canEdit = me.can.marketing_edit;

  const totals = (campaigns.data || []).reduce((a, c) => ({
    budget: a.budget + c.budget_cents, spent: a.spent + c.spent_cents, revenue: a.revenue + c.stats.revenue_cents,
    orders: a.orders + c.stats.orders,
  }), { budget: 0, spent: 0, revenue: 0, orders: 0 });

  const today = new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10);
  const newCampaign = () => setCamp({ channel: 'instagram', status: 'planned', starts_on: today, budget_cents: 0, spent_cents: 0, target_subscriptions: 0,
    destination: '/planos', lead_capture: true, subscription_discount_bp: 0, subscription_discount_months: 0 });
  const newCoupon = (campaign?: number) => setCoupon({ kind: 'percent', percent_bp: 1000, amount_cents: 0, min_order_cents: 0, max_uses_per_customer: 1, is_active: true, valid_in_store: true, valid_in_club: false, club_months: 1, campaign: campaign ?? null });

  return (
    <div>
      <PageHeader title="Campanhas e cupons"
        subtitle="Planeje campanhas, gere o QR Code e o link de cada uma, acompanhe leads, investimento e retorno, e crie cupons. Cada cupom vale na loja avulsa, na assinatura do Club ou nas duas; na assinatura, você escolhe se o desconto é só na 1ª mensalidade ou em todas."
        actions={canEdit && tab !== 'recurring' && tab !== 'leads' && tab !== 'club' && (tab === 'campaigns'
          ? <Btn variant="primary" onClick={newCampaign}>Nova campanha</Btn>
          : <Btn variant="primary" onClick={() => newCoupon()}>Novo cupom</Btn>)} />

      <div className="adm-grid adm-grid--kpi">
        <Kpi label="Orçamento das campanhas" value={fmt.money(totals.budget)} />
        <Kpi label="Investido" value={fmt.money(totals.spent)} hint={totals.budget ? `${fmt.pct(totals.spent / totals.budget, 0)} do orçamento` : undefined} />
        <Kpi label="Vendas com cupom de campanha" value={fmt.money(totals.revenue)} hint={`${totals.orders} pedidos`} />
        <Kpi label="Retorno (ROAS)" value={totals.spent ? `${(totals.revenue / totals.spent).toFixed(2).replace('.', ',')}×` : '—'} />
      </div>

      <div className="adm-section"><Tabs value={tab} onChange={setTab} items={[{ value: 'campaigns', label: 'Campanhas' }, { value: 'leads', label: 'Leads' }, { value: 'coupons', label: 'Cupons' }, { value: 'recurring', label: 'Ração todo mês' }, { value: 'club', label: 'Vantagem do Club' }]} /></div>

      {tab === 'campaigns' && (campaigns.error ? <ErrorBox error={campaigns.error} retry={campaigns.reload} /> : !campaigns.data ? <Loading /> :
        campaigns.data.length === 0 ? <Card className="adm-section"><EmptyState title="Nenhuma campanha ainda">Cadastre a próxima ação (Instagram, influenciador, evento) com orçamento e cupom para medir o retorno.</EmptyState></Card> : (
          <div className="adm-grid adm-grid--3 adm-section">
            {campaigns.data.map((c) => (
              <Card key={c.id} title={c.name} subtitle={`${c.channel_label} · ${fmt.date(c.starts_on)}${c.ends_on ? ` a ${fmt.date(c.ends_on)}` : ''}`}
                actions={<Badge tone={c.status === 'active' ? 'ok' : statusTone(c.status)}>{c.status_label}</Badge>}>
                {c.objective && <p className="adm-note" style={{ marginBottom: '0.6rem' }}>{c.objective}</p>}
                {(c.funnel.scans > 0 || c.funnel.visits > 0 || c.funnel.leads > 0) && (
                  <div className="adm-funnel-mini">
                    <div><strong>{fmt.num(c.funnel.scans)}</strong><span>leituras do QR</span></div>
                    <div><strong>{fmt.num(c.funnel.leads)}</strong><span>leads</span></div>
                    <div><strong>{fmt.num(c.funnel.buyers)}</strong><span>compraram</span></div>
                  </div>
                )}
                <div className="adm-list">
                  <div className="adm-list__item"><span>Investido / orçamento</span><strong className="adm-num">{fmt.moneyShort(c.spent_cents)} / {fmt.moneyShort(c.budget_cents)}</strong></div>
                  {c.budget_cents > 0 && (
                    <div className="adm-share__bar" aria-hidden="true"><span style={{ flexGrow: Math.min(c.spent_cents, c.budget_cents), background: c.spent_cents > c.budget_cents ? 'var(--a-danger)' : 'var(--s1)' }} />
                      <span style={{ flexGrow: Math.max(0, c.budget_cents - c.spent_cents), background: 'transparent' }} /></div>
                  )}
                  <div className="adm-list__item"><span>Pedidos com cupom</span><strong className="adm-num">{c.stats.orders}</strong></div>
                  <div className="adm-list__item"><span>Vendas</span><strong className="adm-num">{fmt.money(c.stats.revenue_cents)}</strong></div>
                  <div className="adm-list__item"><span>ROAS · custo por pedido</span><strong className="adm-num">{c.stats.roas !== null ? `${c.stats.roas.toFixed(2).replace('.', ',')}×` : '—'} · {fmt.money(c.stats.cost_per_order_cents)}</strong></div>
                  {c.target_subscriptions > 0 && <div className="adm-list__item"><span>Meta de assinaturas</span><strong className="adm-num">{c.target_subscriptions}</strong></div>}
                  <div className="adm-list__item"><span>Cupons</span><span>{c.coupons.length ? c.coupons.map((cp) => <Badge key={cp.id} tone={cp.is_active ? 'info' : ''}>{cp.code}</Badge>) : <span className="adm-muted">nenhum</span>}</span></div>
                </div>
                <div className="adm-row" style={{ marginTop: '0.75rem' }}>
                  {c.qr_url && <Btn size="sm" variant="primary" onClick={() => setQrFor(c)}>QR Code</Btn>}
                  <Btn size="sm" onClick={() => setReportFor(c)}>Relatório</Btn>
                  {canEdit && <Btn size="sm" onClick={() => setCamp(c)}>Editar</Btn>}
                  {canEdit && <Btn size="sm" onClick={() => { setTab('coupons'); newCoupon(c.id); }}>Criar cupom</Btn>}
                </div>
                {c.utm_campaign && <p className="adm-note" style={{ marginTop: '0.5rem' }}>utm_campaign={c.utm_campaign}</p>}
              </Card>
            ))}
          </div>
        ))}

      {tab === 'recurring' && <RecurringFood />}
      {tab === 'club' && <ClubAdvantage />}

      {tab === 'leads' && <div className="adm-section"><LeadsList campaigns={campaigns.data || []} onChanged={campaigns.reload} /></div>}

      {tab === 'coupons' && (
        <Card className="adm-section" flush>
          {coupons.error ? <ErrorBox error={coupons.error} retry={coupons.reload} /> : !coupons.data ? <Loading /> : coupons.data.length === 0 ? (
            <EmptyState title="Nenhum cupom">Crie um cupom percentual, de valor fixo ou de frete grátis.</EmptyState>
          ) : (
            <div className="adm-table-wrap">
              {canEdit && <BulkBar sel={couponSel}>
                <Btn size="sm" variant="primary" busy={bulk.busy} onClick={() => setCouponsActive(true)}>Ativar</Btn>
                <Btn size="sm" busy={bulk.busy} onClick={() => setCouponsActive(false)}>Desativar</Btn>
              </BulkBar>}
              <table className="adm-table">
                <thead><tr>{canEdit && <th className="adm-check"><SelectAllBox sel={couponSel} /></th>}<th>Código</th><th>Desconto</th><th>Onde vale</th><th>Campanha</th><th>Validade</th><th className="r">Usos</th><th className="r">Vendas</th><th className="r">Desconto dado</th><th>Situação</th></tr></thead>
                <tbody>
                  {coupons.data.map((c) => (
                    <tr key={c.id} className={canEdit ? 'is-click' : ''} onClick={() => canEdit && setCoupon(c)}>
                      {canEdit && <td className="adm-check"><SelectBox sel={couponSel} id={c.id} label={c.code} /></td>}
                      <td className="adm-cell-title">{c.code}{c.description && <div className="adm-cell-sub">{c.description}</div>}</td>
                      <td>{c.summary}{c.min_order_cents > 0 && <div className="adm-cell-sub">mín. {fmt.money(c.min_order_cents)}</div>}</td>
                      <td>{c.valid_in_store && <Badge>Loja</Badge>} {c.valid_in_club && <Badge tone="info">Club</Badge>}</td>
                      <td>{c.campaign_name || <span className="adm-muted">—</span>}</td>
                      <td className="adm-cell-sub">{c.valid_until ? `até ${fmt.date(c.valid_until)}` : 'sem prazo'}</td>
                      <td className="r">{c.stats.uses}{c.max_uses ? ` / ${c.max_uses}` : ''}{c.stats.subscriptions > 0 && <div className="adm-cell-sub">{c.stats.subscriptions} no Club</div>}</td>
                      <td className="r">{fmt.money(c.stats.revenue_cents)}</td>
                      <td className="r">{fmt.money(c.stats.discount_cents)}</td>
                      <td><Badge tone={c.is_active ? 'ok' : ''}>{c.is_active ? 'Ativo' : 'Inativo'}</Badge></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}

      <CampaignDrawer draft={camp} coupons={coupons.data || []} onClose={() => setCamp(null)} onSaved={() => { setCamp(null); campaigns.reload(); }} />
      <QrDrawer campaign={qrFor} onClose={() => setQrFor(null)} />
      <ReportDrawer campaign={reportFor} onClose={() => setReportFor(null)} />
      <CouponDrawer draft={coupon} campaigns={campaigns.data || []} onClose={() => setCoupon(null)}
        onSaved={() => { setCoupon(null); coupons.reload(); campaigns.reload(); }} />
    </div>
  );
}

const DESTINATIONS = [{ value: '/planos', label: 'Página do Club (planos)' }, { value: '/', label: 'Início da loja' }, { value: '/loja', label: 'Loja (produtos)' }];

function CampaignDrawer({ draft, coupons, onClose, onSaved }: { draft: Partial<Campaign> | null; coupons: Coupon[]; onClose: () => void; onSaved: () => void }) {
  const { lookups } = useAdmin();
  const [d, setD] = useState<Partial<Campaign> | null>(null);
  const { busy, run } = useAction();
  const cur = d ?? draft;
  const set = (patch: Partial<Campaign>) => setD({ ...cur, ...patch });
  const save = () => run(async () => {
    const body = { ...cur };
    delete body.coupons; delete body.stats; delete body.funnel; delete body.offer_preview; delete body.qr_url; delete body.link_url;
    if (cur?.id) await adminApi.patch(`/campaigns/${cur.id}/`, body);
    else await adminApi.post('/campaigns/', body);
    setD(null);
    onSaved();
  }, 'Campanha salva');
  const remove = () => {
    if (!cur?.id || !window.confirm('Excluir esta campanha?')) return;
    run(async () => { await adminApi.del(`/campaigns/${cur.id}/`); setD(null); onSaved(); }, 'Campanha excluída');
  };
  const close = () => { setD(null); onClose(); };
  return (
    <Drawer open={!!draft} title={cur?.id ? 'Editar campanha' : 'Nova campanha'} onClose={close}
      footer={<>{cur?.id && <Btn variant="danger" onClick={remove}>Excluir</Btn>}<span className="adm-spacer" /><Btn onClick={close}>Cancelar</Btn><Btn variant="primary" busy={busy} onClick={save}>Salvar</Btn></>}>
      {cur && (
        <div className="adm-form">
          <Field label="Nome" wide><input value={cur.name || ''} onChange={(e) => set({ name: e.target.value })} placeholder="Ex.: Lançamento Vila Happy" /></Field>
          <Field label="Canal"><select value={cur.channel} onChange={(e) => set({ channel: e.target.value })}>
            {lookups?.campaign_channels.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}</select></Field>
          <Field label="Situação"><select value={cur.status} onChange={(e) => set({ status: e.target.value })}>
            {lookups?.campaign_statuses.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}</select></Field>
          <Field label="Início"><input type="date" value={cur.starts_on || ''} onChange={(e) => set({ starts_on: e.target.value })} /></Field>
          <Field label="Fim"><input type="date" value={cur.ends_on || ''} onChange={(e) => set({ ends_on: e.target.value || null })} /></Field>
          <Field label="Orçamento"><MoneyInput value={cur.budget_cents} onChange={(v) => set({ budget_cents: v ?? 0 })} /></Field>
          <Field label="Investido até agora" hint="Entra no resultado, rateado pelos meses da campanha."><MoneyInput value={cur.spent_cents} onChange={(v) => set({ spent_cents: v ?? 0 })} /></Field>
          <Field label="Meta de novas assinaturas"><input type="number" min={0} value={cur.target_subscriptions ?? 0} onChange={(e) => set({ target_subscriptions: Number(e.target.value) || 0 })} /></Field>
          <Field label="utm_campaign" hint="Gerado do nome se ficar vazio."><input value={cur.utm_campaign || ''} onChange={(e) => set({ utm_campaign: e.target.value })} /></Field>
          <Field label="Objetivo" wide><input value={cur.objective || ''} onChange={(e) => set({ objective: e.target.value })} /></Field>
          <Field label="Observações" wide><textarea value={cur.notes || ''} onChange={(e) => set({ notes: e.target.value })} /></Field>

          <h3 className="adm-field--wide" style={{ margin: '0.75rem 0 0' }}>QR Code e chegada na loja</h3>
          <Field label="Para onde o QR leva"><select value={DESTINATIONS.some((d) => d.value === (cur.destination || '/planos')) ? cur.destination || '/planos' : 'other'}
            onChange={(e) => set({ destination: e.target.value === 'other' ? '/loja/' : e.target.value })}>
            {DESTINATIONS.map((d) => <option key={d.value} value={d.value}>{d.label}</option>)}<option value="other">Outra página da loja…</option></select></Field>
          {!DESTINATIONS.some((d) => d.value === (cur.destination || '/planos')) && (
            <Field label="Caminho" hint="Ex.: /loja/bolinha-vila"><input value={cur.destination || ''} onChange={(e) => set({ destination: e.target.value })} /></Field>
          )}
          <Field label="Código do QR" hint="Fica no link: /q/código. Gerado sozinho; mudar depois de imprimir quebra a placa.">
            <input value={cur.qr_code || ''} onChange={(e) => set({ qr_code: e.target.value })} placeholder="ex.: ativacao" /></Field>
          <Field label="Desconto na assinatura do box" hint="Só para quem chega pela campanha e ainda não teve box.">
            <span className="adm-input-affix adm-input-affix--end"><input type="number" min={0} max={100} step={1} value={(cur.subscription_discount_bp || 0) / 100}
              onChange={(e) => set({ subscription_discount_bp: Math.round(Number(e.target.value) * 100) })} /><span>%</span></span></Field>
          {(cur.subscription_discount_bp || 0) > 0 && (
            <Field label="Por quanto tempo"><select value={cur.subscription_discount_months ?? 0} onChange={(e) => set({ subscription_discount_months: Number(e.target.value) })}>
              <option value={0}>Enquanto durar a assinatura</option><option value={1}>Só no primeiro box</option><option value={2}>2 primeiros meses</option><option value={3}>3 primeiros meses</option>
              <option value={6}>6 primeiros meses</option></select></Field>
          )}
          <label className="adm-check adm-field--wide"><input type="checkbox" checked={cur.lead_capture ?? true} onChange={(e) => set({ lead_capture: e.target.checked })} /> Convidar quem chega a deixar nome, WhatsApp e e-mail</label>
          {(cur.lead_capture ?? true) && <>
            <Field label="Cupom para quem deixar o contato" hint="Da loja avulsa (ex.: 10% nos produtos). Crie na aba Cupons.">
              <select value={cur.lead_coupon ?? ''} onChange={(e) => set({ lead_coupon: e.target.value ? Number(e.target.value) : null })}>
                <option value="">Sem cupom</option>{coupons.filter((c) => c.is_active).map((c) => <option key={c.id} value={c.id}>{c.code} · {c.summary}</option>)}</select></Field>
            <Field label="Brinde para quem assinar" hint="Opcional. Ex.: um petisco extra"><input value={cur.lead_gift || ''} onChange={(e) => set({ lead_gift: e.target.value })} /></Field>
            <Field label="Título do convite" hint="Vazio = texto padrão" wide><input value={cur.lead_title || ''} maxLength={120} onChange={(e) => set({ lead_title: e.target.value })} placeholder="Que bom te ver por aqui!" /></Field>
            <Field label="Texto do convite" hint="Vazio = montado com o cupom e o desconto" wide><input value={cur.lead_text || ''} maxLength={300} onChange={(e) => set({ lead_text: e.target.value })} placeholder={cur.offer_preview?.text} /></Field>
          </>}
        </div>
      )}
    </Drawer>
  );
}

function CouponDrawer({ draft, campaigns, onClose, onSaved }: { draft: Partial<Coupon> | null; campaigns: Campaign[]; onClose: () => void; onSaved: () => void }) {
  const [d, setD] = useState<Partial<Coupon> | null>(null);
  const { busy, run } = useAction();
  const cur = d ?? draft;
  const set = (patch: Partial<Coupon>) => setD({ ...cur, ...patch });
  const close = () => { setD(null); onClose(); };
  const save = () => run(async () => {
    const body = { ...cur };
    delete body.stats; delete body.summary;
    if (cur?.id) await adminApi.patch(`/coupons/${cur.id}/`, body);
    else await adminApi.post('/coupons/', body);
    setD(null);
    onSaved();
  }, 'Cupom salvo');
  const remove = () => {
    if (!cur?.id || !window.confirm('Excluir este cupom? Se já foi usado, desative em vez de excluir.')) return;
    run(async () => { await adminApi.del(`/coupons/${cur.id}/`); setD(null); onSaved(); }, 'Cupom excluído');
  };
  const toLocal = (iso: string | null | undefined) => (iso ? iso.slice(0, 16) : '');
  return (
    <Drawer open={!!draft} title={cur?.id ? `Cupom ${cur.code}` : 'Novo cupom'} onClose={close}
      footer={<>{cur?.id && <Btn variant="danger" onClick={remove}>Excluir</Btn>}<span className="adm-spacer" /><Btn onClick={close}>Cancelar</Btn><Btn variant="primary" busy={busy} onClick={save}>Salvar</Btn></>}>
      {cur && (
        <div className="adm-form">
          <Field label="Código" hint="O cliente digita no checkout. Maiúsculas, sem espaço."><input value={cur.code || ''} onChange={(e) => set({ code: e.target.value.toUpperCase().replace(/\s/g, '') })} placeholder="VILA10" /></Field>
          <Field label="Campanha"><select value={cur.campaign ?? ''} onChange={(e) => set({ campaign: e.target.value ? Number(e.target.value) : null })}>
            <option value="">Sem campanha</option>{campaigns.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field>
          <div className="adm-field--wide">
            <span className="adm-field__label">Onde o cupom vale</span>
            <label className="adm-check"><input type="checkbox" checked={cur.valid_in_store ?? true} onChange={(e) => set({ valid_in_store: e.target.checked })} /> Loja avulsa (produtos)</label>
            <label className="adm-check"><input type="checkbox" checked={!!cur.valid_in_club} onChange={(e) => set({ valid_in_club: e.target.checked, ...(e.target.checked && cur.kind === 'free_shipping' ? { kind: 'percent' } : {}) })} /> Assinatura do Club (mensalidade do box)</label>
          </div>
          {cur.valid_in_club && (
            <Field label="Na assinatura, o desconto vale" hint="Depois, a mensalidade volta ao valor normal sozinha." wide>
              <select value={cur.club_months ?? 1} onChange={(e) => set({ club_months: Number(e.target.value) })}>
                <option value={1}>Só na primeira mensalidade</option><option value={0}>Em todas as mensalidades (enquanto durar a assinatura)</option>
                <option value={2}>Nas 2 primeiras mensalidades</option><option value={3}>Nas 3 primeiras mensalidades</option><option value={6}>Nas 6 primeiras mensalidades</option>
              </select></Field>
          )}
          <Field label="Tipo"><select value={cur.kind} onChange={(e) => set({ kind: e.target.value })}>
            <option value="percent">Percentual (%)</option><option value="fixed">Valor fixo{cur.valid_in_club ? ' (por box, na mensalidade)' : ''}</option>{!cur.valid_in_club && <option value="free_shipping">Frete grátis</option>}</select></Field>
          {cur.kind === 'percent' && (
            <Field label="Percentual"><span className="adm-input-affix adm-input-affix--end">
              <input type="number" step="0.5" value={(cur.percent_bp || 0) / 100} onChange={(e) => set({ percent_bp: Math.round(Number(e.target.value) * 100) })} /><span>%</span></span></Field>
          )}
          {cur.kind === 'fixed' && <Field label="Valor do desconto"><MoneyInput value={cur.amount_cents} onChange={(v) => set({ amount_cents: v ?? 0 })} /></Field>}
          {cur.kind === 'percent' && <Field label="Desconto máximo" hint="Opcional"><MoneyInput value={cur.max_discount_cents} onChange={(v) => set({ max_discount_cents: v })} /></Field>}
          <Field label={cur.valid_in_club && !(cur.valid_in_store ?? true) ? 'Mensalidade mínima' : 'Pedido mínimo (produtos)'}><MoneyInput value={cur.min_order_cents} onChange={(v) => set({ min_order_cents: v ?? 0 })} /></Field>
          <Field label="Válido a partir de"><input type="datetime-local" value={toLocal(cur.valid_from)} onChange={(e) => set({ valid_from: e.target.value || null })} /></Field>
          <Field label="Válido até"><input type="datetime-local" value={toLocal(cur.valid_until)} onChange={(e) => set({ valid_until: e.target.value || null })} /></Field>
          <Field label="Limite total de usos" hint="Vazio = sem limite"><input type="number" min={1} value={cur.max_uses ?? ''} onChange={(e) => set({ max_uses: e.target.value ? Number(e.target.value) : null })} /></Field>
          <Field label="Usos por cliente"><input type="number" min={0} value={cur.max_uses_per_customer ?? 1} onChange={(e) => set({ max_uses_per_customer: Number(e.target.value) || 0 })} /></Field>
          <Field label="Descrição interna" wide><input value={cur.description || ''} onChange={(e) => set({ description: e.target.value })} /></Field>
          <label className="adm-check adm-field--wide"><input type="checkbox" checked={!!cur.first_order_only} onChange={(e) => set({ first_order_only: e.target.checked })} /> Só na primeira compra do cliente{cur.valid_in_club ? ' (no Club: só para quem ainda não teve box)' : ''}</label>
          {(cur.valid_in_store ?? true) && <label className="adm-check adm-field--wide"><input type="checkbox" checked={!!cur.combine_with_member_price} onChange={(e) => set({ combine_with_member_price: e.target.checked })} /> Na loja, vale também para membros do Club (desconto em cima do preço de membro)</label>}
          <label className="adm-check adm-field--wide"><input type="checkbox" checked={cur.is_active ?? true} onChange={(e) => set({ is_active: e.target.checked })} /> Ativo</label>
        </div>
      )}
    </Drawer>
  );
}
