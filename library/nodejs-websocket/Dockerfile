FROM node:20-slim

RUN useradd -m -u 1001 appuser

WORKDIR /app
COPY package.json ./
RUN npm install --production
COPY server.js ./

USER appuser

HEALTHCHECK --interval=5s --timeout=3s --retries=3 \
    CMD node -e "require('http').get('http://localhost:8080/health', r => process.exit(r.statusCode === 200 ? 0 : 1))"

CMD ["node", "server.js"]
