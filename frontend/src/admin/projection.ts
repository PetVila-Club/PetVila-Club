/** Tipos e premissas da calculadora de projeção. A conta roda no servidor (apps/backoffice/simulator.py, etapa 5
 * do Financeiro); aqui ficam só os formatos da resposta e os padrões de churn por modalidade da tela. */
import type { ProjectionInputs } from './api';

export const COMMITMENTS = [1, 3, 6, 12] as const;

export interface ProjectionMonth {
  month: number;
  subscribers: Record<string, number>;
  totalSubscribers: number;
  newSubscribers: number;
  churned: number;
  clubRevenue: number;
  storeRevenue: number;
  revenue: number;
  productCost: number;
  perBoxCost: number;
  storeCost: number;
  fees: number;
  taxes: number;
  contribution: number;
  fixed: number;
  marketing: number;
  acquisition: number;
  result: number;
  cumulative: number;
}

export interface ProjectionSummary {
  months: ProjectionMonth[];
  endSubscribers: number;
  endMrr: number;
  totalRevenue: number;
  totalResult: number;
  breakEvenMonth: number | null;
  cashNeed: number;
  contributionPerBox: number;
  avgTicket: number;
  ltv: number | null;
  ltvCac: number | null;
  paybackMonths: number | null;
  blendedChurn: number;
}

export function churnFor(inputs: ProjectionInputs, c: number): number {
  const custom = inputs.churn_by_commitment?.[String(c)];
  if (custom !== undefined && custom !== null) return custom;
  const base = inputs.monthly_churn;
  // Quem tem fidelidade só pode sair na renovação: churn mensal efetivo menor.
  return c === 1 ? base : c === 3 ? base * 0.6 : c === 6 ? base * 0.45 : base * 0.3;
}

export function defaultChurnByCommitment(inputs: ProjectionInputs): Record<string, number> {
  return Object.fromEntries(COMMITMENTS.map((c) => [String(c), Number(churnFor({ ...inputs, churn_by_commitment: undefined }, c).toFixed(4))]));
}

export interface SensitivityRow { key: string; label: string; down_cents: number; up_cents: number; impact_cents: number }
export interface SimulationResponse {
  result: ProjectionSummary;
  sensitivity?: SensitivityRow[];
  compare?: { name: string; summary: Omit<ProjectionSummary, 'months'> }[];
}
