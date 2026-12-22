FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    UV_NO_CACHE=1 \
    UV_PYTHON_DOWNLOADS=never

RUN useradd -m -u 1000 user
WORKDIR /home/user/app

# Install exactly the versions and hashes recorded in uv.lock
RUN pip install uv==0.11.21
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

# The code stays owned by root: the server can write only to its data folder
COPY src ./src
RUN mkdir data && chown user:user data

# Run container as non-root user
USER user
ENV HOME=/home/user \
    PATH=/home/user/app/.venv/bin:$PATH \
    PYTHONPATH=/home/user/app/src \
    PORT=8765 \
    PORTFOLIOLAB_DB_PATH=/home/user/app/data/portfoliolab.db

EXPOSE 8765

# Without --no-proxy-headers, anyone could pose as another client by sending X-Forwarded-For
CMD ["sh", "-c", "exec uvicorn portfoliolab.api:app --host 0.0.0.0 --port ${PORT:-8765} --no-proxy-headers"]
