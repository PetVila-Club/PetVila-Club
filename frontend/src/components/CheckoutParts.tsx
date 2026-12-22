import { useEffect, useState, type FormEvent } from 'react';
import { Link } from 'react-router-dom';
import { api, ApiError } from '../api/client';
import type { Address, ShippingOption } from '../api/types';
import { useAuth } from '../lib/auth';
import { BILLING_LABEL, cepMask, cpfMask, money } from '../lib/format';
import { usePaymentMethods } from '../lib/paymentMethods';
import { errorMessage, useApi } from '../lib/useApi';
import { Alert, Field, Spinner } from './common';
import { AddressForm } from './Forms';

export function AddressPicker({ value, onChange }: { value: number | null; onChange: (id: number, address: Address) => void }) {
  const { data, loading, reload } = useApi<Address[]>('/me/addresses/');
  const [adding, setAdding] = useState(false);

  useEffect(() => {
    if (value === null && data && data.length) {
      const def = data.find((a) => a.is_default) || data[0];
      onChange(def.id, def);
    }
  }, [data, value, onChange]);

  if (loading) return <Spinner />;
  const list = data || [];
  return (
    <fieldset className="stack">
      <legend>Endereço de entrega</legend>
      {list.length > 0 && (
        <div className="choice-grid">
          {list.map((a) => (
            <label className="choice" key={a.id}>
              <input type="radio" name="address" checked={value === a.id} onChange={() => onChange(a.id, a)} />
              <strong>{a.label}</strong>
              <span className="small">{a.street}, {a.number}{a.complement ? ` · ${a.complement}` : ''}</span>
              <span className="small muted">{a.district} · {a.city}/{a.state} · {cepMask(a.cep)}</span>
            </label>
          ))}
        </div>
      )}
      {adding || list.length === 0 ? (
        <div className="card">
          <AddressForm onSaved={async (a) => { setAdding(false); await reload(); onChange(a.id, a); }} onCancel={list.length ? () => setAdding(false) : undefined} />
        </div>
      ) : (
        <button type="button" className="btn btn--ghost btn--sm" onClick={() => setAdding(true)}>Adicionar outro endereço</button>
      )}
    </fieldset>
  );
}

/**
 * Compra sem cadastro (11/12/2026): quem não tem conta informa só nome, e-mail, CPF e celular e segue direto para
 * entrega e pagamento. A conta nasce com esses dados e o link para criar a senha chega por e-mail.
 * E-mail que já tem conta: entra ali mesmo com a senha, sem sair do checkout.
 */
export function GuestIdentity() {
  const { login, adopt } = useAuth();
  const [mode, setMode] = useState<'new' | 'login'>('new');
  const [form, setForm] = useState({ full_name: '', email: '', cpf: '', phone: '', marketing_opt_in: false });
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const set = (key: string, value: string | boolean) => setForm((f) => ({ ...f, [key]: value }));

  const createAccount = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const session = await api<{ access: string; refresh: string }>('/auth/checkout-account/', {
        body: { ...form, accept_terms: true }, auth: false,
      });
      await adopt(session);
    } catch (err) {
      if (err instanceof ApiError && err.code === 'account_exists') {
        setMode('login');
        setNotice(err.data.password_pending
          ? 'Você já comprou com este e-mail. Use a senha, se já criou, ou peça o link para criar a senha.'
          : 'Este e-mail já tem conta na PetVila. Digite sua senha para continuar.');
      } else {
        setError(errorMessage(err));
      }
    } finally {
      setBusy(false);
    }
  };

  const enter = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError('');
    try {
      await login(form.email, password);
    } catch (err) {
      const msg = errorMessage(err);
      setError(msg === 'No active account found with the given credentials' ? 'E-mail ou senha incorretos.' : msg);
    } finally {
      setBusy(false);
    }
  };

  const sendLink = async () => {
    setBusy(true);
    setError('');
    try {
      await api('/auth/password/forgot/', { body: { email: form.email }, auth: false });
      setNotice(`Enviamos para ${form.email} um link para criar ou trocar a senha. Abra, crie a senha e volte aqui: seu carrinho continua salvo.`);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  if (mode === 'login') {
    return (
      <fieldset className="stack guest-id">
        <legend>Entrar para continuar</legend>
        {notice && <Alert tone="info">{notice}</Alert>}
        <form className="form" onSubmit={enter}>
          <Field label="E-mail"><input type="email" value={form.email} onChange={(e) => set('email', e.target.value)} required autoComplete="email" /></Field>
          <Field label="Senha"><input type="password" value={password} onChange={(e) => setPassword(e.target.value)} required autoComplete="current-password" /></Field>
          {error && <Alert tone="error">{error}</Alert>}
          <button className="btn btn--brand" disabled={busy}>{busy ? 'Entrando…' : 'Entrar e continuar'}</button>
        </form>
        <p className="small">
          <button type="button" className="btn--link" onClick={sendLink} disabled={busy || !form.email}>Não tenho senha ou esqueci</button>
          {' · '}
          <button type="button" className="btn--link" onClick={() => { setMode('new'); setError(''); setNotice(''); }}>Comprar com outro e-mail</button>
        </p>
      </fieldset>
    );
  }

  return (
    <fieldset className="stack guest-id">
      <legend>Seus dados</legend>
      <p className="field__hint">
        Sem cadastro e sem senha agora: com estes dados já criamos sua conta, e o link para criar a senha da Minha Vila chega no seu e-mail.
        {' '}Já tem conta? <button type="button" className="btn--link" onClick={() => setMode('login')}>Entrar</button>
      </p>
      <form className="form" onSubmit={createAccount}>
        <Field label="Nome completo"><input value={form.full_name} onChange={(e) => set('full_name', e.target.value)} required autoComplete="name" /></Field>
        <Field label="E-mail"><input type="email" value={form.email} onChange={(e) => set('email', e.target.value)} required autoComplete="email" /></Field>
        <div className="form form--2">
          <Field label="CPF" hint="Exigido para emitir a cobrança."><input value={cpfMask(form.cpf)} onChange={(e) => set('cpf', e.target.value)} required inputMode="numeric" autoComplete="off" /></Field>
          <Field label="Celular"><input value={form.phone} onChange={(e) => set('phone', e.target.value)} inputMode="tel" autoComplete="tel" placeholder="(11) 90000-0000" /></Field>
        </div>
        <label className="check small">
          <input type="checkbox" checked={form.marketing_opt_in} onChange={(e) => set('marketing_opt_in', e.target.checked)} />
          <span>Quero receber novidades e ofertas da PetVila por e-mail (opcional).</span>
        </label>
        {error && <Alert tone="error">{error}</Alert>}
        <button className="btn btn--brand" disabled={busy}>{busy ? 'Salvando…' : 'Continuar para entrega'}</button>
        <p className="small muted">Ao continuar, você aceita os <Link to="/termos" target="_blank">termos de uso</Link> e a <Link to="/privacidade" target="_blank">política de privacidade</Link>.</p>
      </form>
    </fieldset>
  );
}

/** O Asaas exige CPF para emitir a cobrança. Pede só quando falta. */
export function CpfGate() {
  const { user, refreshUser } = useAuth();
  const [cpf, setCpf] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  if (!user || user.cpf) return null;
  const save = async () => {
    setBusy(true);
    setError('');
    try {
      await api('/me/', { method: 'PATCH', body: { cpf } });
      await refreshUser();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="card stack">
      <p><strong>Precisamos do seu CPF</strong> para emitir a cobrança no provedor de pagamento.</p>
      <div className="btn-row">
        <Field label="CPF"><input value={cpfMask(cpf)} onChange={(e) => setCpf(e.target.value)} inputMode="numeric" autoComplete="off" /></Field>
        <button type="button" className="btn" onClick={save} disabled={busy} style={{ alignSelf: 'end' }}>Salvar CPF</button>
      </div>
      {error && <Alert tone="error">{error}</Alert>}
    </div>
  );
}

/**
 * Meios aceitos: recorrência (planos e ração) no cartão de crédito ou no Pix (18/12/2026, com Pix Automático do
 * Asaas); compra avulsa da loja, cartão de crédito ou Pix. O servidor recusa qualquer outro.
 */
export const RECURRING_BILLING = ['CREDIT_CARD', 'PIX'];
export const STORE_BILLING = ['CREDIT_CARD', 'PIX'];

export function BillingPicker({ value, onChange, recurring = false, withStore = false }: { value: string; onChange: (v: string) => void; recurring?: boolean; withStore?: boolean }) {
  const hints: Record<string, string> = {
    PIX: recurring
      ? 'Pague o 1º mês pelo QR Code. Ao pagar, o app do seu banco oferece o Pix Automático: autorizando, as próximas mensalidades são debitadas sozinhas no vencimento. Se preferir não autorizar, mandamos o Pix de cada mês por e-mail.'
      : 'QR Code na hora, aprovação em instantes. Dá para trocar para cartão depois, se preferir.',
    CREDIT_CARD: recurring
      ? 'Cobrança automática todo mês no cartão. Ao confirmar, você vai direto para a página segura do Asaas; a PetVila não recebe nem guarda dados de cartão.'
      : 'Ao confirmar, você vai direto para a página segura do Asaas. A PetVila não recebe nem guarda dados de cartão.',
  };
  const methods = usePaymentMethods();
  // Só os meios ligados no /admin (Configurações › Pagamentos).
  // Com recorrência e itens avulsos no mesmo pagamento, só o que vale para os dois.
  const keys = (recurring ? RECURRING_BILLING : STORE_BILLING).filter((k) => (recurring ? methods.recurring : methods.store).includes(k)
    && (!recurring || !withStore || methods.store.includes(k)));
  useEffect(() => {
    if (keys.length && !keys.includes(value)) onChange(keys[0]);
  }, [keys.join(','), value]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <fieldset>
      <legend>Forma de pagamento</legend>
      <div className="choice-grid">
        {keys.map((key) => [key, BILLING_LABEL[key]] as const).map(([key, label]) => (
          <label className="choice" key={key}>
            <input type="radio" name="billing" checked={value === key} onChange={() => onChange(key)} />
            <strong>{label}</strong>
            <span className="small muted">{hints[key]}</span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}

/** Opções de frete do Melhor Envio (transportadora, prazo e valor). A mais barata vem marcada. */
export function ShippingOptions({ options, value, onChange }: {
  options: ShippingOption[]; value: number | null; onChange: (id: number) => void;
}) {
  return (
    <fieldset className="stack shipping-options" style={{ ['--stack' as string]: '0.5rem' }}>
      <legend className="small"><strong>Entrega</strong></legend>
      {options.map((o) => (
        <label className="check small" key={o.id}>
          <input type="radio" name="shipping-service" checked={value === o.id} onChange={() => onChange(o.id)} />
          <span style={{ flex: 1 }}>
            {o.label}
            {o.eta_days != null && <span className="muted"> · até {o.eta_days} dias úteis</span>}
          </span>
          <span>{o.free ? <><s className="muted">{money(o.full_price_cents)}</s> Grátis</> : money(o.price_cents)}</span>
        </label>
      ))}
    </fieldset>
  );
}

/**
 * Frete no resumo: quando sai grátis, mostra riscado quanto custaria (cotação real para o CEP) e, sempre que
 * houver, o prazo em dias úteis. Sem cotação, fica só "Grátis": nunca riscamos um valor inventado.
 */
export function FreightRows({ label = 'Frete', service, priceCents, quotedCents, etaDays, etaLabel = 'Prazo de entrega', note }: {
  label?: string; service?: string | null; priceCents: number; quotedCents?: number | null;
  etaDays?: number | null; etaLabel?: string; note?: string;
}) {
  const quoted = quotedCents ?? 0;
  return (
    <>
      <div className="summary__row">
        <span>{label}{service ? ` (${service})` : ''}</span>
        <span className="freight-value">
          {priceCents < quoted && <><s className="muted" aria-label={`De ${money(quoted)}`}>{money(quoted)}</s>{' '}</>}
          {priceCents > 0 ? money(priceCents) : <strong className="freight-free">Grátis{note ? ` (${note})` : ''}</strong>}
        </span>
      </div>
      {etaDays ? (
        <div className="summary__row small muted">
          <span>{etaLabel}</span><span className="freight-value">até {etaDays} {etaDays === 1 ? 'dia útil' : 'dias úteis'} após o pagamento</span>
        </div>
      ) : null}
    </>
  );
}
