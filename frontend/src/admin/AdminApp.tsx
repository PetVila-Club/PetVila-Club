import { useCallback, useEffect, useState } from 'react';
import { Navigate, NavLink, Route, Routes, useLocation } from 'react-router-dom';
import { ApiError } from '../api/client';
import { Logo } from '../components/Brand';
import { adminApi, adminSession, type AdminMe, type Lookups } from './api';
import './admin.css';
import AgentApprovals from './pages/AgentApprovals';
import Alerts from './pages/Alerts';
import Audit from './pages/Audit';
import Boards from './pages/Boards';
import Banners from './pages/Banners';
import Campaigns from './pages/Campaigns';
import Costs from './pages/Costs';
import Customers from './pages/Customers';
import Dashboard from './pages/Dashboard';
import Emails from './pages/Emails';
import Finance from './pages/Finance';
import Incidents from './pages/Incidents';
import Payments from './pages/Payments';
import Plans from './pages/Plans';
import Products from './pages/Products';
import Projection from './pages/Projection';
import Reviews from './pages/Reviews';
import Settings from './pages/Settings';
import Stock from './pages/Stock';
import Subscriptions from './pages/Subscriptions';
import Support from './pages/Support';
import Taxonomy from './pages/Taxonomy';
import Team from './pages/Team';
import { AdminContext, Loading, useToasts } from './ui';

interface NavItem { to: string; label: string; icon: string; show?: (me: AdminMe) => boolean }
const NAV: { group: string; items: NavItem[] }[] = [
  { group: '', items: [{ to: '/admin', label: 'Visão geral', icon: '◎' }] },
  {
    group: 'Operação',
    items: [
      { to: '/admin/pedidos', label: 'Pedidos', icon: '▤' },
      { to: '/admin/curadoria', label: 'Curadoria', icon: '✦' },
      { to: '/admin/expedicao', label: 'Expedição', icon: '➜' },
      { to: '/admin/ocorrencias', label: 'Ocorrências', icon: '!', show: (me) => !!me.can.incidents_view },
      { to: '/admin/assinantes', label: 'Assinantes', icon: '♥' },
    ],
  },
  {
    group: 'Clientes',
    items: [
      { to: '/admin/clientes', label: 'Clientes', icon: '☻', show: (me) => !!me.can.customers_view },
      { to: '/admin/atendimento', label: 'Atendimento', icon: '✆', show: (me) => !!me.can.support_view },
      { to: '/admin/avaliacoes', label: 'Avaliações', icon: '★', show: (me) => !!me.can.reviews_view },
    ],
  },
  {
    group: 'Catálogo',
    items: [
      { to: '/admin/produtos', label: 'Produtos e estoque', icon: '▦' },
      { to: '/admin/estoque', label: 'Estoque e lotes', icon: '▥', show: (me) => !!me.can.stock_view },
      { to: '/admin/planos', label: 'Boxes e preços', icon: '▣' },
      { to: '/admin/categorias', label: 'Categorias e atributos', icon: '☰' },
    ],
  },
  {
    group: 'Marketing',
    items: [
      { to: '/admin/campanhas', label: 'Campanhas e cupons', icon: '✚', show: (me) => me.can.marketing_view },
      { to: '/admin/banners', label: 'Banners da home', icon: '▭' },
    ],
  },
  {
    group: 'Comunicação',
    items: [{ to: '/admin/emails', label: 'E-mails', icon: '✉', show: (me) => !!me.can.emails_view }],
  },
  {
    group: 'Financeiro',
    items: [
      { to: '/admin/cobrancas', label: 'Cobranças e estornos', icon: '$', show: (me) => !!me.can.payments_view },
      { to: '/admin/resultado', label: 'Resultado e margem', icon: '≋', show: (me) => me.can.finance },
      { to: '/admin/custos', label: 'Custos', icon: '−', show: (me) => me.can.finance },
      { to: '/admin/projecao', label: 'Projeção', icon: '↗', show: (me) => me.can.finance },
    ],
  },
  {
    group: 'Configurações',
    items: [
      { to: '/admin/alertas', label: 'Alertas', icon: '⚑' },
      { to: '/admin/configuracoes', label: 'Operação e integrações', icon: '⚙' },
      { to: '/admin/auditoria', label: 'Auditoria', icon: '⌕', show: (me) => me.can.finance },
      { to: '/admin/equipe', label: 'Equipe e acessos', icon: '☺', show: (me) => !!me.can.team_manage },
      { to: '/admin/aprovacoes', label: 'Aprovações dos agentes', icon: '✓', show: (me) => !!me.can.team_manage },
    ],
  },
];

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

  const loadMe = useCallback(async () => {
    try {
      const data = await adminApi.get<AdminMe>('/me/');
      setMe(data);
      adminApi.get<Lookups>('/lookups/').then(setLookups).catch(() => undefined);
    } catch (err) {
      if (err instanceof ApiError && (err.status === 401 || err.status === 403)) adminSession.tokens.clear();
      setMe(null);
    } finally {
      setChecking(false);
    }
  }, []);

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
    <AdminContext.Provider value={{ me, lookups, toast }}>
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
                    <NavLink key={it.to} to={it.to} end={it.to === '/admin'} className="adm-side__link">
                      <span aria-hidden="true" className="adm-side__icon">{it.icon}</span>{it.label}
                    </NavLink>
                  ))}
                </div>
              );
            })}
          </nav>
          <div className="adm-side__foot">
            {me.is_superuser && <a href="/painel/" className="adm-side__link adm-side__link--muted" title="Acesso de emergência, só superusuário">Painel técnico (emergência) ↗</a>}
            <a href="/" className="adm-side__link adm-side__link--muted">Ver a loja ↗</a>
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
              <Route index element={<Dashboard />} />
              <Route path="pedidos" element={<Boards kind="orders" />} />
              <Route path="curadoria" element={<Boards kind="curation" />} />
              <Route path="expedicao" element={<Boards kind="shipping" />} />
              <Route path="assinantes" element={<Subscriptions />} />
              <Route path="clientes" element={<Customers />} />
              <Route path="ocorrencias" element={<Incidents />} />
              <Route path="estoque" element={<Stock />} />
              <Route path="categorias" element={<Taxonomy />} />
              <Route path="alertas" element={<Alerts />} />
              <Route path="configuracoes" element={<Settings />} />
              <Route path="auditoria" element={<Audit />} />
              <Route path="atendimento" element={<Support />} />
              <Route path="avaliacoes" element={<Reviews />} />
              <Route path="produtos" element={<Products />} />
              <Route path="planos" element={<Plans />} />
              <Route path="campanhas" element={<Campaigns />} />
              <Route path="banners" element={<Banners />} />
              <Route path="cobrancas" element={<Payments />} />
              <Route path="resultado" element={<Finance />} />
              <Route path="custos" element={<Costs />} />
              <Route path="projecao" element={<Projection />} />
              <Route path="emails" element={<Emails />} />
              <Route path="equipe" element={<Team />} />
              <Route path="aprovacoes" element={<AgentApprovals />} />
              <Route path="*" element={<Navigate to="/admin" replace />} />
            </Routes>
          </main>
        </div>
        {menuOpen && <button type="button" className="adm-scrim" aria-label="Fechar menu" onClick={() => setMenuOpen(false)} />}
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
        <a href="/" className="adm-link adm-login__store">Ir para a loja</a>
      </form>
    </div>
  );
}
