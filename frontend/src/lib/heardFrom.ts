/**
 * "Por onde você conheceu a PetVila?" — mesmos códigos de backend/apps/marketing/crm.py (HEARD_FROM)
 * e do formulário da LP (src/lib/leads/schema.ts). `detail` = pergunta extra que aparece para a opção.
 */
export const HEARD_FROM: { value: string; label: string; detail?: string; detailRequired?: boolean }[] = [
  { value: 'instagram', label: 'Instagram' },
  { value: 'indicacao', label: 'Indicação de alguém', detail: 'Quem indicou? (opcional)' },
  { value: 'condominio', label: 'Meu condomínio', detail: 'Qual condomínio?', detailRequired: true },
  { value: 'qr_code', label: 'Placa ou panfleto (QR Code)' },
  { value: 'google', label: 'Google' },
  { value: 'outro', label: 'Outro', detail: 'Onde? (opcional)' },
];

export const HEARD_FROM_LABEL: Record<string, string> = Object.fromEntries(HEARD_FROM.map((o) => [o.value, o.label]));
