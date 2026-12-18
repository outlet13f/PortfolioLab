FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Hugging Face Spaces runs containers as UID 1000
RUN useradd -m -u 1000 user
WORKDIR /home/user/app

COPY --chown=user pyproject.toml README.md ./
COPY --chown=user src ./src
RUN pip install . \
    && mkdir -p /home/user/app/data \
    && chown -R user:user /home/user/app

USER user
ENV HOME=/home/user \
    PORT=7860 \
    PORTFOLIOLAB_DB_PATH=/home/user/app/data/portfoliolab.db

EXPOSE 7860

# If HF persistent storage is enabled (/data), keep saved portfolios & price cache there
CMD ["sh", "-c", "if [ -w /data ]; then export PORTFOLIOLAB_DB_PATH=/data/portfoliolab.db; fi; exec uvicorn portfoliolab.api:app --host 0.0.0.0 --port ${PORT:-7860}"]
