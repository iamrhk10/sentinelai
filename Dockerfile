# A Dockerfile is a recipe for building an "image": a snapshot of the app plus
# everything it needs to run. Anyone with Docker can run it the same way.

# Start from a small official Python image. "slim" leaves out extra tools we
# don't need, which keeps the image smaller.
FROM python:3.12-slim

# PYTHONDONTWRITEBYTECODE: don't litter the image with .pyc files.
# PYTHONUNBUFFERED: send logs straight to the terminal instead of buffering.
# SENTINEL_DB: where the app stores its SQLite file (see app/main.py). We point
# it at /data so we can keep it outside the app code, in a volume.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SENTINEL_DB=/data/sentinelai.db

WORKDIR /app

# Copy ONLY the requirements first, then install. Docker caches each step, so
# as long as requirements.txt is unchanged, editing your code later does not
# re-download every package. This is the single biggest build-speed habit.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Now copy the application code (tests, .venv and the like are excluded by
# .dockerignore).
COPY app ./app

# Run as a normal user, not root. If someone ever breaks into the app, they
# land with far fewer powers. /data is where the database will live.
RUN useradd --create-home --uid 10001 appuser \
    && mkdir /data \
    && chown appuser /data
USER appuser

# Mount a volume here to keep incidents when the container is replaced.
VOLUME /data

# Documentation for humans: the app listens on port 8000 inside the container.
EXPOSE 8000

# Every 30 seconds Docker calls /health. If it fails 3 times in a row the
# container is marked "unhealthy". Python's standard library does the request,
# so we don't have to install curl just for this.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3).status == 200 else 1)"

# 0.0.0.0 means "accept connections from outside the container". With the
# default 127.0.0.1 the port mapping would not work. No --reload here:
# that flag is for development only.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
