import { useApi } from './useApi';

/** Canais de contato por departamento. Vêm do /admin (Configurações › E-mails de contato); estes são o padrão. */
export interface Contact { key: string; label: string; description: string; email: string }

export const FALLBACK_CONTACTS: Contact[] = [
  { key: 'atendimento', label: 'Atendimento', description: 'Dúvidas sobre produtos, assinaturas, pedidos, entregas, trocas e cancelamentos.', email: 'atendimento@petvilaclub.com' },
  { key: 'suporte', label: 'Suporte', description: 'Dificuldades de acesso, erros no checkout, problemas na conta e utilização da plataforma.', email: 'suporte@petvilaclub.com' },
  { key: 'financeiro', label: 'Financeiro', description: 'Pagamentos, cobranças, contabilidade, notas fiscais e certificados digitais.', email: 'financeiro@petvilaclub.com' },
  { key: 'comercial', label: 'Comercial', description: 'Vendas, oportunidades B2B e negociações com clientes.', email: 'comercial@petvilaclub.com' },
  { key: 'parcerias', label: 'Parcerias', description: 'Influenciadores, embaixadores, colaborações e parcerias estratégicas.', email: 'parcerias@petvilaclub.com' },
  { key: 'marketing', label: 'Marketing', description: 'Campanhas, publicidade, conteúdo, agências e comunicação de marca.', email: 'marketing@petvilaclub.com' },
  { key: 'contato', label: 'Institucional', description: 'Contatos gerais e assuntos sem departamento definido.', email: 'contato@petvilaclub.com' },
];

export function useContacts() {
  const { data } = useApi<{ contacts: Contact[] }>('/store/contacts/');
  const list = data?.contacts.length ? data.contacts : FALLBACK_CONTACTS;
  const email = (key: string) => list.find((c) => c.key === key)?.email
    || FALLBACK_CONTACTS.find((c) => c.key === key)?.email || 'contato@petvilaclub.com';
  return { list, email };
}

export function MailLink({ to }: { to: string }) {
  return <a href={`mailto:${to}`}>{to}</a>;
}
