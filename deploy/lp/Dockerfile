# LP (Astro + adapter Node). Build a partir da raiz do repositório:
#   docker build -f deploy/lp/Dockerfile .
# Imagem base pelo espelho oficial da AWS (o Docker Hub limita pulls anônimos de IPs compartilhados).
# As variáveis PUBLIC_* entram no build (vão para o HTML); as privadas só no container em execução.
FROM public.ecr.aws/docker/library/node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY astro.config.mjs tsconfig.json ./
COPY public ./public
COPY src ./src
ARG PUBLIC_SITE_URL=https://petvilaclub.com.br
ARG PUBLIC_APP_ENV=production
ARG PUBLIC_GA4_ID=
ARG PUBLIC_META_PIXEL_ID=
ENV PUBLIC_SITE_URL=$PUBLIC_SITE_URL PUBLIC_APP_ENV=$PUBLIC_APP_ENV \
    PUBLIC_GA4_ID=$PUBLIC_GA4_ID PUBLIC_META_PIXEL_ID=$PUBLIC_META_PIXEL_ID PUBLIC_DEMO_MODE=false
RUN npm run build && npm prune --omit=dev --no-audit --no-fund

FROM public.ecr.aws/docker/library/node:22-alpine
WORKDIR /app
ENV NODE_ENV=production HOST=0.0.0.0 PORT=4321
COPY --from=build --chown=node:node /app/node_modules ./node_modules
COPY --from=build --chown=node:node /app/dist ./dist
COPY --chown=node:node package.json ./
COPY --chown=node:node deploy/lp/server.mjs ./server.mjs
USER node
EXPOSE 4321
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD wget -qO- http://127.0.0.1:4321/healthz > /dev/null || exit 1
CMD ["node", "server.mjs"]
