// Servidor da LP (petvilaclub.com.br) na VPS, atrás do Caddy.
// Faz o que antes ficava no vercel.json: redireciona www e .com para o domínio canônico,
// aplica os cabeçalhos de segurança e de cache, e entrega tudo ao handler do Astro
// (arquivos estáticos e as rotas /api e /crm).
import http from 'node:http';

process.env.ASTRO_NODE_AUTOSTART = 'disabled';
const { handler } = await import('./dist/server/entry.mjs');

const CANONICAL_HOST = new URL(process.env.PUBLIC_SITE_URL || 'https://petvilaclub.com.br').host;
const REDIRECT_HOSTS = new Set(['www.petvilaclub.com.br', 'petvilaclub.com', 'www.petvilaclub.com']);
const PORT = Number(process.env.PORT || 4321);
const HOST = process.env.HOST || '0.0.0.0';

const CSP = [
  "default-src 'self'",
  "script-src 'self' 'unsafe-inline' https://www.googletagmanager.com https://connect.facebook.net",
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data: blob: https://images.unsplash.com https://www.facebook.com https://*.google-analytics.com https://*.googletagmanager.com",
  "font-src 'self'",
  "connect-src 'self' https://*.google-analytics.com https://*.analytics.google.com https://*.googletagmanager.com https://www.facebook.com https://connect.facebook.net",
  "frame-src 'none'",
  "object-src 'none'",
  "base-uri 'self'",
  "form-action 'self'",
  "frame-ancestors 'none'",
  'upgrade-insecure-requests',
].join('; ');

const BASE_HEADERS = {
  'X-Content-Type-Options': 'nosniff',
  'Referrer-Policy': 'strict-origin-when-cross-origin',
  'X-Frame-Options': 'DENY',
  'Permissions-Policy': 'camera=(), microphone=(), geolocation=(), payment=(), usb=()',
  'Content-Security-Policy': CSP,
  'Cross-Origin-Opener-Policy': 'same-origin',
};

function pathHeaders(path) {
  if (path.startsWith('/_astro/')) return { 'Cache-Control': 'public, max-age=31536000, immutable' };
  if (path.startsWith('/crm') || path.startsWith('/api/')) {
    return { 'Cache-Control': 'no-store', 'X-Robots-Tag': 'noindex, nofollow' };
  }
  return {};
}

const server = http.createServer((req, res) => {
  const host = (req.headers['x-forwarded-host'] || req.headers.host || '').toString().split(',')[0].trim().toLowerCase().replace(/:\d+$/, '');
  const url = req.url || '/';
  const path = url.split('?')[0];

  if (REDIRECT_HOSTS.has(host)) {
    res.writeHead(308, { Location: `https://${CANONICAL_HOST}${url}` });
    res.end();
    return;
  }
  if (path === '/healthz') {
    res.writeHead(200, { 'Content-Type': 'text/plain', 'Cache-Control': 'no-store' });
    res.end('ok');
    return;
  }

  for (const [k, v] of Object.entries({ ...BASE_HEADERS, ...pathHeaders(path) })) res.setHeader(k, v);
  // O handler do Astro pode sobrescrever Cache-Control das páginas; para /_astro, /api e /crm vale o nosso.
  const forced = pathHeaders(path);
  if (Object.keys(forced).length) {
    const writeHead = res.writeHead.bind(res);
    res.writeHead = (...args) => {
      for (const [k, v] of Object.entries(forced)) res.setHeader(k, v);
      return writeHead(...args);
    };
  }
  handler(req, res);
});

server.listen(PORT, HOST, () => console.log(`[lp] ouvindo em http://${HOST}:${PORT}`));

for (const sig of ['SIGTERM', 'SIGINT']) {
  process.on(sig, () => {
    server.close(() => process.exit(0));
    setTimeout(() => process.exit(0), 5000).unref();
  });
}
process.on('unhandledRejection', (err) => console.error('[lp] promessa rejeitada sem tratamento', err));
