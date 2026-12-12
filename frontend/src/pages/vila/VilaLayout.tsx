import { useState } from 'react';
import { NavLink, Outlet } from 'react-router-dom';
import { api } from '../../api/client';
import { Alert } from '../../components/common';
import { SectionBanners } from '../../components/CampaignCarousel';
import { PageHero } from '../../components/PageHero';
import { useAuth } from '../../lib/auth';

const TABS = [
  { to: '/minha-vila', label: 'Visão geral', end: true },
  { to: '/minha-vila/caes', label: 'Meus cães' },
  { to: '/minha-vila/mural', label: 'Mural da Vila' },
  { to: '/minha-vila/fotos', label: 'Minhas fotos' },
  { to: '/minha-vila/assinaturas', label: 'Assinaturas' },
  { to: '/minha-vila/entregas', label: 'Entregas e avaliações' },
  { to: '/minha-vila/pedidos', label: 'Pedidos da loja' },
  { to: '/minha-vila/pagamentos', label: 'Pagamentos' },
  { to: '/minha-vila/enderecos', label: 'Endereços' },
  { to: '/minha-vila/dados', label: 'Meus dados' },
  { to: '/minha-vila/atendimento', label: 'Atendimento' },
];

export default function VilaLayout() {
  const { user, logout } = useAuth();
  return (
    <>
    <PageHero tone="chamego" compact art="dog" label="Minha Vila" title="Oi," emphasis={`${user?.full_name.split(' ')[0] ?? ''}.`}>
      {user?.is_member && <p><span className="badge badge--brand">Membro do Club</span></p>}
    </PageHero>
    <SectionBanners section="minha_vila" inline />
    <div className="wrap page vila">
      <div className="vila__grid">
        <nav className="vila__nav" aria-label="Minha Vila">
          {TABS.map((t) => (
            <NavLink key={t.to} to={t.to} end={t.end}>{t.label}</NavLink>
          ))}
          <button type="button" className="btn--link" onClick={logout}>Sair</button>
        </nav>
        <section className="vila__content">{user?.password_pending && <PasswordPending email={user.email} />}<Outlet /></section>
      </div>
      <style>{`
        .vila__grid { display: grid; gap: 1.5rem; }
        .vila__nav { display: flex; gap: 0.4rem; overflow-x: auto; padding-bottom: 0.5rem; scrollbar-width: thin; }
        .vila__nav a, .vila__nav button { white-space: nowrap; text-decoration: none; padding: 0.5rem 0.9rem; border-radius: 999px; border: 1.5px solid transparent; font-weight: 600; font-size: var(--step--1); background: var(--chamego); }
        .vila__nav a.active { background: var(--terra); color: var(--chamego); border-color: var(--terra); }
        .vila__content { min-width: 0; display: grid; gap: 1.25rem; align-content: start; }
        @media (min-width: 60rem) {
          .vila__grid { grid-template-columns: 15rem 1fr; align-items: start; }
          .vila__nav { flex-direction: column; position: sticky; top: 6rem; overflow: visible; }
          .vila__nav a, .vila__nav button { border-radius: 0.9rem; text-align: left; }
        }
      `}</style>
    </div>
    </>
  );
}

/** Conta criada no checkout: lembra de criar a senha e reenvia o link. */
function PasswordPending({ email }: { email: string }) {
  const [sent, setSent] = useState(false);
  const [busy, setBusy] = useState(false);
  const resend = async () => {
    setBusy(true);
    try {
      await api('/auth/password/forgot/', { body: { email }, auth: false });
      setSent(true);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Alert tone="info">
      <strong>Crie sua senha</strong> para entrar na Minha Vila de qualquer aparelho. Enviamos o link para {email}.{' '}
      {sent ? 'Enviamos de novo: confira a caixa de entrada e o spam.'
        : <button type="button" className="btn--link" onClick={resend} disabled={busy}>Reenviar link</button>}
    </Alert>
  );
}
