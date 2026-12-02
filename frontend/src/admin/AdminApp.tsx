import { useEffect, useState } from 'react';
import { Link, Navigate, NavLink, Route, Routes, useLocation } from 'react-router-dom';
import { ApiError } from '../api/client';
import { Logo } from '../components/Brand';
import { useAuth } from '../lib/auth';
import { adminApi, type AdminMe, type Lookups } from './api';
import './admin.css';
import Boards from './pages/Boards';
import Campaigns from './pages/Campaigns';
import Costs from './pages/Costs';
import Dashboard from './pages/Dashboard';
import Finance from './pages/Finance';
import Plans from './pages/Plans';
import Products from './pages/Products';
import Projection from './pages/Projection';
import Subscriptions from './pages/Subscriptions';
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
      { to: '/admin/assinantes', label: 'Assinantes', icon: '♥' },
    ],
  },
  {
    group: 'Catálogo',
    items: [
      { to: '/admin/produtos', label: 'Produtos e estoque', icon: '▦' },
      { to: '/admin/planos', label: 'Boxes e preços', icon: '▣' },
    ],
  },
  {
    group: 'Marketing',
    items: [{ to: '/admin/campanhas', label: 'Campanhas e cupons', icon: '✚', show: (me) => me.can.marketing_view }],
  },
  {
    group: 'Financeiro',
    items: [
      { to: '/admin/resultado', label: 'Resultado e margem', icon: '≋', show: (me) => me.can.finance },
      { to: '/admin/custos', label: 'Custos', icon: '−', show: (me) => me.can.finance },
      { to: '/admin/projecao', label: 'Projeção', icon: '↗', show: (me) => me.can.finance },
    ],
  },
];

const ROLE_LABEL: Record<string, string> = {
  gestor: 'Gestor', curador: 'Curadoria', operacao: 'Operação', atendimento: 'Atendimento', financeiro: 'Financeiro',
};

export default function AdminApp() {
  const { user, loading, logout } = useAuth();
  const location = useLocation();
  const [me, setMe] = useState<AdminMe | null>(null);
  const [denied, setDenied] = useState(false);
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

  useEffect(() => {
    if (!user) return;
    adminApi.get<AdminMe>('/me/')
      .then((data) => {
        setMe(data);
        adminApi.get<Lookups>('/lookups/').then(setLookups).catch(() => undefined);
      })
      .catch((err) => { if (err instanceof ApiError && err.status === 403) setDenied(true); });
  }, [user]);

  useEffect(() => { setMenuOpen(false); }, [location.pathname]);

  if (loading) return <div className="adm adm-center"><Loading /></div>;
  if (!user) return <Navigate to={`/entrar?next=${encodeURIComponent(location.pathname)}`} replace />;
  if (denied) {
    return (
      <div className="adm adm-center">
        <div className="adm-card adm-denied">
          <h1>Área da equipe</h1>
          <p>Sua conta ({user.email}) não tem papel na equipe PetVila. Peça ao gestor para liberar o acesso.</p>
          <div className="adm-row"><Link className="adm-btn adm-btn--default" to="/">Ir para a loja</Link>
            <button type="button" className="adm-btn adm-btn--ghost" onClick={logout}>Sair</button></div>
        </div>
      </div>
    );
  }
  if (!me) return <div className="adm adm-center"><Loading /></div>;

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
            <a href="/painel/" className="adm-side__link adm-side__link--muted">Painel técnico ↗</a>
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
              <Route path="produtos" element={<Products />} />
              <Route path="planos" element={<Plans />} />
              <Route path="campanhas" element={<Campaigns />} />
              <Route path="resultado" element={<Finance />} />
              <Route path="custos" element={<Costs />} />
              <Route path="projecao" element={<Projection />} />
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
