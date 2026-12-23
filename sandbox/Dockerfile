FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
RUN pip install --disable-pip-version-check --no-cache-dir --only-binary=:all: \
    numpy==2.5.5 rank-bm25==0.2.2 PyYAML==6.0.5 filelock==4.7.0 backoff==2.2.1 \
    pydantic==2.14.4 onnxruntime==1.32.0 tokenizers==0.23.3
COPY retrieval/ /app/retrieval/
USER 65532:65532
ENTRYPOINT ["python","-m","retrieval","--config","/app/input.yaml"]
