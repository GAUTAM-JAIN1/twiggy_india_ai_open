FROM python:3.11-slim

WORKDIR /srv/twiggy

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    APP_ENV=production \
    AUTO_INIT_DB=true \
    AUTO_SEED_IF_EMPTY=true \
    PORT=8000

COPY backend/requirements.txt backend/requirements.txt
RUN python -m pip install --no-cache-dir --upgrade pip && \
    python -m pip install --no-cache-dir -r backend/requirements.txt

COPY backend backend
COPY data/official data/official

# Bake fresh CPU-only ML artifacts (.joblib + metrics.json) into the image.
RUN python backend/ml/train_models.py && \
    chmod -R a+rX backend/ml/artifacts backend/ml/metrics.json

USER 10001:10001

EXPOSE 8000
CMD ["sh", "-c", "exec python -m uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]
