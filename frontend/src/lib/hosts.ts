/**
 * Loja e painel em endereços separados: store.petvilaclub.com.br e gestao.petvilaclub.com.br.
 * O mesmo frontend atende os dois; aqui ficam as regras que dependem do endereço aberto.
 */
const ADMIN_PREFIX = 'gestao.';
const STORE_PREFIX = 'store.';

export const isAdminHost = (host = window.location.hostname) => host.startsWith(ADMIN_PREFIX);

/** Endereço da loja visto a partir do painel (no subdomínio, aponta para o site da loja). */
export const storeUrl = (host = window.location.hostname) =>
  isAdminHost(host) ? `https://${STORE_PREFIX}${host.slice(ADMIN_PREFIX.length)}/` : '/';

/**
 * Roda antes do React:
 * - no subdomínio do painel, qualquer página que não seja do painel vai para /admin;
 * - no site da loja, apaga sessões antigas do painel guardadas ali antes da separação.
 */
export function applyHostRules(): void {
  const { hostname, pathname } = window.location;
  if (isAdminHost(hostname)) {
    if (!pathname.startsWith('/admin')) window.location.replace('/admin');
    return;
  }
  if (hostname.startsWith(STORE_PREFIX)) {
    try {
      for (const key of Object.keys(localStorage)) if (key.startsWith('pv.admin.')) localStorage.removeItem(key);
    } catch { /* navegador sem armazenamento: nada a limpar */ }
  }
}
