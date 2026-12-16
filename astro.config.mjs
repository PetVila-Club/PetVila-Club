// @ts-check
import { defineConfig } from 'astro/config';
import node from '@astrojs/node';

// Domínio canônico. Pode ser sobrescrito em preview com PUBLIC_SITE_URL.
const site = process.env.PUBLIC_SITE_URL || 'https://petvilaclub.com.br';

export default defineConfig({
  site,
  // Página estática; só as rotas de /api e /crm rodam sob demanda (prerender = false).
  output: 'static',
  // Servidor Node próprio (deploy/lp/server.mjs), atrás do Caddy da VPS.
  adapter: node({ mode: 'standalone' }),
  // O Caddy termina o HTTPS: confiar no X-Forwarded-Proto/Host só para o domínio da LP,
  // senão a checagem de origem dos formulários do CRM recusa o POST (https x http).
  security: {
    allowedDomains: [{ hostname: new URL(site).hostname, protocol: 'https' }],
  },
  trailingSlash: 'never',
  build: { inlineStylesheets: 'auto' },
  prefetch: false,
  devToolbar: { enabled: false },
});
