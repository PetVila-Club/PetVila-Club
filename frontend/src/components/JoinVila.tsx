import { useState, type FormEvent } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { api, ApiError } from '../api/client';
import { fetchClubStatus } from '../lib/club';
import { HEARD_FROM } from '../lib/heardFrom';
import './join-vila.css';

/**
 * "Faça parte da Vila": cadastro de interesse/novidades e lista de espera do Club (CRM central).
 * Não cria conta, não cobra e não reserva vaga. Opt-ins de e-mail e WhatsApp separados e desmarcados.
 */
const PLANS = [
  { value: '', label: 'Ainda não sei' },
  { value: 'happy', label: 'Vila Happy' },
  { value: 'essential', label: 'Vila Essential' },
  { value: 'care', label: 'Vila Care' },
];
const INTERESTS = [
  { value: 'club', label: 'Club (assinatura de boxes)' },
  { value: 'store', label: 'Store (produtos avulsos)' },
  { value: 'news', label: 'Novidades da PetVila' },
];

type Props = {
  mode: 'interest' | 'waitlist';
  source: string;
  defaultPlan?: string;
  id?: string;
  title?: string;
  intro?: string;
};

function utms(search: string): Record<string, string> {
  const p = new URLSearchParams(search);
  const out: Record<string, string> = {};
  ['utm_source', 'utm_medium', 'utm_campaign', 'utm_content', 'utm_term'].forEach((k) => {
    const v = p.get(k);
    if (v) out[k] = v.slice(0, 120);
  });
  return out;
}

export function JoinVila({ mode, source, defaultPlan = '', id, title, intro }: Props) {
  const location = useLocation();
  const waitlist = mode === 'waitlist';
  const [form, setForm] = useState({
    name: '', email: '', phone: '', plan: PLANS.some((p) => p.value === defaultPlan) ? defaultPlan : '',
    interests: waitlist ? ['club'] : ['club', 'store'], email_opt_in: false, whatsapp_opt_in: false,
    heard_from: '', heard_from_detail: '', accept_privacy: false, website: '',
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [done, setDone] = useState<null | { waitlist: boolean }>(null);
  const set = <K extends keyof typeof form>(k: K, v: (typeof form)[K]) => setForm((f) => ({ ...f, [k]: v }));
  const toggle = (value: string) => set('interests', form.interests.includes(value)
    ? form.interests.filter((x) => x !== value) : [...form.interests, value]);

  const heard = HEARD_FROM.find((o) => o.value === form.heard_from);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    // "Por onde você conheceu": obrigatório aqui; o servidor aceita vazio só para abas abertas antes do campo.
    const missing: Record<string, string> = {};
    if (!form.heard_from) missing.heard_from = 'Conta pra gente por onde você chegou.';
    else if (heard?.detailRequired && !form.heard_from_detail.trim()) missing.heard_from_detail = 'Qual é o condomínio?';
    if (Object.keys(missing).length) { setFieldErrors(missing); setError('Confira os campos destacados.'); return; }
    setBusy(true); setError(''); setFieldErrors({});
    try {
      const res = await api<{ ok: boolean; waitlist: boolean }>('/crm/signup/', {
        method: 'POST', auth: false,
        body: { ...form, heard_from_detail: heard?.detail ? form.heard_from_detail.trim() : '', waitlist, source, page: location.pathname, utm: utms(location.search) },
      });
      setDone({ waitlist: res.waitlist });
      if (waitlist && !res.waitlist) fetchClubStatus(true); // o Club abriu enquanto a pessoa preenchia
    } catch (err) {
      if (err instanceof ApiError && err.status === 400) {
        const fe: Record<string, string> = {};
        Object.entries(err.data).forEach(([k, v]) => { if (Array.isArray(v)) fe[k] = String(v[0]); });
        setFieldErrors(fe);
        setError(fe.non_field_errors || 'Confira os campos destacados.');
      } else {
        setError(err instanceof ApiError ? err.message : 'Não conseguimos registrar agora. Tente de novo em instantes.');
      }
    } finally {
      setBusy(false);
    }
  };

  const heading = title ?? (waitlist ? 'Entre na lista de espera' : 'Faça parte da Vila');
  return (
    <section className="join-vila card" id={id} aria-labelledby={`${id || 'join'}-title`}>
      <div className="join-vila__copy">
        <h2 id={`${id || 'join'}-title`}>{heading}</h2>
        <p>{intro ?? (waitlist
          ? 'As vagas do Club estão preenchidas no momento. Deixe seu contato e avisamos sobre novas vagas conforme suas preferências de comunicação.'
          : 'Deixe seu contato para acompanhar a PetVila: novidades do Club, da Store e o que vem por aí. Sem compra e sem criar conta.')}</p>
      </div>
      {done ? (
        <div className="join-vila__done" role="status">
          <strong>{done.waitlist ? 'Você está na lista de espera.' : 'Cadastro feito. Obrigado por fazer parte da Vila!'}</strong>
          <p>{done.waitlist
            ? 'Avisaremos sobre novas vagas conforme suas preferências de comunicação.'
            : waitlist ? 'O Club está aceitando novas assinaturas agora. ' : 'Guardamos seu contato. '}
          {waitlist && !done.waitlist && <Link to="/club">Escolha seu plano</Link>}</p>
        </div>
      ) : (
        <form className="join-vila__form" onSubmit={submit} noValidate>
          <div className="join-vila__row">
            <label className="field"><span>Nome</span>
              <input value={form.name} onChange={(e) => set('name', e.target.value)} autoComplete="name" required maxLength={160}
                aria-invalid={Boolean(fieldErrors.name)} />
              {fieldErrors.name && <small className="field__error">{fieldErrors.name}</small>}
            </label>
            <label className="field"><span>E-mail</span>
              <input type="email" value={form.email} onChange={(e) => set('email', e.target.value)} autoComplete="email" required
                aria-invalid={Boolean(fieldErrors.email)} />
              {fieldErrors.email && <small className="field__error">{fieldErrors.email}</small>}
            </label>
          </div>
          <div className="join-vila__row">
            <label className="field"><span>WhatsApp (opcional)</span>
              <input type="tel" inputMode="tel" value={form.phone} onChange={(e) => set('phone', e.target.value)} autoComplete="tel"
                placeholder="(11) 90000-0000" aria-invalid={Boolean(fieldErrors.phone)} />
              {fieldErrors.phone && <small className="field__error">{fieldErrors.phone}</small>}
            </label>
            <label className="field"><span>Plano de interesse (opcional)</span>
              <select value={form.plan} onChange={(e) => set('plan', e.target.value)}>
                {PLANS.map((p) => <option key={p.value} value={p.value}>{p.label}</option>)}
              </select>
            </label>
          </div>
          <div className="join-vila__row">
            <label className="field"><span>Por onde você conheceu a PetVila?</span>
              <select value={form.heard_from} required aria-invalid={Boolean(fieldErrors.heard_from)}
                onChange={(e) => setForm((f) => ({ ...f, heard_from: e.target.value, heard_from_detail: '' }))}>
                <option value="">Escolha uma opção</option>
                {HEARD_FROM.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
              </select>
              {fieldErrors.heard_from && <small className="field__error">{fieldErrors.heard_from}</small>}
            </label>
            {heard?.detail && (
              <label className="field"><span>{heard.detail}</span>
                <input value={form.heard_from_detail} onChange={(e) => set('heard_from_detail', e.target.value)} maxLength={120}
                  required={heard.detailRequired} aria-invalid={Boolean(fieldErrors.heard_from_detail)} />
                {fieldErrors.heard_from_detail && <small className="field__error">{fieldErrors.heard_from_detail}</small>}
              </label>
            )}
          </div>
          {!waitlist && (
            <fieldset className="join-vila__interests">
              <legend>Tenho interesse em</legend>
              {INTERESTS.map((i) => (
                <label key={i.value} className="check"><input type="checkbox" checked={form.interests.includes(i.value)}
                  onChange={() => toggle(i.value)} /> <span>{i.label}</span></label>
              ))}
            </fieldset>
          )}
          <div className="join-vila__consents">
            <label className="check"><input type="checkbox" checked={form.email_opt_in} onChange={(e) => set('email_opt_in', e.target.checked)} />
              <span className="small">Quero receber novidades e ofertas da PetVila por e-mail.</span></label>
            <label className="check"><input type="checkbox" checked={form.whatsapp_opt_in} onChange={(e) => set('whatsapp_opt_in', e.target.checked)} />
              <span className="small">Quero receber novidades e ofertas pelo WhatsApp.</span></label>
            <label className="check"><input type="checkbox" checked={form.accept_privacy} onChange={(e) => set('accept_privacy', e.target.checked)} required />
              <span className="small">Li o <Link to="/privacidade" target="_blank">Aviso de Privacidade</Link> e autorizo a PetVila a guardar meus dados para registrar meu interesse. Posso pedir para sair quando quiser.</span></label>
            {fieldErrors.accept_privacy && <small className="field__error">{fieldErrors.accept_privacy}</small>}
          </div>
          {/* Campo invisível para robôs. */}
          <div className="join-vila__hp" aria-hidden="true">
            <label>Site <input tabIndex={-1} autoComplete="off" value={form.website} onChange={(e) => set('website', e.target.value)} /></label>
          </div>
          {error && <p className="field__error" role="alert">{error}</p>}
          <button type="submit" className="btn btn--brand" disabled={busy || !form.accept_privacy}>
            {busy ? 'Enviando…' : waitlist ? 'Entrar na lista de espera' : 'Quero fazer parte'}
          </button>
        </form>
      )}
    </section>
  );
}
