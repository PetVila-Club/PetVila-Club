export interface Tag { id: number; code: string; name: string; kind: 'ingredient' | 'material' | 'feature' | 'health' }
export interface Category { id: number; slug: string; name: string; description: string; is_kit_category: boolean }

export interface SKU {
  id: number; code: string; variant_name: string; unit_description: string;
  price_cents: number | null; list_price_cents: number | null; member_price_cents: number | null;
  net_weight_g: number | null; weight_g: number | null; available: number; sellable: boolean;
  contains: Tag[]; suitable_sizes: string[];
  /** Ração que pode virar pedido recorrente mensal: preço por unidade com o desconto de recorrência. */
  recurring_price_cents?: number | null; recurring_member_price_cents?: number | null; promo_active?: boolean;
  /** A promoção é o preço que vale para quem está vendo: a loja mostra o preço cheio riscado. */
  promo_applied?: boolean; promo_ends_at?: string | null;
  /** "box": só vem no box (sem preço na loja); "members": só membro do Club compra. */
  exclusive?: Exclusive; locked?: boolean;
  /** Quanto dá para pôr no carrinho de uma vez (saldo, ou limite por pedido na ração comprada no fornecedor). */
  max_quantity?: number;
  /** Foto da embalagem deste peso, quando houver. */
  image?: string | null;
}
/** Ficha da ração: alimenta os filtros da loja e o "Sobre o produto". */
export interface FoodInfo {
  brand: string; line: string; flavor: string; life_stages: string[]; sizes: string[]; breed: string; features: string[];
  weights_g: number[]; composition?: string; nutrition?: string; feeding_guide?: string;
}
export type Exclusive = 'box' | 'members' | null;

export interface StoreCategoryRef { slug: string; name: string; parent: { slug: string; name: string } | null }
export interface Department { shortcut_icon?: string | null; slug: string; name: string; children: { slug: string; name: string }[] }

export interface ProductPromo { list_price_cents: number; price_cents: number; off_pct: number; ends_at: string | null }

export interface ProductSummary {
  id: number; slug: string; name: string; short_description: string; category: Category; store_category: StoreCategoryRef | null;
  /** Outras categorias em que o produto também aparece (ex.: mordedor que também é brinquedo). */
  also_in?: StoreCategoryRef[]; picture: string;
  is_recurring_food: boolean; recurring_frequencies?: number[]; is_originals: boolean; from_price_cents: number | null; from_list_price_cents: number | null; from_member_price_cents: number | null; on_promo?: boolean;
  /** Promoção que vale para quem está vendo ("de/por"); null sem promoção ou quando o preço de membro é menor. */
  promo?: ProductPromo | null;
  sellable: boolean;
  /** Exclusividade: "box" (só no box, aparece no catálogo sem venda) ou "members" (todo mundo vê, só membro compra). */
  exclusive?: Exclusive;
  /** Quem está vendo não pode comprar por causa da exclusividade. */
  locked?: boolean;
  /** Boxes em que o produto exclusivo pode vir. */
  boxes?: { code: string; name: string }[];
  food?: FoodInfo | null;
}
export interface Product extends ProductSummary {
  description: string; conservation: string; skus: SKU[]; images?: string[];
  /** Desconto de recorrência (0,10 = 10%) quando a ração vira pedido mensal; null se o produto não permite. */
  recurring_discount_rate?: number | null;
}

export interface OfferPrice { commitment_months: number; price_cents: number }
export interface Offer {
  id: number; version: number; price_cents: number; prices: OfferPrice[]; from_price_cents: number; currency: string;
  billing_cycle: string; shipping_cents: number; commitment_options: number[]; benefits: string; terms: string;
}
/** Box do Club. Sem quantidade de itens nem custo: a API só expõe o que o cliente pode ver. */
export interface Plan {
  id: number; code: string; name: string; tagline: string; purpose: string; description: string;
  highlight: boolean; extras: { title: string; copy: string }[]; offer: Offer | null;
  /** O que vem no box, só os nomes (sem quantidades). Os produtos nunca vêm: a surpresa é o item. */
  composition: { categories: string[] } | null;
  available: boolean;
}

export interface User {
  id: number; email: string; full_name: string; cpf: string; phone: string; marketing_opt_in: boolean;
  marketing_opt_in_updated_at: string | null; terms_version: string; is_member: boolean; is_staff_panel: boolean;
  /** Conta criada no checkout que ainda não criou senha (o link chega por e-mail). */
  password_pending?: boolean;
}

export interface Address {
  id: number; label: string; recipient: string; cep: string; street: string; number: string; complement: string;
  district: string; city: string; state: string; is_default: boolean;
}

export interface Dog {
  id: number; name: string; birth_date: string | null; estimated_age_years: number | null; age_years: number | null;
  size: '' | 'pequeno' | 'medio' | 'grande'; weight_kg: string | null; breed: string; preferences: string[];
  restrictions: string[]; preferences_detail: Tag[]; restrictions_detail: Tag[]; notes: string; is_active: boolean;
  temperament: '' | 'calmo' | 'equilibrado' | 'agitado'; bite_intensity: '' | 'leve' | 'moderada' | 'forte';
  health_conditions: string[]; photo: string | null;
  profile_version: number; missing_fields: string[];
}

export interface Payment {
  id: number; external_id: string; purpose: 'order' | 'subscription' | 'adjustment'; billing_type: string; status: string;
  status_label: string; is_paid: boolean; value_cents: number; refunded_cents: number; due_date: string | null;
  invoice_url: string; bank_slip_url: string; pix_payload: string; pix_qr_image: string; confirmed_at: string | null;
  reference: string; created_at: string;
}

export interface QuoteLine {
  sku_id: number; sku_code: string; name: string; quantity: number; list_price_cents: number; unit_price_cents: number;
  total_cents: number; member_unit_price_cents: number; available: number; promo_active?: boolean;
  promo_applied?: boolean; promo_ends_at?: string | null;
  /** Preço por unidade se o item virar pedido recorrente mensal; null quando o produto não permite. */
  recurring_unit_price_cents?: number | null;
  /** Frequências da recorrência liberadas para esta ração (dias: 14, 30, 60). */
  recurring_frequencies?: number[];
}
/** Ração marcada para receber com recorrência no carrinho. */
export interface FoodQuoteLine {
  sku_id: number; sku_code: string; name: string; quantity: number; list_price_cents: number;
  base_unit_price_cents: number; unit_price_cents: number; total_cents: number; discount_cents: number;
  member_unit_price_cents?: number;
  /** Frequência escolhida (dias) e as liberadas para a ração. */
  frequency_days?: number; frequencies?: number[];
}
/** Rações da mesma frequência saem juntas e pagam um frete. */
export interface FoodGroup {
  frequency_days: number; label: string; sku_ids: number[]; merchandise_cents: number; shipping_cents: number;
  total_per_delivery_cents: number; shipping_quoted_cents: number | null; free_shipping_rule: string; zone: string | null; eta_days: number | null;
  /** Prazo da 1ª entrega em dias úteis: separação (e fornecedor, se houver) + transportadora. */
  first_eta_days?: number | null;
}
/** Frete no checkout da assinatura: o box sai grátis (cotação só para mostrar riscada); a ração é cobrada. */
export interface SubscriptionShipping {
  box: { quoted_cents: number | null; service: string; eta_days: number };
  food: { quoted_cents: number; shipping_cents: number; service: string; eta_days: number | null; problem: string } | null;
}
export interface FoodQuote {
  groups?: FoodGroup[];
  lines: FoodQuoteLine[]; discount_rate: number; member_pricing: boolean; merchandise_cents: number; discount_cents: number;
  shipping_cents: number; total_per_delivery_cents: number; zone: string | null; eta_days: number | null;
  problems: string[]; can_checkout: boolean;
  /** Funil para o Club: quanto a ração todo mês sai com preço de membro e qual plano oferecer. */
  subscriber?: boolean; member_merchandise_cents?: number; club_savings_cents?: number; club_offer?: ClubOffer | null;
}
export interface ClubOffer {
  plan_code: string; plan_name: string; tagline: string; highlight: boolean; price_cents: number; from_price_cents: number;
  matches_cart: boolean;
  top_item: string; department_slug: string | null; department_name: string | null;
}
export interface ShippingOption {
  id: number; name: string; company: string; picture: string; label: string; price_cents: number;
  full_price_cents: number; eta_days: number | null; free: boolean; free_rule?: string;
}
export interface Quote {
  /** Frete pelo Melhor Envio: opções de transportadora; vazio quando vale a tabela de regiões. */
  shipping_provider?: 'melhorenvio' | 'zones'; shipping_options?: ShippingOption[];
  shipping_service_id?: number | null; shipping_service?: string;
  /** Frete cheio cotado e a regra de frete grátis que zerou o frete (vazio = cliente paga). */
  shipping_quoted_cents?: number; free_shipping_rule?: string;
  lines: QuoteLine[]; member_pricing: boolean; subtotal_cents: number; discount_cents: number; shipping_cents: number;
  total_cents: number; eta_days: number | null; zone: string | null; problems: string[]; can_checkout: boolean;
  member_merchandise_cents: number; club_savings_cents: number; club_offer: ClubOffer | null;
  /** Vantagem do Club neste pedido: o que o membro economiza (member) ou economizaria, em preço e em frete. */
  club_advantage?: { member: boolean; price_cents: number; shipping_cents: number; total_cents: number; shipping_known: boolean };
  /** Já assinou o Club (mesmo aguardando pagamento ou pausado): nunca mostrar a oferta de assinatura. */
  subscriber?: boolean;
  credit_available_cents?: number;
  /** Desconto de recorrência (0,10 = 10%) para ração marcada "todo mês". */
  recurring_discount_rate?: number;
  member_discount_cents?: number;
  coupon_discount_cents?: number;
  coupon?: { code: string; valid: boolean; error: string | null; description: string;
    merchandise_discount_cents: number; shipping_discount_cents: number } | null;
}

export interface OrderLine {
  id: number; sku_code: string; product_name: string; variant_name: string; quantity: number; list_price_cents: number;
  unit_price_cents: number; total_cents: number;
}
/** Rastreio de cada volume do envio (só etiquetas ativas). */
export interface Tracking { volume: number; carrier: string; tracking_code: string; tracking_url: string; delivered: boolean }
export interface Order {
  id: number; number: string; status: string; status_label: string; subtotal_cents: number; discount_cents: number;
  shipping_cents: number; total_cents: number; credit_cents: number; member_pricing: boolean; shipping_address: Record<string, string>;
  eta_days: number | null; billing_type: string; lines: OrderLine[]; payment: Payment | null; shipping_service?: string;
  shipments: { id: number; number: string; status: string; status_label: string; tracking_code: string; tracking_url: string; trackings?: Tracking[] }[];
  created_at: string; paid_at: string | null;
}

export interface Cycle {
  id: number; code: string; number: number; status: string; status_label: string; billing_date: string | null;
  cutoff_date: string | null; price_cents: number; shipping_cents: number; paid_at: string | null;
  ship_on?: string | null; expected_delivery_on?: string | null;
}
export interface BoxChange {
  id: number; status: 'scheduled' | 'provider_pending' | 'applied' | 'canceled'; status_label: string;
  from_plan_name: string; to_plan_name: string; to_plan_code: string; from_price_cents: number; to_price_cents: number;
  effective_on: string; adjustment: 'none' | 'charge' | 'credit_offer' | 'credit' | 'refund'; adjustment_label: string;
  adjustment_cents: number; adjustment_payment_url: string | null; adjustment_paid_at: string | null; created_at: string;
}
export interface BoxOption { plan: string; name: string; tagline: string; price_cents: number; effective_on: string | null }
export interface Subscription {
  id: number; number: string; kind: 'kit' | 'food'; kind_label: string; status: string; status_label: string;
  plan_name: string | null; plan_code: string | null; dog: number | null; dog_name: string | null; sku_name: string | null; quantity: number;
  frequency_days: number; commitment_months: number | null; commitment_ends_on: string | null; in_commitment: boolean;
  box_change: BoxChange | null; next_box_change_on: string | null; price_cents: number; shipping_cents: number;
  total_per_cycle_cents: number; billing_type: string; shipping_address: Record<string, string>; started_at: string | null;
  next_billing_date: string | null; next_cutoff_date: string | null; cancel_requested_at: string | null;
  cancel_effective_date: string | null; cycles: Cycle[]; pending_payment: Payment | null; created_at: string;
  pix_auto_status?: string; pix_auto_label?: string;
  card_last4?: string; card_brand?: string; card_refused_at?: string | null;
  /** Dia do mês em que o assinante recebe (null = sem dia escolhido). */
  delivery_day?: number | null; next_delivery_on?: string | null; delivery_day_available?: boolean;
}

export interface DeliveryLine {
  id: number; sku_code: string; product_name: string; quantity: number; dog: number | null; dog_name: string | null;
  replaced_sku: { sku_code: string; product_name: string; justification: string } | null;
  review: { id: number; rating: number; comment: string; dog_reaction: string; allow_public: boolean } | null;
}
export interface Delivery {
  id: number; number: string; kind: string; kind_label: string; status: string; status_label: string; reference: string;
  content_status: 'previsto' | 'confirmado'; carrier: string; tracking_code: string; tracking_url: string; trackings?: Tracking[];
  shipped_at: string | null; delivered_at: string | null; lines: DeliveryLine[]; can_review: boolean; created_at: string;
}

export interface Ticket {
  id: number; protocol: string; kind: string; kind_label: string; status: string; status_label: string; subject: string;
  description: string; reference: string; due_at: string | null; resolution: string; resolved_at: string | null;
  messages: { id: number; body: string; from_team: boolean; created_at: string }[]; created_at: string;
}

/** Banner da store: carrossel de uma seção da loja (editado em /admin/banners). */
export interface HomeBanner {
  id: number;
  title: string;
  emphasis: string;
  intro: string;
  description: string;
  cta_label: string;
  cta_url: string;
  secondary_label: string;
  secondary_url: string;
  theme: 'patinha' | 'terra' | 'chamego';
  visual: 'boxes' | 'photo_round' | 'photo' | 'none';
  picture: string;
  image_alt: string;
  /** Imagem de fundo que cobre o banner (e a versão para celular, opcional). */
  background?: string;
  background_mobile?: string;
  /** Cores livres (#rrggbb); as ausentes seguem o conjunto do tema. */
  colors?: { bg?: string; text?: string; emphasis?: string; button?: string; button_text?: string };
}

/** Seções da loja que têm banners próprios no /admin (Banners da store). */
export type StoreSection = 'home' | 'loja' | 'club' | 'produto' | 'carrinho' | 'ajuda' | 'minha_vila' | 'promocoes';

export interface HomeBannersResponse {
  section?: StoreSection;
  autoplay_seconds: number;
  banners: HomeBanner[];
}

/** Foto ou vídeo de assinante aprovado para o carrossel "É sobre viver junto". */
export interface CommunityMediaItem {
  id: number;
  kind: 'photo' | 'video';
  url: string;
  poster: string;
  caption: string;
  credit: string;
  width: number | null;
  height: number | null;
  fit: 'auto' | 'cover' | 'contain';
  focus_x: number;
  focus_y: number;
}

export interface CommunityMediaResponse {
  placement: string;
  items: CommunityMediaItem[];
}
