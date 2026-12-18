/**
 * Carrinho da loja. Guarda só SKU, quantidade e se o item é recorrente no navegador; preço, desconto
 * de assinante, desconto de recorrência, frete e disponibilidade são sempre recalculados pelo servidor.
 *
 * Ração pode entrar como compra única ou como pedido recorrente (`recurring`), a cada `frequency_days` dias
 * (14, 30 ou 60, conforme a ração). No checkout, os itens recorrentes viram recorrências; os demais formam o
 * pedido avulso.
 */
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react';

export interface CartItem {
  sku_id: number; quantity: number; name: string; recurring?: boolean;
  /** Dias entre entregas da ração recorrente (14, 30 ou 60). Sem valor, vale a padrão da ração. */
  frequency_days?: number;
}

interface CartState {
  items: CartItem[];
  /** Itens de compra única (pedido avulso). */
  oneTime: CartItem[];
  /** Rações marcadas para receber com recorrência. */
  recurring: CartItem[];
  count: number;
  add: (item: CartItem) => void;
  setQuantity: (skuId: number, quantity: number) => void;
  /** Frequência em dias, ou null para compra única. */
  setRecurring: (skuId: number, frequency: number | null) => void;
  remove: (skuId: number) => void;
  /** Remove só os itens de um tipo (ex.: depois de fechar o pedido avulso). */
  clearKind: (recurring: boolean) => void;
  clear: () => void;
}

const KEY = 'pv.cart';
export const RECURRING_MAX_QTY = 10;
const CartContext = createContext<CartState | null>(null);

function load(): CartItem[] {
  try {
    const raw = localStorage.getItem(KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed.filter((i) => Number.isInteger(i.sku_id) && i.quantity > 0) : [];
  } catch {
    return [];
  }
}

const cap = (item: CartItem, quantity: number) => Math.min(item.recurring ? RECURRING_MAX_QTY : 50, quantity);

export function CartProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<CartItem[]>(load);

  useEffect(() => {
    try {
      localStorage.setItem(KEY, JSON.stringify(items));
    } catch { /* ignore */ }
  }, [items]);

  const add = useCallback((item: CartItem) => {
    setItems((prev) => {
      const found = prev.find((i) => i.sku_id === item.sku_id);
      if (found) {
        // A escolha mais recente (uma vez ou todo mês) vale para a linha toda.
        const next = { ...found, recurring: !!item.recurring, frequency_days: item.recurring ? item.frequency_days : undefined };
        return prev.map((i) => (i.sku_id === item.sku_id ? { ...next, quantity: cap(next, i.quantity + item.quantity) } : i));
      }
      return [...prev, { ...item, recurring: !!item.recurring, quantity: cap(item, item.quantity) }];
    });
  }, []);
  const setQuantity = useCallback((skuId: number, quantity: number) => {
    setItems((prev) => (quantity <= 0 ? prev.filter((i) => i.sku_id !== skuId) : prev.map((i) => (i.sku_id === skuId ? { ...i, quantity: cap(i, quantity) } : i))));
  }, []);
  const setRecurring = useCallback((skuId: number, frequency: number | null) => {
    setItems((prev) => prev.map((i) => {
      if (i.sku_id !== skuId) return i;
      const next = { ...i, recurring: frequency !== null, frequency_days: frequency ?? undefined };
      return { ...next, quantity: cap(next, i.quantity) };
    }));
  }, []);
  const remove = useCallback((skuId: number) => setItems((prev) => prev.filter((i) => i.sku_id !== skuId)), []);
  const clearKind = useCallback((recurring: boolean) => setItems((prev) => prev.filter((i) => !!i.recurring !== recurring)), []);
  const clear = useCallback(() => setItems([]), []);

  const value = useMemo(() => {
    const oneTime = items.filter((i) => !i.recurring);
    const recurring = items.filter((i) => i.recurring);
    return { items, oneTime, recurring, count: items.reduce((n, i) => n + i.quantity, 0), add, setQuantity, setRecurring, remove, clearKind, clear };
  }, [items, add, setQuantity, setRecurring, remove, clearKind, clear]);
  return <CartContext.Provider value={value}>{children}</CartContext.Provider>;
}

export function useCart(): CartState {
  const ctx = useContext(CartContext);
  if (!ctx) throw new Error('useCart fora do CartProvider');
  return ctx;
}
