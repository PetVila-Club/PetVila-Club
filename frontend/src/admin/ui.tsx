import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { errorMessage } from '../lib/useApi';
import type { AdminMe, Lookups } from './api';

/* ------------------------------------------------------------------ formatos */

const brl = new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' });
const brlShort = new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL', maximumFractionDigits: 0 });
const compact = new Intl.NumberFormat('pt-BR', { notation: 'compact', maximumFractionDigits: 1 });
const num = new Intl.NumberFormat('pt-BR');

export const fmt = {
  money: (c: number | null | undefined) => (c === null || c === undefined ? '—' : brl.format(c / 100)),
  moneyShort: (c: number | null | undefined) => (c === null || c === undefined ? '—' : brlShort.format(Math.round(c / 100))),
  moneyAxis: (c: number) => (Math.abs(c) >= 100000 ? `R$ ${compact.format(c / 100)}` : brlShort.format(c / 100)),
  pct: (v: number | null | undefined, digits = 1) =>
    v === null || v === undefined || Number.isNaN(v) ? '—' : `${(v * 100).toFixed(digits).replace('.', ',')}%`,
  num: (v: number | null | undefined) => (v === null || v === undefined ? '—' : num.format(v)),
  month: (ym: string, long = false) => {
    const [y, m] = ym.split('-').map(Number);
    const d = new Date(Date.UTC(y, m - 1, 15));
    const label = d.toLocaleDateString('pt-BR', { month: long ? 'long' : 'short', timeZone: 'UTC' }).replace('.', '');
    return long ? `${label} de ${y}` : `${label}/${String(y).slice(2)}`;
  },
  day: (iso: string) => {
    const [, m, d] = iso.slice(0, 10).split('-');
    return `${d}/${m}`;
  },
  dateTime: (iso: string | null | undefined) => (iso
    ? new Date(iso).toLocaleString('pt-BR', { day: '2-digit', month: '2-digit', year: '2-digit', hour: '2-digit', minute: '2-digit' })
    : '—'),
  date: (iso: string | null | undefined) => {
    if (!iso) return '—';
    const [y, m, d] = iso.slice(0, 10).split('-');
    return `${d}/${m}/${y}`;
  },
};

/** Converte "1.234,56" / "1234.56" / "1234" em centavos. */
export function parseMoney(text: string): number | null {
  const clean = text.replace(/[^\d,.-]/g, '');
  if (!clean) return null;
  const normalized = clean.includes(',') ? clean.replace(/\./g, '').replace(',', '.') : clean;
  const value = Number(normalized);
  return Number.isFinite(value) ? Math.round(value * 100) : null;
}

export function centsToInput(c: number | null | undefined): string {
  if (c === null || c === undefined) return '';
  return (c / 100).toFixed(2).replace('.', ',');
}

/* ------------------------------------------------------------------ contexto */

export interface AdminCtx { me: AdminMe; lookups: Lookups | null; reloadLookups: () => void; toast: (msg: string, tone?: 'ok' | 'error') => void }
export const AdminContext = createContext<AdminCtx | null>(null);
export function useAdmin(): AdminCtx {
  const ctx = useContext(AdminContext);
  if (!ctx) throw new Error('useAdmin fora do painel');
  return ctx;
}

export function useToasts() {
  const [items, setItems] = useState<{ id: number; msg: string; tone: 'ok' | 'error' }[]>([]);
  const toast = useCallback((msg: string, tone: 'ok' | 'error' = 'ok') => {
    const id = Date.now() + Math.random();
    setItems((cur) => [...cur, { id, msg, tone }]);
    setTimeout(() => setItems((cur) => cur.filter((t) => t.id !== id)), tone === 'error' ? 7000 : 3500);
  }, []);
  const view = (
    <div className="adm-toasts" aria-live="polite">
      {items.map((t) => <div key={t.id} className={`adm-toast adm-toast--${t.tone}`}>{t.msg}</div>)}
    </div>
  );
  return { toast, view };
}

/** Executa uma ação com feedback (toast) e estado de carregamento. */
export function useAction() {
  const { toast } = useAdmin();
  const [busy, setBusy] = useState(false);
  const run = useCallback(async (fn: () => Promise<unknown>, success?: string) => {
    setBusy(true);
    try {
      await fn();
      if (success) toast(success);
      return true;
    } catch (err) {
      toast(errorMessage(err), 'error');
      return false;
    } finally {
      setBusy(false);
    }
  }, [toast]);
  return { busy, run };
}

/* ------------------------------------------------------------------ seleção em lote */

/**
 * Seleção de várias linhas de uma lista, para agir em lote (Felipe, 13/12/2026: toda lista com ação item a item
 * ganha "selecionar todos"). `visible` são os ids que podem ser marcados na tela agora; o que sai da tela deixa de
 * contar.
 */
export function useSelection(visible: number[]) {
  const [picked, setPicked] = useState<number[]>([]);
  const selected = picked.filter((id) => visible.includes(id));
  const all = visible.length > 0 && selected.length === visible.length;
  return {
    selected,
    all,
    has: (id: number) => selected.includes(id),
    toggle: (id: number) => setPicked((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id])),
    toggleAll: () => setPicked(all ? [] : visible),
    /** Marca ou desmarca um grupo (ex.: uma coluna do board). */
    setMany: (ids: number[], on: boolean) => setPicked((s) => (on ? Array.from(new Set([...s, ...ids])) : s.filter((x) => !ids.includes(x)))),
    clear: () => setPicked([]),
  };
}

export type Selection = ReturnType<typeof useSelection>;

/** Caixa de "selecionar todos" para o cabeçalho da tabela. */
export function SelectAllBox({ sel, disabled }: { sel: Selection; disabled?: boolean }) {
  return <input type="checkbox" aria-label="Selecionar todos" checked={sel.all} disabled={disabled}
    onClick={(e) => e.stopPropagation()} onChange={sel.toggleAll} />;
}

/** Caixa de uma linha. Não abre a linha ao clicar. */
export function SelectBox({ sel, id, label }: { sel: Selection; id: number; label?: string }) {
  return <input type="checkbox" aria-label={label ? `Selecionar ${label}` : 'Selecionar'} checked={sel.has(id)}
    onClick={(e) => e.stopPropagation()} onChange={() => sel.toggle(id)} />;
}

/**
 * Faz a mesma ação item a item, pelos endpoints de sempre (mesmas regras e permissões), e resume o resultado num
 * aviso só. Um item que falha não interrompe os outros.
 */
export function useBulk() {
  const { toast } = useAdmin();
  const [busy, setBusy] = useState(false);
  const run = useCallback(async (ids: number[], fn: (id: number) => Promise<unknown>, done: string) => {
    setBusy(true);
    let ok = 0;
    const failed: string[] = [];
    try {
      for (const id of ids) {
        try {
          await fn(id);
          ok += 1;
        } catch (err) {
          failed.push(errorMessage(err));
        }
      }
    } finally {
      setBusy(false);
    }
    if (failed.length) {
      const reasons = Array.from(new Set(failed)).slice(0, 3).join(' · ');
      toast(`${done}: ${ok} de ${ids.length}. ${failed.length} não foram: ${reasons}`, 'error');
    } else {
      toast(`${done}: ${ok}`);
    }
    return { ok, failed: failed.length };
  }, [toast]);
  return { busy, run };
}

/** Barra que aparece com itens marcados: quantos são, as ações e "limpar". */
export function BulkBar({ sel, children }: { sel: Selection; children: ReactNode }) {
  if (!sel.selected.length) return null;
  return (
    <div className="adm-bulkbar" role="toolbar" aria-label="Ações em lote">
      <strong>{sel.selected.length} selecionado{sel.selected.length > 1 ? 's' : ''}</strong>
      {children}
      <span className="adm-spacer" />
      <Btn size="sm" variant="ghost" onClick={sel.clear}>Limpar seleção</Btn>
    </div>
  );
}

/* ------------------------------------------------------------------ peças */

export function PageHeader({ title, subtitle, actions }: { title: string; subtitle?: ReactNode; actions?: ReactNode }) {
  return (
    <header className="adm-page-head">
      <div>
        <h1>{title}</h1>
        {subtitle && <p>{subtitle}</p>}
      </div>
      {actions && <div className="adm-page-head__actions">{actions}</div>}
    </header>
  );
}

export function Card({ title, subtitle, actions, children, className = '', flush = false }: {
  title?: ReactNode; subtitle?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string; flush?: boolean;
}) {
  return (
    <section className={`adm-card ${flush ? 'adm-card--flush' : ''} ${className}`}>
      {(title || actions) && (
        <div className="adm-card__head">
          <div>
            {title && <h2>{title}</h2>}
            {subtitle && <p>{subtitle}</p>}
          </div>
          {actions && <div className="adm-card__actions">{actions}</div>}
        </div>
      )}
      {children}
    </section>
  );
}

export function Kpi({ label, value, hint, delta, deltaLabel, tone }: {
  label: string; value: ReactNode; hint?: ReactNode; delta?: number | null; deltaLabel?: string; tone?: 'ok' | 'warn' | 'danger';
}) {
  const dir = delta === null || delta === undefined ? null : delta > 0.0005 ? 'up' : delta < -0.0005 ? 'down' : 'flat';
  return (
    <div className={`adm-kpi ${tone ? `adm-kpi--${tone}` : ''}`}>
      <span className="adm-kpi__label">{label}</span>
      <strong className="adm-kpi__value">{value}</strong>
      {(dir || hint) && (
        <span className="adm-kpi__foot">
          {dir && (
            <span className={`adm-delta adm-delta--${dir}`}>
              {dir === 'up' ? '▲' : dir === 'down' ? '▼' : '•'} {fmt.pct(Math.abs(delta!), 0)}
              {deltaLabel && <span className="adm-delta__label"> {deltaLabel}</span>}
            </span>
          )}
          {hint && <span className="adm-kpi__hint">{hint}</span>}
        </span>
      )}
    </div>
  );
}

export function Badge({ tone = '', children }: { tone?: 'ok' | 'warn' | 'danger' | 'info' | ''; children: ReactNode }) {
  return <span className={`adm-badge ${tone ? `adm-badge--${tone}` : ''}`}>{children}</span>;
}

export function statusTone(status: string): 'ok' | 'warn' | 'danger' | 'info' | '' {
  if (['active', 'paid', 'delivered', 'published', 'approved', 'closed', 'checked', 'finished_ok'].includes(status)) return 'ok';
  if (['canceled', 'refunded', 'past_due', 'rejected', 'divergent', 'exception', 'archived'].includes(status)) return 'danger';
  if (['pending', 'pending_payment', 'needs_review', 'paused', 'draft', 'in_review', 'planned'].includes(status)) return 'warn';
  if (['shipped', 'picking', 'fulfilling', 'suggested'].includes(status)) return 'info';
  return '';
}

/** Botão de excluir em dois passos: o primeiro clique arma, o segundo confirma. */
export function ConfirmDelete({ label, onConfirm, busy, confirmLabel = 'Confirmar exclusão' }: {
  label: string; onConfirm: () => void; busy?: boolean; confirmLabel?: string;
}) {
  const [armed, setArmed] = useState(false);
  if (!armed) return <Btn size="sm" variant="danger" onClick={() => setArmed(true)}>{label}</Btn>;
  return (
    <span className="adm-row">
      <Btn size="sm" variant="danger" busy={busy} onClick={onConfirm}>{confirmLabel}</Btn>
      <Btn size="sm" variant="ghost" onClick={() => setArmed(false)}>Cancelar</Btn>
    </span>
  );
}

export function Btn({ children, variant = 'default', size, busy, ...rest }: React.ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: 'default' | 'primary' | 'ghost' | 'danger'; size?: 'sm'; busy?: boolean;
}) {
  return (
    <button type="button" {...rest} disabled={rest.disabled || busy}
      className={`adm-btn adm-btn--${variant} ${size ? `adm-btn--${size}` : ''} ${rest.className || ''}`}>
      {busy && <span className="adm-spin" aria-hidden="true" />}
      {children}
    </button>
  );
}

export function Field({ label, hint, children, wide }: { label: string; hint?: ReactNode; children: ReactNode; wide?: boolean }) {
  return (
    <label className={`adm-field ${wide ? 'adm-field--wide' : ''}`}>
      <span className="adm-field__label">{label}</span>
      {children}
      {hint && <small className="adm-field__hint">{hint}</small>}
    </label>
  );
}

export function MoneyInput({ value, onChange, placeholder, ...rest }: {
  value: number | null | undefined; onChange: (cents: number | null) => void; placeholder?: string;
} & Omit<React.InputHTMLAttributes<HTMLInputElement>, 'value' | 'onChange'>) {
  const [text, setText] = useState(centsToInput(value));
  const focused = useRef(false);
  useEffect(() => {
    if (!focused.current) setText(centsToInput(value));
  }, [value]);
  return (
    <span className="adm-input-affix">
      <span>R$</span>
      <input {...rest} inputMode="decimal" value={text} placeholder={placeholder ?? '0,00'}
        onFocus={() => { focused.current = true; }}
        onBlur={() => { focused.current = false; setText(centsToInput(parseMoney(text))); }}
        onChange={(e) => { setText(e.target.value); onChange(parseMoney(e.target.value)); }} />
    </span>
  );
}

export function PercentInput({ value, onChange, step = 0.1 }: { value: number; onChange: (v: number) => void; step?: number }) {
  return (
    <span className="adm-input-affix adm-input-affix--end">
      <input type="number" step={step} value={Number((value * 100).toFixed(2))}
        onChange={(e) => onChange((Number(e.target.value) || 0) / 100)} />
      <span>%</span>
    </span>
  );
}

export function Drawer({ open, title, onClose, children, footer, wide, xl }: {
  open: boolean; title: ReactNode; onClose: () => void; children: ReactNode; footer?: ReactNode; wide?: boolean; xl?: boolean;
}) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);
  if (!open) return null;
  return (
    <div className="adm-drawer-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <aside className={`adm-drawer ${wide ? 'adm-drawer--wide' : ''} ${xl ? 'adm-drawer--xl' : ''}`} role="dialog" aria-modal="true" aria-label={typeof title === 'string' ? title : undefined}>
        <header className="adm-drawer__head">
          <h2>{title}</h2>
          <button type="button" className="adm-icon-btn" onClick={onClose} aria-label="Fechar">✕</button>
        </header>
        <div className="adm-drawer__body">{children}</div>
        {footer && <footer className="adm-drawer__foot">{footer}</footer>}
      </aside>
    </div>
  );
}

export function Tabs<T extends string>({ value, onChange, items }: { value: T; onChange: (v: T) => void; items: { value: T; label: ReactNode }[] }) {
  return (
    <div className="adm-tabs" role="tablist">
      {items.map((it) => (
        <button key={it.value} type="button" role="tab" aria-selected={value === it.value}
          className={value === it.value ? 'is-active' : ''} onClick={() => onChange(it.value)}>{it.label}</button>
      ))}
    </div>
  );
}

export function Loading() {
  return <div className="adm-loading"><span className="adm-spin" /> Carregando…</div>;
}

export function ErrorBox({ error, retry }: { error: unknown; retry?: () => void }) {
  return (
    <div className="adm-error" role="alert">
      <span>{errorMessage(error)}</span>
      {retry && <Btn size="sm" onClick={retry}>Tentar de novo</Btn>}
    </div>
  );
}

export function EmptyState({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="adm-empty">
      <strong>{title}</strong>
      {children && <p>{children}</p>}
    </div>
  );
}

export function MarginBar({ value, target = 0.3 }: { value: number | null; target?: number }) {
  if (value === null || value === undefined) return <span className="adm-muted">—</span>;
  const tone = value < 0 ? 'danger' : value < target ? 'warn' : 'ok';
  return (
    <span className={`adm-margin adm-margin--${tone}`}>
      <span className="adm-margin__track"><span style={{ width: `${Math.max(0, Math.min(1, value)) * 100}%` }} /></span>
      <span className="adm-margin__val">{fmt.pct(value)}</span>
    </span>
  );
}

export interface SectionTab { path: string; label: string; element: ReactNode; show?: (me: AdminMe) => boolean }

/** Abas de uma seção do menu (ex.: Produtos › Lotes). Cada aba tem endereço próprio: base ou base/path. */
export function Section({ base, tabs, active }: { base: string; tabs: SectionTab[]; active: string }) {
  const { me } = useAdmin();
  const visible = tabs.filter((t) => !t.show || t.show(me));
  const current = visible.find((t) => t.path === active) ?? visible[0];
  if (!current) return <EmptyState title="Sem acesso a esta área" />;
  const href = (t: SectionTab) => (t.path ? `${base}/${t.path}` : base);
  return (
    <div>
      {visible.length > 1 && (
        <nav className="adm-section-tabs" aria-label="Abas da seção">
          {visible.map((t) => (
            <Link key={t.path} to={href(t)} className={t === current ? 'is-active' : ''} aria-current={t === current ? 'page' : undefined}>{t.label}</Link>
          ))}
        </nav>
      )}
      {current.element}
    </div>
  );
}
