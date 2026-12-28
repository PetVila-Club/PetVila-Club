/** Chamadas da API do painel de gestão (/api/v1/admin). */
import { ApiError, createSession } from '../api/client';
import type { StoreSection } from '../api/types';
import { useApi } from '../lib/useApi';

/** Sessão do painel: tokens e renovação próprios, sem relação com o login de cliente da loja. */
export const adminSession = createSession('pv.admin.access', 'pv.admin.refresh', '/admin/auth/refresh/');
const api = adminSession.api;

/** useApi com a sessão do painel (nunca a da loja). */
export function useAdminApi<T>(path: string | null) {
  return useApi<T>(path, api);
}
const tokens = adminSession.tokens;

export const adminApi = {
  get: <T>(path: string) => api<T>(`/admin${path}`),
  post: <T>(path: string, body: unknown = {}) => api<T>(`/admin${path}`, { method: 'POST', body }),
  patch: <T>(path: string, body: unknown) => api<T>(`/admin${path}`, { method: 'PATCH', body }),
  put: <T>(path: string, body: unknown) => api<T>(`/admin${path}`, { method: 'PUT', body }),
  del: <T = void>(path: string) => api<T>(`/admin${path}`, { method: 'DELETE' }),
};

/** Upload de foto do produto (multipart). */
export const MAX_PRODUCT_IMAGES = 5;

/** Envia uma ou mais fotos para a galeria do produto e devolve o produto atualizado. */
export async function uploadProductImages(id: number, files: File[]): Promise<AdminProduct> {
  const BASE = (import.meta.env.VITE_API_URL as string | undefined)?.replace(/\/$/, '') || '';
  const form = new FormData();
  files.forEach((f) => form.append('images', f));
  const res = await fetch(`${BASE}/api/v1/admin/products/${id}/images/`, {
    method: 'POST',
    headers: tokens.access ? { Authorization: `Bearer ${tokens.access}` } : {},
    body: form,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError(res.status, (data as { detail?: string }).detail || 'Não foi possível enviar a foto.', data);
  return data as AdminProduct;
}

/** Compras: envia um ou mais XML de NF-e de compra (multipart, campo "xml"). */
export interface XmlImportResult { file: string; ok: boolean; invoice_id?: number | null; status?: string; number?: string; error?: string; code?: string }
export async function uploadPurchaseXml(files: File[]): Promise<XmlImportResult[]> {
  const BASE = (import.meta.env.VITE_API_URL as string | undefined)?.replace(/\/$/, '') || '';
  const form = new FormData();
  files.forEach((f) => form.append('xml', f));
  const res = await fetch(`${BASE}/api/v1/admin/purchasing/invoices/`, {
    method: 'POST',
    headers: tokens.access ? { Authorization: `Bearer ${tokens.access}` } : {},
    body: form,
  });
  const data = await res.json().catch(() => ({})) as { results?: XmlImportResult[]; detail?: string };
  if (data.results) return data.results;
  throw new ApiError(res.status, data.detail || 'Não foi possível importar o XML.', data);
}

/** Baixa um arquivo do painel (XML, CSV) com o login do painel. */
export async function downloadAdminFile(path: string, fallbackName: string): Promise<void> {
  const BASE = (import.meta.env.VITE_API_URL as string | undefined)?.replace(/\/$/, '') || '';
  const res = await fetch(`${BASE}/api/v1/admin${path}`, { headers: tokens.access ? { Authorization: `Bearer ${tokens.access}` } : {} });
  if (!res.ok) {
    const data = await res.json().catch(() => ({})) as { detail?: string };
    throw new ApiError(res.status, data.detail || 'Não foi possível baixar o arquivo.', data);
  }
  const blob = await res.blob();
  const name = /filename="([^"]+)"/.exec(res.headers.get('Content-Disposition') || '')?.[1] || fallbackName;
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

/** Envia (POST) a foto de um banner da store e devolve o banner atualizado. */
export type BannerImageSlot = 'main' | 'background' | 'background_mobile';
export async function uploadBannerImage(id: number, file: File, slot: BannerImageSlot = 'main'): Promise<AdminHomeBanner> {
  const BASE = (import.meta.env.VITE_API_URL as string | undefined)?.replace(/\/$/, '') || '';
  const form = new FormData();
  form.append('image', file);
  const res = await fetch(`${BASE}/api/v1/admin/home-banners/${id}/image/?slot=${slot}`, {
    method: 'POST',
    headers: tokens.access ? { Authorization: `Bearer ${tokens.access}` } : {},
    body: form,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError(res.status, (data as { detail?: string }).detail || 'Não foi possível enviar a foto.', data);
  return data as AdminHomeBanner;
}

export interface AdminHomeBanner {
  id: number; name: string; section: StoreSection; section_label: string; department: string; is_active: boolean; position: number; starts_at: string | null; ends_at: string | null;
  title: string; emphasis: string; intro: string; description: string; cta_label: string; cta_url: string;
  secondary_label: string; secondary_url: string; theme: 'patinha' | 'terra' | 'chamego'; theme_label: string;
  visual: 'boxes' | 'photo_round' | 'photo' | 'none'; visual_label: string; image: string | null; picture: string;
  background_image: string | null; background_image_mobile: string | null;
  bg_color: string; text_color: string; emphasis_color: string; button_color: string; button_text_color: string;
  product: number | null; product_name: string | null; image_alt: string; campaign: number | null; campaign_name: string | null;
  status: 'live' | 'scheduled' | 'ended' | 'off' | 'no_picture'; status_label: string; updated_at: string;
}
interface BannerCount { total: number; live: number }
export type { PromoMenu } from '../lib/promoMenu';
import type { PromoMenu } from '../lib/promoMenu';

export interface AdminHomeBanners {
  autoplay_seconds: number; autoplay_choices: number[]; banners: AdminHomeBanner[];
  promo_menu: PromoMenu; promo_visibility_choices: { value: PromoMenu['visibility']; label: string }[];
  sections: ({ value: StoreSection; label: string } & BannerCount)[];
  departments: ({ slug: string; name: string } & BannerCount)[];
  all_store: BannerCount;
}

export interface AdminMe {
  id: number;
  name: string;
  email: string;
  roles: string[];
  is_superuser: boolean;
  can: { finance: boolean; catalog_edit: boolean; products_purge?: boolean; test_purge?: boolean; plans_edit: boolean; marketing_edit: boolean; marketing_view: boolean; operations: boolean; team_manage?: boolean; payments_view?: boolean; subscriptions_manage?: boolean; emails_view?: boolean; emails_edit?: boolean; customers_view?: boolean; support_view?: boolean; reviews_view?: boolean; stock_view?: boolean; incidents_view?: boolean; label_print?: boolean; packages_view?: boolean; purchasing_view?: boolean; purchasing_import?: boolean; purchasing_receive?: boolean; costs_central?: boolean; payables?: boolean };
}

export interface Option { value: string; label: string }
export interface CategoryOption { id: number; name: string; parent: number | null; has_children: boolean; in_store: boolean; boxes: string[] }
export interface Lookups {
  /** Categoria única (Departamento › Subcategoria), em ordem de árvore. */
  categories: CategoryOption[];
  plans: { id: number; code: string; name: string }[];
  cost_categories: Option[];
  cost_kinds: Option[];
  cost_operations?: Option[];
  cost_formats?: Option[];
  cost_payment_methods?: Option[];
  cost_allocations?: Option[];
  campaign_channels: Option[];
  campaign_statuses: Option[];
  coupon_kinds: Option[];
  /** Configurações › Estoque baixo: SKU com até esta quantidade disponível aparece como estoque baixo. */
  low_stock_threshold?: number;
  /** Ingredientes, materiais e características (Configurações › Atributos), para a Indicação para o box. */
  sku_tags?: { code: string; name: string; kind: string; kind_label: string }[];
  /** Desconto fixo de membro da loja, em pontos-base. null = desligado (preço de membro digitado). */
  member_discount_bp?: number | null;
}

export interface Revenue { club: number; food: number; store: number }
export interface SeriesPoint {
  month: string;
  active_kit: number;
  active_by_plan: Record<string, number>;
  mrr_cents: number;
  new_subscriptions: number;
  ended_subscriptions: number;
  churn_rate: number | null;
  revenue: Revenue;
}
export interface Dashboard {
  today: string;
  kpis: {
    mrr_cents: number;
    active_subscriptions: number;
    revenue_month_cents: number;
    revenue_prev_month_cents: number;
    revenue_prev_same_period_cents: number;
    new_subscriptions_month: number;
    ended_subscriptions_month: number;
    churn_rate_30d: number | null;
    delinquency_rate: number | null;
    paused_subscriptions: number;
    average_ticket_cents: number | null;
    paid_orders_30d: number;
    average_rating: number | null;
    contribution_month_cents: number | null;
    contribution_margin_month: number | null;
    result_month_cents: number | null;
  };
  queues: {
    cycles_awaiting_curation: number;
    kits_to_review: number;
    kits_to_close: number;
    shipments_open: number;
    open_alerts: number;
  };
  series: SeriesPoint[];
  daily_revenue: { date: string; value_cents: number }[];
  mix: { plan_id: number; code: string; name: string; active: number; mrr_cents: number;
    by_commitment: { commitment_months: number; label: string; count: number }[] }[];
  top_products: { sku_id: number; sku_code: string; name: string; quantity: number }[];
  low_stock: { sku_id: number; sku_code: string; name: string; available: number }[];
  recent_orders: { id: number; number: string; customer: string; status: string; status_label: string; total_cents: number;
    created_at: string; coupon_code: string }[];
}

export interface ResultLine {
  key: string;
  label: string;
  value_cents: number;
  pct: number | null;
  level: number;
  items?: { name: string; category: string; value_cents: number }[];
  detail?: Record<string, number>;
}
export interface BoxResult {
  plan_id: number | null; plan: string; boxes: number; revenue_cents: number; cogs_cents: number; estimated_cogs_cents: number;
  fees_cents: number; taxes_cents: number; per_box_costs_cents: number; contribution_cents: number; margin: number | null;
  avg_ticket_cents: number | null; avg_cost_cents: number | null;
}
export interface MonthResult {
  month: string;
  revenue: Revenue & { adjustment: number; total: number };
  counts: { boxes: number; orders: number; payments: number; food_cycles?: number; active_subscriptions?: number };
  lines: ResultLine[];
  boxes: BoxResult[];
  estimated_cogs_cents: number;
  /** Frete das entregas da loja: etiqueta ou cotação; absorbed = frete grátis pago pela PetVila. */
  store_freight?: { cost_cents: number; estimated_cents: number; absorbed_cents: number; free_orders: number; manual_per_order?: boolean };
  centers?: CenterResult[];
  corporate?: CorporateResult;
  allocation_bases?: Record<string, Record<string, number>>;
}
export interface CostLine { name: string; category?: string; value_cents: number; estimated_cents?: number; method?: string }
export interface CenterResult {
  key: 'subscriptions' | 'store'; label: string; revenue_cents: number; refunds_cents: number; taxes_cents: number;
  net_revenue_cents: number; cogs_cents: number; gross_margin_cents: number; fees_cents: number; variable_cents: number;
  variable_items: CostLine[]; contribution_cents: number; direct_fixed_cents: number; direct_fixed_items: CostLine[];
  result_before_allocation_cents: number; allocated_cents: number; allocated_items: CostLine[];
  result_after_allocation_cents: number; gross_margin: number | null; contribution_margin: number | null;
  after_allocation_margin: number | null;
}
export interface CorporateFixed extends CostLine {
  id: number; kind: string; allocation_method: string; allocation_subscriptions_bp: number; allocated_cents: number;
  kept_reason?: string; parts?: Record<string, number>;
}
export interface CorporateResult {
  key: 'corporate'; label: string; fixed_cents: number; fixed_items: CorporateFixed[]; allocated_out_cents: number;
  campaigns_cents: number; result_cents: number; reconciles: boolean;
}
export interface ResultPoint {
  month: string; revenue: Revenue & { adjustment: number; total: number }; gross_profit: number; contribution: number;
  result: number; cogs: number; fixed: number; campaigns: number;
}
export interface PlanEconomics {
  plan_id: number; code: string; name: string; tagline: string; max_cost_cents: number | null;
  avg_real_cost_cents: number | null; reference_cost_cents: number; per_box_costs_cents: number; fee_rate: number;
  tax_rate: number; offer_version: number | null; reference_cost_basis?: 'real' | 'stock' | 'budget';
  /** Meta de margem dos boxes (Financeiro › Preço dos boxes), em bp. */
  target_margin_bp?: number;
  prices: { commitment_months: number; label: string; price_cents: number; contribution_cents: number; margin: number | null }[];
}

export interface CostItem {
  id: number; name: string; description: string; category: string; category_label: string; kind: string; kind_label: string;
  nature: 'fixed' | 'variable'; operation: string; operation_label: string; value_format: 'money' | 'percent' | 'composite';
  value_format_label: string; amount_cents: number; rate_bp: number; payment_method: string; payment_method_label: string;
  included_quantity: number | null; is_optional: boolean; plan: number | null; plan_name: string | null; starts_on: string;
  ends_on: string | null; notes: string; is_active: boolean; previous: number | null; previous_name: string | null;
  updated_at?: string; change_reason?: string; allocation_method: string; allocation_method_label?: string;
  allocation_subscriptions_bp: number;
}
export interface CostChange {
  id: number; cost_item: number | null; cost_name: string; action: string; action_label: string;
  before: Record<string, unknown> | null; after: Record<string, unknown> | null; changed_fields: string[];
  reason: string; effective_from: string | null; actor_name: string | null; created_at: string;
}
export interface CostDefault {
  key: string; name: string; category: string; kind: string; operation: string; value_format: string;
  amount_cents?: number; rate_bp?: number; payment_method?: string; included_quantity?: number; is_optional?: boolean;
  description?: string; notes?: string; similar: { id: number; name: string } | null; suggested: boolean;
}

export interface OrderStats { orders: number; revenue_cents: number; discount_cents: number; pending: number }
export interface Coupon {
  id: number; code: string; campaign: number | null; campaign_name: string | null; description: string; kind: string;
  kind_label: string; percent_bp: number; amount_cents: number; min_order_cents: number; max_discount_cents: number | null;
  valid_from: string | null; valid_until: string | null; max_uses: number | null; max_uses_per_customer: number;
  first_order_only: boolean; combine_with_member_price: boolean; valid_in_store: boolean; valid_in_club: boolean;
  club_months: number; is_active: boolean; summary: string;
  stats: OrderStats & { uses: number; subscriptions: number };
}
export interface Campaign {
  id: number; name: string; channel: string; channel_label: string; status: string; status_label: string;
  objective: string; starts_on: string; ends_on: string | null; budget_cents: number; spent_cents: number;
  target_subscriptions: number; utm_campaign: string; notes: string;
  coupons: { id: number; code: string; is_active: boolean; summary: string }[];
  stats: OrderStats & { roas: number | null; cost_per_order_cents: number | null; budget_used: number | null };
  qr_code: string | null; destination: string; lead_capture: boolean; lead_title: string; lead_text: string;
  lead_coupon: number | null; lead_gift: string; subscription_discount_bp: number; subscription_discount_months: number;
  qr_url: string | null; link_url: string; funnel: CampaignFunnel; offer_preview: LeadOffer;
}

export interface LeadOffer {
  enabled: boolean; title: string; text: string; has_coupon: boolean; gift: string; subscription_promo: string;
}

export interface CampaignFunnel {
  scans: number; visits: number; visitors: number; leads: number; leads_email_opt_in: number;
  leads_whatsapp_opt_in: number; signups: number; orders: number; orders_revenue_cents: number; subscriptions: number;
  subscriptions_revenue_cents: number; revenue_cents: number; buyers: number; leads_not_bought: number;
  pending_orders: number; lead_rate: number | null;
  daily?: { day: string; visits: number; scans: number; leads: number }[];
}

/** Visão geral › Visitas e funil. */
export interface FunnelStep { key: string; label: string; people: number; rate?: number | null }
export interface AbandonedCart {
  id: number; value_cents: number; created_at: string; active_at: string; reached_checkout: boolean;
  items: { name: string; quantity: number; recurring: boolean; total_cents: number }[];
  contact: { name: string; email: string; phone: string; customer_id: number | null; marketing_opt_in: boolean } | null;
}
export interface SiteFunnel {
  enabled: boolean; days: number; from: string; to: string; measuring_since: string | null;
  kpis: { people: number; people_before: number | null; visits: number; page_views: number; buyers: number; conversion: number | null };
  sales: { total: number; unlinked: number };
  daily: { day: string; people: number; buyers: number }[];
  store_funnel: FunnelStep[]; club_funnel: FunnelStep[];
  sources: { source: string; people: number; cart: number; buyers: number; revenue_cents: number }[];
  products: { id: number; name: string; views: number; people: number; cart: number }[];
  pages: { path: string; views: number; people: number }[];
  devices: { device: string; people: number }[];
  carts: { count: number; value_cents: number; rate: number | null; with_contact: number; active_now: number; rows: AbandonedCart[] };
}

export interface CampaignLead {
  id: number; campaign: number | null; campaign_name: string | null; name: string; email: string; phone: string;
  email_opt_in: boolean; whatsapp_opt_in: boolean; whatsapp_url: string | null; coupon_code: string; gift: string;
  gift_delivered_at: string | null; contacted_at: string | null; notes: string; created_at: string;
  customer_id: number | null; consent_version: string;
  status: 'lead' | 'account' | 'bought' | 'subscribed'; status_label: string; orders: number; subscriptions: number;
  revenue_cents: number;
}

export interface AdminSKU extends PackingFlags {
  id: number; product: number; code: string; variant_name: string; unit_description: string; price_cents: number | null;
  member_price_cents: number | null; cost_cents: number; weight_g: number | null; net_weight_g: number | null;
  length_cm: string | null; width_cm: string | null; height_cm: string | null; suitable_sizes: string[];
  suitable_bite?: string[]; suitable_life_stages?: string[]; contains?: string[];
  /** O que falta para a curadoria poder usar o SKU nos boxes (porte, conferência). */
  missing_box_data?: string[];
  attributes_complete: boolean; requires_refrigeration: boolean; tracks_lots: boolean; ncm: string; icms_origin: number | null; is_active: boolean;
  sellable_in_store: boolean; available: number; physical: number; reserved: number; margin: number | null;
  member_margin: number | null; missing_sale_data: string[]; recommended_data?: string[]; sellable: boolean;
  promo_price_cents?: number | null; promo_starts_at?: string | null; promo_ends_at?: string | null; min_price_cents?: number | null;
  promo_active?: boolean;
  /** true = preço de membro calculado pelo desconto fixo; member_discount_bp = desconto da categoria (null = desligado). */
  member_price_auto?: boolean; member_discount_bp?: number | null;
  gtin?: string; cest?: string; ncm_status?: string; purpose?: string; last_cost_cents?: number;
}
export interface AdminProduct {
  id: number; name: string; slug: string; category: number; category_name: string; in_store_menu?: boolean;
  /** Categorias extras: o produto também aparece nelas na loja. Boxes, margem e NF-e seguem a principal. */
  extra_categories?: number[];
  short_description: string; description: string; conservation: string;
  image_url: string; picture: string; images: { id: number | null; url: string }[]; is_active: boolean; is_recurring_food: boolean; recurring_frequencies?: number[]; brand?: string; supplier?: string; skus: AdminSKU[]; updated_at: string;
}

export interface OfferRow {
  id: number; version: number; status: string; status_label: string; price_cents: number | null; shipping_cents: number;
  prices: { commitment_months: number; label: string; price_cents: number | null }[]; benefits: string;
  valid_from: string | null; valid_until: string | null; approval_note: string; internal_notes: string;
}
export interface AdminPlan {
  id: number; code: string; name: string; tagline: string; purpose: string; description: string;
  max_cost_cents: number | null; highlight: boolean; is_active: boolean; base_item_count: number | null;
  /** Modalidades (meses) desligadas na loja e no checkout. */
  hidden_commitments: number[];
  box_weight_g: number | null; box_length_cm: string | null; box_width_cm: string | null; box_height_cm: string | null;
  current_offer_id: number | null; active_subscriptions: number; economics?: PlanEconomics; offers: OfferRow[];
  compositions: { id: number; version: number; status: string; status_label: string; valid_from: string | null; notes: string;
    lines: { label: string; quantity: number }[] }[];
  stock: BoxStockSummary | null;
}
export interface BoxStockSummary {
  composition_id: number; version: number; boxes_possible: number; bottleneck: string | null;
  estimated_cost_cents: number | null; from_stock: boolean; lines_without_product: string[];
  items_weight_g: number | null; lines_without_weight: string[];
  fill?: { target_cents: number; status: BoxFill['status']; empty_slots: string[]; boxes_limit_reached: boolean } | null;
}
/** Box montado pelo valor na loja (22/12/2026): itens até a soma chegar ao preço do Mensal. null = quantidade por vaga. */
export interface BoxFill {
  target_cents: number; max_value_cents: number; max_cost_cents: number | null; max_items: number;
  status: 'ok' | 'empty_slot' | 'short' | 'over_cost' | 'over_value'; empty_slots: string[];
  boxes_possible: number; boxes_limit_reached: boolean;
  example: { value_cents: number; cost_cents: number;
    items: { line: string; sku_id: number; name: string; cost_cents: number; price_cents: number; purpose: string }[] };
}
export interface KitValue { value_cents: number; target_cents: number | null; missing_cents: number | null }
export interface BoxStockProduct {
  sku_id: number; code: string; name: string; category: string; available: number; reserved: number;
  cost_cents: number; price_cents: number | null; chosen: boolean; profile_ready: boolean;
}
export interface BoxStockLine {
  line_id: number; label: string; quantity: number; categories: string[]; products: BoxStockProduct[]; chosen: number[];
  in_stock: number; units_available: number; boxes_possible: number | null;
  cost_basis: 'chosen' | 'stock' | 'catalog' | 'none' | 'value'; unit_cost_cents: number | null; cost_cents: number | null;
  chosen_out_of_stock: string[];
  budget_cents: number | null; planned: Record<string, number>; planned_units: number;
  planned_unit_cost_cents: number | null; planned_cost_cents: number | null;
}
export type CompositionStatusKey = 'ideal' | 'review_value' | 'review_costs' | 'critical' | 'unknown';
export interface CompositionStatus {
  key: CompositionStatusKey; label: string; tone: 'ok' | 'warn' | 'danger' | ''; text: string;
  profitability_ok: boolean | null; advantage_ok: boolean | null;
}
export interface CompositionEvaluation {
  price_cents: number | null; product_cost_cents: number | null; store_value_cents: number | null;
  saving_cents: number | null; economy: number | null; gross_margin_cents: number | null; gross_margin: number | null;
  variable_costs_cents: number | null; after_variable_cents: number | null; after_variable_margin: number | null;
  operating_cost_cents: number | null; status: CompositionStatus; economy_target_bp: number; floor_cents: number;
}
export interface CompositionPriceRange {
  floor_cents: number | null; contribution_floor_cents: number | null; ceiling_cents: number | null; compatible: boolean | null; min_contribution_cents: number; adequate_bp: number;
}
export interface CompositionView {
  cost_cents: number | null; store_value_cents: number | null; member_value_cents: number | null; promo_value_cents: number | null;
  method: string; evaluation: CompositionEvaluation; price_range: CompositionPriceRange;
  ranges?: Record<'cost' | 'public' | 'member' | 'promo', AdvantageRange | null>; worst?: CompositionEvaluation;
  by_modality?: CompositionModalityRow[];
}
export interface CompositionModalityRow {
  commitment_months: number; label: string; discount_bp: number; price_cents: number | null; published_cents: number | null;
  economy: number | null; saving_cents: number | null; economy_target_bp: number; after_variable_cents: number | null;
  after_variable_margin: number | null; status: CompositionStatus;
}
export interface CompositionPanelLine {
  line_id: number; label: string; quantity: number; method: 'weighted' | 'simple'; method_label: string;
  budget_cents: number | null; estimated_cost_cents: number | null; planned_cost_cents: number | null; cost_cents: number | null;
  cost_range: AdvantageRange | null; public_cents: number | null; diff_cents: number | null; over_budget: boolean; planned_units: number;
}
export interface CompositionPanel {
  plan: { id: number; name: string };
  modality: { commitment_months: number; label: string; discount_bp: number; price_cents: number | null; published_cents: number | null } | null;
  bands: AdvantageBands & { source?: string }; min_contribution_cents: number;
  sold_modalities?: { commitment_months: number; label: string }[];
  budget: {
    total_cents: number | null; lines_total_cents: number | null; used_cents: number | null; used_pct: number | null;
    available_cents: number | null; within: boolean | null; lines_over: string[]; lines_without_budget: string[];
    suggested: Record<string, number>; view: 'planned' | 'estimated';
  };
  lines: CompositionPanelLine[]; estimated: CompositionView; planned: CompositionView | null;
  current_view: 'planned' | 'estimated'; status: CompositionStatus; alerts: { level: string; text: string }[];
  exclusive_box_products: string[]; rule_price?: PlanPriceRule;
  expensive_products?: { sku_id: number; name: string; line: string; cost_cents: number; price_cents: number; ratio: number }[];
}
export interface BoxStock {
  composition_id: number; version: number; status: string; plan_id: number; plan: string; max_cost_cents: number | null;
  lines: BoxStockLine[]; boxes_possible: number; bottleneck: string | null; estimated_cost_cents: number | null;
  lines_without_product: string[]; from_stock: boolean; can_edit: boolean; can_edit_budget?: boolean;
  finance?: CompositionPanel; preview?: boolean; fill?: BoxFill | null;
}

/** Modelos de box: composições validadas para reusar, com os números de hoje. */
export interface BoxTemplateItem {
  sku_id: number; code: string; name: string; slot: string | null; price_cents: number; cost_cents: number; available: number;
  problem: string | null;
}
export interface BoxTemplate {
  id: number; plan_id: number; name: string; notes: string; is_active: boolean; items: BoxTemplateItem[];
  value_cents: number; target_cents: number | null; cost_cents: number; max_cost_cents: number | null;
  within_budget: boolean; reaches_value: boolean; problems: string[]; boxes_possible: number; times_used: number | null;
  created_at: string; created_by: string | null;
}
export interface BoxTemplateProduct {
  sku_id: number; code: string; name: string; category: string; price_cents: number; cost_cents: number; available: number;
  problem: string | null;
}
export interface BoxTemplatePlan {
  id: number; code: string; name: string; target_cents: number | null; max_cost_cents: number | null;
  slots: { id: number; label: string; products: BoxTemplateProduct[] }[]; templates: BoxTemplate[];
}

export interface OrderCard {
  id: number; number: string; status: string; status_label: string; customer: string; total_cents: number; items: number;
  coupon_code: string; member_pricing: boolean; created_at: string; paid_at: string | null; billing_type: string;
  shipment: { id: number; number: string; status: string; tracking_code: string } | null;
  archived: boolean; can_archive: boolean;
}
export interface KitCard {
  id: number; code: string; status: string; status_label: string; dog: string; customer: string; plan: string;
  plan_code: string; cost_cents: number; max_cost_cents: number | null; review_reasons: string[]; value?: KitValue;
  lines: { sku_code: string; name: string; quantity: number }[]; created_at: string;
  archived: boolean; can_archive: boolean;
  ship_on?: string | null; expected_delivery_on?: string | null;
}
export interface ShipmentCard {
  id: number; number: string; kind: string; kind_label: string; status: string; status_label: string; customer: string;
  reference: string; items: number; carrier: string; tracking_code: string; city: string;
  divergences: { sku: string; expected: number; counted: number; kind: string }[]; created_at: string;
  shipped_at: string | null; box_refunded: boolean;
  archived: boolean; can_archive: boolean;
  ship_on?: string | null; expected_delivery_on?: string | null;
}
export interface SubscriptionRow {
  id: number; number: string; kind: string; status: string; status_label: string; customer: string; email: string;
  dog: string | null; plan: string; plan_code: string | null; commitment_months: number | null;
  commitment_ends_on: string | null; price_cents: number; started_at: string | null; next_billing_date: string | null;
  cancel_effective_date: string | null;
}
export interface AlertRow { id: number; kind: string; kind_label: string; title: string; detail: string; status: string; created_at: string }

export interface ProjectionPlanInput {
  code: string; name: string; current_subscribers: number; new_per_month: number;
  prices: Record<string, number | null>; product_cost_cents: number; max_cost_cents: number | null;
}
export interface ProjectionInputs {
  horizon_months: number;
  plans: ProjectionPlanInput[];
  commitment_mix: Record<string, number>;
  monthly_churn: number;
  churn_by_commitment?: Record<string, number>;
  growth_rate: number;
  fee_rate: number;
  tax_rate: number;
  per_box_cost_cents: number;
  fixed_costs_cents: number;
  marketing_cents: number;
  cac_cents: number;
  store_revenue_cents: number;
  store_margin: number;
  /** Loja avulsa detalhada. Cenários antigos não têm: o servidor usa venda/margem acima (legacyStore). */
  store?: ProjectionStoreInputs;
  initial_cash_cents: number;
  notes?: string;
}
export interface ProjectionStoreInputs {
  member_buyer_rate: number;
  member_orders_per_buyer: number;
  member_ticket_cents: number;
  food_rate: number;
  food_ticket_cents: number;
  food_margin: number;
  guest_orders: number;
  guest_ticket_cents: number;
  margin: number;
  member_discount: number;
  cost_per_order_cents: number;
  /** De onde veio cada premissa padrão: real (90 dias), catalog, costs ou reference. */
  source?: Record<string, 'real' | 'catalog' | 'costs' | 'reference'>;
}
export interface Scenario { id: number; name: string; inputs: ProjectionInputs; notes: string; use_in_overview: boolean; created_by_name: string | null; updated_at: string }

export type RemoveResult = { result: 'deleted' | 'archived'; message: string };
export type PurgePreview = {
  products: { id: number; name: string; skus: string[] }[];
  groups: { key: string; label: string; count: number; examples: string[] }[];
  blockers: string[];
  confirm_word: string;
  asaas_env: string;
};
export type PurgeResult = { result: 'purged'; message: string; snapshot_id: number; removed: Record<string, number> };

export interface TeamMember {
  id: number; full_name: string; email: string; is_active: boolean; is_principal: boolean;
  last_login: string | null; date_joined: string; roles: string[];
}
export interface RoleInfo { code: string; label: string; description: string }

/* ---------------------------------------------------------------- cobranças e assinaturas */

export interface PersonRef { name: string; email: string; phone: string }
export interface PaymentRow {
  id: number; external_id: string; purpose: string; purpose_label: string; reference: string; customer: PersonRef;
  billing_type: string; status: string; status_label: string; is_paid: boolean; value_cents: number;
  net_value_cents: number | null; refunded_cents: number; due_date: string | null; confirmed_at: string | null;
  created_at: string; order_id: number | null; subscription_id: number | null;
}
export interface SaleItem { name: string; quantity: number; sku: string }
export interface SaleShipment {
  id: number | null; number: string; status: string; status_label: string; carrier: string; tracking_code: string;
  tracking_url: string; has_label: boolean; label_print_url: string;
}
export interface SaleRow extends PaymentRow {
  invoice_url: string; items: SaleItem[]; units: number; cycle_number: number | null; shipment: SaleShipment;
  order: { id: number; number: string; status: string; status_label: string; coupon_code: string } | null;
  subscription: { id: number; number: string } | null;
}
export interface SalesList {
  results: SaleRow[]; total: number; page: number; pages: number; page_size: number;
  tabs: { key: string; label: string; count: number }[];
}
export interface RefundRow { id: number; value_cents: number; reason: string; status: string; status_label: string; error: string; requested_by: string; created_at: string }
export interface PaymentEventRow {
  id: number; external_event_id: string; event_type: string; payment_external_id: string; received_at: string;
  processed_at: string | null; result: string; error: string;
}
export interface PaymentDetail extends PaymentRow {
  invoice_url: string; external_subscription_id: string; refunds: RefundRow[]; events: PaymentEventRow[];
  refundable_cents: number; can_refund: boolean; can_reprocess: boolean;
}
export interface SubscriptionDetail {
  id: number; number: string; kind: string; kind_label: string; status: string; status_label: string; customer: PersonRef;
  dog: string | null; plan: string; quantity: number; frequency_days: number; commitment_months: number | null;
  commitment_ends_on: string | null; in_commitment: boolean; in_regret_window: boolean; price_cents: number;
  shipping_cents: number; billing_type: string; shipping_address: Record<string, string>; started_at: string | null;
  created_at: string; next_billing_date: string | null; cancel_requested_at: string | null;
  cancel_effective_date: string | null; paused_at: string | null; asaas_subscription_id: string | null;
  pix_auto_status: string; pix_auto_label: string; pix_auto_updated_at: string | null;
  card_last4?: string; card_refused_at?: string | null;
  delivery_day: number | null; delivery_transit_days: number | null;
  delivery_day_options: { can_change: boolean; allowed: number[]; max_day: number; next_delivery_on: string | null } | null;
  allowed_actions: string[];
  cycles: { id: number; number: number; code: string; status: string; status_label: string; plan: string | null;
    billing_date: string | null; cutoff_date: string | null; price_cents: number; paid_at: string | null;
    ship_on: string | null; expected_delivery_on: string | null;
    kit: { id: number; status_label: string } | null; can_generate_kit: boolean }[];
  events: { kind: string; label: string; at: string; actor: string; detail: Record<string, unknown> }[];
  box_changes: { id: number; status_label: string; from_plan: string; to_plan: string; effective_on: string;
    effective_cycle_number: number; from_price_cents: number; to_price_cents: number; adjustment_label: string;
    adjustment_cents: number }[];
  payments: PaymentRow[] | null;
}
export interface EmailVariable { key: string; label: string }
export interface EmailTemplateRow {
  kind: string; label: string; trigger: string; required: boolean; enabled: boolean;
  subject: string; intro: string; default_subject: string; default_intro: string; customized: boolean;
  variables: EmailVariable[]; updated_at: string | null; updated_by: string | null; sent_30d: number; failed_30d: number;
  reply_to: string;
}
export interface EmailTemplates { templates: EmailTemplateRow[]; can_edit: boolean; provider: string; from_email: string; reply_to: string }
export interface EmailRow {
  id: number; kind: string; kind_label: string; to_email: string; customer: string; user_id: number | null; subject: string;
  status: 'pending' | 'sent' | 'failed'; status_label: string; attempts: number; error: string; created_at: string;
  sent_at: string | null; retryable: boolean;
}
export interface EmailList {
  results: EmailRow[]; total: number; page: number; pages: number; can_resend: boolean;
  summary: { sent_30d: number; failed_30d: number; pending: number };
}
export interface EmailPreview { subject: string; html: string }
export type EmailBrandOptions = Record<string, string | number>;
export interface EmailBrandChoice { value: string; label: string; url: string }
export interface EmailBrand {
  options: EmailBrandOptions; defaults: EmailBrandOptions; custom_logo_url: string;
  logos: EmailBrandChoice[]; illustrations: EmailBrandChoice[]; colors: { key: string; label: string }[]; palette: string[];
  can_edit: boolean; kinds: Option[]; updated_at: string | null; updated_by: string | null;
}

/** Envia (POST) o logo próprio dos e-mails e devolve o visual atualizado. */
export async function uploadEmailLogo(file: File): Promise<EmailBrand> {
  const BASE = (import.meta.env.VITE_API_URL as string | undefined)?.replace(/\/$/, '') || '';
  const form = new FormData();
  form.append('image', file);
  const res = await fetch(`${BASE}/api/v1/admin/emails/brand/logo/`, {
    method: 'POST',
    headers: tokens.access ? { Authorization: `Bearer ${tokens.access}` } : {},
    body: form,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError(res.status, (data as { detail?: string }).detail || 'Não foi possível enviar o logo.', data);
  return data as EmailBrand;
}

export interface AgentApiKey {
  id: number; name: string; key_hint: string; roles: string[]; can_request_changes: boolean; is_active: boolean;
  created_at: string; last_used_at: string | null; revoked_at: string | null; created_by: string | null;
}

export interface AgentChangeRequest {
  id: number; agent: string; method: string; path: string; query_string: string; content_type: string;
  payload: unknown; files: { field: string; name: string; url: string }[]; reason: string;
  status: 'pending' | 'applied' | 'failed' | 'rejected'; status_label: string; created_at: string;
  decided_at: string | null; decided_by: string | null; decision_note: string; result_status: number | null; result: unknown;
}

/** Foto ou vídeo da comunidade (envio da equipe ou do assinante). */
export interface AdminCommunityMedia {
  id: number; kind: 'photo' | 'video'; url: string; poster_url: string; caption: string; credit: string;
  source: 'team' | 'subscriber'; source_label: string; status: 'pending' | 'approved' | 'rejected' | 'archived'; status_label: string;
  rejection_reason: string; show_in_store: boolean; in_store: boolean; position: number;
  customer: number | null; customer_name: string | null; customer_email: string | null; dog: number | null; dog_name: string | null;
  reviewed_by_name: string | null; reviewed_at: string | null; consent_accepted_at: string | null; consent_version: string;
  consent_store: boolean; consent_social: boolean; consent_note: string;
  processing: 'ready' | 'processing' | 'failed'; processing_error: string; width: number | null; height: number | null;
  fit: 'auto' | 'cover' | 'contain'; focus_x: number; focus_y: number;
  duration_seconds: string | null; size_bytes: number | null; likes?: number; created_at: string; updated_at: string;
}
export interface AdminCommunityList {
  counts: Record<AdminCommunityMedia['status'], number>; ffmpeg: boolean;
  limits: { video_seconds: number; video_mb: number; photo_mb: number; store_limit: number };
  items: AdminCommunityMedia[];
}

/** Envia uma foto ou vídeo da equipe, com barra de progresso (vídeo de celular pode ser grande). */
export function uploadCommunityMedia(fields: Record<string, string>, file: File, onProgress: (pct: number) => void): Promise<AdminCommunityMedia> {
  const BASE = (import.meta.env.VITE_API_URL as string | undefined)?.replace(/\/$/, '') || '';
  const form = new FormData();
  Object.entries(fields).forEach(([k, v]) => form.append(k, v));
  form.append('file', file);
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', `${BASE}/api/v1/admin/community-media/`);
    if (tokens.access) xhr.setRequestHeader('Authorization', `Bearer ${tokens.access}`);
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) onProgress(Math.round((e.loaded / e.total) * 100)); };
    xhr.onload = () => {
      let data: Record<string, unknown> = {};
      try { data = JSON.parse(xhr.responseText); } catch { /* resposta vazia */ }
      if (xhr.status >= 200 && xhr.status < 300) resolve(data as unknown as AdminCommunityMedia);
      else if (xhr.status === 413) reject(new ApiError(413, 'Arquivo grande demais para o servidor.', data));
      else reject(new ApiError(xhr.status, (data as { detail?: string }).detail || 'Não foi possível enviar o arquivo.', data));
    };
    xhr.onerror = () => reject(new ApiError(0, 'A conexão caiu durante o envio. Tente de novo.'));
    xhr.send(form);
  });
}

// Precificação de assinaturas (Financeiro, etapa 3)
export type PlanPricingRow = {
  id: number; code: string; name: string; tagline: string; price_cents: number; product_cost_cents: number;
  cost_basis: string; contribution_margin: number | null; after_allocation_margin: number | null; alerts: number;
  store_value_pct?: number | null; store_total_cents?: number | null; avulso_total_cents?: number | null;
  /** Vantagem comercial na modalidade de menor compromisso à venda (PDR fase 2). */
  advantage?: { commitment_months: number; label: string; price_cents: number; pct: number | null; saving_cents: number | null;
    level: AdvantageLevel; partial: boolean; worst_pct: number | null; below_target: string[] } | null;
  below_margin_target?: boolean;
};
export type AdvantageBands = { adequate_bp: number; excellent_bp: number };
export type PlanPricingOverview = { target_margin_bp: number; plans: PlanPricingRow[];
  advantage_bands?: { default: AdvantageBands; plans: Record<string, AdvantageBands> }; price_rule?: PriceRule };
export type AdvantageLevel = { key: 'critical' | 'attention' | 'adequate' | 'excellent' | 'unknown'; label: string; tone: '' | 'ok' | 'warn' | 'danger'; text: string };
export type AdvantageRange = { min: number; avg: number; max: number } | null;
export type AdvantageEconomy = { value_cents: number | null; saving_cents: number | null; pct: number | null };
export type BoxAdvantageModality = {
  commitment_months: number; label: string; price_cents: number; simulated?: boolean; hidden?: boolean;
  bases: {
    public: AdvantageEconomy & { worst: AdvantageEconomy; best: AdvantageEconomy; partial: boolean };
    member: AdvantageEconomy & { worst: AdvantageEconomy; best: AdvantageEconomy; partial: boolean };
    promo: AdvantageEconomy & { worst: AdvantageEconomy; best: AdvantageEconomy; partial: boolean };
    avulso: AdvantageEconomy & { shipping_cents: number; shipping_source: string; partial: boolean };
  };
  level: AdvantageLevel; alerts: { level: 'danger' | 'warn' | 'info'; text: string }[]; bands?: AdvantageBands & { source?: string };
  required_store_value_cents: number | null; gap_to_target_cents: number | null;
  kits: { count: number; pct: AdvantageRange };
  financial: { product_cost_cents: number; gross_margin_cents: number; gross_margin: number | null; variable_costs_cents: number;
    after_variable_cents: number; after_variable_margin: number | null; after_allocation_cents: number;
    after_allocation_margin: number | null; operating_cost_cents: number } | null;
};
export type BoxAdvantage = {
  plan: { id: number; code: string; name: string }; bands: AdvantageBands & { source: 'plan' | 'default' };
  values: { public: AdvantageRange; member: AdvantageRange; promo: AdvantageRange; cost: AdvantageRange;
    lines: { label: string; quantity: number; products: number; cost: AdvantageRange; public: AdvantageRange; member: AdvantageRange; promo: AdvantageRange }[];
    exclusive_box_products: string[]; partial: Record<string, string[]>; has_composition: boolean; simulated?: boolean };
  shipping: { cents: number; source: string }; modalities: BoxAdvantageModality[]; kits: number; simulated: boolean;
  history?: { day: string; modalities: { commitment_months: number; price_cents: number; public: number | null; level: string; worst_pct: number | null }[] }[];
};
/** Valor do box na loja (só informação, 21/12/2026): quanto os produtos do box custariam avulso e para o membro. */
export type BoxStoreValue = {
  plan: { id: number; code: string; name: string }; box_price_cents: number | null;
  box_price_label: string | null; box_price_months: number | null;
  store_total_cents: number | null; member_value_pct: number | null;
  public_total_cents: number | null; shipping_cents: number; shipping_source: 'orders' | 'reserve';
  avulso_total_cents: number | null; value_pct: number | null;
  lines: { label: string; quantity: number; products: number; unit_store_cents: number | null; unit_public_cents: number | null;
    store_cents: number | null; public_cents: number | null; cost_basis: string }[];
  lines_without_price: string[];
};
export type PriceBreakdownData = {
  price_cents: number; product_cost_cents: number; variable_costs: Record<string, number>; variable_total_cents: number;
  allocated_fixed_cents: number; gross_margin_cents: number; gross_margin: number | null; contribution_cents: number;
  contribution_margin: number | null; after_allocation_cents: number; after_allocation_margin: number | null;
  estimated: string[]; missing: string[]; allocation_note: string | null; fixed_unit_cents: number; rate_bp: number;
};
export type CompositionLine = {
  label: string; quantity: number; skus: number; min_cents: number | null; avg_cents: number | null; max_cents: number | null;
  in_stock?: number; chosen?: number; cost_basis?: 'chosen' | 'stock' | 'catalog' | 'none';
  options: { sku_id: number; code: string; name: string; cost_cents: number; available?: number; chosen?: boolean }[];
};
export type PlanModality = {
  commitment_months: number; label: string; billing: string; charges: number; boxes: number; invoices: number;
  notifications: number; monthly_price_cents: number; contract_total_cents: number; discount_vs_monthly: number | null;
  financing_cost_cents: number; contribution_cents: number; contribution_margin: number | null;
  after_allocation_cents: number; after_allocation_margin: number | null; contract_contribution_cents: number;
};
export type PlanPricingDetail = {
  plan: { id: number; code: string; name: string; tagline: string; max_cost_cents: number | null };
  offer: { id: number; version: number; prices: Record<string, number> } | null;
  params: {
    commitment_months: number; price_cents: number; current_price_cents: number | null; cost_basis: string;
    target_margin_bp: number; target_level: string; payment_method: string; anticipation: boolean;
    include_allocation: boolean; boxes_per_month: number | null;
  };
  costs: {
    real: { kits: number; min_cents: number; avg_cents: number; max_cents: number } | null;
    composition: { version: number | null; lines: CompositionLine[]; min_cents: number; avg_cents: number; max_cents: number; lines_without_cost: string[]; boxes_possible?: number; from_stock?: boolean } | null;
    budget_cents: number | null;
  };
  product_cost_cents: number; breakdown: PriceBreakdownData | null; suggested_price_cents: number | null;
  modalities: PlanModality[]; alerts: { level: 'danger' | 'warn' | 'info'; text: string }[];
  store_value: BoxStoreValue;
  advantage?: BoxAdvantage;
  price_rule?: PlanPriceRule;
};

// Precificação de produtos (Financeiro, etapa 4)
/** Parte do frete grátis do assinante que cabe a uma unidade, e a margem que sobra. */
export type MemberShippingScenario = { shipping_cents: number; contribution_cents: number; contribution: number | null; order_units: number };
export type MemberShippingMargin = {
  price_cents: number; rule: string; order_shipping_cents: number;
  average: MemberShippingScenario; smallest: MemberShippingScenario; min_price_cents: number | null;
};
export type MemberShippingContext = {
  /** false = nenhuma regra ligada: a conta mostra a regra de membros desligada (ou nada). */
  live: boolean; registered_cents: number; options: { id: number; name: string; live: boolean }[];
  rules: { id: number | null; name: string; describe: string; live: boolean; members_only: boolean; min_merchandise_cents: number;
    max_quote_cents: number | null; shipping_cents: number; source: 'orders' | 'reserve' | 'limit' | 'simulated'; orders: number }[];
};
export type ProductPricingRow = {
  id: number; code: string; name: string; product_id: number; category: string; category_id: number; brand: string;
  supplier: string; is_active: boolean; cost_cents: number; price_cents: number | null; member_price_cents: number | null;
  promo_price_cents: number | null; promo_starts_at: string | null; promo_ends_at: string | null; promo_active: boolean;
  min_price_cents: number | null;
  member_price_auto: boolean; member_discount_bp: number | null; member_limited_by: string;
  margins: Record<string, { gross: number | null; contribution: number | null; contribution_cents: number | null }>;
  target_bp: number; min_bp: number; target_source: string; suggested_price_cents: number | null;
  floor_price_cents: number | null; alerts: { level: 'danger' | 'warn' | 'info'; text: string }[];
  /** nodata = sem custo cadastrado (informação insuficiente, sem margem). */
  level: 'ok' | 'warn' | 'danger' | 'nodata'; pending_proposal: { id: number; status: string } | null;
  /** Preços hoje abaixo do custo (price/member/promo/recurring). */
  below_cost?: string[];
  purpose?: string; exclusive?: 'box' | 'members' | null;
  /** Produto que entra em algum box: em quais (só informação). */
  box?: { plans: string[] } | null;
  member_shipping: MemberShippingMargin | null;
};
export type ProductPricingList = {
  targets: { target_bp: number; min_bp: number }; items_per_order: number; items_per_order_note: string;
  categories: { id: number; name: string; margin_target_bp: number | null; margin_min_bp: number | null; skus: number;
    member_discount_bp?: number | null; inherited_member_discount_bp?: number | null }[];
  /** Desconto fixo de membro em vigor (null = desligado). */
  member_discount_bp: number | null;
  brands: string[]; suppliers: string[];
  summary: { skus: number; danger: number; warn: number; promo: number; without_cost: number; pending: number; in_boxes?: number; below_cost?: number;
    member_shipping_loss: number };
  member_shipping: MemberShippingContext;
  rows: ProductPricingRow[];
};
export type MemberDiscountData = {
  current_bp: number | null; bp: number; can_edit: boolean; changed: number | null;
  boxes: { discounts: { label: string; bp: number }[]; average_bp: number };
  categories: { name: string; bp: number }[];
  summary: { skus: number; manual: number; changes: number; limited: number; below_min_margin: number; goes_up: number; without_cost: number };
  rows: { id: number; code: string; name: string; is_active: boolean; price_cents: number; before_cents: number | null; after_cents: number | null;
    manual: boolean; discount_bp: number; limited_by: string; without_cost: boolean; below_min_margin: boolean; changes: boolean; goes_up: boolean }[];
};
export type ProductSimulation = {
  sku: { id: number; code: string; name: string; cost_cents: number };
  values: Record<string, number | string | null>; current: Record<string, number>; cost_cents: number;
  items_per_order: number; targets: { target_bp: number; min_bp: number; source: string };
  points: { key: string; label: string; price_cents: number; breakdown: PriceBreakdownData }[];
  errors: string[]; suggested_price_cents: number | null; floor_price_cents: number | null;
  /** Avisos que não bloqueiam (abaixo do mínimo sustentável, sem custo). */
  warnings?: string[];
  /** Preços simulados abaixo do custo: só passam como proposta de venda abaixo do custo, aprovada pelo gestor. */
  below_cost?: { key: string; label: string; price_cents: number }[]; allow_loss?: boolean;
  member_shipping: MemberShippingContext;
  member_shipping_points: (MemberShippingMargin & { key: string; label: string })[];
  boxes?: { plan: string; box_price_cents: number | null; box_price_label: string | null; store_total_cents: number | null;
    member_value_pct: number | null; public_total_cents: number | null; shipping_cents: number; avulso_total_cents: number | null; value_pct: number | null }[];
};
export type PriceProposalData = {
  id: number; sku_id: number; sku_code: string; sku_name: string; status: string; status_label: string;
  current: Record<string, number | string | null>; proposed: Record<string, number | string | null>;
  analysis: { points?: { key: string; price_cents: number; contribution_margin: number | null }[] };
  reason: string; decision_note: string; created_by: string | null; decided_by: string | null; published_by: string | null;
  allows_loss?: boolean; loss_reason?: string;
  created_at: string; decided_at: string | null; published_at: string | null;
};

// Visão geral e histórico do Financeiro (etapa 6)
export type RealizedMonth = {
  month: string; revenue_cents: number; contribution_cents: number; result_cents: number;
  contribution_margin: number | null; result_margin: number | null;
  centers: { key: string; label: string; revenue_cents: number; result_cents: number }[]; reconciles: boolean;
  counts: { boxes: number; orders: number; payments: number; food_cycles: number; active_subscriptions: number };
};
export type FinanceOverview = {
  today: string;
  realized: { current: RealizedMonth; previous: RealizedMonth; series: { month: string; revenue: { total: number }; contribution: number; result: number }[] };
  projected: {
    months: { month: string; revenue_cents: number; result_cents: number; subscribers: number }[]; note: string;
    source: { kind: 'base' | 'scenario'; scenario_id: number | null; scenario_name: string | null; invalid_scenario_name?: string };
  };
  pricing: { plans: PlanPricingRow[]; target_margin_bp: number; products: ProductPricingList['summary'] };
  pending: { price_proposals: number; offers_in_review: number };
  alerts: { level: 'danger' | 'warn' | 'info'; text: string; to: string }[];
};
export type PriceHistoryRow = {
  id: number; at: string; action: string; action_label: string; object: string; object_type: string;
  changes: Record<string, unknown>; reason: string; actor: string | null;
};

/* ------------------------------------------------------------------ importador de fotos de produtos */

export interface PhotoProductRef { id: number; name: string; is_active: boolean; picture: string; photos: number; brand: string }
export type PhotoSource = '' | 'barcode' | 'ean' | 'sku' | 'name' | 'vision' | 'manual';
export interface PhotoImportRow {
  id: number; url: string; file: string; status: 'pending' | 'published' | 'discarded'; codes: string[];
  product: PhotoProductRef | null; suggested: PhotoProductRef | null; source: PhotoSource; source_label: string;
  confidence: number; note: string; alternatives: { id: number; name: string; score: number }[];
  vision_status: '' | 'done' | 'failed' | 'off'; created_at: string; published_at: string | null;
}
export interface PhotoImportList {
  results: PhotoImportRow[]; counts: { pending: number; published: number };
  vision_enabled: boolean; confident: number; max_per_product: number;
}
export interface PhotoCatalogItem {
  id: number; name: string; brand: string; is_active: boolean; picture: string; photos: number;
  codes: string[]; gtins: string[]; variants: string[];
}
export interface PhotoUploadResult { created: number[]; skipped: { file: string; reason: string }[] }
export interface PhotoPublishResult { published: number; failed: number; results: { id: number; ok: boolean; error?: string }[] }

/** Envia fotos para o importador (multipart, renova o login se precisar). `codes[i]` são os códigos lidos na foto i. */
export function uploadPhotoImports(files: File[], codes: Record<number, string[]>): Promise<PhotoUploadResult> {
  const form = new FormData();
  files.forEach((f) => form.append('images', f, f.name));
  form.append('codes', JSON.stringify(codes));
  return api<PhotoUploadResult>('/admin/photo-imports/', { method: 'POST', body: form });
}

/* ------------------------------------------------------------------ descrições pelo rótulo */

export interface LabelTexts { brand: string; short_description: string; description: string; conservation: string }
export interface LabelDraftRow extends LabelTexts {
  id: number; status: 'pending' | 'applied' | 'discarded'; missing: string; photos_used: number; created_at: string; applied_at: string | null;
}
export interface LabelProductRow {
  id: number; name: string; is_active: boolean; category: string; photos: string[]; codes: string[];
  current: LabelTexts; draft: LabelDraftRow | null;
}
export interface LabelProductList { results: LabelProductRow[]; counts: { empty: number; draft: number; all: number }; vision_enabled: boolean }
export interface LabelApplyResult { applied: number; failed: number; results: { id: number; ok: boolean; error?: string; fields?: string[] }[] }

export interface PlanMonthKit {
  kit_id: number; cycle: string; dog: string; closed_at: string; price_cents: number; product_cost_cents: number;
  store_value_cents: number | null; member_value_cents: number | null; partial: boolean; current_prices: boolean;
  over_budget: boolean; below_commercial_target: boolean; evaluation: CompositionEvaluation;
}
export interface PlanMonthTotals {
  boxes: number; revenue_cents: number; product_cost_cents: number; avg_cost_cents: number | null;
  min_cost_cents: number | null; max_cost_cents: number | null; variable_costs_cents: number; operating_cost_cents: number;
  gross_margin_cents: number; gross_margin: number | null; after_variable_cents: number; after_variable_margin: number | null;
  allocated_fixed_cents: number | null; net_cents: number | null; net_margin: number | null; missing_costs: string[];
  store_value_cents: number | null; saving_cents: number | null; avg_economy: number | null;
  over_budget: number; below_commercial_target: number; status: CompositionStatus; economy_target_bp: number | null;
}
export interface PlanMonth {
  plan: { id: number; name: string }; month: string; kind: 'realized' | 'simulation' | 'empty';
  min_contribution_cents: number; budget_cents: number | null;
  kits: PlanMonthKit[]; totals: PlanMonthTotals | null; boxes?: number; method?: string; current_prices?: number;
  modality?: { label: string; price_cents: number | null } | null;
}

/** Regra dos boxes: os itens valem na loja o preço do Mensal; prazo maior tem desconto (21 e 22/12/2026). */
export interface PriceRule {
  discount_bp: Record<'1' | '3' | '6' | '12', number>; excellent_extra_bp: number; min_contribution_cents: number; max_purchase_bp: number;
  /** Composição pelo valor: ligada, folga acima do preço e máximo de itens por caixa. */
  fill_by_value: boolean; fill_max_over_bp: number; fill_max_items: number;
}
export interface PlanPriceRuleModality {
  commitment_months: number; label: string; discount_bp: number; suggested_cents: number; current_cents: number | null;
  store_discount: number; after_variable_cents: number; after_variable_margin: number | null; below_floor: boolean; on_sale?: boolean;
}
export interface PlanPriceRule {
  rule: PriceRule; store_value_cents: number | null; product_cost_cents: number | null;
  store_value_range: AdvantageRange; cost_range: AdvantageRange; partial: boolean;
  lines?: { label: string; quantity: number; products: number; cost: AdvantageRange; public: AdvantageRange }[];
  exclusive_box_products: string[]; modalities: PlanPriceRuleModality[]; mensal_cents: number | null;
  budget_cents: number | null; store_value_needed_cents: number | null; cost_reduction_needed_cents: number | null;
  by_value?: boolean; closes: boolean | null; alerts: { level: string; text: string }[];
}

/* ------------------------------------------------------------------ expedição: embalagens e etiquetas */

export interface ShippingPackage {
  id: number; name: string; code: string; kind: string; kind_label: string; weight_g: number;
  inner_length_cm: string; inner_width_cm: string; inner_height_cm: string;
  outer_length_cm: string; outer_width_cm: string; outer_height_cm: string;
  max_weight_g: number; cost_cents: number; needs_protection: boolean; protection_weight_g: number; protection_cost_cents: number;
  protection_clearance_cm: string; supply_sku: number | null; supply_name: string | null; is_active: boolean; uses: number;
}

export interface ShippingLabel {
  id: number; shipment_id: number; shipment_number: string; order_number: string; volume: number; external_id: string;
  status: string; status_label: string; carrier: string; service: string; cost_cents: number; adjustment_cents: number;
  adjustment_note: string; total_cents: number; tracking_code: string; tracking_url: string; print_url: string;
  created_at: string; created_by: string | null; active: boolean; cancel_requested_at: string | null; canceled_at: string | null;
  canceled_by: string | null; cancel_reason: string; refund_status: 'none' | 'pending' | 'confirmed' | 'denied'; refund_label: string;
  refund_cents: number; refund_at: string | null; refund_by: string | null;
}

/** Como o produto viaja na caixa (SKU). */
export interface PackingFlags {
  can_rotate?: boolean; can_stack?: boolean; is_fragile?: boolean; needs_protection?: boolean; ships_in_own_package?: boolean; ships_alone?: boolean;
}
export const PACKING_FLAGS: { key: keyof PackingFlags; label: string; standard: boolean }[] = [
  { key: 'can_rotate', label: 'Pode deitar ou virar na caixa', standard: true },
  { key: 'can_stack', label: 'Pode ter outro produto em cima', standard: true },
  { key: 'is_fragile', label: 'Frágil', standard: false },
  { key: 'needs_protection', label: 'Precisa de proteção extra', standard: false },
  { key: 'ships_in_own_package', label: 'Pode ir na embalagem original', standard: false },
  { key: 'ships_alone', label: 'Sempre em volume separado', standard: false },
];
