# 화면: React 빌드 → nginx 정적 제공 + /api 역방향 프록시(SSE)
FROM node:22-alpine AS build
WORKDIR /src
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM nginx:1.27-alpine
# /etc/nginx/templates/*.template 은 컨테이너 시작 시 환경 변수(BASIC_AUTH)를 넣어 conf.d로 생성된다.
COPY nginx.conf /etc/nginx/templates/default.conf.template
COPY --from=build /src/dist /usr/share/nginx/html
EXPOSE 80
