FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Dependencies first so code changes don't reinstall them.
COPY requirements.txt requirements-dev.txt ./
RUN pip install -r requirements-dev.txt

COPY pyproject.toml ./
COPY sql ./sql
COPY src ./src
COPY tests ./tests
# Run from source rather than pip-installing, so the code finds sql/schema.sql
# at the same relative path as in a local checkout.
ENV PYTHONPATH=/app/src \
    PYTEST_ADDOPTS="-p no:cacheprovider"

# Run as a non-root user.
RUN useradd --create-home quant && mkdir -p /app/data/raw && chown -R quant /app/data
USER quant

CMD ["python", "-m", "quantstream.pipeline"]
