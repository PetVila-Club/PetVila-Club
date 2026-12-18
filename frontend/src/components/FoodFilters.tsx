import type { ProductSummary } from '../api/types';

/** Filtros da categoria Rações (18/12/2026): marca, linha, porte, fase, peso, sabor, preço, características e
 *  disponibilidade. Rodam na vitrine já carregada, com as mesmas peças visuais do menu lateral da loja. */

export interface FoodFilter {
  brands: string[]; lines: string[]; sizes: string[]; stages: string[]; weights: number[]; flavors: string[];
  features: string[]; price: string; onlyAvailable: boolean;
}
export const EMPTY_FOOD: FoodFilter = { brands: [], lines: [], sizes: [], stages: [], weights: [], flavors: [], features: [], price: '', onlyAvailable: false };

const SIZE: Record<string, string> = { mini: 'Mini', pequeno: 'Pequeno', medio: 'Médio', grande: 'Grande', gigante: 'Gigante', todos: 'Todos os portes' };
const STAGE: Record<string, string> = { filhote: 'Filhote', adulto: 'Adulto', senior: 'Sênior' };
const PRICES: { value: string; label: string; min: number; max: number }[] = [
  { value: '0-100', label: 'Até R$ 100', min: 0, max: 10000 },
  { value: '100-200', label: 'R$ 100 a R$ 200', min: 10000, max: 20000 },
  { value: '200-300', label: 'R$ 200 a R$ 300', min: 20000, max: 30000 },
  { value: '300+', label: 'Acima de R$ 300', min: 30000, max: Number.MAX_SAFE_INTEGER },
];
const kg = (g: number) => `${(g / 1000).toLocaleString('pt-BR', { maximumFractionDigits: 1 })} kg`;
const any = <T,>(picked: T[], values: T[]) => picked.length === 0 || picked.some((v) => values.includes(v));

export function matchesFood(p: ProductSummary, f: FoodFilter): boolean {
  const food = p.food;
  if (!food) return f === EMPTY_FOOD || JSON.stringify(f) === JSON.stringify(EMPTY_FOOD);
  const range = PRICES.find((r) => r.value === f.price);
  const price = p.from_price_cents;
  return any(f.brands, [food.brand]) && any(f.lines, [food.line]) && any(f.sizes, food.sizes)
    && any(f.stages, food.life_stages) && any(f.weights, food.weights_g) && any(f.flavors, [food.flavor])
    && any(f.features, food.features) && (!f.onlyAvailable || p.sellable)
    && (!range || (price !== null && price >= range.min && price < range.max));
}

function Group<T extends string | number>({ title, options, picked, onChange }: {
  title: string; options: { value: T; label: string }[]; picked: T[]; onChange: (v: T[]) => void;
}) {
  if (options.length < 2) return null;
  return (
    <fieldset className="shop__filter">
      <legend className="shop__filter-title">{title}</legend>
      {options.map((o) => (
        <label key={String(o.value)} className="check">
          <input type="checkbox" checked={picked.includes(o.value)}
            onChange={(e) => onChange(e.target.checked ? [...picked, o.value] : picked.filter((v) => v !== o.value))} />
          {o.label}
        </label>
      ))}
    </fieldset>
  );
}

const uniq = <T,>(values: T[]) => Array.from(new Set(values.filter((v) => v !== '' && v !== null && v !== undefined)));

export function FoodFilters({ products, value, onChange }: { products: ProductSummary[]; value: FoodFilter; onChange: (v: FoodFilter) => void }) {
  const foods = products.map((p) => p.food!).filter(Boolean);
  const opts = (vals: string[], labels?: Record<string, string>) => uniq(vals).sort().map((v) => ({ value: v, label: labels?.[v] ?? v }));
  const set = (patch: Partial<FoodFilter>) => onChange({ ...value, ...patch });
  const active = JSON.stringify(value) !== JSON.stringify(EMPTY_FOOD);
  // No celular os filtros ficam recolhidos para a vitrine aparecer logo; no computador, abertos.
  const desktop = typeof window !== 'undefined' && window.matchMedia?.('(min-width: 64rem)').matches;
  return (
    <details className="shop__filters" open={desktop}>
      <summary className="shop__filter-title">Filtrar rações{active ? ' (ativos)' : ''}</summary>
      <Group title="Marca" options={opts(foods.map((f) => f.brand))} picked={value.brands} onChange={(brands) => set({ brands })} />
      <Group title="Linha" options={opts(foods.map((f) => f.line))} picked={value.lines} onChange={(lines) => set({ lines })} />
      <Group title="Porte do cão" options={opts(foods.flatMap((f) => f.sizes), SIZE)} picked={value.sizes} onChange={(sizes) => set({ sizes })} />
      <Group title="Fase da vida" options={opts(foods.flatMap((f) => f.life_stages), STAGE)} picked={value.stages} onChange={(stages) => set({ stages })} />
      <Group title="Peso da embalagem" options={uniq(foods.flatMap((f) => f.weights_g)).sort((a, b) => a - b).map((g) => ({ value: g, label: kg(g) }))}
        picked={value.weights} onChange={(weights) => set({ weights })} />
      <Group title="Sabor" options={opts(foods.map((f) => f.flavor))} picked={value.flavors} onChange={(flavors) => set({ flavors })} />
      <Group title="Características" options={opts(foods.flatMap((f) => f.features))} picked={value.features} onChange={(features) => set({ features })} />
      <fieldset className="shop__filter">
        <legend className="shop__filter-title">Faixa de preço</legend>
        <select value={value.price} onChange={(e) => set({ price: e.target.value })} aria-label="Faixa de preço">
          <option value="">Qualquer preço</option>
          {PRICES.map((p) => <option key={p.value} value={p.value}>{p.label}</option>)}
        </select>
      </fieldset>
      <label className="check shop__filter">
        <input type="checkbox" checked={value.onlyAvailable} onChange={(e) => set({ onlyAvailable: e.target.checked })} />
        Só disponíveis para compra
      </label>
      {active && <button type="button" className="btn--link" onClick={() => onChange(EMPTY_FOOD)}>Limpar filtros</button>}
    </details>
  );
}
