import { useMemo, useState } from 'react';
import { adminApi, type Campaign, type CampaignFunnel, type CampaignLead, useAdminApi } from '../api';
import { downloadBlob, downloadSvg, plaqueSvg, qrSvg, svgToPng } from '../qrArt';
import { Badge, BulkBar, Btn, Card, Drawer, EmptyState, ErrorBox, Field, fmt, Kpi, Loading, SelectAllBox, SelectBox, useAction, useAdmin, useBulk, useSelection } from '../ui';

/* ------------------------------------------------------------------ QR Code */

export function QrDrawer({ campaign, onClose }: { campaign: Campaign | null; onClose: () => void }) {
  const { toast } = useAdmin();
  const promo = campaign?.offer_preview.subscription_promo;
  const [text, setText] = useState<{ headline: string; subline: string; footer: string; note: string } | null>(null);
  const cur = text ?? {
    headline: promo ? `Assine o Club com ${promo}` : 'Conheça o PetVila Club',
    subline: campaign?.offer_preview.has_coupon ? 'e ganhe desconto na primeira compra da loja' : 'Boxes mensais com petiscos, brinquedos e cuidado para o seu cão',
    footer: 'Aponte a câmera do celular',
    note: (campaign?.qr_url || '').replace(/^https?:\/\//, ''),
  };
  const url = campaign?.qr_url || '';
  const svgQr = useMemo(() => (url ? qrSvg(url) : ''), [url]);
  const svgPlaque = useMemo(() => (url ? plaqueSvg(url, cur) : ''), [url, cur.headline, cur.subline, cur.footer, cur.note]); // eslint-disable-line react-hooks/exhaustive-deps
  const { busy, run } = useAction();
  if (!campaign) return null;
  const base = `qr-petvila-${campaign.qr_code}`;
  const png = (svg: string, width: number, name: string) => run(async () => downloadBlob(await svgToPng(svg, width), name), 'PNG baixado');
  const copy = (value: string) => navigator.clipboard?.writeText(value).then(() => toast('Link copiado'));
  const close = () => { setText(null); onClose(); };

  return (
    <Drawer open title={`QR Code · ${campaign.name}`} onClose={close} xl>
      <p className="adm-note" style={{ marginBottom: '1rem' }}>
        O QR abre <strong>{url.replace(/^https?:\/\//, '')}</strong>, registra a leitura e leva para <strong>{campaign.destination}</strong> com
        as UTMs da campanha. Se quiser mudar o destino depois, edite a campanha: a placa impressa continua valendo.
      </p>
      <div className="adm-grid adm-grid--2">
        <Card title="Placa pronta para imprimir" subtitle="Proporção A4 / A5. PNG de 2480 px (A4 a 300 dpi) ou SVG para a gráfica."
          actions={<span className="adm-row"><Btn size="sm" variant="primary" busy={busy} onClick={() => png(svgPlaque, 2480, `${base}-placa.png`)}>PNG</Btn>
            <Btn size="sm" onClick={() => downloadSvg(svgPlaque, `${base}-placa.svg`)}>SVG</Btn></span>}>
          <div className="adm-qr-preview adm-qr-preview--plaque" dangerouslySetInnerHTML={{ __html: svgPlaque }} />
          <div className="adm-form" style={{ marginTop: '0.75rem' }}>
            <Field label="Chamada" wide><input value={cur.headline} maxLength={66} onChange={(e) => setText({ ...cur, headline: e.target.value })} /></Field>
            <Field label="Texto de apoio" wide><input value={cur.subline} maxLength={110} onChange={(e) => setText({ ...cur, subline: e.target.value })} /></Field>
            <Field label="Rodapé" wide><input value={cur.footer} maxLength={34} onChange={(e) => setText({ ...cur, footer: e.target.value })} /></Field>
            <Field label="Frase final" hint="Linha menor embaixo do rodapé. Começa com o link; troque por uma frase ou deixe vazio." wide>
              <input value={cur.note} maxLength={60} onChange={(e) => setText({ ...cur, note: e.target.value })} /></Field>
          </div>
        </Card>
        <Card title="Só o QR Code" subtitle="Para aplicar em outra arte (banner, flyer, adesivo). PNG de 3000 px ou SVG."
          actions={<span className="adm-row"><Btn size="sm" variant="primary" busy={busy} onClick={() => png(svgQr, 3000, `${base}.png`)}>PNG</Btn>
            <Btn size="sm" onClick={() => downloadSvg(svgQr, `${base}.svg`)}>SVG</Btn></span>}>
          <div className="adm-qr-preview" dangerouslySetInnerHTML={{ __html: svgQr }} />
          <div className="adm-list" style={{ marginTop: '0.75rem' }}>
            <div className="adm-list__item"><span>Link do QR</span><span className="adm-row"><code>{url.replace(/^https?:\/\//, '')}</code><Btn size="sm" variant="ghost" onClick={() => copy(url)}>Copiar</Btn></span></div>
            <div className="adm-list__item"><span>Link para bio, posts e WhatsApp</span><Btn size="sm" variant="ghost" onClick={() => copy(campaign.link_url)}>Copiar</Btn></div>
          </div>
          <p className="adm-note" style={{ marginTop: '0.75rem' }}>
            Antes de imprimir, teste lendo o QR da tela com a câmera do celular. Na placa, deixe o QR com pelo menos
            10 cm de lado para leitura a 1 metro.
          </p>
        </Card>
      </div>
    </Drawer>
  );
}

/* ------------------------------------------------------------------ relatório */

export function FunnelKpis({ f }: { f: CampaignFunnel }) {
  return (
    <div className="adm-grid adm-grid--kpi">
      <Kpi label="Leituras do QR" value={fmt.num(f.scans)} hint={`${fmt.num(f.visits)} visitas · ${fmt.num(f.visitors)} pessoas`} />
      <Kpi label="Leads" value={fmt.num(f.leads)} hint={f.lead_rate !== null ? `${fmt.pct(f.lead_rate, 0)} de quem chegou` : undefined} />
      <Kpi label="Cadastros" value={fmt.num(f.signups)} />
      <Kpi label="Compraram ou assinaram" value={fmt.num(f.buyers)} hint={`${f.orders} pedidos · ${f.subscriptions} assinaturas`} />
      <Kpi label="Vendas" value={fmt.money(f.revenue_cents)} hint={f.subscriptions ? `assinaturas: ${fmt.money(f.subscriptions_revenue_cents)} (1ª mensalidade)` : undefined} />
      <Kpi label="Leads que não compraram" value={fmt.num(f.leads_not_bought)} tone={f.leads_not_bought ? 'warn' : undefined} />
    </div>
  );
}

export function ReportDrawer({ campaign, onClose }: { campaign: Campaign | null; onClose: () => void }) {
  const report = useAdminApi<{ funnel: CampaignFunnel }>(campaign ? `/admin/campaigns/${campaign.id}/report/` : null);
  if (!campaign) return null;
  return (
    <Drawer open title={`Relatório · ${campaign.name}`} onClose={onClose} xl>
      {report.error ? <ErrorBox error={report.error} retry={report.reload} /> : !report.data ? <Loading /> : (
        <>
          <FunnelKpis f={report.data.funnel} />
          {report.data.funnel.pending_orders > 0 && <p className="adm-note">{report.data.funnel.pending_orders} pedido(s) da campanha aguardando pagamento (ainda não contam como venda).</p>}
          {(report.data.funnel.daily || []).length > 0 && (
            <Card className="adm-section" title="Por dia" flush>
              <div className="adm-table-wrap"><table className="adm-table">
                <thead><tr><th>Dia</th><th className="r">Leituras do QR</th><th className="r">Visitas</th><th className="r">Leads</th></tr></thead>
                <tbody>{report.data.funnel.daily!.map((d) => (
                  <tr key={d.day}><td>{fmt.date(d.day)}</td><td className="r">{d.scans}</td><td className="r">{d.visits}</td><td className="r">{d.leads}</td></tr>
                ))}</tbody>
              </table></div>
            </Card>
          )}
          <div className="adm-section"><LeadsList campaign={campaign.id} onChanged={report.reload} /></div>
        </>
      )}
    </Drawer>
  );
}

/* ------------------------------------------------------------------ leads */

type LeadFilter = 'all' | 'not_bought' | 'bought' | 'gift';
const STATUS_TONE: Record<CampaignLead['status'], 'ok' | 'warn' | 'info' | ''> = { subscribed: 'ok', bought: 'ok', account: 'info', lead: 'warn' };

function csvCell(v: string | number): string {
  const s = String(v ?? '');
  return /[";\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}

function exportLeads(rows: CampaignLead[]) {
  const head = ['Data', 'Campanha', 'Nome', 'E-mail', 'WhatsApp', 'Aceita e-mail', 'Aceita WhatsApp', 'Situação',
    'Pedidos', 'Assinaturas', 'Vendas', 'Cupom', 'Brinde', 'Brinde entregue', 'Contatado em', 'Observações'];
  const lines = rows.map((r) => [
    new Date(r.created_at).toLocaleString('pt-BR'), r.campaign_name || '', r.name, r.email, r.phone,
    r.email_opt_in ? 'sim' : 'não', r.whatsapp_opt_in ? 'sim' : 'não', r.status_label, r.orders, r.subscriptions,
    (r.revenue_cents / 100).toFixed(2).replace('.', ','), r.coupon_code, r.gift, r.gift_delivered_at ? fmt.date(r.gift_delivered_at) : '',
    r.contacted_at ? fmt.date(r.contacted_at) : '', r.notes,
  ].map(csvCell).join(';'));
  downloadBlob(new Blob(['﻿' + [head.join(';'), ...lines].join('\r\n')], { type: 'text/csv;charset=utf-8' }),
    `leads-petvila-${new Date().toISOString().slice(0, 10)}.csv`);
}

export function LeadsList({ campaign, campaigns, onChanged }: { campaign?: number; campaigns?: Campaign[]; onChanged?: () => void }) {
  const { me } = useAdmin();
  const [filter, setFilter] = useState<LeadFilter>('all');
  const [camp, setCamp] = useState<string>(campaign ? String(campaign) : '');
  const [q, setQ] = useState('');
  const params = new URLSearchParams({ ...(camp ? { campaign: camp } : {}), ...(filter !== 'all' ? { status: filter } : {}), ...(q ? { q } : {}) });
  const data = useAdminApi<{ results: CampaignLead[]; counts: Record<LeadFilter, number> }>(`/admin/leads/?${params}`);
  const rows = data.data?.results ?? [];
  const sel = useSelection(rows.map((r) => r.id));
  const bulk = useBulk();
  const [open, setOpen] = useState<CampaignLead | null>(null);
  const canEdit = me.roles.includes('gestor') || me.roles.includes('atendimento') || me.is_superuser;
  const reload = () => { data.reload(); onChanged?.(); };
  const act = async (body: Record<string, unknown>, done: string) => {
    await bulk.run(sel.selected, (id) => adminApi.patch(`/leads/${id}/`, body), done);
    sel.clear();
    reload();
  };
  const counts = data.data?.counts;
  const label = (k: LeadFilter, t: string) => <>{t} {counts && <span className="adm-chip__n">{counts[k]}</span>}</>;

  return (
    <Card flush title={campaign ? 'Leads desta campanha' : undefined}
      actions={<Btn size="sm" onClick={() => exportLeads(sel.selected.length ? rows.filter((r) => sel.has(r.id)) : rows)} disabled={!rows.length}
        title="Planilha (CSV, abre no Excel) com a lista atual ou só os selecionados">⤓ Exportar{sel.selected.length ? ' selecionados' : ''}</Btn>}>
      <div className="adm-sales-bar" style={{ padding: '0.75rem 1rem' }}>
        <div className="adm-chips" role="tablist">
          {([['all', 'Todos'], ['not_bought', 'Não compraram'], ['bought', 'Compraram ou assinaram'], ['gift', 'Brinde a entregar']] as [LeadFilter, string][]).map(([k, t]) => (
            <button key={k} type="button" role="tab" aria-selected={filter === k} className={`adm-chip${filter === k ? ' is-active' : ''}`} onClick={() => setFilter(k)}>{label(k, t)}</button>
          ))}
        </div>
        {!campaign && campaigns && (
          <select value={camp} onChange={(e) => setCamp(e.target.value)} aria-label="Campanha">
            <option value="">Todas as campanhas</option>{campaigns.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
        )}
        <input className="adm-search" type="search" placeholder="Buscar nome, e-mail ou WhatsApp" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Buscar leads" />
      </div>
      {data.error ? <ErrorBox error={data.error} retry={data.reload} /> : !data.data ? <Loading /> : rows.length === 0 ? (
        <EmptyState title="Nenhum lead aqui">Quem ler o QR e deixar o contato no convite aparece nesta lista, com a campanha de origem.</EmptyState>
      ) : (
        <div className="adm-table-wrap">
          {canEdit && <BulkBar sel={sel}>
            <Btn size="sm" variant="primary" busy={bulk.busy} onClick={() => act({ contacted: true }, 'Marcados como contatados')}>Marcar contatado</Btn>
            <Btn size="sm" busy={bulk.busy} onClick={() => act({ gift_delivered: true }, 'Brinde marcado como entregue')}>Brinde entregue</Btn>
          </BulkBar>}
          <table className="adm-table">
            <thead><tr>{canEdit && <th className="adm-check"><SelectAllBox sel={sel} /></th>}<th>Lead</th><th>Contato</th>{!campaign && <th>Campanha</th>}<th>Situação</th><th className="r">Vendas</th><th>Contatado</th></tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id} className="is-click" onClick={() => setOpen(r)}>
                  {canEdit && <td className="adm-check"><SelectBox sel={sel} id={r.id} label={r.name} /></td>}
                  <td className="adm-cell-title">{r.name}<div className="adm-cell-sub">{new Date(r.created_at).toLocaleString('pt-BR', { dateStyle: 'short', timeStyle: 'short' })}</div></td>
                  <td>{r.email}<div className="adm-cell-sub">{r.phone || '—'} {r.whatsapp_opt_in && <Badge tone="ok">WhatsApp ok</Badge>} {r.email_opt_in && <Badge tone="ok">e-mail ok</Badge>}</div></td>
                  {!campaign && <td>{r.campaign_name || <span className="adm-muted">—</span>}</td>}
                  <td><Badge tone={STATUS_TONE[r.status]}>{r.status_label}</Badge>{r.gift && r.status === 'subscribed' && !r.gift_delivered_at && <div className="adm-cell-sub">brinde: {r.gift}</div>}</td>
                  <td className="r">{r.revenue_cents ? fmt.money(r.revenue_cents) : '—'}</td>
                  <td className="adm-cell-sub">{r.contacted_at ? fmt.date(r.contacted_at) : '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <LeadDrawer lead={open} canEdit={canEdit} canDelete={me.roles.includes('gestor') || me.is_superuser}
        onClose={() => setOpen(null)} onSaved={() => { setOpen(null); reload(); }} />
    </Card>
  );
}

function LeadDrawer({ lead, canEdit, canDelete, onClose, onSaved }: { lead: CampaignLead | null; canEdit: boolean; canDelete: boolean; onClose: () => void; onSaved: () => void }) {
  const [notes, setNotes] = useState<string | null>(null);
  const { busy, run } = useAction();
  if (!lead) return null;
  const close = () => { setNotes(null); onClose(); };
  const patch = (body: Record<string, unknown>, done: string) => run(async () => { await adminApi.patch(`/leads/${lead.id}/`, body); setNotes(null); onSaved(); }, done);
  const remove = () => {
    if (!window.confirm('Excluir este lead? Use quando a pessoa pedir para apagar os dados (LGPD).')) return;
    run(async () => { await adminApi.del(`/leads/${lead.id}/`); setNotes(null); onSaved(); }, 'Lead excluído');
  };
  return (
    <Drawer open title={lead.name} onClose={close}
      footer={canEdit ? <>{canDelete && <Btn variant="danger" onClick={remove}>Excluir (LGPD)</Btn>}<span className="adm-spacer" /><Btn onClick={close}>Fechar</Btn>
        <Btn variant="primary" busy={busy} onClick={() => patch({ notes: notes ?? lead.notes }, 'Lead salvo')}>Salvar</Btn></> : undefined}>
      <div className="adm-list">
        <div className="adm-list__item"><span>E-mail</span><strong>{lead.email}</strong></div>
        <div className="adm-list__item"><span>WhatsApp</span><span className="adm-row">{lead.phone || '—'}{lead.whatsapp_url && lead.whatsapp_opt_in && <a className="adm-btn adm-btn--sm" href={lead.whatsapp_url} target="_blank" rel="noreferrer">Abrir conversa</a>}</span></div>
        <div className="adm-list__item"><span>Aceita receber</span><span>{[lead.email_opt_in && 'e-mail', lead.whatsapp_opt_in && 'WhatsApp'].filter(Boolean).join(' e ') || 'só o benefício (sem ofertas)'}</span></div>
        <div className="adm-list__item"><span>Campanha</span><span>{lead.campaign_name || '—'}</span></div>
        <div className="adm-list__item"><span>Situação</span><Badge tone={STATUS_TONE[lead.status]}>{lead.status_label}</Badge></div>
        {lead.coupon_code && <div className="adm-list__item"><span>Cupom entregue</span><code>{lead.coupon_code}</code></div>}
        {lead.gift && <div className="adm-list__item"><span>Brinde se assinar</span><span>{lead.gift}{lead.gift_delivered_at ? ` · entregue ${fmt.date(lead.gift_delivered_at)}` : ''}</span></div>}
        <div className="adm-list__item"><span>Consentimento</span><span className="adm-cell-sub">aviso {lead.consent_version || '—'} · {new Date(lead.created_at).toLocaleString('pt-BR')}</span></div>
      </div>
      {!lead.whatsapp_opt_in && lead.phone && <p className="adm-note">Esta pessoa não autorizou ofertas por WhatsApp. Fale por lá só para entregar o benefício ou responder a ela.</p>}
      {canEdit && (
        <div className="adm-form" style={{ marginTop: '1rem' }}>
          <div className="adm-row adm-field--wide">
            <Btn size="sm" onClick={() => patch({ contacted: !lead.contacted_at }, lead.contacted_at ? 'Contato desmarcado' : 'Marcado como contatado')}>{lead.contacted_at ? 'Desmarcar contatado' : 'Marcar contatado'}</Btn>
            {lead.gift && <Btn size="sm" onClick={() => patch({ gift_delivered: !lead.gift_delivered_at }, 'Brinde atualizado')}>{lead.gift_delivered_at ? 'Brinde não entregue' : 'Brinde entregue'}</Btn>}
            {lead.whatsapp_opt_in && <Btn size="sm" variant="ghost" onClick={() => patch({ whatsapp_opt_in: false }, 'Saiu do WhatsApp')}>Pediu para sair do WhatsApp</Btn>}
            {lead.email_opt_in && <Btn size="sm" variant="ghost" onClick={() => patch({ email_opt_in: false }, 'Saiu do e-mail')}>Pediu para sair do e-mail</Btn>}
          </div>
          <Field label="Observações" wide><textarea value={notes ?? lead.notes} onChange={(e) => setNotes(e.target.value)} /></Field>
        </div>
      )}
    </Drawer>
  );
}
