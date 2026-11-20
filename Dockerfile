FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 DATA_DIR=/data TZ=Australia/Brisbane
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY static ./static
RUN useradd --uid 1000 --no-create-home homeair && mkdir -p /data && chown homeair /data
USER homeair
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=60s --timeout=5s --start-period=20s CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/static/manifest.webmanifest')"
CMD ["uvicorn", "app.main:app_from_env", "--factory", "--host", "0.0.0.0", "--port", "8000"]
