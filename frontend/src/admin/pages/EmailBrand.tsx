import { useEffect, useMemo, useState } from 'react';
import { adminApi, uploadEmailLogo, useAdminApi } from '../api';
import type { EmailBrand as Brand, EmailBrandOptions, EmailPreview } from '../api';
import { Btn, Card, ErrorBox, Field, Loading, Tabs, useAction, useAdmin } from '../ui';

const isHex = (v: unknown): v is string => typeof v === 'string' && /^#[0-9a-fA-F]{6}$/.test(v);

function luminance(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}
/** Contraste WCAG entre duas cores #rrggbb (1 a 21). */
function contrast(a: string, b: string): number {
  const [x, y] = [luminance(a), luminance(b)].sort((m, n) => n - m);
  return (x + 0.05) / (y + 0.05);
}

const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString('pt-BR', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }) : '');

/** Aba "Visual" de Marketing > E-mails: logo, cores, ilustração, assinatura e rodapé de todos os avisos. */
export default function EmailBrand() {
  const { data, error, reload } = useAdminApi<Brand>('/admin/emails/brand/');
  const [brand, setBrand] = useState<Brand | null>(null);
  useEffect(() => { if (data) setBrand(data); }, [data]);
  if (error) return <ErrorBox error={error} retry={reload} />;
  if (!brand) return <Loading />;
  return <Editor key={brand.updated_at || 'novo'} brand={brand} onSaved={setBrand} />;
}

function Editor({ brand, onSaved }: { brand: Brand; onSaved: (b: Brand) => void }) {
  const { me, toast } = useAdmin();
  const [opts, setOpts] = useState<EmailBrandOptions>(brand.options);
  const [kind, setKind] = useState('welcome');
  const [device, setDevice] = useState<'pc' | 'cel'>('pc');
  const [preview, setPreview] = useState<EmailPreview | null>(null);
  const [previewError, setPreviewError] = useState('');
  const [uploading, setUploading] = useState(false);
  const { busy, run } = useAction();
  const canEdit = brand.can_edit;
  const set = (patch: EmailBrandOptions) => setOpts((o) => ({ ...o, ...patch }));
  const str = (k: string) => String(opts[k] ?? '');

  useEffect(() => {
    const t = window.setTimeout(() => {
      adminApi.post<EmailPreview>('/emails/brand/preview/', { kind, options: opts })
        .then((p) => { setPreview(p); setPreviewError(''); })
        .catch((err: Error) => setPreviewError(err.message));
    }, 300);
    return () => window.clearTimeout(t);
  }, [kind, opts]);

  const dirty = JSON.stringify(opts) !== JSON.stringify(brand.options);
  const isDefault = Object.keys(brand.defaults).every((k) => String(opts[k]) === String(brand.defaults[k]));

  const save = () => run(async () => {
    onSaved(await adminApi.patch<Brand>('/emails/brand/', { options: opts }));
  }, 'Visual dos e-mails salvo: vale para todos os próximos envios');
  const sendTest = () => run(() => adminApi.post('/emails/brand/test/', { kind, options: opts }), `Teste enviado para ${me.email}`);
  const resetAll = () => set({ ...brand.defaults });
  const upload = async (f: File) => {
    setUploading(true);
    try {
      const fresh = await uploadEmailLogo(f);
      onSaved(fresh);
      toast('Logo enviado');
    } catch (err) {
      toast(err instanceof Error ? err.message : 'Não foi possível enviar o logo.', 'error');
    } finally {
      setUploading(false);
    }
  };
  const removeLogo = () => run(async () => { onSaved(await adminApi.del<Brand>('/emails/brand/logo/')); }, 'Logo próprio removido');

  const eff = (k: string) => (isHex(opts[k]) ? String(opts[k]).toLowerCase() : String(brand.defaults[k]));
  const warnings = useMemo(() => {
    const w: string[] = [];
    if (contrast(eff('text_color'), eff('card_bg')) < 4.5) w.push('o texto está com pouco contraste com o fundo');
    if (contrast(eff('title_color'), eff('card_bg')) < 3) w.push('os títulos somem no fundo');
    if (contrast(eff('button_text_color'), eff('accent_color')) < 3) w.push('o texto do botão está difícil de ler');
    if (contrast(eff('footer_text'), eff('footer_bg')) < 4.5) w.push('o texto do rodapé está difícil de ler');
    return w;
  }, [opts]);

  const headerBg = eff('header_bg');
  const logos = [...brand.logos, ...(brand.custom_logo_url ? [{ value: 'custom', label: 'Logo próprio', url: brand.custom_logo_url }] : [])];

  return (
    <div className="adm-mailbrand adm-section">
      <div className="adm-mailbrand__form">
        <p className="adm-note">
          Este é o visual de <strong>todos</strong> os e-mails automáticos da loja. O texto de cada aviso continua na aba Modelos.
          {brand.updated_by && <> Última alteração por {brand.updated_by} em {when(brand.updated_at)}.</>}
        </p>

        <Card title="Logo e topo">
          <span className="adm-field__label">Logo</span>
          <div className="adm-mailbrand__choices">
            {logos.map((l) => (
              <button key={l.value} type="button" disabled={!canEdit} aria-pressed={opts.logo === l.value}
                className={`adm-mailbrand__choice ${opts.logo === l.value ? 'is-active' : ''}`} onClick={() => set({ logo: l.value })}>
                <span className="adm-mailbrand__thumb" style={{ background: headerBg }}><img src={l.url} alt="" /></span>
                <small>{l.label}</small>
              </button>
            ))}
          </div>
          {canEdit && (
            <div className="adm-row adm-mailbrand__upload">
              <label className={`adm-btn adm-btn--default adm-btn--sm ${uploading ? 'is-busy' : ''}`}>
                <input type="file" hidden accept="image/png,image/jpeg" disabled={uploading}
                  onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ''; if (f) upload(f); }} />
                {uploading ? 'Enviando…' : brand.custom_logo_url ? 'Trocar logo próprio' : 'Enviar logo próprio'}
              </label>
              {brand.custom_logo_url && <Btn size="sm" variant="ghost" busy={busy} onClick={removeLogo}>Remover logo próprio</Btn>}
              <small className="adm-muted">PNG com fundo transparente, de preferência com 600 px de largura.</small>
            </div>
          )}
          <Field label={`Tamanho do logo: ${str('logo_width')} px`} wide>
            <input type="range" min={100} max={280} step={5} disabled={!canEdit} value={Number(opts.logo_width) || 190}
              onChange={(e) => set({ logo_width: Number(e.target.value) })} />
          </Field>
          <span className="adm-field__label">Ilustração no canto do topo</span>
          <div className="adm-mailbrand__choices">
            {brand.illustrations.map((l) => (
              <button key={l.value} type="button" disabled={!canEdit} aria-pressed={opts.illustration === l.value}
                className={`adm-mailbrand__choice ${opts.illustration === l.value ? 'is-active' : ''}`} onClick={() => set({ illustration: l.value })}>
                <span className="adm-mailbrand__thumb adm-mailbrand__thumb--tall" style={{ background: headerBg }}>
                  {l.url ? <img src={l.url} alt="" /> : <span className="adm-muted">—</span>}
                </span>
                <small>{l.label}</small>
              </button>
            ))}
          </div>
        </Card>

        <Card title="Cores" actions={canEdit && brand.colors.some((c) => opts[c.key] !== brand.defaults[c.key])
          ? <button type="button" className="adm-link" onClick={() => set(Object.fromEntries(brand.colors.map((c) => [c.key, brand.defaults[c.key]])))}>voltar às cores da PetVila</button>
          : undefined}>
          <div className="adm-colors">
            {brand.colors.map(({ key, label }) => {
              const value = str(key);
              const custom = value.toLowerCase() !== String(brand.defaults[key]).toLowerCase();
              return (
                <div key={key} className={`adm-color ${custom ? 'is-custom' : ''}`}>
                  <span className="adm-color__label">{label}</span>
                  <span className="adm-row" style={{ gap: '0.35rem' }}>
                    <input type="color" value={eff(key)} disabled={!canEdit} aria-label={`${label}: escolher cor`}
                      onChange={(e) => set({ [key]: e.target.value })} />
                    <input className="adm-color__hex" value={value} disabled={!canEdit} maxLength={7} aria-label={`${label}: código da cor`}
                      onChange={(e) => set({ [key]: e.target.value.trim() })} />
                  </span>
                  <span className="adm-color__swatches">
                    {brand.palette.map((c) => <button key={c} type="button" disabled={!canEdit} style={{ background: c }} title={c} aria-label={`${label}: ${c}`}
                      onClick={() => set({ [key]: c })} />)}
                    {custom && <button type="button" className="adm-color__reset" disabled={!canEdit} onClick={() => set({ [key]: brand.defaults[key] })}
                      title="Voltar à cor padrão" aria-label={`${label}: voltar à cor padrão`}>↺</button>}
                  </span>
                </div>
              );
            })}
          </div>
          <small className="adm-field__hint">As bolinhas são as cores da marca: Patinha, Chamego, Terra, Fucinho, branco e creme claro.</small>
          {warnings.length > 0 && <p className="adm-note adm-note--warn">Atenção: {warnings.join('; ')}. Dá para salvar, mas o e-mail pode ficar difícil de ler.</p>}
        </Card>

        <Card title="Assinatura e rodapé">
          <div className="adm-form">
            <Field label="Assinatura" wide hint="Aparece no fim de todo e-mail, antes do rodapé. Deixe vazio para não mostrar.">
              <textarea rows={2} maxLength={160} disabled={!canEdit} value={str('signature')} onChange={(e) => set({ signature: e.target.value })} />
            </Field>
            <Field label="Frase do rodapé" wide>
              <input maxLength={140} disabled={!canEdit} value={str('tagline')} onChange={(e) => set({ tagline: e.target.value })} />
            </Field>
            <Field label="Instagram" hint="Só o nome do perfil, sem @">
              <input maxLength={40} disabled={!canEdit} value={str('instagram')} placeholder="petvilaclub" onChange={(e) => set({ instagram: e.target.value })} />
            </Field>
            <Field label="TikTok" hint="Vazio = não aparece">
              <input maxLength={40} disabled={!canEdit} value={str('tiktok')} onChange={(e) => set({ tiktok: e.target.value })} />
            </Field>
            <Field label="WhatsApp" hint="DDD + número. Vazio = não aparece">
              <input maxLength={20} inputMode="tel" disabled={!canEdit} value={str('whatsapp')} placeholder="11 91234-5678" onChange={(e) => set({ whatsapp: e.target.value })} />
            </Field>
            <Field label="Empresa (última linha)">
              <input maxLength={160} disabled={!canEdit} value={str('company')} onChange={(e) => set({ company: e.target.value })} />
            </Field>
          </div>
        </Card>

        {canEdit && (
          <div className="adm-row adm-mailbrand__actions">
            <Btn variant="ghost" onClick={resetAll} disabled={isDefault}>Voltar ao padrão PetVila</Btn>
            <span className="adm-spacer" />
            <Btn busy={busy} onClick={sendTest}>Enviar teste para mim</Btn>
            <Btn onClick={() => setOpts(brand.options)} disabled={!dirty}>Desfazer</Btn>
            <Btn variant="primary" busy={busy} disabled={!dirty} onClick={save}>Salvar visual</Btn>
          </div>
        )}
      </div>

      <div className="adm-mailbrand__preview">
        <div className="adm-row adm-mailbrand__preview-bar">
          <select value={kind} onChange={(e) => setKind(e.target.value)} aria-label="Aviso da prévia">
            {brand.kinds.map((k) => <option key={k.value} value={k.value}>{k.label}</option>)}
          </select>
          <Tabs value={device} onChange={setDevice} items={[{ value: 'pc', label: 'Computador' }, { value: 'cel', label: 'Celular' }]} />
        </div>
        {previewError ? <div className="adm-callout adm-callout--danger">{previewError}</div> : !preview ? <Loading /> : (
          <>
            <div className="adm-mail-preview__subject"><span className="adm-muted">Assunto:</span> {preview.subject}</div>
            <div className={`adm-mailbrand__device adm-mailbrand__device--${device}`}>
              <iframe title="Prévia do e-mail" className="adm-mail-frame adm-mailbrand__frame" sandbox="" srcDoc={preview.html} />
            </div>
            {dirty && <p className="adm-note">Prévia com as mudanças ainda não salvas.</p>}
          </>
        )}
      </div>
    </div>
  );
}
