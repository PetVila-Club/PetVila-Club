import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { HomeBanner } from '../../api/types';
import { CampaignSlide } from '../../components/CampaignCarousel';
import { adminApi, type AdminHomeBanner, type AdminHomeBanners, type Campaign, uploadBannerImage, useAdminApi } from '../api';
import { Badge, Btn, Card, Drawer, EmptyState, ErrorBox, Field, fmt, Loading, PageHeader, useAction, useAdmin } from '../ui';

const THEMES = [
  { value: 'patinha', label: 'Patinha (laranja)' },
  { value: 'terra', label: 'Terra (marrom)' },
  { value: 'chamego', label: 'Chamego (creme)' },
] as const;
const VISUALS = [
  { value: 'boxes', label: 'Arte das caixas PetVila' },
  { value: 'photo_round', label: 'Foto em círculo' },
  { value: 'photo', label: 'Foto livre (PNG recortado fica melhor)' },
] as const;
const STATUS_TONE: Record<AdminHomeBanner['status'], 'ok' | 'warn' | 'danger' | 'info' | ''> = {
  live: 'ok', scheduled: 'info', ended: '', off: '', no_picture: 'warn',
};

type Draft = Partial<AdminHomeBanner>;

/** "2026-12-24T10:00:00-03:00" → "2026-12-24T10:00" no fuso do navegador (para <input type="datetime-local">). */
function toLocalInput(iso: string | null | undefined): string {
  if (!iso) return '';
  const d = new Date(iso);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}
const fromLocalInput = (v: string) => (v ? new Date(v).toISOString() : null);
const dateTime = (iso: string) => `${fmt.date(toLocalInput(iso))} ${toLocalInput(iso).slice(11, 16)}`;

function period(b: AdminHomeBanner): string {
  if (b.starts_at && b.ends_at) return `de ${dateTime(b.starts_at)} até ${dateTime(b.ends_at)}`;
  if (b.starts_at) return `a partir de ${dateTime(b.starts_at)}`;
  if (b.ends_at) return `até ${dateTime(b.ends_at)}`;
  return 'sem prazo';
}

function asStoreBanner(d: Draft, localPicture?: string): HomeBanner {
  return {
    id: d.id ?? 0, title: d.title || 'Título do banner', emphasis: d.emphasis || '', intro: d.intro || '',
    description: d.description || '', cta_label: d.cta_label || 'Texto do botão', cta_url: d.cta_url || '/loja',
    secondary_label: d.secondary_label || '', secondary_url: d.secondary_url || '', theme: d.theme || 'patinha',
    visual: d.visual || 'boxes', picture: localPicture || d.picture || '', image_alt: d.image_alt || '',
  };
}

/** Banner em miniatura, igual ao da loja: desenhado como num desktop de 1280 px e reduzido para caber. */
function Preview({ banner }: { banner: HomeBanner }) {
  const box = useRef<HTMLDivElement>(null);
  const stage = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ scale: 0.2, height: 150 });
  useLayoutEffect(() => {
    const measure = () => {
      if (!box.current || !stage.current) return;
      const scale = box.current.clientWidth / 1280;
      setSize({ scale, height: stage.current.offsetHeight * scale });
    };
    measure();
    const observer = new ResizeObserver(measure);
    if (box.current) observer.observe(box.current);
    if (stage.current) observer.observe(stage.current);
    return () => observer.disconnect();
  }, []);
  return (
    <div className="adm-banner-preview" ref={box} style={{ height: size.height }} aria-hidden="true" inert>
      <div className="adm-banner-preview__stage" ref={stage} style={{ transform: `scale(${size.scale})` }}>
        <div className="campaigns campaigns--preview"><div className="campaigns__track"><CampaignSlide banner={banner} index={1} total={1} /></div></div>
      </div>
    </div>
  );
}

export default function Banners() {
  const { me } = useAdmin();
  const canEdit = me.can.marketing_edit;
  const list = useAdminApi<AdminHomeBanners>('/admin/home-banners/');
  const [draft, setDraft] = useState<Draft | null>(null);
  const { busy, run } = useAction();
  const banners = list.data?.banners || [];
  const live = banners.filter((b) => b.status === 'live').length;

  const move = (from: number, to: number) => {
    const ids = banners.map((b) => b.id);
    const [moved] = ids.splice(from, 1);
    ids.splice(to, 0, moved);
    run(async () => list.setData(await adminApi.post<AdminHomeBanners>('/home-banners/order/', { ids })), 'Ordem atualizada');
  };
  const setAutoplay = (seconds: number) => run(async () => list.setData(await adminApi.post<AdminHomeBanners>('/home-banners/autoplay/', { seconds })),
    seconds ? `Os banners passam sozinhos a cada ${seconds} segundos` : 'Passagem automática desligada');
  const toggle = (b: AdminHomeBanner) => run(async () => { await adminApi.patch(`/home-banners/${b.id}/`, { is_active: !b.is_active }); await list.reload(); },
    b.is_active ? 'Banner desativado' : 'Banner ativado');
  const newBanner = () => setDraft({ name: '', is_active: true, theme: 'patinha', visual: 'boxes', title: '', emphasis: '', intro: '', description: '', cta_label: '', cta_url: '/loja', secondary_label: '', secondary_url: '', image_alt: '', product: null, campaign: null, starts_at: null, ends_at: null });

  return (
    <div>
      <PageHeader title="Banners da home"
        subtitle="O carrossel do topo da loja. Crie um banner para cada campanha, escolha a ordem, as cores, a foto e o período em que ele aparece. Sem nenhum banner no ar, a loja mostra os banners padrão (Loja e Club)."
        actions={canEdit && <Btn variant="primary" onClick={newBanner}>Novo banner</Btn>} />

      {list.error ? <ErrorBox error={list.error} retry={list.reload} /> : !list.data ? <Loading /> : (
        <>
          <Card className="adm-section" title="Passagem automática"
            subtitle={`${live} ${live === 1 ? 'banner no ar' : 'banners no ar'}. A passagem pausa sozinha quando o cliente põe o mouse em cima, navega pelo teclado ou prefere menos movimento, e tem botão de pausa.`}>
            <div className="adm-row" role="group" aria-label="Intervalo da passagem automática">
              {list.data.autoplay_choices.map((s) => (
                <Btn key={s} size="sm" variant={list.data!.autoplay_seconds === s ? 'primary' : 'default'} disabled={!canEdit || busy}
                  aria-pressed={list.data!.autoplay_seconds === s} onClick={() => setAutoplay(s)}>
                  {s === 0 ? 'Desligada (só com clique)' : `A cada ${s} s`}
                </Btn>
              ))}
            </div>
          </Card>

          {banners.length === 0 ? (
            <Card className="adm-section"><EmptyState title="Nenhum banner cadastrado">A home está mostrando os banners padrão. Crie o primeiro banner da sua campanha.</EmptyState></Card>
          ) : (
            <div className="adm-banner-list adm-section">
              {banners.map((b, i) => (
                <Card key={b.id} className={`adm-banner-card ${b.status === 'live' ? '' : 'is-off'}`}>
                  <div className="adm-banner-card__grid">
                    <button type="button" className="adm-banner-card__thumb" onClick={() => setDraft(b)} aria-label={`Editar ${b.name}`}>
                      <Preview banner={asStoreBanner(b)} />
                    </button>
                    <div className="adm-banner-card__info">
                      <div className="adm-row" style={{ gap: '0.5rem' }}>
                        <span className="adm-banner-card__pos">{i + 1}</span>
                        <h3>{b.name}</h3>
                        <Badge tone={STATUS_TONE[b.status]}>{b.status_label}</Badge>
                      </div>
                      <p className="adm-cell-sub">{b.title} {b.emphasis} · botão “{b.cta_label}” → {b.cta_url}</p>
                      <p className="adm-cell-sub">Período: {period(b)}{b.campaign_name ? ` · campanha ${b.campaign_name}` : ''}</p>
                      {canEdit && (
                        <div className="adm-row" style={{ marginTop: '0.5rem' }}>
                          <Btn size="sm" onClick={() => setDraft(b)}>Editar</Btn>
                          <Btn size="sm" onClick={() => toggle(b)} disabled={busy}>{b.is_active ? 'Desativar' : 'Ativar'}</Btn>
                          <Btn size="sm" variant="ghost" disabled={busy || i === 0} onClick={() => move(i, i - 1)} aria-label={`Subir ${b.name}`} title="Mostrar antes">↑</Btn>
                          <Btn size="sm" variant="ghost" disabled={busy || i === banners.length - 1} onClick={() => move(i, i + 1)} aria-label={`Descer ${b.name}`} title="Mostrar depois">↓</Btn>
                        </div>
                      )}
                    </div>
                  </div>
                </Card>
              ))}
            </div>
          )}
        </>
      )}

      <BannerDrawer draft={draft} canEdit={canEdit} onClose={() => setDraft(null)} onSaved={() => { setDraft(null); list.reload(); }} />
    </div>
  );
}

function BannerDrawer({ draft, canEdit, onClose, onSaved }: { draft: Draft | null; canEdit: boolean; onClose: () => void; onSaved: () => void }) {
  const { me, toast } = useAdmin();
  const [d, setD] = useState<Draft | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [filePreview, setFilePreview] = useState('');
  const { busy, run } = useAction();
  const products = useAdminApi<{ id: number; name: string; picture: string }[]>(draft ? '/admin/home-banners/products/' : null);
  const campaigns = useAdminApi<Campaign[]>(draft && me.can.marketing_view ? '/admin/campaigns/' : null);
  const cur = d ?? draft;
  const set = (patch: Draft) => setD({ ...cur, ...patch });

  useEffect(() => {
    if (!file) { setFilePreview(''); return; }
    const url = URL.createObjectURL(file);
    setFilePreview(url);
    return () => URL.revokeObjectURL(url);
  }, [file]);

  const close = () => { setD(null); setFile(null); onClose(); };
  const missing = cur && [
    !cur.name?.trim() && 'nome interno', !cur.title?.trim() && 'título', !cur.cta_label?.trim() && 'texto do botão',
    !cur.cta_url?.trim() && 'link do botão',
  ].filter(Boolean);
  const save = () => {
    if (!cur) return;
    if (missing && missing.length) { toast(`Falta preencher: ${missing.join(', ')}.`, 'error'); return; }
    run(async () => {
      const body: Record<string, unknown> = { ...cur };
      for (const k of ['id', 'image', 'picture', 'status', 'status_label', 'product_name', 'campaign_name', 'theme_label', 'visual_label', 'updated_at', 'position']) delete body[k];
      const saved = cur.id ? await adminApi.patch<AdminHomeBanner>(`/home-banners/${cur.id}/`, body) : await adminApi.post<AdminHomeBanner>('/home-banners/', body);
      if (file) await uploadBannerImage(saved.id, file);
      setD(null); setFile(null);
      onSaved();
    }, 'Banner salvo');
  };
  const removeImage = () => cur?.id && run(async () => {
    const fresh = await adminApi.del<AdminHomeBanner>(`/home-banners/${cur.id}/image/`);
    setD({ ...cur, image: fresh.image, picture: fresh.picture });
  }, 'Foto removida');
  const remove = () => {
    if (!cur?.id || !window.confirm(`Excluir o banner “${cur.name}”? Se quiser só tirar da loja, use Desativar.`)) return;
    run(async () => { await adminApi.del(`/home-banners/${cur.id}/`); setD(null); onSaved(); }, 'Banner excluído');
  };

  const productPicture = products.data?.find((p) => p.id === cur?.product)?.picture;
  const shownPicture = filePreview || (cur?.image ? cur.picture : '') || productPicture || '';
  const needsPhoto = cur?.visual && cur.visual !== 'boxes';

  return (
    <Drawer open={!!draft} wide title={cur?.id ? `Banner: ${cur.name}` : 'Novo banner'} onClose={close}
      footer={canEdit ? <>{cur?.id && <Btn variant="danger" onClick={remove}>Excluir</Btn>}<span className="adm-spacer" />
        <Btn onClick={close}>Cancelar</Btn><Btn variant="primary" busy={busy} onClick={save}>{cur?.id ? 'Salvar banner' : 'Criar banner'}</Btn></> : undefined}>
      {cur && (
        <>
          <p className="adm-field__label">Prévia (como fica na loja)</p>
          <Preview banner={asStoreBanner(cur, shownPicture)} />
          {needsPhoto && !shownPicture && <p className="adm-note adm-note--warn">Este banner precisa de foto: envie uma ou escolha um produto. Sem foto ele não aparece na loja.</p>}
          {missing && missing.length > 0 && <p className="adm-note">Falta preencher: {missing.join(', ')}.</p>}

          <div className="adm-form" style={{ marginTop: '1rem' }}>
            <Field label="Nome interno" hint="Só aparece aqui no painel."><input value={cur.name || ''} onChange={(e) => set({ name: e.target.value })} placeholder="Ex.: Natal 2026" disabled={!canEdit} maxLength={80} /></Field>
            <label className="adm-check"><input type="checkbox" checked={cur.is_active ?? true} onChange={(e) => set({ is_active: e.target.checked })} disabled={!canEdit} /> Ativo (aparece na loja dentro do período)</label>

            <Field label="Título" hint="Ex.: Tudo o que o seu cão"><input value={cur.title || ''} onChange={(e) => set({ title: e.target.value })} disabled={!canEdit} maxLength={80} /></Field>
            <Field label="Destaque do título" hint="Final do título, em outra cor. Ex.: ama."><input value={cur.emphasis || ''} onChange={(e) => set({ emphasis: e.target.value })} disabled={!canEdit} maxLength={40} /></Field>
            <Field label="Chamada" wide hint="Frase curta abaixo do título."><input value={cur.intro || ''} onChange={(e) => set({ intro: e.target.value })} disabled={!canEdit} maxLength={90} /></Field>
            <Field label="Texto" wide hint={`${(cur.description || '').length}/240`}><textarea value={cur.description || ''} onChange={(e) => set({ description: e.target.value })} disabled={!canEdit} maxLength={240} rows={3} /></Field>

            <Field label="Texto do botão"><input value={cur.cta_label || ''} onChange={(e) => set({ cta_label: e.target.value })} disabled={!canEdit} maxLength={40} placeholder="Ex.: Ver presentes" /></Field>
            <Field label="Link do botão" hint="Página da loja (/loja, /planos, /loja?section=mordedores, /produto/…) ou https://…"><input value={cur.cta_url || ''} onChange={(e) => set({ cta_url: e.target.value })} disabled={!canEdit} maxLength={300} /></Field>
            <Field label="Link secundário: texto" hint="Opcional. Ex.: Conheça o Club"><input value={cur.secondary_label || ''} onChange={(e) => set({ secondary_label: e.target.value })} disabled={!canEdit} maxLength={40} /></Field>
            <Field label="Link secundário: endereço"><input value={cur.secondary_url || ''} onChange={(e) => set({ secondary_url: e.target.value })} disabled={!canEdit} maxLength={300} placeholder="/planos" /></Field>

            <Field label="Cores"><select value={cur.theme} onChange={(e) => set({ theme: e.target.value as Draft['theme'] })} disabled={!canEdit}>
              {THEMES.map((t) => <option key={t.value} value={t.value}>{t.label}</option>)}</select></Field>
            <Field label="Imagem do banner"><select value={cur.visual} onChange={(e) => set({ visual: e.target.value as Draft['visual'] })} disabled={!canEdit}>
              {VISUALS.map((t) => <option key={t.value} value={t.value}>{t.label}</option>)}</select></Field>

            {needsPhoto && (
              <>
                <Field label="Foto enviada" wide hint="JPG, PNG ou WebP, até 8 MB. Quadrada fica melhor. Tem preferência sobre a foto do produto.">
                  <div className="adm-photos">
                    {(filePreview || cur.image) && (
                      <figure className="adm-photo">
                        <img src={filePreview || cur.picture} alt="" />
                        {canEdit && (
                          <figcaption className="adm-photo__actions">
                            <button type="button" className="is-danger" disabled={busy} aria-label="Remover foto" title="Remover foto"
                              onClick={() => (filePreview ? setFile(null) : removeImage())}>✕</button>
                          </figcaption>
                        )}
                      </figure>
                    )}
                    {canEdit && (
                      <label className={`adm-photo adm-photo--add ${busy ? 'is-busy' : ''}`}>
                        <input type="file" accept="image/jpeg,image/png,image/webp" disabled={busy}
                          onChange={(e) => { setFile(e.target.files?.[0] || null); e.target.value = ''; }} />
                        <span aria-hidden>+</span>
                        <small>{filePreview || cur.image ? 'Trocar foto' : 'Enviar foto'}</small>
                      </label>
                    )}
                  </div>
                </Field>
                <Field label="Ou usar a foto de um produto" hint="Vale quando não há foto enviada. Se o produto sair da loja, o banner some junto.">
                  <select value={cur.product ?? ''} onChange={(e) => set({ product: e.target.value ? Number(e.target.value) : null })} disabled={!canEdit}>
                    <option value="">Nenhum</option>
                    {products.data?.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
                  </select>
                </Field>
                <Field label="Descrição da foto" hint="Para leitores de tela. Ex.: Mordedor de nylon em formato de osso."><input value={cur.image_alt || ''} onChange={(e) => set({ image_alt: e.target.value })} disabled={!canEdit} maxLength={160} /></Field>
              </>
            )}

            <Field label="Aparece a partir de" hint="Vazio = já aparece."><input type="datetime-local" value={toLocalInput(cur.starts_at)} onChange={(e) => set({ starts_at: fromLocalInput(e.target.value) })} disabled={!canEdit} /></Field>
            <Field label="Sai do ar em" hint="Vazio = sem prazo."><input type="datetime-local" value={toLocalInput(cur.ends_at)} onChange={(e) => set({ ends_at: fromLocalInput(e.target.value) })} disabled={!canEdit} /></Field>
            {me.can.marketing_view && (
              <Field label="Campanha de marketing" hint="Opcional: liga o banner a uma campanha de Campanhas e cupons." wide>
                <select value={cur.campaign ?? ''} onChange={(e) => set({ campaign: e.target.value ? Number(e.target.value) : null })} disabled={!canEdit}>
                  <option value="">Nenhuma</option>
                  {campaigns.data?.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
                </select>
              </Field>
            )}
          </div>
        </>
      )}
    </Drawer>
  );
}
