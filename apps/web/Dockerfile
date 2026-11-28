FROM node:22-alpine

WORKDIR /workspace
COPY package.json package-lock.json ./
COPY apps/web/package.json apps/web/package.json
COPY packages/shared/package.json packages/shared/package.json
RUN npm ci
COPY apps/web apps/web
COPY packages/shared packages/shared

EXPOSE 5173
CMD ["npm", "run", "dev", "--workspace", "@alita/web", "--", "--host", "0.0.0.0"]
