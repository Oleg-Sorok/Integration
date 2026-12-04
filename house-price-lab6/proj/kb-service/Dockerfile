FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    HF_HOME=/models \
    TOKENIZERS_PARALLELISM=false \
    OMP_NUM_THREADS=2

# Install the CPU-only PyTorch wheel, then the pinned embedding/API stack.
RUN pip install --no-cache-dir \
      --index-url https://download.pytorch.org/whl/cpu \
      --extra-index-url https://pypi.org/simple \
      "torch==2.6.0+cpu" \
    && pip install --no-cache-dir --index-url https://pypi.org/simple \
      sentence-transformers==4.1.0 \
      transformers==4.51.3 \
      fastapi==0.115.12 \
      uvicorn==0.34.2 \
      "psycopg[binary]==3.2.9" \
      prometheus-client==0.22.1

COPY main.py corpus.json ./
EXPOSE 8003
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8003"]
