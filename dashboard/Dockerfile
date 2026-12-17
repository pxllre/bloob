# dash.bloob.lol: the Vue app built once, then served by the same Hono server that answers /api and /auth
FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
# optional: PostHog project key for the pages' analytics (none = no analytics)
ARG VITE_POSTHOG_KEY=
ENV VITE_POSTHOG_KEY=${VITE_POSTHOG_KEY}
RUN npm run build

FROM node:22-alpine
ENV NODE_ENV=production
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --omit=dev --no-audit --no-fund
COPY server ./server
COPY --from=build /app/web/dist ./web/dist
USER node
EXPOSE 3001
CMD ["node", "server/index.ts"]
