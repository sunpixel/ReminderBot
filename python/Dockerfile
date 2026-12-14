FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Keep the SQLite database outside the image layer and run as an unprivileged user.
RUN groupadd --system schedulebot \
    && useradd --system --gid schedulebot --home-dir /app --shell /usr/sbin/nologin schedulebot \
    && mkdir -p /data \
    && chown schedulebot:schedulebot /data

COPY pyproject.toml requirements.txt ./
RUN python -m pip install -r requirements.txt

COPY src ./src

RUN python -m pip install --no-deps . \
    && chown -R schedulebot:schedulebot /app /data

USER schedulebot

ENV DB_PATH=/data/schedule.sqlite3

CMD ["python", "-m", "schedulebot.main"]
