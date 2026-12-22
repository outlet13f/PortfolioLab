FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Run container as non-root user
RUN useradd -m -u 1000 user
WORKDIR /home/user/app

COPY --chown=user pyproject.toml README.md ./
COPY --chown=user src ./src
RUN pip install . \
    && mkdir -p /home/user/app/data \
    && chown -R user:user /home/user/app

USER user
ENV HOME=/home/user \
    PORT=8765 \
    PORTFOLIOLAB_DB_PATH=/home/user/app/data/portfoliolab.db

EXPOSE 8765

# Without --no-proxy-headers, anyone could pose as another client by sending X-Forwarded-For
CMD ["sh", "-c", "exec uvicorn portfoliolab.api:app --host 0.0.0.0 --port ${PORT:-8765} --no-proxy-headers"]
