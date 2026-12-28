import { useCallback, useEffect, useState } from 'react';
import { Navigate, NavLink, Route, Routes, useLocation } from 'react-router-dom';
import { ApiError } from '../api/client';
import { storeUrl } from '../lib/hosts';
import { Logo } from '../components/Brand';
import { adminApi, adminSession, type AdminMe, type Lookups } from './api';
import './admin.css';
import AgentApprovals from './pages/AgentApprovals';
import Alerts from './pages/Alerts';
import Audit from './pages/Audit';
import Boards from './pages/Boards';
import ShortcutIcons from './pages/ShortcutIcons';
import MetaAds from './pages/MetaAds';
import SiteFunnel from './pages/SiteFunnel';
import Banners, { BANNER_SECTIONS } from './pages/Banners';
import BoxTemplates from './pages/BoxTemplates';
import Campaigns from './pages/Campaigns';
import Centers from './pages/Centers';
import LabelDrafts from './pages/LabelDrafts';
import PhotoImport from './pages/PhotoImport';
import PlanPricing from './pages/PlanPricing';
import ProductPricing from './pages/ProductPricing';
import FinanceOverview from './pages/FinanceOverview';
import { CommunityCarouselAdmin, CommunityReview } from './pages/Community';
import CostHistory from './pages/CostHistory';
import Costs from './pages/Costs';
import Customers from './pages/Customers';
import Dashboard from './pages/Dashboard';
import Emails from './pages/Emails';
import Finance from './pages/Finance';
import Incidents from './pages/Incidents';
import LabelPrinter from './pages/LabelPrinter';
import ShippingLabels from './pages/ShippingLabels';
import ShippingPackages from './pages/ShippingPackages';
import { StationPill } from './printing/StationPill';
import Payments from './pages/Payments';
import Plans from './pages/Plans';
import Products from './pages/Products';
import Projection from './pages/Projection';
import Food from './pages/Food';
import CostCentral from './pages/purchasing/CostCentral';
import Invoices from './pages/purchasing/Invoices';
import Payables from './pages/purchasing/Payables';
import StockValuation from './pages/purchasing/StockValuation';
import Suppliers from './pages/purchasing/Suppliers';
import Reviews from './pages/Reviews';
import Settings from './pages/Settings';
import Stock from './pages/Stock';
import Subscriptions from './pages/Subscriptions';
import Support from './pages/Support';
import Taxonomy from './pages/Taxonomy';
import Contacts from './pages/Contacts';
import ClubAdmission from './pages/ClubAdmission';
import Crm, { Waitlist } from './pages/Crm';
import Team from './pages/Team';
import { AdminContext, Loading, Section, type SectionTab, useToasts } from './ui';

interface NavItem { to: string; label: string; icon: string; show?: (me: AdminMe) => boolean }

/** Seções com abas: telas pequenas ou parecidas ficam juntas num só item do menu. */
const SECTIONS: Record<string, SectionTab[]> = {
  planos: [
    { path: '', label: 'Boxes e preços', element: <Plans /> },
    { path: 'modelos', label: 'Modelos de box', element: <BoxTemplates />, show: (me) => !!me.can.stock_view },
    { path: 'vagas', label: 'Vagas do Club', element: <ClubAdmission />, show: (me) => me.can.marketing_view || me.can.operations || me.can.plans_edit },
  ],
  campanhas: [
    { path: '', label: 'Campanhas e cupons', element: <Campaigns />, show: (me) => me.can.marketing_view },
    { path: 'crm', label: 'CRM', element: <Crm />, show: (me) => me.can.marketing_view },
    { path: 'lista-de-espera', label: 'Lista de espera', element: <Waitlist />, show: (me) => me.can.marketing_view },
    { path: 'meta-ads', label: 'Meta Ads', element: <MetaAds />, show: (me) => me.can.marketing_view },
  ],
  home: [
    { path: '', label: 'Resumo', element: <Dashboard /> },
    { path: 'funil', label: 'Visitas e funil', element: <SiteFunnel />, show: (me) => me.can.marketing_view },
    { path: 'alertas', label: 'Alertas', element: <Alerts /> },
  ],
  expedicao: [
    { path: '', label: 'Envios', element: <Boards kind="shipping" /> },
    { path: 'ocorrencias', label: 'Ocorrências', element: <Incidents />, show: (me) => !!me.can.incidents_view },
    { path: 'embalagens', label: 'Embalagens', element: <ShippingPackages />, show: (me) => !!me.can.packages_view },
    { path: 'etiquetas', label: 'Etiquetas', element: <ShippingLabels />, show: (me) => !!me.can.packages_view },
    { path: 'impressora', label: 'Impressora', element: <LabelPrinter />, show: (me) => !!me.can.label_print },
  ],
  clientes: [
    { path: '', label: 'Clientes', element: <Customers />, show: (me) => !!me.can.customers_view },
    { path: 'assinantes', label: 'Assinantes', element: <Subscriptions /> },
  ],
  atendimento: [
    { path: '', label: 'Atendimento', element: <Support />, show: (me) => !!me.can.support_view },
    { path: 'avaliacoes', label: 'Avaliações', element: <Reviews />, show: (me) => !!me.can.reviews_view },
  ],
  produtos: [
    { path: '', label: 'Produtos e estoque', element: <Products /> },
    { path: 'racoes', label: 'Rações', element: <Food /> },
    { path: 'lotes', label: 'Lotes e movimentos', element: <Stock />, show: (me) => !!me.can.stock_view },
    { path: 'fotos', label: 'Importar fotos', element: <PhotoImport />, show: (me) => !!me.can.catalog_edit },
    { path: 'descricoes', label: 'Descrições pelo rótulo', element: <LabelDrafts />, show: (me) => !!me.can.catalog_edit },
  ],
  // Financeiro (PDR de 12/12/2026): as abas novas entram aqui conforme as etapas ficam prontas.
  financeiro: [
    { path: '', label: 'Visão geral', element: <FinanceOverview /> },
    { path: 'resultado', label: 'Resultado do mês', element: <Finance /> },
    { path: 'custos', label: 'Custos', element: <Costs /> },
    { path: 'centros', label: 'Centros de resultado', element: <Centers /> },
    { path: 'assinaturas', label: 'Preço dos boxes', element: <PlanPricing /> },
    { path: 'produtos', label: 'Preço dos produtos', element: <ProductPricing /> },
    { path: 'projecao', label: 'Simulador', element: <Projection /> },
    { path: 'historico', label: 'Histórico', element: <CostHistory /> },
    { path: 'contas-a-pagar', label: 'Contas a pagar', element: <Payables />, show: (me) => !!me.can.payables },
  ],
  // Compras via NF-e (13/12/2026): notas de compra, fornecedores e a Central de Custos.
  compras: [
    { path: '', label: 'Notas fiscais', element: <Invoices />, show: (me) => !!me.can.purchasing_view },
    { path: 'fornecedores', label: 'Fornecedores', element: <Suppliers />, show: (me) => !!me.can.purchasing_view },
    { path: 'custos', label: 'Custos e aquisições', element: <CostCentral />, show: (me) => !!me.can.costs_central },
    { path: 'estoque-valorizado', label: 'Estoque valorizado', element: <StockValuation />, show: (me) => !!me.can.costs_central || !!me.can.purchasing_receive },
  ],
  configuracoes: [
    { path: '', label: 'Operação e integrações', element: <Settings /> },
    { path: 'categorias', label: 'Categorias e atributos', element: <Taxonomy /> },
    { path: 'contatos', label: 'E-mails de contato', element: <Contacts /> },
  ],
  comunidade: [
    { path: '', label: 'Carrossel da loja', element: <CommunityCarouselAdmin /> },
    { path: 'aprovar', label: 'Para aprovar', element: <CommunityReview /> },
  ],
  // Banners da store: uma aba por seção da loja (a Home continua em /admin/banners).
  banners: [...BANNER_SECTIONS.map((s) => ({ path: s.path, label: s.label, element: <Banners key={s.value} section={s.value} /> })), { path: 'icones', label: 'Ícones dos atalhos', element: <ShortcutIcons /> }],
  equipe: [
    { path: '', label: 'Equipe e acessos', element: <Team /> },
    { path: 'aprovacoes', label: 'Aprovações dos agentes', element: <AgentApprovals /> },
  ],
};

/** Item do menu de uma seção com abas aparece se alguma aba estiver liberada. */
const anyTab = (key: string) => (me: AdminMe) => SECTIONS[key].some((t) => !t.show || t.show(me));

const NAV: { group: string; items: NavItem[] }[] = [
  { group: '', items: [{ to: '/admin', label: 'Visão geral', icon: '◎' }] },
  {
    group: 'Operação',
    items: [
      { to: '/admin/pedidos', label: 'Pedidos', icon: '▤' },
      { to: '/admin/curadoria', label: 'Curadoria', icon: '✦' },
      { to: '/admin/expedicao', label: 'Expedição', icon: '➜' },
      { to: '/admin/compras', label: 'Compras', icon: '⇩', show: anyTab('compras') },
    ],
  },
  {
    group: 'Clientes',
    items: [
      { to: '/admin/clientes', label: 'Clientes', icon: '☻', show: anyTab('clientes') },
      { to: '/admin/atendimento', label: 'Atendimento', icon: '✆', show: anyTab('atendimento') },
    ],
  },
  {
    group: 'Catálogo',
    items: [
      { to: '/admin/produtos', label: 'Produtos', icon: '▦' },
      { to: '/admin/planos', label: 'Boxes e preços', icon: '▣' },
    ],
  },
  {
    group: 'Marketing',
    items: [
      { to: '/admin/campanhas', label: 'Campanhas, CRM e espera', icon: '✚', show: anyTab('campanhas') },
      { to: '/admin/banners', label: 'Banners da store', icon: '▭' },
      { to: '/admin/comunidade', label: 'Fotos da Vila', icon: '❤' },
      { to: '/admin/emails', label: 'E-mails', icon: '✉', show: (me) => !!me.can.emails_view },
    ],
  },
  {
    group: 'Financeiro',
    items: [
      { to: '/admin/cobrancas', label: 'Vendas e cobranças', icon: '$', show: (me) => !!me.can.payments_view },
      { to: '/admin/financeiro', label: 'Financeiro', icon: '≋', show: (me) => me.can.finance },
    ],
  },
  {
    group: 'Configurações',
    items: [
      { to: '/admin/configuracoes', label: 'Configurações', icon: '⚙' },
      { to: '/admin/equipe', label: 'Equipe e acessos', icon: '☺', show: (me) => !!me.can.team_manage },
      { to: '/admin/auditoria', label: 'Auditoria', icon: '⌕', show: (me) => me.can.finance },
    ],
  },
];

/** Endereços antigos do menu levam para a aba nova (favoritos e links continuam funcionando). */
const OLD_PATHS: Record<string, string> = {
  ocorrencias: '/admin/expedicao/ocorrencias',
  assinantes: '/admin/clientes/assinantes',
  avaliacoes: '/admin/atendimento/avaliacoes',
  estoque: '/admin/produtos/lotes',
  resultado: '/admin/financeiro/resultado',
  'resultado/custos': '/admin/financeiro/custos',
  'resultado/projecao': '/admin/financeiro/projecao',
  custos: '/admin/financeiro/custos',
  projecao: '/admin/financeiro/projecao',
  categorias: '/admin/configuracoes/categorias',
  aprovacoes: '/admin/equipe/aprovacoes',
};

const ROLE_LABEL: Record<string, string> = {
  gestor: 'Gestor', curador: 'Curadoria', operacao: 'Operação', atendimento: 'Atendimento', financeiro: 'Financeiro',
};

export default function AdminApp() {
  const location = useLocation();
  const [me, setMe] = useState<AdminMe | null>(null);
  const [checking, setChecking] = useState(() => !!(adminSession.tokens.access || adminSession.tokens.refresh));
  const [lookups, setLookups] = useState<Lookups | null>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const { toast, view: toasts } = useToasts();

  useEffect(() => {
    document.body.classList.add('adm-body');
    const prevTitle = document.title;
    document.title = 'Gestão · PetVila Club';
    return () => {
      document.body.classList.remove('adm-body');
      document.title = prevTitle;
    };
  }, []);

  const reloadLookups = useCallback(() => {
    adminApi.get<Lookups>('/lookups/').then(setLookups).catch(() => undefined);
  }, []);

  const loadMe = useCallback(async () => {
    try {
      const data = await adminApi.get<AdminMe>('/me/');
      setMe(data);
      reloadLookups();
    } catch (err) {
      if (err instanceof ApiError && (err.status === 401 || err.status === 403)) adminSession.tokens.clear();
      setMe(null);
    } finally {
      setChecking(false);
    }
  }, [reloadLookups]);

  useEffect(() => { if (checking) loadMe(); }, [checking, loadMe]);

  const logout = useCallback(() => {
    adminSession.tokens.clear();
    setMe(null);
    setLookups(null);
  }, []);

  useEffect(() => { setMenuOpen(false); }, [location.pathname]);

  if (checking) return <div className="adm adm-center"><Loading /></div>;
  if (!me) return <AdminLogin onSignedIn={loadMe} />;

  return (
    <AdminContext.Provider value={{ me, lookups, reloadLookups, toast }}>
      <div className={`adm adm-shell ${menuOpen ? 'is-menu-open' : ''}`}>
        <aside className="adm-side">
          <div className="adm-side__brand">
            <Logo height="1.9rem" tone="light" />
            <span>Gestão</span>
          </div>
          <nav aria-label="Painel">
            {NAV.map((g) => {
              const items = g.items.filter((it) => !it.show || it.show(me));
              if (!items.length) return null;
              return (
                <div key={g.group || 'home'} className="adm-side__group">
                  {g.group && <span className="adm-side__label">{g.group}</span>}
                  {items.map((it) => (
                    <NavLink key={it.to} to={it.to} end={it.to === '/admin'}
                      className={({ isActive }) => `adm-side__link${isActive || (it.to === '/admin' && ['/admin/alertas', '/admin/funil'].includes(location.pathname)) ? ' active' : ''}`}>
                      <span aria-hidden="true" className="adm-side__icon">{it.icon}</span>{it.label}
                    </NavLink>
                  ))}
                </div>
              );
            })}
          </nav>
          <div className="adm-side__foot">
            {me.is_superuser && <a href="/painel/" className="adm-side__link adm-side__link--muted" title="Acesso de emergência, só superusuário">Painel técnico (emergência) ↗</a>}
            <a href={storeUrl()} className="adm-side__link adm-side__link--muted">Ver a loja ↗</a>
            <div className="adm-side__user">
              <strong>{me.name}</strong>
              <span>{me.is_superuser ? 'Administrador' : me.roles.map((r) => ROLE_LABEL[r] || r).join(', ')}</span>
              <button type="button" className="adm-link" onClick={logout}>Sair</button>
            </div>
          </div>
        </aside>
        <div className="adm-main">
          <div className="adm-topbar">
            <button type="button" className="adm-icon-btn" aria-label="Menu" onClick={() => setMenuOpen((v) => !v)}>☰</button>
            <Logo height="1.5rem" />
          </div>
          <main className="adm-content">
            <Routes>
              <Route index element={<Section base="/admin" tabs={SECTIONS.home} active="" />} />
              <Route path="funil" element={<Section base="/admin" tabs={SECTIONS.home} active="funil" />} />
              <Route path="alertas" element={<Section base="/admin" tabs={SECTIONS.home} active="alertas" />} />
              <Route path="pedidos" element={<Boards kind="orders" />} />
              <Route path="curadoria" element={<Boards kind="curation" />} />
              {Object.entries(SECTIONS).filter(([k]) => k !== 'home').flatMap(([key, tabs]) => tabs.map((t) => (
                <Route key={`${key}/${t.path}`} path={t.path ? `${key}/${t.path}` : key}
                  element={<Section base={`/admin/${key}`} tabs={tabs} active={t.path} />} />
              )))}
              <Route path="cobrancas" element={<Payments />} />
              <Route path="emails" element={<Emails />} />
              <Route path="auditoria" element={<Audit />} />
              {Object.entries(OLD_PATHS).map(([from, to]) => <Route key={from} path={from} element={<Navigate to={to} replace />} />)}
              <Route path="*" element={<Navigate to="/admin" replace />} />
            </Routes>
          </main>
        </div>
        {menuOpen && <button type="button" className="adm-scrim" aria-label="Fechar menu" onClick={() => setMenuOpen(false)} />}
        {me.can.label_print && <StationPill />}
        {toasts}
      </div>
    </AdminContext.Provider>
  );
}

/** Login próprio do painel: independente da conta de cliente logada na loja. */
function AdminLogin({ onSignedIn }: { onSignedIn: () => Promise<void> }) {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError('');
    try {
      const data = await adminSession.api<{ access: string; refresh: string }>('/admin/auth/login/', { body: { email, password }, auth: false });
      adminSession.tokens.set(data.access, data.refresh);
      await onSignedIn();
    } catch (err) {
      setError(err instanceof ApiError && err.status === 401 ? 'E-mail ou senha incorretos.' : err instanceof Error ? err.message : 'Não foi possível entrar.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="adm adm-center adm-login-page">
      <form className="adm-card adm-login" onSubmit={submit}>
        <div className="adm-login__brand"><Logo height="2rem" /><span>Gestão</span></div>
        <h1>Entrar no painel</h1>
        <p className="adm-note">Acesso da equipe PetVila. É separado da conta de cliente da loja.</p>
        <label className="adm-field"><span className="adm-field__label">E-mail</span>
          <input type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} autoFocus /></label>
        <label className="adm-field"><span className="adm-field__label">Senha</span>
          <input type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} /></label>
        {error && <div className="adm-callout adm-callout--danger" role="alert">{error}</div>}
        <button type="submit" className="adm-btn adm-btn--primary" disabled={busy}>{busy ? 'Entrando…' : 'Entrar'}</button>
        <a href={storeUrl()} className="adm-link adm-login__store">Ir para a loja</a>
      </form>
    </div>
  );
}
