# The whole application in one image: the API, and the interface that it serves at the same address.
# Railway finds this file by itself. The interface at Hostinger is built separately (DEPLOYMENT.md).

FROM node:24-slim AS interface
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
# Fonts with the same letter widths as Arial, Times New Roman, Courier New, Calibri and Cambria, for text that is written anew.
RUN apt-get update \
 && apt-get install -y --no-install-recommends fonts-liberation fonts-crosextra-carlito fonts-crosextra-caladea \
 && rm -rf /var/lib/apt/lists/*
# FORWARDED_ALLOW_IPS: only the proxy of the server can reach this port; it says whether a request came over https.
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 FORWARDED_ALLOW_IPS=*
WORKDIR /srv
COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/language_model ./language_model
COPY backend/engine ./engine
COPY backend/app ./app
COPY --from=interface /build/backend/web ./web
# One process only: the locks around training and counting work inside one process.
# Runs as root, because Railway mounts volumes for root.
CMD ["sh", "-c", "exec uvicorn app.server:app --host 0.0.0.0 --port ${PORT:-8100} --timeout-graceful-shutdown 30"]
