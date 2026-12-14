import { useEffect, useState, type FormEvent } from 'react';
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom';
import { api, ApiError } from '../api/client';
import {
  campaignFromUrl, type CampaignArrival, currentCampaign, leadState, markSeen, rememberCampaign, saveArrival,
  savedArrival, seenThisSession, setLeadState, visitorId,
} from '../lib/attribution';
import { useAuth } from '../lib/auth';
import { Alert, Field, Spinner } from './common';
import './campaign-invite.css';

/** /q/:code: endereço impresso no QR. Registra a leitura e leva ao destino da campanha (com as UTMs). */
export function QrLanding() {
  const { code = '' } = useParams();
  const navigate = useNavigate();
  useEffect(() => {
    let done = false;
    api<CampaignArrival & { destination: string }>(`/marketing/qr/${encodeURIComponent(code)}/`, { body: { visitor: visitorId() }, auth: false })
      .then((res) => {
        if (done) return;
        rememberCampaign(res.campaign);
        markSeen(res.campaign);
        saveArrival({ campaign: res.campaign, name: res.name, offer: res.offer });
        navigate(res.destination || '/planos', { replace: true });
      })
      .catch(() => { if (!done) navigate('/planos', { replace: true }); });
    return () => { done = true; };
  }, [code, navigate]);
  return <div className="wrap page"><Spinner label="Abrindo a PetVila" /></div>;
}

/** Registra a chegada por link com utm_campaign (uma vez por sessão) e guarda o convite da campanha. */
export function useCampaignArrival(): CampaignArrival | null {
  const location = useLocation();
  const [arrival, setArrival] = useState<CampaignArrival | null>(() => savedArrival());
  useEffect(() => {
    const code = campaignFromUrl(location.search);
    if (!code) return;
    rememberCampaign(code);
    if (seenThisSession(code)) { setArrival(savedArrival()); return; }
    markSeen(code);
    api<CampaignArrival>('/marketing/visit/', { body: { campaign: code, visitor: visitorId(), landing: location.pathname }, auth: false })
      .then((res) => {
        if (!res.offer) return;
        const a = { campaign: res.campaign, name: res.name, offer: res.offer };
        saveArrival(a);
        setArrival(a);
      })
      .catch(() => { /* sem convite; a atribuição segue pelo cabeçalho */ });
  }, [location.search, location.pathname]);
  return arrival && arrival.campaign === currentCampaign() ? arrival : null;
}

const HIDE_ON = [/^\/checkout/, /^\/carrinho/, /^\/minha-vila/, /^\/pagamento/, /^\/pedido/, /^\/assinatura/, /^\/entrar/, /^\/cadastro/, /^\/criar-senha/];

const onlyDigits = (v: string) => v.replace(/\D/g, '').slice(0, 11);
function phoneMask(v: string): string {
  const d = onlyDigits(v);
  if (d.length <= 2) return d;
  if (d.length <= 7) return `(${d.slice(0, 2)}) ${d.slice(2)}`;
  return `(${d.slice(0, 2)}) ${d.slice(2, d.length - 4)}-${d.slice(-4)}`;
}

/**
 * Convite discreto para quem chegou por uma campanha: canto da tela, aparece depois de alguns segundos, fecha com
 * um toque e não volta. Pede nome, WhatsApp e e-mail com aceite LGPD; ofertas só nos canais marcados.
 */
export function CampaignInvite() {
  const arrival = useCampaignArrival();
  const { user } = useAuth();
  const location = useLocation();
  const [visible, setVisible] = useState(false);
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState({ name: '', email: '', phone: '', email_opt_in: false, whatsapp_opt_in: false, accept_privacy: false });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState<{ coupon_code: string; coupon_summary: string; gift: string } | null>(null);
  const [copied, setCopied] = useState(false);

  const offer = arrival?.offer;
  const code = arrival?.campaign || '';
  const hidden = HIDE_ON.some((r) => r.test(location.pathname));
  const eligible = Boolean(offer?.enabled && code && !leadState(code) && !user);

  useEffect(() => {
    if (!eligible || visible) return;
    const t = window.setTimeout(() => setVisible(true), 4000);
    return () => window.clearTimeout(t);
  }, [eligible, visible]);

  if (!offer || !code || (!result && (!visible || !eligible)) || hidden) return null;

  const set = (k: keyof typeof form, v: string | boolean) => setForm((f) => ({ ...f, [k]: v }));
  const later = () => { setLeadState(code, 'later'); setVisible(false); setResult(null); };
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError('');
    try {
      const res = await api<{ coupon_code: string; coupon_summary: string; gift: string }>('/marketing/leads/', {
        body: { ...form, phone: onlyDigits(form.phone), whatsapp_opt_in: form.whatsapp_opt_in && Boolean(form.phone), campaign: code, visitor: visitorId() },
        auth: false,
      });
      setLeadState(code, 'done');
      setResult(res);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Não foi possível enviar agora. Tente de novo.');
    } finally {
      setBusy(false);
    }
  };
  const copy = () => navigator.clipboard?.writeText(result?.coupon_code || '').then(() => setCopied(true));

  return (
    <aside className={`invite ${open || result ? 'invite--open' : ''}`} aria-label="Convite da PetVila" role="dialog">
      <button type="button" className="invite__close" onClick={later} aria-label="Fechar convite">✕</button>
      {result ? (
        <div className="stack invite__done">
          <p className="invite__title">Prontinho, {form.name.split(' ')[0]}!</p>
          {result.coupon_code ? (
            <>
              <p className="small">Seu cupom para a primeira compra da loja ({result.coupon_summary.toLowerCase()}):</p>
              <button type="button" className="invite__coupon" onClick={copy}>{result.coupon_code}<span>{copied ? 'copiado' : 'copiar'}</span></button>
              <p className="small muted">Também mandamos para o seu e-mail. Use no carrinho. Não vale para a assinatura.</p>
            </>
          ) : <p className="small">Guardamos seu contato. Mandamos as novidades nos canais que você escolheu.</p>}
          {offer.subscription_promo && <p className="small"><strong>Assinando o Club por aqui:</strong> {offer.subscription_promo}{result.gift ? ` e ${result.gift}` : ''}.</p>}
          <div className="invite__actions">
            {offer.subscription_promo && <Link to="/planos" className="btn btn--brand btn--sm" onClick={later}>Ver os boxes</Link>}
            <Link to="/loja" className="btn btn--ghost btn--sm" onClick={later}>Ir para a loja</Link>
          </div>
        </div>
      ) : !open ? (
        <div className="invite__teaser">
          <p className="invite__title">{offer.title}</p>
          <p className="small">{offer.text}</p>
          <div className="invite__actions">
            <button type="button" className="btn btn--brand btn--sm" onClick={() => setOpen(true)}>{offer.has_coupon ? 'Quero meu cupom' : 'Quero receber'}</button>
            <button type="button" className="btn btn--link btn--sm" onClick={later}>Agora não</button>
          </div>
        </div>
      ) : (
        <form className="stack invite__form" onSubmit={submit}>
          <p className="invite__title">{offer.title}</p>
          <Field label="Seu nome"><input value={form.name} onChange={(e) => set('name', e.target.value)} required autoComplete="name" maxLength={160} /></Field>
          <Field label="WhatsApp"><input value={phoneMask(form.phone)} onChange={(e) => set('phone', e.target.value)} inputMode="tel" autoComplete="tel" placeholder="(11) 99999-9999" /></Field>
          <Field label="E-mail"><input type="email" value={form.email} onChange={(e) => set('email', e.target.value)} required autoComplete="email" /></Field>
          <fieldset className="invite__optins">
            <legend className="small">Quero receber ofertas e novidades por:</legend>
            <label className="check"><input type="checkbox" checked={form.whatsapp_opt_in} onChange={(e) => set('whatsapp_opt_in', e.target.checked)} /><span>WhatsApp</span></label>
            <label className="check"><input type="checkbox" checked={form.email_opt_in} onChange={(e) => set('email_opt_in', e.target.checked)} /><span>E-mail</span></label>
          </fieldset>
          <label className="check">
            <input type="checkbox" checked={form.accept_privacy} onChange={(e) => set('accept_privacy', e.target.checked)} required />
            <span className="small">Li o <Link to="/privacidade" target="_blank">Aviso de Privacidade</Link> e autorizo a PetVila a guardar meus dados para me enviar o benefício desta ação. Posso pedir para sair quando quiser.</span>
          </label>
          {error && <Alert tone="error">{error}</Alert>}
          <button type="submit" className="btn btn--brand btn--block" disabled={busy || !form.accept_privacy}>{busy ? 'Enviando…' : offer.has_coupon ? 'Receber meu cupom' : 'Enviar'}</button>
        </form>
      )}
    </aside>
  );
}

/** Faixa nas páginas do Club: "você chegou pela campanha X: 20% off no primeiro box". */
export function CampaignPromoNote() {
  const arrival = savedArrival();
  const promo = arrival?.offer?.subscription_promo;
  if (!promo) return null;
  return (
    <div className="wrap campaign-note">
      <Alert tone="ok">Você chegou pela {arrival!.name}: assinando o Club por aqui, <strong>{promo}</strong>{arrival!.offer!.subscription_discount_months === 0 ? ' enquanto a assinatura durar' : ''}.</Alert>
    </div>
  );
}
