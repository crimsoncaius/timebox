FROM python:3.12-slim-bookworm
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /usr/local/bin/uv
WORKDIR /srv/backend
COPY backend/pyproject.toml backend/uv.lock backend/README.md ./
RUN uv sync --locked --no-install-project --extra hosted --no-cache
COPY backend/alembic.ini ./
COPY backend/alembic/ ./alembic/
COPY backend/app/ ./app/
COPY backend/scripts/account_cutover.py backend/scripts/account_maintenance.py backend/scripts/host_accounts.py ./scripts/
COPY plugins/timebox/*.py /srv/plugins/timebox/
ENV PATH=/srv/backend/.venv/bin:$PATH PYTHONPATH=/srv/backend:/srv/plugins/timebox PYTHONDONTWRITEBYTECODE=1
RUN chmod -R a+rX /srv && useradd --system --create-home timebox
USER timebox
# Q1 inference belongs only in native app bundles.
RUN python -c 'from importlib.util import find_spec; from pathlib import Path; assert find_spec("onnxruntime") is None and not any(Path("/srv").rglob("*.onnx"))'
RUN python -c 'from scripts.host_accounts import create_host; import server; from app.readiness import expected_alembic_head; expected_alembic_head()'
CMD ["sh", "-c", "exec uvicorn scripts.host_accounts:create_host --factory --host 0.0.0.0 --port ${PORT:?} --no-access-log"]
