/** Tipos das telas de Compras (NF-e de compra, fornecedores, contas a pagar e Central de Custos). */
import type { Option } from '../../api';

export interface InvoiceRow {
  id: number; access_key: string; number: string; series: string; issued_at: string | null; entry_date: string | null;
  created_at: string; supplier_id: number | null; supplier: string; supplier_cnpj: string; total_cents: number;
  status: string; status_label: string; items: number | null; imported_by: string; error: string; warnings: number;
  source?: 'xml' | 'pdf';
}

export interface InvoiceList {
  invoices: InvoiceRow[]; status_counts: Record<string, number>; statuses: Option[];
  suppliers: { id: number; name: string }[]; can_import: boolean; company_document: string;
}

export interface Issue { level: 'danger' | 'warn' | 'info'; key: string; text: string }

export interface Pricing {
  applies?: boolean; box?: boolean; reason?: string; cost_basis_cents?: number;
  suggested_price_cents?: number | null; member_price_cents?: number | null; min_price_cents?: number | null;
  member_discount_bp?: number | null; target_bp?: number; min_bp?: number; target_source?: string;
  pending?: string[]; rule_version?: string; gross_margin?: number | null; contribution_margin?: number | null;
  member_gross_margin?: number | null; member_contribution_margin?: number | null;
  comparison?: {
    cost_before_cents: number; last_cost_cents: number; purchase_cost_cents: number; cost_after_cents: number;
    cost_change: number | null; purchase_vs_last: number | null; price_cents: number | null; member_price_cents: number | null;
    gross_margin_before?: number | null; gross_margin_after?: number | null;
    contribution_margin_before?: number | null; contribution_margin_after?: number | null;
  } | null;
}

export interface ItemRow {
  id: number; line: number; supplier_code: string; description: string; gtin: string; gtin_raw: string; gtin_tax: string;
  ncm: string; cest: string; cfop: string; origin: string; commercial_unit: string; quantity: string; unit_value: string;
  tax_unit: string; tax_quantity: string | null; total_cents: number; discount_cents: number; freight_cents: number;
  insurance_cents: number; other_cents: number; ipi_cents: number; icms_st_cents: number; fcp_st_cents: number;
  ipi_devol_cents: number; ii_cents: number; icms_deson_cents: number; icms_cents: number; pis_cents: number; cofins_cents: number; allocated_cents: number; credit_cents: number;
  effective_total_cents: number; effective_unit_cents: number; original_unit_cents: number;
  lots: { code: string; quantity: string; manufactured_on: string | null; expires_on: string | null }[];
  action: 'link' | 'create' | 'ignore'; match_method: string; match_label: string;
  sku: { id: number; code: string; name: string; purpose: string; is_active: boolean; ncm: string; ncm_status: string; tracks_lots: boolean } | null;
  suggestions: { sku_id: number; code: string; name: string; score: number }[];
  conversion_factor: string; billed_units: string; whole_units: number | null; received_units: number; remaining_units: number;
  destination: string; destination_label: string; category_id: number | null; category: string;
  commercial_name: string; brand: string; manual_allocation_cents: number | null; pricing: Pricing; issues: Issue[];
  level: 'danger' | 'warn' | 'ok';
}

export interface BoxImpact {
  plan_id: number; plan: string; budget_cents: number | null; cost_before_cents: number; cost_after_cents: number;
  price_cents: number | null; target_bp: number; over_budget: boolean; margin_before?: number | null;
  margin_after?: number | null; below_target?: boolean; needs_review: boolean;
}

export interface Payable {
  id: number; supplier_id: number | null; supplier: string; invoice_id: number | null; invoice_number: string;
  document: string; description: string; kind: string; kind_label: string; operation: string; due_date: string;
  amount_cents: number; status: string; status_label: string; paid_on: string | null; paid_cents: number | null;
  payment_note: string; overdue: boolean; days_to_due: number | null;
}

export interface InvoiceDetail extends Omit<InvoiceRow, 'warnings'> {
  model: string; nature_of_operation: string; protocol: string; authorized_at: string | null; environment: string;
  supplier_data: Record<string, string>; recipient_document: string;
  products_cents: number; discount_cents: number; freight_cents: number; insurance_cents: number; other_cents: number;
  ipi_cents: number; icms_st_cents: number; fcp_st_cents: number; icms_cents: number; pis_cents: number;
  cofins_cents: number; ii_cents: number; ipi_devol_cents: number; icms_deson_cents: number; extra_freight_cents: number; extra_other_cents: number;
  payment: { duplicates?: { number: string; due_date: string; amount_cents: number }[]; methods?: { method: string; amount_cents: number }[] };
  additional_info: string; allocation_method: string;
  costing: {
    method?: string; shared_cents?: number; residual_cents?: number; taxes_shared_cents?: number;
    components?: { key: string; label: string; sign: number; invoice_cents: number; items_cents: number; allocated_cents: number; credit: boolean }[];
    credits?: string[]; credits_cents?: number;
    effective_cents?: number; expected_cents?: number; reconciles?: boolean; difference_cents?: number; warnings?: string[];
    boxes?: BoxImpact[]; pricing_rule?: { id: string; label?: string }; analyzed_at?: string;
  };
  warnings: string[]; attempts: number; approved_by: string; approved_at: string | null; canceled_reason: string;
  xml_size: number; is_locked: boolean; has_pdf?: boolean; has_xml?: boolean;
  summary: {
    items: number; new: number; existing: number; ignored: number; with_issues: number; blocking: number;
    to_boxes: number; to_store: number; operational: number; fiscal_pending: number; pricing_pending: number;
    units: number; received_units: number;
  };
  lines: ItemRow[];
  receipts: {
    id: number; status: string; status_label: string; received_on: string; actor: string; created_at: string; notes: string;
    reversed_at: string | null; reversal_reason: string;
    lines: { sku: string; name: string; units: number; unit_cost_cents: number; lot_code: string; expires_on: string | null; divergence_note: string }[];
  }[];
  movements: { id: number; kind: string; sku: string; quantity: number; unit_cost_cents: number | null; created_at: string; reason: string }[];
  payables: Payable[];
  history: { action: string; actor: string; at: string; reason: string; changes: Record<string, unknown> }[];
  can: { edit: boolean; approve: boolean; receive: boolean; cancel?: boolean; cancel_blocker?: string; edit_issued_at?: boolean };
  options: {
    destinations: Option[]; allocations: Option[]; actions: Option[];
    categories: { id: number; name: string; parent: number | null; has_children: boolean; in_store: boolean; boxes: string[]; is_kit: boolean }[];
  };
}

export const ACTION_LABEL: Record<string, string> = { link: 'Vincular a produto', create: 'Cadastrar novo', ignore: 'Ignorar' };

export const PERIOD_OPTIONS = [
  { value: '30', label: 'Últimos 30 dias' },
  { value: '90', label: 'Últimos 90 dias' },
  { value: '365', label: 'Últimos 12 meses' },
  { value: 'year', label: 'Este ano' },
];

/** Converte a escolha de período em ?from=&to= (datas locais). */
export function periodQuery(p: string): string {
  const today = new Date();
  const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  const from = p === 'year' ? new Date(today.getFullYear(), 0, 1) : new Date(today.getTime() - Number(p) * 86400000);
  return `from=${iso(from)}&to=${iso(today)}`;
}

export function invoiceTone(status: string): 'ok' | 'warn' | 'danger' | 'info' | '' {
  return ({ error: 'danger', imported: 'warn', in_review: 'warn', approved: 'info', partial: 'info', received: 'ok', canceled: '' } as const)[status as 'error'] ?? '';
}
