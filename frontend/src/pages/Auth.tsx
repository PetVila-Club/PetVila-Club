import { useState, type FormEvent } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { DogArt } from '../components/Brand';
import { Alert, Field } from '../components/common';
import { PageHero } from '../components/PageHero';
import { api } from '../api/client';
import { useAuth } from '../lib/auth';
import { cpfMask } from '../lib/format';
import { errorMessage } from '../lib/useApi';

function useNext() {
  const [params] = useSearchParams();
  const next = params.get('next') || '/minha-vila';
  return next.startsWith('/') && !next.startsWith('//') ? next : '/minha-vila';
}

function AuthShell({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <PageHero tone="patinha" label="Minha Vila" title={title} art={null} aside={<div className="card auth-card">{children}</div>}>
      <p>Seus cães, assinaturas, pedidos, entregas e pagamentos em um só lugar.</p>
      <div className="auth-dog" aria-hidden="true"><span /><DogArt /></div>
    </PageHero>
  );
}

export function Login() {
  const { login } = useAuth();
  const navigate = useNavigate();
  const next = useNext();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError('');
    try {
      await login(email, password);
      navigate(next, { replace: true });
    } catch (err) {
      setError(errorMessage(err) === 'No active account found with the given credentials' ? 'E-mail ou senha incorretos.' : errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <AuthShell title="Entrar">
      <form className="form" onSubmit={submit}>
        <Field label="E-mail"><input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required autoComplete="email" /></Field>
        <Field label="Senha"><input type="password" value={password} onChange={(e) => setPassword(e.target.value)} required autoComplete="current-password" /></Field>
        {error && <Alert tone="error">{error}</Alert>}
        <button className="btn btn--brand btn--block" disabled={busy}>{busy ? 'Entrando…' : 'Entrar'}</button>
        <p className="small"><Link to="/confirmar-email">Reenviar confirmação de e-mail</Link></p>
        <p className="small">Ainda não tem conta? <Link to={`/cadastro?next=${encodeURIComponent(next)}`}>Criar conta</Link></p>
        <p className="small"><Link to="/esqueci-senha">Esqueci minha senha</Link></p>
      </form>
    </AuthShell>
  );
}

export function Register() {
  const { register } = useAuth();
  const navigate = useNavigate();
  const next = useNext();
  const [form, setForm] = useState({ full_name: '', email: '', cpf: '', phone: '', password: '', marketing_opt_in: false, accept_terms: false });
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const set = (key: string, value: string | boolean) => setForm((f) => ({ ...f, [key]: value }));

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError('');
    try {
      await register(form);
      navigate(`/confirmar-email?email=${encodeURIComponent(form.email)}&next=${encodeURIComponent(next)}`, { replace: true });
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <AuthShell title="Criar conta">
      <form className="form" onSubmit={submit}>
        <Field label="Nome completo"><input value={form.full_name} onChange={(e) => set('full_name', e.target.value)} required autoComplete="name" /></Field>
        <Field label="E-mail"><input type="email" value={form.email} onChange={(e) => set('email', e.target.value)} required autoComplete="email" /></Field>
        <div className="form form--2">
          <Field label="CPF" hint="Usado para emitir as cobranças."><input value={cpfMask(form.cpf)} onChange={(e) => set('cpf', e.target.value)} inputMode="numeric" /></Field>
          <Field label="Celular"><input value={form.phone} onChange={(e) => set('phone', e.target.value)} inputMode="tel" autoComplete="tel" /></Field>
        </div>
        <Field label="Senha" hint="Mínimo de 8 caracteres, sem ser só números."><input type="password" value={form.password} onChange={(e) => set('password', e.target.value)} required minLength={8} autoComplete="new-password" /></Field>
        <label className="check">
          <input type="checkbox" checked={form.accept_terms} onChange={(e) => set('accept_terms', e.target.checked)} required />
          <span>Li e aceito os <Link to="/termos" target="_blank">termos de uso</Link> e a <Link to="/privacidade" target="_blank">política de privacidade</Link>.</span>
        </label>
        <label className="check">
          <input type="checkbox" checked={form.marketing_opt_in} onChange={(e) => set('marketing_opt_in', e.target.checked)} />
          <span>Quero receber novidades e ofertas da PetVila por e-mail (opcional; avisos sobre pedidos e assinaturas chegam de qualquer forma).</span>
        </label>
        {error && <Alert tone="error">{error}</Alert>}
        <button className="btn btn--brand btn--block" disabled={busy}>{busy ? 'Criando…' : 'Criar conta'}</button>
        <p className="small">Já tem conta? <Link to={`/entrar?next=${encodeURIComponent(next)}`}>Entrar</Link></p>
      </form>
    </AuthShell>
  );
}

export function ForgotPassword() {
  const [email, setEmail] = useState('');
  const [done, setDone] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError('');
    try {
      const res = await api<{ detail: string }>('/auth/password/forgot/', { body: { email }, auth: false });
      setDone(res.detail);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <AuthShell title="Esqueci minha senha">
      {done ? (
        <div className="form">
          <Alert tone="ok">{done}</Alert>
          <p className="small muted">Confira também a caixa de spam. O link vale por 2 horas (se a sua conta foi criada num pedido e ainda não tem senha, chega o link para criar a senha).</p>
          <p className="small"><Link to="/entrar">Voltar para entrar</Link></p>
        </div>
      ) : (
        <form className="form" onSubmit={submit}>
          <p className="small muted">Informe o e-mail da sua conta. Enviaremos um link para você criar uma nova senha.</p>
          <Field label="E-mail"><input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required autoComplete="email" /></Field>
          {error && <Alert tone="error">{error}</Alert>}
          <button className="btn btn--brand btn--block" disabled={busy}>{busy ? 'Enviando…' : 'Enviar link'}</button>
          <p className="small"><Link to="/entrar">Voltar para entrar</Link></p>
        </form>
      )}
    </AuthShell>
  );
}

export function ResetPassword() {
  const [params] = useSearchParams();
  const uid = params.get('uid') || '';
  const token = params.get('token') || '';
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [done, setDone] = useState(false);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (password !== confirm) {
      setError('As senhas não são iguais.');
      return;
    }
    setBusy(true);
    setError('');
    try {
      await api('/auth/password/reset/', { body: { uid, token, password }, auth: false });
      setDone(true);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  if (!uid || !token) {
    return (
      <AuthShell title="Nova senha">
        <div className="form">
          <Alert tone="error">Link incompleto. Abra o link do e-mail de novo ou peça outro.</Alert>
          <Link to="/esqueci-senha" className="btn btn--brand btn--block">Pedir novo link</Link>
        </div>
      </AuthShell>
    );
  }

  return (
    <AuthShell title="Nova senha">
      {done ? (
        <div className="form">
          <Alert tone="ok">Senha alterada. Agora é só entrar com a nova senha.</Alert>
          <Link to="/entrar" className="btn btn--brand btn--block">Entrar</Link>
        </div>
      ) : (
        <form className="form" onSubmit={submit}>
          <Field label="Nova senha" hint="Mínimo de 8 caracteres, sem ser só números."><input type="password" value={password} onChange={(e) => setPassword(e.target.value)} required minLength={8} autoComplete="new-password" /></Field>
          <Field label="Repita a nova senha"><input type="password" value={confirm} onChange={(e) => setConfirm(e.target.value)} required minLength={8} autoComplete="new-password" /></Field>
          {error && (
            <Alert tone="error">
              {error} {/expirou|usado/.test(error) && <Link to="/esqueci-senha">Pedir novo link</Link>}
            </Alert>
          )}
          <button className="btn btn--brand btn--block" disabled={busy}>{busy ? 'Salvando…' : 'Salvar nova senha'}</button>
        </form>
      )}
    </AuthShell>
  );
}

export function ConfirmEmail() {
  const [params] = useSearchParams();
  const next = useNext();
  const token = params.get('token');
  const [email, setEmail] = useState(params.get('email') || '');
  const [password, setPassword] = useState('');
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [confirmed, setConfirmed] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError('');
    try {
      const result = await api<{ detail: string }>(token ? '/auth/email/confirm/' : '/auth/email/resend/', {
        body: token ? { token, password } : { email }, auth: false,
      });
      setMessage(result.detail);
      if (token) { setPassword(''); setConfirmed(true); }
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return <AuthShell title="Confirmar e-mail">
    {!token && <p>Abra o link enviado ao seu e-mail para liberar o acesso. Se precisar, solicite outro abaixo.</p>}
    {message && <Alert tone="ok">{message}</Alert>}
    {error && <Alert tone="error">{error}</Alert>}
    {!confirmed && <form className="form" onSubmit={submit}>
      {token
        ? <Field label="Senha escolhida no cadastro"><input type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} /></Field>
        : <Field label="E-mail"><input type="email" required autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} /></Field>}
      <button className="btn" disabled={busy}>{token ? 'Confirmar e-mail' : 'Reenviar link'}</button>
    </form>}
    {token && !confirmed && <Link to="/confirmar-email">Pedir outro link</Link>}
    <Link to={`/entrar?next=${encodeURIComponent(next)}`}>Entrar</Link>
  </AuthShell>;
}

/** Conta criada no checkout: o cliente cria a senha pelo link do e-mail e já entra na Minha Vila. */
export function CreatePassword() {
  const [params] = useSearchParams();
  const token = params.get('token') || '';
  const { adopt } = useAuth();
  const navigate = useNavigate();
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (password !== confirm) {
      setError('As senhas não são iguais.');
      return;
    }
    setBusy(true);
    setError('');
    try {
      const session = await api<{ access: string; refresh: string }>('/auth/password/create/', { body: { token, password }, auth: false });
      await adopt(session);
      navigate('/minha-vila', { replace: true });
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <AuthShell title="Criar senha">
      {!token ? (
        <div className="form">
          <Alert tone="error">Link incompleto. Abra o link do e-mail de novo ou peça outro.</Alert>
          <Link to="/esqueci-senha" className="btn btn--brand btn--block">Pedir novo link</Link>
        </div>
      ) : (
        <form className="form" onSubmit={submit}>
          <p className="small muted">Sua conta foi criada no seu pedido. Escolha uma senha para entrar na Minha Vila sempre que quiser.</p>
          <Field label="Senha" hint="Mínimo de 8 caracteres, sem ser só números."><input type="password" value={password} onChange={(e) => setPassword(e.target.value)} required minLength={8} autoComplete="new-password" /></Field>
          <Field label="Repita a senha"><input type="password" value={confirm} onChange={(e) => setConfirm(e.target.value)} required minLength={8} autoComplete="new-password" /></Field>
          {error && (
            <Alert tone="error">
              {error} {/expirou|usado/.test(error) && <Link to="/esqueci-senha">Pedir novo link</Link>}
            </Alert>
          )}
          <button className="btn btn--brand btn--block" disabled={busy}>{busy ? 'Salvando…' : 'Criar senha e entrar'}</button>
        </form>
      )}
    </AuthShell>
  );
}
