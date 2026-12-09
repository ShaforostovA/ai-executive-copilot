FROM python:3.13-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

COPY backend/pyproject.toml /app/backend/pyproject.toml
COPY backend/requirements.lock /app/backend/requirements.lock
COPY backend/src /app/backend/src
COPY backend/alembic.ini /app/backend/alembic.ini
COPY backend/alembic /app/backend/alembic
COPY backend/scripts /app/backend/scripts
COPY backend/certs /tmp/copilot-certs
RUN python -m pip install --no-cache-dir /app/backend -c /app/backend/requirements.lock
RUN python -c "from pathlib import Path; import certifi; root = Path('/tmp/copilot-certs/russian_trusted_root_ca_pem.crt').read_bytes(); sub = Path('/tmp/copilot-certs/russian_trusted_sub_ca_pem.crt').read_bytes(); Path('/etc/ssl/certs/copilot-gigachat-ca.pem').write_bytes(Path(certifi.where()).read_bytes() + b'\n' + root + b'\n' + sub + b'\n')" && rm -rf /tmp/copilot-certs
ENV COPILOT_GIGACHAT_CA_BUNDLE=/etc/ssl/certs/copilot-gigachat-ca.pem

RUN useradd --create-home --uid 10001 appuser
USER appuser
EXPOSE 8000
CMD ["uvicorn", "copilot_api.main:app", "--host", "0.0.0.0", "--port", "8000"]
