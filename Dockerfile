FROM python:3.12.16-slim-bookworm AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

FROM base AS dependencies
COPY backend/requirements-runtime.txt /tmp/requirements-runtime.txt
RUN python -m venv /opt/airline \
    && /opt/airline/bin/python -m pip install --no-cache-dir --only-binary=:all: \
       -r /tmp/requirements-runtime.txt

FROM base AS runtime
WORKDIR /app
COPY --from=dependencies /opt/airline /opt/airline
ENV PATH="/opt/airline/bin:$PATH"
RUN mkdir -p /app/backend/results && chown 10001:10001 /app/backend/results
COPY backend/src ./backend/src
USER 10001:10001
