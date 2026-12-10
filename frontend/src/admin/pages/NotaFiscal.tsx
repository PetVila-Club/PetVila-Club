import { useState } from 'react';
import { dateTime } from '../../lib/format';
import { adminApi, useAdminApi } from '../api';
import { Badge, Btn, Card, ErrorBox, Field, Loading, useAction } from '../ui';

type Rules = {
  cnpj: string; state: string; nature_of_operation: string; tax_regime: number; cfop_internal: string; cfop_interstate: string;
  icms_cst: string; pis_cst: string; cofins_cst: string; default_origin: number; commercial_unit: string; freight_mode: number;
  additional_info: string; auto_issue: boolean; reviewed_with_accountant: boolean;
};
type Status = {
  provider: string; configured: boolean; environment: string; webhook_url: string; webhook_secret_set: boolean;
  settings: Rules; updated_at: string; counts_30d: { authorized: number; rejected: number; processing: number };
  last_event_at: string | null; can_edit: boolean;
};

const TEXT_FIELDS: [keyof Rules, string, string?][] = [
  ['cnpj', 'CNPJ do emitente', 'O mesmo cadastrado na Focus NFe, com o certificado A1.'],
  ['state', 'UF do emitente', 'Venda para a mesma UF usa o CFOP de dentro do estado.'],
  ['nature_of_operation', 'Natureza da operação'],
  ['cfop_internal', 'CFOP dentro do estado', 'Comum: 5102 (revenda) ou 5405 (com substituição tributária).'],
  ['cfop_interstate', 'CFOP para outro estado', 'Comum para consumidor final: 6108.'],
  ['icms_cst', 'CSOSN / CST do ICMS', 'Simples Nacional sem crédito: 102.'],
  ['pis_cst', 'CST do PIS'], ['cofins_cst', 'CST da COFINS'], ['commercial_unit', 'Unidade'],
];

/** Card da aba Integrações: emissor de NF-e (Focus NFe) e regras fiscais definidas com o contador. */
export function NotaFiscalCard() {
  const { data, error, reload } = useAdminApi<Status>('/admin/integrations/nfe/');
  const { busy, run } = useAction();
  const [rules, setRules] = useState<Rules | null>(null);
  if (error) return <ErrorBox error={error} retry={reload} />;
  if (!data) return <Loading />;
  const r = rules ?? data.settings;
  const set = (patch: Partial<Rules>) => setRules({ ...r, ...patch });
  const production = data.environment === 'producao';
  return <Card title="Nota fiscal · Focus NFe" subtitle={production ? 'Produção (notas reais)' : 'Homologação (notas de teste, sem valor fiscal)'}
    actions={<Badge tone={data.configured ? (production ? 'ok' : 'warn') : 'danger'}>{data.configured ? 'Conectado' : 'Não configurado'}</Badge>}>
    {!data.configured && <div className="adm-callout adm-callout--warn">Falta o token da Focus NFe no arquivo de configuração do servidor (FOCUS_NFE_TOKEN). Enquanto isso, a nota é registrada à mão na Expedição.</div>}
    {!r.reviewed_with_accountant && <div className="adm-callout adm-callout--warn">Confira CFOP, CSOSN/CST e origem com o contador antes de emitir notas reais.</div>}
    <p>Últimos 30 dias: {data.counts_30d.authorized} autorizadas
      {data.counts_30d.processing > 0 && <> · {data.counts_30d.processing} em processamento</>}
      {data.counts_30d.rejected > 0 && <> · <Badge tone="danger">{data.counts_30d.rejected} rejeitadas</Badge></>}</p>
    <p className="adm-muted">Avisos da Focus: {data.last_event_at ? `último em ${dateTime(data.last_event_at)}` : 'nenhum ainda'} · endereço {data.webhook_url}
      {!data.webhook_secret_set && ' · segredo do aviso NÃO configurado (FOCUS_NFE_WEBHOOK_TOKEN)'}</p>
    {data.can_edit && data.configured && <div className="adm-row"><Btn busy={busy} onClick={() => run(async () => {
      const res = await adminApi.post<{ already: boolean }>('/integrations/nfe/webhook/', {});
      if (res.already) window.alert('O aviso já estava cadastrado na Focus NFe.');
    }, 'Aviso cadastrado na Focus NFe')}>Cadastrar aviso (webhook) na Focus</Btn></div>}
    <h4>Regras da NF-e</h4>
    <p className="adm-muted">Razão social, endereço, inscrição estadual e certificado digital ficam no cadastro da empresa no painel da Focus NFe. O NCM e a origem de cada produto ficam no cadastro do SKU.</p>
    <div className="adm-form">
      {TEXT_FIELDS.map(([key, label, hint]) => <Field key={key} label={label} hint={hint}>
        <input value={String(r[key] ?? '')} disabled={!data.can_edit} onChange={(e) => set({ [key]: e.target.value } as Partial<Rules>)} /></Field>)}
      <Field label="Regime tributário"><select value={r.tax_regime} disabled={!data.can_edit} onChange={(e) => set({ tax_regime: Number(e.target.value) })}>
        <option value={1}>Simples Nacional</option><option value={2}>Simples Nacional, excesso de sublimite</option><option value={3}>Regime Normal</option></select></Field>
      <Field label="Origem padrão da mercadoria"><select value={r.default_origin} disabled={!data.can_edit} onChange={(e) => set({ default_origin: Number(e.target.value) })}>
        <option value={0}>0 · Nacional</option><option value={1}>1 · Importado direto</option><option value={2}>2 · Importado comprado no Brasil</option></select></Field>
      <Field label="Frete"><select value={r.freight_mode} disabled={!data.can_edit} onChange={(e) => set({ freight_mode: Number(e.target.value) })}>
        <option value={0}>Por conta do remetente (PetVila)</option><option value={1}>Por conta do destinatário</option><option value={9}>Sem frete</option></select></Field>
      <Field label="Informações complementares" wide hint="Sai no rodapé da nota. O número do pedido entra sozinho.">
        <textarea rows={2} value={r.additional_info} disabled={!data.can_edit} onChange={(e) => set({ additional_info: e.target.value })} /></Field>
      <label className="adm-check"><input type="checkbox" checked={r.auto_issue} disabled={!data.can_edit} onChange={(e) => set({ auto_issue: e.target.checked })} /> Emitir sozinho quando a expedição for conferida</label>
      <label className="adm-check"><input type="checkbox" checked={r.reviewed_with_accountant} disabled={!data.can_edit} onChange={(e) => set({ reviewed_with_accountant: e.target.checked })} /> Regras conferidas com o contador</label>
    </div>
    {data.can_edit && rules && <Btn variant="primary" busy={busy} onClick={() => run(async () => {
      await adminApi.patch('/integrations/nfe/', { settings: rules }); setRules(null); await reload();
    }, 'Regras da NF-e salvas')}>Salvar regras</Btn>}
  </Card>;
}
