FROM python:3.11-slim AS core
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY experiments.py app.py routing.py hardening.py improvements.py ledger.py semantic.py stream_guard.py dashboard.html ./
RUN useradd --create-home tomato && mkdir /data && chown tomato /data
ENV DB_PATH=/data/tomato.db
USER tomato
EXPOSE 8000
CMD ["sh","-c","exec uvicorn app:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]

# Optional separate image target. Default runtime below stays lightweight.
FROM core AS neural
USER root
COPY requirements-semantic.txt .
RUN pip install --no-cache-dir -r requirements-semantic.txt
RUN python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('sentence-transformers/all-MiniLM-L6-v2', trust_remote_code=False).save('/app/encoder')"
ENV SEMANTIC_MODEL=/app/encoder
USER tomato
FROM core AS standard
