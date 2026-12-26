import { useState, type FormEvent } from 'react';
import { adminApi, useAdminApi } from '../api';
import { BulkBar, Badge, Btn, Card, EmptyState, ErrorBox, Field, fmt, Kpi, Loading, PageHeader, SelectAllBox, SelectBox, useAction, useSelection } from '../ui';

interface TokenInfo { set: boolean; last4: string; from_env: boolean; unreadable: boolean }
interface MetaConfig {
  mode: 'test' | 'live'; pixel_enabled: boolean; capi_enabled: boolean; catalog_enabled: boolean; send_renewals: boolean;
  pixel_id: string; test_event_code: string; from_env: { pixel_id: boolean; test_event_code: boolean }; token: TokenInfo; graph_version: string;
  live_allowed: boolean; tracking_enabled: boolean; tester_link: string; catalog_url: string;
  checked_at: string | null; check_ok: boolean | null; check_message: string; updated_at: string | null; updated_by: string;
}
interface NameCount { name: string; count: number; net_cents: number }
interface RevenueRow { key: string; label: string; count: number; gross_cents: number; refunded_cents: number; net_cents: number }
interface Rate { visitors: number; buyers: number; rate: number | null }
interface Overview {
  config: MetaConfig; can_edit: boolean;
  status: { sent: number; failed: number; pending: number; skipped: number; last_sent_at: string | null; by_event: { name: string; sent: number; failed: number; pending: number; skipped: number }[] };
  indicators: {
    product_views: number; carts: number; checkouts: number; purchases: number; subscriptions: number; food_subscriptions: number; canceled_subscriptions: number;
    revenue: { rows: RevenueRow[]; gross_cents: number; refunded_cents: number; net_cents: number };
    conversion: { store: Rate; club: Rate }; origins: NameCount[]; campaigns: NameCount[];
  };
}
interface DeliveryRow {
  id: number; event: string; event_id: string; occurred_at: string; vertical: string; purchase_type: string; value_cents: number | null;
  reference: string; status: string; status_label: string; test: boolean; attempts: number; sent_at: string | null; next_attempt_at: string | null;
  message: string; trace_id: string; pixel_fired: boolean; can_reprocess: boolean;
}
interface DeliveryPage { results: DeliveryRow[]; total: number; page: number; pages: number; events: string[] }

const PERIODS = [[1, 'Hoje'], [7, '7 dias'], [30, '30 dias'], [90, '90 dias']] as const;
const EVENT: Record<string, string> = {
  ViewContent: 'Produto ou plano visto', Search: 'Busca', AddToCart: 'Pôs no carrinho', InitiateCheckout: 'Abriu o checkout', AddPaymentInfo: 'Escolheu o pagamento',
  Purchase: 'Compra confirmada', Subscribe: 'Nova assinatura', Lead: 'Contato deixado', CompleteRegistration: 'Cadastro concluído', SubscriptionRenewal: 'Renovação',
};
const TONE: Record<string, 'ok' | 'warn' | 'danger' | 'info' | ''> = { sent: 'ok', failed: 'danger', pending: 'warn', sending: 'info', skipped: '' };
const VERTICAL: Record<string, string> = { store: 'Store', club: 'Club' };

/** Marketing › Campanhas › Meta Ads: ligar o Pixel e a Conversions API, conferir os envios e ver de onde vêm as vendas. */
export default function MetaAds() {
  const [days, setDays] = useState<number>(7);
  const { data, error, loading, reload } = useAdminApi<Overview>(`/admin/meta-ads/?days=${days}`);
  if (error) return <ErrorBox error={error} retry={reload} />;
  if (!data) return <Loading />;
  const { config: c, status: s, indicators: i } = data;
  const on = c.pixel_enabled || c.capi_enabled;

  return (
    <div style={{ opacity: loading ? 0.6 : 1, transition: 'opacity 150ms' }}>
      <PageHeader title="Meta Ads" subtitle="Pixel e Conversions API para as campanhas no Facebook e no Instagram."
        actions={<>
          <div className="adm-chips" role="group" aria-label="Período">
            {PERIODS.map(([v, t]) => <button key={v} type="button" aria-pressed={days === v} className={`adm-chip${days === v ? ' is-active' : ''}`} onClick={() => setDays(v)}>{t}</button>)}
          </div>
          <Btn onClick={reload}>Atualizar</Btn>
        </>} />

      {!c.tracking_enabled && <p className="adm-callout adm-callout--warn" style={{ marginBottom: '1rem' }}>A medição está desligada: a loja não registra a origem das vendas e nada vai para a Meta{on && ', mesmo com o Pixel ou a Conversions API marcados'}.</p>}
      {c.tracking_enabled && !on && <p className="adm-callout" style={{ marginBottom: '1rem' }}>Só a medição interna está ligada: nada vai para a Meta e os clientes não veem aviso de cookies.</p>}
      {c.tracking_enabled && on && c.mode === 'test' && <p className="adm-callout adm-callout--warn" style={{ marginBottom: '1rem' }}>Modo Teste: só navegadores abertos pelo link de teste enviam eventos. A Conversions API vai com o código de teste; os clientes não veem nada.</p>}

      <div className="adm-grid adm-grid--kpi">
        <Kpi label="Pixel" value={c.pixel_enabled ? 'Ligado' : 'Desligado'} tone={c.pixel_enabled ? 'ok' : undefined} hint={c.pixel_id || 'sem ID'} />
        <Kpi label="Conversions API" value={c.capi_enabled ? 'Ligada' : 'Desligada'} tone={c.check_ok === false ? 'danger' : c.capi_enabled ? 'ok' : undefined}
          hint={c.check_ok === null ? 'conexão ainda não testada' : `${c.check_ok ? 'conexão certa' : 'com erro'} em ${fmt.dateTime(c.checked_at)}`} />
        <Kpi label="Eventos enviados" value={fmt.num(s.sent)} hint={s.last_sent_at ? `último em ${fmt.dateTime(s.last_sent_at)}` : 'nenhum envio ainda'} />
        <Kpi label="Na fila" value={fmt.num(s.pending)} tone={s.pending > 200 ? 'warn' : undefined} hint="saem em até 1 minuto" />
        <Kpi label="Falhas" value={fmt.num(s.failed)} tone={s.failed ? 'danger' : undefined} hint={s.skipped ? `${fmt.num(s.skipped)} não enviados de propósito` : undefined} />
      </div>
      {c.check_ok === false && <p className="adm-callout adm-callout--warn" style={{ marginTop: '0.8rem' }}>Resposta da Meta: {c.check_message}</p>}

      <Card className="adm-section" title="Resultados na loja" subtitle="Pessoas, pela medição própria do site; vendas e assinaturas, só com pagamento confirmado. Cancelado ou devolvido por inteiro não conta. Sem a equipe.">
        <div className="adm-grid adm-grid--kpi">
          <Kpi label="Viram um produto" value={fmt.num(i.product_views)} />
          <Kpi label="Carrinhos" value={fmt.num(i.carts)} />
          <Kpi label="Checkouts" value={fmt.num(i.checkouts)} />
          <Kpi label="Compras confirmadas" value={fmt.num(i.purchases)} hint={`Store: ${fmt.pct(i.conversion.store.rate)} de quem entrou`} />
          <Kpi label="Novas assinaturas" value={fmt.num(i.subscriptions)} hint={`Club: ${fmt.pct(i.conversion.club.rate)} de quem entrou${i.canceled_subscriptions ? ` · ${fmt.num(i.canceled_subscriptions)} já canceladas` : ''}`} />
          <Kpi label="Rações recorrentes novas" value={fmt.num(i.food_subscriptions)} />
        </div>
      </Card>
      <RevenueCard revenue={i.revenue} />
      <div className="adm-grid adm-grid--2 adm-section">
        <CountTable title="Origem das vendas e assinaturas" subtitle="Última origem conhecida em 30 dias." head="Origem" rows={i.origins} empty="Nenhuma venda no período" />
        <CountTable title="Campanhas que venderam" subtitle="Pelo utm_campaign do link do anúncio." head="Campanha" rows={i.campaigns} empty="Nenhuma venda com campanha no período" />
      </div>

      {data.can_edit && <ConfigForm key={c.updated_at || 'novo'} config={c} onSaved={reload} />}
      <CatalogCard config={c} canEdit={data.can_edit} onSaved={reload} />
      <History canEdit={data.can_edit} version={c.graph_version} />
    </div>
  );
}

function RevenueCard({ revenue: r }: { revenue: Overview['indicators']['revenue'] }) {
  return (
    <Card className="adm-section" flush title="Receita das vendas do período"
      subtitle="Cobranças pagas no período, menos o que foi devolvido ou contestado delas até hoje. A Meta não desconta estornos: compare as campanhas por aqui.">
      {!r.rows.length ? <EmptyState title="Nenhuma cobrança paga no período" /> : <div className="adm-table-wrap"><table className="adm-table">
        <thead><tr><th>Tipo</th><th className="r">Cobranças</th><th className="r">Recebido</th><th className="r">Devolvido</th><th className="r">Ficou com a loja</th></tr></thead>
        <tbody>
          {r.rows.map((x) => <tr key={x.key}><td>{x.label}</td><td className="r">{fmt.num(x.count)}</td><td className="r">{fmt.money(x.gross_cents)}</td><td className="r">{fmt.money(x.refunded_cents)}</td><td className="r">{fmt.money(x.net_cents)}</td></tr>)}
          <tr><td><strong>Total</strong></td><td /><td className="r">{fmt.money(r.gross_cents)}</td><td className="r">{fmt.money(r.refunded_cents)}</td><td className="r"><strong>{fmt.money(r.net_cents)}</strong></td></tr>
        </tbody>
      </table></div>}
    </Card>
  );
}

function CountTable({ title, subtitle, head, rows, empty }: { title: string; subtitle: string; head: string; rows: NameCount[]; empty: string }) {
  return (
    <Card flush title={title} subtitle={subtitle}>
      {!rows.length ? <EmptyState title={empty} /> : <div className="adm-table-wrap"><table className="adm-table">
        <thead><tr><th>{head}</th><th className="r">Vendas</th><th className="r">Receita líquida</th></tr></thead>
        <tbody>{rows.map((r) => <tr key={r.name}><td>{r.name}</td><td className="r">{fmt.num(r.count)}</td><td className="r">{fmt.money(r.net_cents)}</td></tr>)}</tbody>
      </table></div>}
    </Card>
  );
}

const ENV_HINT = 'Definido no servidor por variável de ambiente.';
const tokenHint = (t: TokenInfo) => (t.from_env ? `Definido no servidor (termina em ${t.last4}). Para trocar, altere META_CAPI_ACCESS_TOKEN.`
  : t.unreadable ? 'O token salvo não pode mais ser lido: a chave do servidor mudou. Cole de novo.'
    : t.set ? `Salvo, termina em ${t.last4}. Deixe vazio para manter.` : 'Ainda não informado.');

function ConfigForm({ config: c, onSaved }: { config: MetaConfig; onSaved: () => void }) {
  const [form, setForm] = useState({
    mode: c.mode, tracking_enabled: c.tracking_enabled, pixel_enabled: c.pixel_enabled, capi_enabled: c.capi_enabled, send_renewals: c.send_renewals,
    pixel_id: c.pixel_id, test_event_code: c.test_event_code, token: '',
  });
  const save = useAction();
  const test = useAction();
  const [result, setResult] = useState<{ ok: boolean; message: string } | null>(null);
  const set = <K extends keyof typeof form>(key: K, value: (typeof form)[K]) => setForm((f) => ({ ...f, [key]: value }));

  const submit = (e: FormEvent) => {
    e.preventDefault();
    // O que vem do servidor (variáveis de ambiente) não é gravado no painel.
    const { pixel_id, test_event_code, ...rest } = form;
    const body = { ...rest, ...(c.from_env.pixel_id ? {} : { pixel_id }), ...(c.from_env.test_event_code ? {} : { test_event_code }) };
    void save.run(async () => { await adminApi.post('/meta-ads/config/', body); onSaved(); }, 'Configuração salva');
  };
  const newLink = () => save.run(async () => { await adminApi.post('/meta-ads/config/', { new_tester_link: true }); onSaved(); }, 'Link de teste novo criado; o anterior parou de valer');

  return (
    <Card className="adm-section" title="Configuração" subtitle="Só o papel Gestor altera. O token fica cifrado no servidor e não aparece aqui depois de salvo."
      actions={<Btn busy={test.busy} onClick={() => test.run(async () => setResult(await adminApi.post('/meta-ads/test/')))}>Testar conexão</Btn>}>
      {result && <p className={`adm-callout ${result.ok ? '' : 'adm-callout--warn'}`} role="status" style={{ marginBottom: '1rem' }}>{result.message}</p>}
      <form onSubmit={submit}>
        <fieldset className="adm-meta__set">
          <legend>Ambiente</legend>
          <label className="adm-check"><input type="radio" name="mode" checked={form.mode === 'test'} onChange={() => set('mode', 'test')} /> Teste: só quem abre o link de teste</label>
          <label className="adm-check"><input type="radio" name="mode" checked={form.mode === 'live'} disabled={!c.live_allowed && c.mode !== 'live'} onChange={() => set('mode', 'live')} /> Produção: visitantes que aceitarem os cookies{!c.live_allowed && ' (exige o Asaas em produção)'}</label>
        </fieldset>
        <fieldset className="adm-meta__set">
          <legend>O que está ligado</legend>
          <label className="adm-check"><input type="checkbox" checked={form.tracking_enabled} onChange={(e) => set('tracking_enabled', e.target.checked)} /> Medição de origem e conversões (interna). Chave geral: sem ela, o Pixel e a Conversions API não funcionam</label>
          <label className="adm-check"><input type="checkbox" checked={form.pixel_enabled} onChange={(e) => set('pixel_enabled', e.target.checked)} /> Pixel (navegador)</label>
          <label className="adm-check"><input type="checkbox" checked={form.capi_enabled} onChange={(e) => set('capi_enabled', e.target.checked)} /> Conversions API (servidor)</label>
          <label className="adm-check"><input type="checkbox" checked={form.send_renewals} onChange={(e) => set('send_renewals', e.target.checked)} /> Enviar renovações, como evento próprio (nunca como compra nova)</label>
        </fieldset>
        <fieldset className="adm-meta__set">
          <legend>Dados da Meta</legend>
          <Field label="ID do Pixel (conjunto de dados)" hint={c.from_env.pixel_id ? ENV_HINT : 'Só números. Fica no Gerenciador de Eventos.'}><input inputMode="numeric" value={form.pixel_id} disabled={c.from_env.pixel_id} onChange={(e) => set('pixel_id', e.target.value)} /></Field>
          <Field label="Token da Conversions API" hint={tokenHint(c.token)}><input type="password" autoComplete="new-password" value={form.token} disabled={c.token.from_env} onChange={(e) => set('token', e.target.value)} /></Field>
          <Field label="Código de eventos de teste" hint={c.from_env.test_event_code ? ENV_HINT : 'Só vai nos envios do modo Teste. No modo Produção é ignorado.'}><input value={form.test_event_code} disabled={c.from_env.test_event_code} onChange={(e) => set('test_event_code', e.target.value)} /></Field>
        </fieldset>
        <div className="adm-row"><Btn type="submit" variant="primary" busy={save.busy}>Salvar</Btn>
          {c.updated_by && <span className="adm-muted">Última alteração: {c.updated_by}, {fmt.dateTime(c.updated_at)}</span>}</div>
      </form>
      {c.tester_link && <p className="adm-note" style={{ marginTop: '1rem' }}>Link de teste: <code className="adm-meta__link">{c.tester_link}</code>{' '}
        <Btn size="sm" onClick={() => copy(c.tester_link)}>Copiar</Btn> <Btn size="sm" variant="ghost" busy={save.busy} onClick={newLink}>Gerar outro</Btn><br />
        Abra no navegador que vai testar e aceite os cookies. Para sair do teste, abra a loja com <code>?meta_teste=sair</code>.</p>}
    </Card>
  );
}

const copy = (text: string) => { void navigator.clipboard?.writeText(text); };

interface CatalogInfo { total: number; ready: number; in_stock: number; missing_total: number; missing: { id: string; name: string; problems: string[] }[] }
function CatalogCard({ config: c, canEdit, onSaved }: { config: MetaConfig; canEdit: boolean; onSaved: () => void }) {
  const { data, error, reload } = useAdminApi<CatalogInfo>('/admin/meta-ads/catalog/');
  const [open, setOpen] = useState(false);
  const { busy, run } = useAction();
  const toggle = () => run(async () => { await adminApi.post('/meta-ads/config/', { catalog_enabled: !c.catalog_enabled }); onSaved(); },
    c.catalog_enabled ? 'Catálogo fora do ar' : 'Catálogo publicado');
  const newLink = () => {
    if (!window.confirm('O endereço atual para de funcionar na hora. Você vai precisar trocar no Gerenciador de Comércio. Gerar outro?')) return;
    void run(async () => { await adminApi.post('/meta-ads/config/', { new_catalog_link: true }); onSaved(); }, 'Endereço novo criado; troque no Gerenciador de Comércio');
  };
  return (
    <Card className="adm-section" title="Catálogo de produtos" subtitle="Arquivo que a Meta lê para os anúncios com produtos. Um item por variante, com o link que abre nela. Preço e estoque são os da loja na hora da leitura. Os planos do Club ficam de fora até a Meta confirmar que aceita."
      actions={canEdit && <Btn busy={busy} onClick={toggle}>{c.catalog_enabled ? 'Tirar do ar' : 'Publicar catálogo'}</Btn>}>
      {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : <>
        <p>{fmt.num(data.ready)} de {fmt.num(data.total)} itens prontos, {fmt.num(data.in_stock)} com estoque.{data.missing_total > 0 && <> {fmt.num(data.missing_total)} com algo faltando. <button type="button" className="adm-link" onClick={() => setOpen(!open)}>{open ? 'Esconder' : 'Ver quais'}</button></>}</p>
        {open && <ul className="adm-meta__missing">{data.missing.map((m) => <li key={m.id}>{m.name}: {m.problems.join(', ')}</li>)}</ul>}
        {c.catalog_url && <p className="adm-note">Endereço para o Gerenciador de Comércio: <code className="adm-meta__link">{c.catalog_url}</code> <Btn size="sm" onClick={() => copy(c.catalog_url)}>Copiar</Btn> <Btn size="sm" variant="ghost" busy={busy} onClick={newLink}>Gerar outro endereço</Btn></p>}
      </>}
    </Card>
  );
}

const STATUS = [['', 'Todos'], ['sent', 'Enviados'], ['pending', 'Na fila'], ['failed', 'Falhas'], ['skipped', 'Não enviados']] as const;
function History({ canEdit, version }: { canEdit: boolean; version: string }) {
  const [status, setStatus] = useState('');
  const [event, setEvent] = useState('');
  const [page, setPage] = useState(1);
  const { data, error, loading, reload } = useAdminApi<DeliveryPage>(`/admin/meta-ads/deliveries/?${new URLSearchParams({ status, event, page: String(page) })}`);
  const sel = useSelection((data?.results ?? []).filter((r) => r.can_reprocess).map((r) => r.id));
  const { busy, run } = useAction();
  const resend = (ids: number[]) => run(async () => { await adminApi.post('/meta-ads/reprocess/', { ids }); sel.clear(); reload(); }, 'Voltou para a fila');
  return (
    <Card className="adm-section" flush title="Histórico de envios"
      subtitle={`Conversions API ${version}. O que a Meta já recebeu não é reenviado, para não contar duas vezes; falhas podem ser reenviadas por até 6 dias.`}
      actions={<>
        <select aria-label="Evento" value={event} onChange={(e) => { setEvent(e.target.value); setPage(1); }}>
          <option value="">Todos os eventos</option>
          {(data?.events ?? []).map((n) => <option key={n} value={n}>{EVENT[n] || n}</option>)}
        </select>
        <div className="adm-chips" role="group" aria-label="Situação">
          {STATUS.map(([v, t]) => <button key={v} type="button" aria-pressed={status === v} className={`adm-chip${status === v ? ' is-active' : ''}`} onClick={() => { setStatus(v); setPage(1); }}>{t}</button>)}
        </div>
      </>}>
      {canEdit && <BulkBar sel={sel}><Btn size="sm" busy={busy} onClick={() => resend(sel.selected)}>Reenviar</Btn></BulkBar>}
      {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : !data.results.length ? <EmptyState title="Nenhum envio aqui">Os eventos aparecem depois de ligar a Conversions API.</EmptyState> : (
        <div className="adm-table-wrap" style={{ opacity: loading ? 0.6 : 1 }}><table className="adm-table">
          <thead><tr>{canEdit && <th><SelectAllBox sel={sel} disabled={!data.results.some((r) => r.can_reprocess)} /></th>}<th>Quando</th><th>Evento</th><th>Referência</th><th className="r">Valor</th><th>Situação</th><th>Detalhe</th></tr></thead>
          <tbody>{data.results.map((r) => (
            <tr key={r.id}>
              {canEdit && <td>{r.can_reprocess && <SelectBox sel={sel} id={r.id} label={r.event_id} />}</td>}
              <td>{fmt.dateTime(r.occurred_at)}</td>
              <td>{EVENT[r.event] || r.event}<br /><span className="adm-muted">{r.event}{r.vertical && ` · ${VERTICAL[r.vertical] || r.vertical}`}</span></td>
              <td>{r.reference || '—'}</td>
              <td className="r">{fmt.money(r.value_cents)}</td>
              <td><Badge tone={TONE[r.status]}>{r.status_label}</Badge>{r.test && <> <Badge tone="info">Teste</Badge></>}</td>
              <td className="adm-meta__detail">{r.message || (r.status === 'pending' ? 'Aguardando envio' : '—')}
                <br /><span className="adm-muted" title={`${r.event_id}${r.trace_id ? ` · ${r.trace_id}` : ''}`}>{r.attempts} {r.attempts === 1 ? 'tentativa' : 'tentativas'}{r.pixel_fired && ' · também pelo Pixel'}</span></td>
            </tr>
          ))}</tbody>
        </table></div>
      )}
      {data && data.pages > 1 && <div className="adm-row" style={{ padding: '0.75rem 1rem' }}>
        <Btn size="sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>Anterior</Btn><span className="adm-muted">Página {data.page} de {data.pages}</span>
        <Btn size="sm" disabled={page >= data.pages} onClick={() => setPage(page + 1)}>Próxima</Btn></div>}
    </Card>
  );
}
