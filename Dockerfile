FROM python:3.12-slim

RUN apt-get update \
  && apt-get install -y --no-install-recommends ca-certificates curl unzip \
  && curl -fsSL https://rclone.org/install.sh | bash \
  && rclone version \
  && apt-get clean \
  && rm -rf /var/lib/apt/lists/*

WORKDIR /app

RUN pip install --no-cache-dir fastapi==0.115.6 uvicorn[standard]==0.32.1 jinja2==3.1.4 \
    sqlalchemy==2.0.36 psycopg2-binary==2.9.10 pandas==2.2.3 openpyxl==3.1.5 plotly==5.24.1 \
    requests==2.32.3 python-dotenv==1.0.1

COPY . /app

# Compat: versões antigas do update script referenciam /workspace
RUN ln -s /app /workspace || true

EXPOSE 8092

CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${APP_INTERNAL_PORT:-8092}"]
