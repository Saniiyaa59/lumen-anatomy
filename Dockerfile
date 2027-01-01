# The whole app as one container: the backend, the built frontend it serves, and the Node
# it tries animations out with. See docs/deploy.md.

FROM node:22-bookworm-slim AS frontend
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY assets /app/assets
COPY frontend ./
# Empty: the page asks the address it came from.
RUN VITE_API_BASE= npm run build

FROM python:3.13-slim-bookworm
# true adds the microphone and the natural voice (about 2 GB of memory, and 850 MB of models on the volume).
ARG SPEECH=false
WORKDIR /app
COPY --from=frontend /usr/local/bin/node /usr/local/bin/node
COPY backend/requirements.txt backend/requirements-speech.txt backend/
RUN pip install --no-cache-dir -r backend/requirements.txt \
 && if [ "$SPEECH" = "true" ]; then pip install --no-cache-dir -r backend/requirements-speech.txt; fi
# The frontend's source and packages stay: the trial runs the browser's own animation runner (backend/app/trial.py).
COPY --from=frontend /app/frontend frontend
COPY assets assets
COPY backend/app backend/app

# What must outlive a deploy goes in /app/data: mount the volume there.
ENV PYTHONUNBUFFERED=1 \
    SITE_DIR=/app/frontend/dist \
    REQUIRE_PASSWORD=true \
    HF_HOME=/app/data/huggingface
EXPOSE 8000
# One process only: sessions being built live in its memory.
CMD ["sh", "-c", "mkdir -p data && chmod 700 data && exec python -m uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
