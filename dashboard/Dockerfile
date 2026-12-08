# The dashboard, built and started by `factory.sh dashboard`. Its server runs the TypeScript sources
# as they are (Node strips the types), and only reads the product (/product) and the factory's runtime
# state (/state), both mounted read-only.
FROM node:26-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run check && npm run build

FROM node:26-alpine
# the product may belong to another uid than the container's user
RUN apk add --no-cache git && git config --system --add safe.directory '*'
WORKDIR /app
COPY package.json ./
COPY src/shared src/shared
COPY src/server src/server
COPY --from=build /app/dist dist
USER node
EXPOSE 8085
CMD ["node", "src/server/main.ts"]
