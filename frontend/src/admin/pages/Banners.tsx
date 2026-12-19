import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import type { HomeBanner, StoreSection } from '../../api/types';
import { CampaignSlide } from '../../components/CampaignCarousel';
import { adminApi, type AdminHomeBanner, type BannerImageSlot, type AdminHomeBanners, type Campaign, type PromoMenu, type HomeHero, uploadBannerImage, useAdminApi } from '../api';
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
  { value: 'none', label: 'Nenhuma (só texto, bom com imagem de fundo)' },
] as const;
const STATUS_TONE: Record<AdminHomeBanner['status'], 'ok' | 'warn' | 'danger' | 'info' | ''> = {
  live: 'ok', scheduled: 'info', ended: '', off: '', no_picture: 'warn',
};

type Draft = Partial<AdminHomeBanner>;

/** Seções da store com banners próprios: onde aparecem e o que a loja mostra quando não há nenhum no ar. */
export const BANNER_SECTIONS: { value: StoreSection; path: string; label: string; where: string; empty: string }[] = [
  { value: 'home', path: '', label: 'Home', where: 'O carrossel grande do topo da página inicial do site (/) e da Store (/store).', empty: 'Sem nenhum banner no ar, a página inicial mostra o cabeçalho padrão, editável em “Topo da home sem banner” abaixo, e a Store mostra os banners padrão (Loja e Club).' },
  { value: 'loja', path: 'loja', label: 'Loja', where: 'No topo da página Loja (todos os produtos) e dos departamentos. Um departamento sem banner próprio usa os da loja toda. Na busca não aparecem.', empty: 'Sem banner no ar, a página mostra o cabeçalho padrão (título e ilustração).' },
  { value: 'club', path: 'club', label: 'Club', where: 'No topo da página do Club (escolha do box), no lugar do cabeçalho.', empty: 'Sem banner no ar, a página mostra o cabeçalho padrão “Escolha o box do seu cão”.' },
  { value: 'produto', path: 'produto', label: 'Produto', where: 'Em todas as páginas de produto, numa faixa abaixo do produto, antes de “Você também pode gostar”.', empty: 'Sem banner no ar, a faixa não aparece.' },
  { value: 'carrinho', path: 'carrinho', label: 'Carrinho', where: 'No carrinho, numa faixa abaixo dos itens (e abaixo do aviso de carrinho vazio).', empty: 'Sem banner no ar, a faixa não aparece.' },
  { value: 'ajuda', path: 'ajuda', label: 'Ajuda', where: 'No topo da página de Ajuda, no lugar do cabeçalho.', empty: 'Sem banner no ar, a página mostra o cabeçalho padrão “Como podemos ajudar?”.' },
  { value: 'promocoes', path: 'promocoes', label: 'Promoções', where: 'No topo da vitrine de Promoções (/promocoes), a página que junta sozinha todos os produtos com preço promocional vigente.', empty: 'Sem banner no ar, a vitrine mostra o cabeçalho padrão, editável em “Link no menu e cabeçalho da vitrine” abaixo. Para usar o mesmo banner da Home, abra a aba Home e use “Copiar para… Promoções”.' },
  { value: 'minha_vila', path: 'minha-vila', label: 'Minha Vila', where: 'Na área do cliente, numa faixa logo abaixo do “Oi, nome”. Bom para recados aos assinantes.', empty: 'Sem banner no ar, a faixa não aparece.' },
];
type ColorField = 'bg_color' | 'text_color' | 'emphasis_color' | 'button_color' | 'button_text_color';

/** Cores de cada conjunto: valem quando a cor livre fica vazia. */
const THEME_COLORS: Record<string, Record<ColorField, string>> = {
  patinha: { bg_color: '#e25d28', text_color: '#301f03', emphasis_color: '#ffe1bc', button_color: '#301f03', button_text_color: '#ffe1bc' },
  terra: { bg_color: '#562a22', text_color: '#ffe1bc', emphasis_color: '#ffe1bc', button_color: '#ffe1bc', button_text_color: '#301f03' },
  chamego: { bg_color: '#ffe1bc', text_color: '#301f03', emphasis_color: '#562a22', button_color: '#301f03', button_text_color: '#ffe1bc' },
};
const COLOR_FIELDS: { key: ColorField; label: string }[] = [
  { key: 'bg_color', label: 'Fundo' }, { key: 'text_color', label: 'Texto' }, { key: 'emphasis_color', label: 'Destaque do título' },
  { key: 'button_color', label: 'Botão' }, { key: 'button_text_color', label: 'Texto do botão' },
];
const PALETTE = ['#e25d28', '#ffe1bc', '#562a22', '#301f03', '#ffffff'];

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
const isHex = (v?: string) => !!v && /^#[0-9a-fA-F]{6}$/.test(v);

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

function asStoreBanner(d: Draft, localPicture?: string, bg?: { background: string; background_mobile: string }): HomeBanner {
  return {
    background: bg ? bg.background : d.background_image || '', background_mobile: bg ? bg.background_mobile : d.background_image_mobile || '',
    id: d.id ?? 0, title: d.title || 'Título do banner', emphasis: d.emphasis || '', intro: d.intro || '',
    description: d.description || '', cta_label: d.cta_label || 'Texto do botão', cta_url: d.cta_url || '/loja',
    secondary_label: d.secondary_label || '', secondary_url: d.secondary_url || '', theme: d.theme || 'patinha',
    colors: { bg: d.bg_color || undefined, text: d.text_color || undefined, emphasis: d.emphasis_color || undefined, button: d.button_color || undefined, button_text: d.button_text_color || undefined },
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

/** Link Promoções do menu, do menu do celular e do rodapé da loja, e o cabeçalho padrão da vitrine /promocoes. */
function PromoMenuCard({ data, canEdit, onSaved }: { data: AdminHomeBanners; canEdit: boolean; onSaved: (d: AdminHomeBanners) => void }) {
  const [form, setForm] = useState<PromoMenu>(data.promo_menu);
  const { busy, run } = useAction();
  useEffect(() => setForm(data.promo_menu), [data.promo_menu]);
  const set = (patch: Partial<PromoMenu>) => setForm((f) => ({ ...f, ...patch }));
  const changed = JSON.stringify(form) !== JSON.stringify(data.promo_menu);
  const save = () => run(async () => onSaved(await adminApi.post<AdminHomeBanners>('/home-banners/promo-menu/', { section: 'promocoes', ...form })),
    'Link de Promoções atualizado na loja');
  return (
    <Card className="adm-section" title="Link no menu e cabeçalho da vitrine"
      subtitle="O link aparece no menu de categorias, no menu do celular e no rodapé da loja, e leva à vitrine /promocoes. O cabeçalho abaixo é o que a vitrine mostra quando não há banner no ar nesta aba.">
      <div className="adm-form">
        <Field label="Texto do link no menu" hint="Ex.: Promoções, Ofertas, Outlet, Black Friday. Vazio volta para “Promoções”.">
          <input value={form.label} maxLength={30} disabled={!canEdit} onChange={(e) => set({ label: e.target.value })} />
        </Field>
        <Field label="Quando o link aparece">
          <select value={form.visibility} disabled={!canEdit} onChange={(e) => set({ visibility: e.target.value as PromoMenu['visibility'] })}>
            {data.promo_visibility_choices.map((c) => <option key={c.value} value={c.value}>{c.label}</option>)}
          </select>
        </Field>
        <Field label="Etiqueta do cabeçalho" hint="A linha pequena acima do título.">
          <input value={form.intro} maxLength={60} disabled={!canEdit} onChange={(e) => set({ intro: e.target.value })} />
        </Field>
        <Field label="Título da vitrine" hint="Vazio volta para “Promoções”.">
          <input value={form.title} maxLength={60} disabled={!canEdit} onChange={(e) => set({ title: e.target.value })} />
        </Field>
        <Field label="Destaque do título" hint="A parte colorida depois do título (ex.: da Vila.). Pode ficar vazia.">
          <input value={form.emphasis} maxLength={60} disabled={!canEdit} onChange={(e) => set({ emphasis: e.target.value })} />
        </Field>
        <Field label="Frase do cabeçalho" hint="Pode ficar vazia." wide>
          <textarea value={form.description} maxLength={300} rows={2} disabled={!canEdit} onChange={(e) => set({ description: e.target.value })} />
        </Field>
      </div>
      {form.visibility === 'always' && <p className="adm-cell-sub">Com “Sempre”, o link aparece mesmo sem promoção no ar; a vitrine mostra “Nenhuma promoção no ar agora”.</p>}
      {canEdit && (
        <div className="adm-row" style={{ marginTop: '0.75rem' }}>
          <Btn variant="primary" disabled={busy || !changed} onClick={save}>Salvar</Btn>
          {changed && <Btn variant="ghost" disabled={busy} onClick={() => setForm(data.promo_menu)}>Desfazer</Btn>}
        </div>
      )}
    </Card>
  );
}

/** Topo da página inicial do site quando não há banner da aba Home no ar. */
function HomeHeroCard({ data, canEdit, onSaved }: { data: AdminHomeBanners; canEdit: boolean; onSaved: (d: AdminHomeBanners) => void }) {
  const [form, setForm] = useState<HomeHero>(data.home_hero);
  const { busy, run } = useAction();
  useEffect(() => setForm(data.home_hero), [data.home_hero]);
  const set = (patch: Partial<HomeHero>) => setForm((f) => ({ ...f, ...patch }));
  const changed = JSON.stringify(form) !== JSON.stringify(data.home_hero);
  const save = () => run(async () => onSaved(await adminApi.post<AdminHomeBanners>('/home-banners/home-hero/', { section: 'home', ...form })),
    'Topo da home atualizado no site');
  const live = data.sections.find((s) => s.value === 'home')?.live ?? 0;
  return (
    <Card className="adm-section" title="Topo da home sem banner"
      subtitle={live
        ? `Agora há ${live} ${live === 1 ? 'banner' : 'banners'} no ar nesta aba, então a página inicial mostra o carrossel. Este cabeçalho volta sozinho quando nenhum banner estiver no ar.`
        : 'Nenhum banner no ar nesta aba: é este cabeçalho que aparece no topo da página inicial do site.'}>
      <div className="adm-form">
        <Field label="Etiqueta" hint="A linha pequena acima do título. Pode ficar vazia.">
          <input value={form.label} maxLength={40} disabled={!canEdit} onChange={(e) => set({ label: e.target.value })} />
        </Field>
        <Field label="Título" hint="Vazio volta para o padrão.">
          <input value={form.title} maxLength={60} disabled={!canEdit} onChange={(e) => set({ title: e.target.value })} />
        </Field>
        <Field label="Destaque do título" hint="A parte colorida depois do título (ex.: da rotina.). Pode ficar vazia.">
          <input value={form.emphasis} maxLength={60} disabled={!canEdit} onChange={(e) => set({ emphasis: e.target.value })} />
        </Field>
        <Field label="Texto" hint="Pode ficar vazio." wide>
          <textarea value={form.text} maxLength={400} rows={3} disabled={!canEdit} onChange={(e) => set({ text: e.target.value })} />
        </Field>
        <Field label="Botão principal">
          <input value={form.cta_label} maxLength={40} disabled={!canEdit} onChange={(e) => set({ cta_label: e.target.value })} />
        </Field>
        <Field label="Link do botão principal" hint="Página do site (/club, /store, /loja, /sobre) ou https://…">
          <input value={form.cta_url} maxLength={300} disabled={!canEdit} onChange={(e) => set({ cta_url: e.target.value })} />
        </Field>
        <Field label="Segundo botão" hint="Vazio esconde o segundo botão.">
          <input value={form.secondary_label} maxLength={40} disabled={!canEdit} onChange={(e) => set({ secondary_label: e.target.value })} />
        </Field>
        <Field label="Link do segundo botão">
          <input value={form.secondary_url} maxLength={300} disabled={!canEdit} onChange={(e) => set({ secondary_url: e.target.value })} />
        </Field>
      </div>
      {canEdit && (
        <div className="adm-row" style={{ marginTop: '0.75rem' }}>
          <Btn variant="primary" disabled={busy || !changed} onClick={save}>Salvar</Btn>
          {changed && <Btn variant="ghost" disabled={busy} onClick={() => setForm(data.home_hero)}>Desfazer</Btn>}
        </div>
      )}
    </Card>
  );
}

export default function Banners({ section = 'home' }: { section?: StoreSection }) {
  const { me } = useAdmin();
  const canEdit = me.can.marketing_edit;
  const info = BANNER_SECTIONS.find((s) => s.value === section) ?? BANNER_SECTIONS[0];
  const [department, setDepartment] = useState('');
  const scope = { section, department: section === 'loja' ? department : '' };
  const list = useAdminApi<AdminHomeBanners>(`/admin/home-banners/?section=${scope.section}&department=${encodeURIComponent(scope.department)}`);
  const [draft, setDraft] = useState<Draft | null>(null);
  const { busy, run } = useAction();
  const banners = list.data?.banners || [];
  const live = banners.filter((b) => b.status === 'live').length;
  const deptName = list.data?.departments.find((d) => d.slug === scope.department)?.name;
  const scopeName = section === 'loja' ? (deptName ? `departamento ${deptName}` : 'loja toda') : info.label;

  const move = (from: number, to: number) => {
    const ids = banners.map((b) => b.id);
    const [moved] = ids.splice(from, 1);
    ids.splice(to, 0, moved);
    run(async () => list.setData(await adminApi.post<AdminHomeBanners>('/home-banners/order/', { ...scope, ids })), 'Ordem atualizada');
  };
  const setAutoplay = (seconds: number) => run(async () => list.setData(await adminApi.post<AdminHomeBanners>('/home-banners/autoplay/', { ...scope, seconds })),
    seconds ? `Os banners passam sozinhos a cada ${seconds} segundos` : 'Passagem automática desligada');
  // Copiar para…: cria um banner igual (textos, cores, fotos, período) em outra aba, editável à parte.
  const copyTo = (b: AdminHomeBanner, target: string) => {
    const [to, dept = ''] = target.split(':');
    const where = BANNER_SECTIONS.find((s) => s.value === to)?.label ?? to;
    run(async () => {
      await adminApi.post(`/home-banners/${b.id}/copy/`, { section: to, department: dept });
      await list.reload();
    }, to === section && dept === scope.department ? 'Banner duplicado nesta aba' : `Banner copiado para ${where}. Edite a cópia lá, se quiser.`);
  };
  const toggle = (b: AdminHomeBanner) => run(async () => { await adminApi.patch(`/home-banners/${b.id}/`, { is_active: !b.is_active }); await list.reload(); },
    b.is_active ? 'Banner desativado' : 'Banner ativado');
  const newBanner = () => setDraft({ name: '', section: scope.section, department: scope.department, is_active: true, theme: 'patinha', visual: 'boxes', title: '', emphasis: '', intro: '', description: '', cta_label: '', cta_url: '/loja', secondary_label: '', secondary_url: '', image_alt: '', product: null, campaign: null, starts_at: null, ends_at: null });
  // Atalho: banner já preenchido que leva à vitrine de Promoções (ela se monta sozinha com os preços promocionais vigentes).
  const promoBanner = () => setDraft({ name: 'Promoções', section: scope.section, department: scope.department, is_active: true, theme: 'patinha', visual: 'boxes', title: 'Promoções', emphasis: 'da Vila.', intro: 'Por tempo limitado', description: 'Preços especiais em produtos escolhidos pela curadoria PetVila, enquanto durar a promoção.', cta_label: 'Ver promoções', cta_url: '/promocoes', secondary_label: '', secondary_url: '', image_alt: '', product: null, campaign: null, starts_at: null, ends_at: null });

  return (
    <div>
      <PageHeader title={`Banners da store · ${info.label}`}
        subtitle={`${info.where} Crie um banner para cada campanha, escolha a ordem, as cores, a foto e o período em que ele aparece. ${info.empty}`}
        actions={canEdit && <>
          {section !== 'promocoes' && <Btn onClick={promoBanner}>Banner de Promoções</Btn>}
          <Btn variant="primary" onClick={newBanner}>Novo banner{section === 'loja' ? ` (${scopeName})` : ''}</Btn>
        </>} />

      {list.error ? <ErrorBox error={list.error} retry={list.reload} /> : !list.data ? <Loading /> : (
        <>
          <SectionSummary data={list.data} current={section} />
          {section === 'loja' && (
            <Card className="adm-section" title="Onde aparece"
              subtitle="“Loja toda” vale para a página Loja e para todo departamento que não tiver banner próprio. Um banner de departamento aparece nele e nas subcategorias dele.">
              <div className="adm-row" role="group" aria-label="Escolher departamento">
                <Btn size="sm" variant={!department ? 'primary' : 'default'} aria-pressed={!department} onClick={() => setDepartment('')}>
                  Loja toda{list.data.all_store.total ? ` · ${list.data.all_store.live} no ar` : ''}
                </Btn>
                {list.data.departments.map((d) => (
                  <Btn key={d.slug} size="sm" variant={department === d.slug ? 'primary' : 'default'} aria-pressed={department === d.slug} onClick={() => setDepartment(d.slug)}>
                    {d.name}{d.total ? ` · ${d.live} no ar` : ''}
                  </Btn>
                ))}
              </div>
            </Card>
          )}
          {section === 'promocoes' && <PromoMenuCard data={list.data} canEdit={canEdit} onSaved={list.setData} />}
          {section === 'home' && <HomeHeroCard data={list.data} canEdit={canEdit} onSaved={list.setData} />}
          <Card className="adm-section" title="Passagem automática"
            subtitle={`${live} ${live === 1 ? 'banner no ar' : 'banners no ar'} em ${scopeName}. O intervalo vale para os carrosséis de todas as seções. A passagem pausa sozinha quando o cliente põe o mouse em cima, navega pelo teclado ou prefere menos movimento, e tem botão de pausa.`}>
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
            <Card className="adm-section"><EmptyState title={`Nenhum banner em ${scopeName}`}>{section === 'loja' && department
              ? `Este departamento está usando os banners da loja toda (ou o cabeçalho padrão, se não houver). Crie um banner só para ${deptName || 'ele'}.`
              : `${info.empty} Crie o primeiro banner da sua campanha.`}</EmptyState></Card>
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
                          <select className="adm-btn adm-btn--default adm-btn--sm adm-banner-copy" value="" disabled={busy}
                            aria-label={`Copiar ${b.name} para outra aba`} onChange={(e) => e.target.value && copyTo(b, e.target.value)}>
                            <option value="">Copiar para…</option>
                            {BANNER_SECTIONS.map((s) => (
                              <option key={s.value} value={s.value}>{s.value === section && !scope.department ? `${s.label} (duplicar aqui)` : s.label}</option>
                            ))}
                            {(list.data?.departments || []).map((d) => <option key={d.slug} value={`loja:${d.slug}`}>Loja · {d.name}</option>)}
                          </select>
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

      <BannerDrawer draft={draft} canEdit={canEdit} departments={list.data?.departments || []} onClose={() => setDraft(null)} onSaved={() => { setDraft(null); list.reload(); }} />
    </div>
  );
}

/** Quantos banners cada seção tem no ar: atalho para as outras abas. */
function SectionSummary({ data, current }: { data: AdminHomeBanners; current: StoreSection }) {
  return (
    <div className="adm-row adm-section" style={{ gap: '0.4rem', flexWrap: 'wrap' }} aria-label="Banners no ar por seção">
      <span className="adm-cell-sub">No ar agora:</span>
      {BANNER_SECTIONS.map((s) => {
        const c = data.sections.find((x) => x.value === s.value);
        return (
          <Link key={s.value} to={s.path ? `/admin/banners/${s.path}` : '/admin/banners'} className="adm-chip-link" aria-current={s.value === current ? 'page' : undefined}>
            <Badge tone={c?.live ? 'ok' : ''}>{s.label}: {c?.live ?? 0}{c && c.total > c.live ? ` de ${c.total}` : ''}</Badge>
          </Link>
        );
      })}
    </div>
  );
}

function BannerDrawer({ draft, canEdit, departments, onClose, onSaved }: {
  draft: Draft | null; canEdit: boolean; departments: { slug: string; name: string }[]; onClose: () => void; onSaved: () => void;
}) {
  const { me, toast } = useAdmin();
  const [d, setD] = useState<Draft | null>(null);
  const [files, setFiles] = useState<Partial<Record<BannerImageSlot, File>>>({});
  const [previews, setPreviews] = useState<Partial<Record<BannerImageSlot, string>>>({});
  const setFile = (slot: BannerImageSlot, f: File | null) => setFiles((cur) => {
    const next = { ...cur };
    if (f) next[slot] = f; else delete next[slot];
    return next;
  });
  const filePreview = previews.main || '';
  const { busy, run } = useAction();
  const products = useAdminApi<{ id: number; name: string; picture: string }[]>(draft ? '/admin/home-banners/products/' : null);
  const campaigns = useAdminApi<Campaign[]>(draft && me.can.marketing_view ? '/admin/campaigns/' : null);
  const cur = d ?? draft;
  const set = (patch: Draft) => setD({ ...cur, ...patch });

  useEffect(() => {
    const urls = Object.fromEntries(Object.entries(files).map(([k, f]) => [k, URL.createObjectURL(f as File)]));
    setPreviews(urls);
    return () => Object.values(urls).forEach((u) => URL.revokeObjectURL(u));
  }, [files]);

  const close = () => { setD(null); setFiles({}); onClose(); };
  const missing = cur && [
    !cur.name?.trim() && 'nome interno', !cur.title?.trim() && 'título', !cur.cta_label?.trim() && 'texto do botão',
    !cur.cta_url?.trim() && 'link do botão',
  ].filter(Boolean);
  const save = () => {
    if (!cur) return;
    if (missing && missing.length) { toast(`Falta preencher: ${missing.join(', ')}.`, 'error'); return; }
    run(async () => {
      const body: Record<string, unknown> = { ...cur };
      for (const k of ['id', 'section_label', 'image', 'background_image', 'background_image_mobile', 'picture', 'status', 'status_label', 'product_name', 'campaign_name', 'theme_label', 'visual_label', 'updated_at', 'position']) delete body[k];
      const saved = cur.id ? await adminApi.patch<AdminHomeBanner>(`/home-banners/${cur.id}/`, body) : await adminApi.post<AdminHomeBanner>('/home-banners/', body);
      for (const [slot, f] of Object.entries(files)) await uploadBannerImage(saved.id, f as File, slot as BannerImageSlot);
      setD(null); setFiles({});
      onSaved();
    }, 'Banner salvo');
  };
  const removeImage = (slot: BannerImageSlot = 'main') => cur?.id && run(async () => {
    const fresh = await adminApi.del<AdminHomeBanner>(`/home-banners/${cur.id}/image/?slot=${slot}`);
    setD({ ...cur, image: fresh.image, picture: fresh.picture, background_image: fresh.background_image, background_image_mobile: fresh.background_image_mobile });
  }, 'Imagem removida');
  const remove = () => {
    if (!cur?.id || !window.confirm(`Excluir o banner “${cur.name}”? Se quiser só tirar da loja, use Desativar.`)) return;
    run(async () => { await adminApi.del(`/home-banners/${cur.id}/`); setD(null); onSaved(); }, 'Banner excluído');
  };

  const productPicture = products.data?.find((p) => p.id === cur?.product)?.picture;
  const shownPicture = filePreview || (cur?.image ? cur.picture : '') || productPicture || '';
  const needsPhoto = cur?.visual === 'photo' || cur?.visual === 'photo_round';
  const bgShown = { background: previews.background || cur?.background_image || '', background_mobile: previews.background_mobile || cur?.background_image_mobile || '' };

  return (
    <Drawer open={!!draft} wide title={cur?.id ? `Banner: ${cur.name}` : 'Novo banner'} onClose={close}
      footer={canEdit ? <>{cur?.id && <Btn variant="danger" onClick={remove}>Excluir</Btn>}<span className="adm-spacer" />
        <Btn onClick={close}>Cancelar</Btn><Btn variant="primary" busy={busy} onClick={save}>{cur?.id ? 'Salvar banner' : 'Criar banner'}</Btn></> : undefined}>
      {cur && (
        <>
          <p className="adm-field__label">Prévia (como fica na loja)</p>
          <Preview banner={asStoreBanner(cur, shownPicture, bgShown)} />
          {needsPhoto && !shownPicture && <p className="adm-note adm-note--warn">Este banner precisa de foto: envie uma ou escolha um produto. Sem foto ele não aparece na loja.</p>}
          {missing && missing.length > 0 && <p className="adm-note">Falta preencher: {missing.join(', ')}.</p>}

          <div className="adm-form" style={{ marginTop: '1rem' }}>
            <Field label="Nome interno" hint="Só aparece aqui no painel."><input value={cur.name || ''} onChange={(e) => set({ name: e.target.value })} placeholder="Ex.: Natal 2026" disabled={!canEdit} maxLength={80} /></Field>
            <Field label="Seção da loja" hint="Em que página o banner aparece. Trocar aqui move o banner para a outra aba.">
              <select value={cur.section || 'home'} onChange={(e) => set({ section: e.target.value as StoreSection, department: '' })} disabled={!canEdit}>
                {BANNER_SECTIONS.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
              </select>
            </Field>
            {cur.section === 'loja' ? (
              <Field label="Departamento" hint="Loja toda = página Loja e departamentos sem banner próprio.">
                <select value={cur.department || ''} onChange={(e) => set({ department: e.target.value })} disabled={!canEdit}>
                  <option value="">Loja toda</option>
                  {departments.map((d) => <option key={d.slug} value={d.slug}>{d.name}</option>)}
                </select>
              </Field>
            ) : <span />}
            <label className="adm-check"><input type="checkbox" checked={cur.is_active ?? true} onChange={(e) => set({ is_active: e.target.checked })} disabled={!canEdit} /> Ativo (aparece na loja dentro do período)</label>

            <Field label="Título" hint="Ex.: Tudo o que o seu cão"><input value={cur.title || ''} onChange={(e) => set({ title: e.target.value })} disabled={!canEdit} maxLength={80} /></Field>
            <Field label="Destaque do título" hint="Final do título, em outra cor. Ex.: ama."><input value={cur.emphasis || ''} onChange={(e) => set({ emphasis: e.target.value })} disabled={!canEdit} maxLength={40} /></Field>
            <Field label="Chamada" wide hint="Frase curta abaixo do título."><input value={cur.intro || ''} onChange={(e) => set({ intro: e.target.value })} disabled={!canEdit} maxLength={90} /></Field>
            <Field label="Texto" wide hint={`${(cur.description || '').length}/240`}><textarea value={cur.description || ''} onChange={(e) => set({ description: e.target.value })} disabled={!canEdit} maxLength={240} rows={3} /></Field>

            <Field label="Texto do botão"><input value={cur.cta_label || ''} onChange={(e) => set({ cta_label: e.target.value })} disabled={!canEdit} maxLength={40} placeholder="Ex.: Ver presentes" /></Field>
            <Field label="Link do botão" hint="Página da loja (/loja, /promocoes, /planos, /loja?section=mordedores, /loja/nome-do-produto) ou https://…"><input value={cur.cta_url || ''} onChange={(e) => set({ cta_url: e.target.value })} disabled={!canEdit} maxLength={300} /></Field>
            <Field label="Link secundário: texto" hint="Opcional. Ex.: Conheça o Club"><input value={cur.secondary_label || ''} onChange={(e) => set({ secondary_label: e.target.value })} disabled={!canEdit} maxLength={40} /></Field>
            <Field label="Link secundário: endereço"><input value={cur.secondary_url || ''} onChange={(e) => set({ secondary_url: e.target.value })} disabled={!canEdit} maxLength={300} placeholder="/planos" /></Field>

            <Field label="Cores (conjunto)"><select value={cur.theme} onChange={(e) => set({ theme: e.target.value as Draft['theme'] })} disabled={!canEdit}>
              {THEMES.map((t) => <option key={t.value} value={t.value}>{t.label}</option>)}</select></Field>
            <Field label="Imagem do banner"><select value={cur.visual} onChange={(e) => set({ visual: e.target.value as Draft['visual'] })} disabled={!canEdit}>
              {VISUALS.map((t) => <option key={t.value} value={t.value}>{t.label}</option>)}</select></Field>

            <ColorEditor cur={cur} canEdit={canEdit} set={set} />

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
                              onClick={() => (filePreview ? setFile('main', null) : removeImage('main'))}>✕</button>
                          </figcaption>
                        )}
                      </figure>
                    )}
                    {canEdit && (
                      <label className={`adm-photo adm-photo--add ${busy ? 'is-busy' : ''}`}>
                        <input type="file" accept="image/jpeg,image/png,image/webp" disabled={busy}
                          onChange={(e) => { setFile('main', e.target.files?.[0] || null); e.target.value = ''; }} />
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

            <Field label="Imagem de fundo" wide hint="Opcional. Cobre o banner inteiro, atrás do texto; a cor escolhida vira um véu à esquerda para o texto continuar legível. Horizontal, 1920×900 ou maior.">
              <ImageSlot url={bgShown.background} canEdit={canEdit} busy={busy} wide label={bgShown.background ? 'Trocar fundo' : 'Enviar fundo'}
                onPick={(f) => setFile('background', f)} onRemove={() => (previews.background ? setFile('background', null) : removeImage('background'))} />
            </Field>
            <Field label="Imagem de fundo no celular" wide hint="Opcional. Vertical (ex.: 1080×1600). Sem ela, o celular usa a imagem de fundo acima.">
              <ImageSlot url={bgShown.background_mobile} canEdit={canEdit} busy={busy} label={bgShown.background_mobile ? 'Trocar' : 'Enviar'}
                onPick={(f) => setFile('background_mobile', f)} onRemove={() => (previews.background_mobile ? setFile('background_mobile', null) : removeImage('background_mobile'))} />
            </Field>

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

function ImageSlot({ url, canEdit, busy, label, wide, onPick, onRemove }: {
  url: string; canEdit: boolean; busy: boolean; label: string; wide?: boolean; onPick: (f: File) => void; onRemove: () => void;
}) {
  return (
    <div className="adm-photos">
      {url && (
        <figure className={`adm-photo ${wide ? 'adm-photo--wide' : 'adm-photo--tall'}`}>
          <img src={url} alt="" />
          {canEdit && (
            <figcaption className="adm-photo__actions">
              <button type="button" className="is-danger" disabled={busy} aria-label="Remover imagem" title="Remover imagem" onClick={onRemove}>✕</button>
            </figcaption>
          )}
        </figure>
      )}
      {canEdit && (
        <label className={`adm-photo adm-photo--add ${busy ? 'is-busy' : ''}`}>
          <input type="file" accept="image/jpeg,image/png,image/webp" disabled={busy}
            onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ''; if (f) onPick(f); }} />
          <span aria-hidden>+</span>
          <small>{label}</small>
        </label>
      )}
    </div>
  );
}

function ColorEditor({ cur, canEdit, set }: { cur: Draft; canEdit: boolean; set: (p: Draft) => void }) {
  const base = THEME_COLORS[cur.theme || 'patinha'];
  const eff = (k: ColorField) => (isHex(cur[k] as string) ? (cur[k] as string).toLowerCase() : base[k]);
  const warnings: string[] = [];
  if (contrast(eff('text_color'), eff('bg_color')) < 4.5) warnings.push('o texto está com pouco contraste com o fundo');
  if (contrast(eff('emphasis_color'), eff('bg_color')) < 3) warnings.push('o destaque do título some no fundo');
  if (contrast(eff('button_text_color'), eff('button_color')) < 4.5) warnings.push('o texto do botão está difícil de ler');
  const custom = COLOR_FIELDS.some(({ key }) => cur[key]);
  return (
    <div className="adm-field adm-field--wide">
      <span className="adm-field__label">Cores livres {custom && canEdit && (
        <button type="button" className="adm-link" onClick={() => set(Object.fromEntries(COLOR_FIELDS.map(({ key }) => [key, ''])) as Draft)}>voltar todas ao conjunto</button>
      )}</span>
      <div className="adm-colors">
        {COLOR_FIELDS.map(({ key, label }) => {
          const value = (cur[key] as string) || '';
          return (
            <div key={key} className={`adm-color ${value ? 'is-custom' : ''}`}>
              <span className="adm-color__label">{label}</span>
              <span className="adm-row" style={{ gap: '0.35rem' }}>
                <input type="color" value={eff(key)} disabled={!canEdit} aria-label={`${label}: escolher cor`}
                  onChange={(e) => set({ [key]: e.target.value } as Draft)} />
                <input className="adm-color__hex" value={value} placeholder={base[key]} disabled={!canEdit} maxLength={7} aria-label={`${label}: código da cor`}
                  onChange={(e) => set({ [key]: e.target.value.trim() } as Draft)} />
              </span>
              <span className="adm-color__swatches">
                {PALETTE.map((c) => <button key={c} type="button" disabled={!canEdit} style={{ background: c }} title={c} aria-label={`${label}: ${c}`}
                  onClick={() => set({ [key]: c } as Draft)} />)}
                {value && <button type="button" className="adm-color__reset" disabled={!canEdit} onClick={() => set({ [key]: '' } as Draft)} title="Usar a cor do conjunto" aria-label={`${label}: usar a cor do conjunto`}>↺</button>}
              </span>
            </div>
          );
        })}
      </div>
      <small className="adm-field__hint">Vazio = cor do conjunto escolhido em Cores. As bolinhas são as cores da marca.</small>
      {warnings.length > 0 && <p className="adm-note adm-note--warn">Atenção: {warnings.join('; ')}. Dá para salvar, mas o banner pode ficar difícil de ler.</p>}
    </div>
  );
}
