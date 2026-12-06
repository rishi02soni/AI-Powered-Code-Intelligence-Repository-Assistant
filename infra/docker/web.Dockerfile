FROM node:22-alpine AS build
WORKDIR /app
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
ARG VITE_DEMO_ENABLED=false
ENV VITE_DEMO_ENABLED=$VITE_DEMO_ENABLED
RUN npm run build

FROM nginxinc/nginx-unprivileged:alpine
COPY --chmod=644 infra/docker/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build --chmod=u=rwX,go=rX /app/dist /usr/share/nginx/html
EXPOSE 8080
