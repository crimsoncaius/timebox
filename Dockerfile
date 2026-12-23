FROM python:3.12-slim-bookworm AS base
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /usr/local/bin/uv
WORKDIR /srv/backend
FROM base AS quick-owner
COPY backend/quick_owner/head.onnx backend/quick_owner/LICENSE ./quick_owner/
COPY backend/scripts/build_quick_owner.py ./scripts/
RUN uv run --no-project --with onnx==1.24.0 python scripts/build_quick_owner.py

FROM base
COPY backend/pyproject.toml backend/uv.lock backend/README.md ./
RUN uv sync --locked --no-install-project --extra hosted --no-cache
COPY backend/alembic.ini ./
COPY backend/alembic/ ./alembic/
COPY --from=quick-owner /srv/backend/quick_owner/ ./quick_owner/
COPY backend/app/ ./app/
COPY backend/scripts/account_cutover.py backend/scripts/account_maintenance.py backend/scripts/host_accounts.py ./scripts/
COPY plugins/timebox/*.py /srv/plugins/timebox/
ENV PATH=/srv/backend/.venv/bin:$PATH PYTHONPATH=/srv/backend:/srv/plugins/timebox PYTHONDONTWRITEBYTECODE=1
RUN chmod -R a+rX /srv && useradd --system --create-home timebox
USER timebox
RUN python -c 'from scripts.host_accounts import create_host; import server; from app.readiness import expected_alembic_head; expected_alembic_head(); from app.ai.quick_owner import load; assert load() is not None'
CMD ["sh", "-c", "exec uvicorn scripts.host_accounts:create_host --factory --host 0.0.0.0 --port ${PORT:?} --no-access-log"]
