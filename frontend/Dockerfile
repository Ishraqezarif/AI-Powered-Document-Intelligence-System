FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json* ./
RUN npm ci || npm install
COPY . .
ARG BACKEND_URL=http://backend:8000
ENV BACKEND_URL=$BACKEND_URL
RUN npm run build
FROM node:22-alpine
WORKDIR /app
ENV NODE_ENV=production PORT=3000 HOSTNAME=0.0.0.0
COPY --from=build /app/.next/standalone ./
COPY --from=build /app/.next/static ./.next/static
COPY edge.mjs ./edge.mjs
EXPOSE 3000
# Next.js listens only on localhost:3001; edge.mjs on :3000 sets X-Forwarded-For to the real client address.
CMD ["sh","-c","PORT=3001 HOSTNAME=127.0.0.1 node server.js & exec node edge.mjs"]
