FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATA_DIR=/data

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN SECRET_KEY=build python manage.py collectstatic --noinput \
    && useradd --system --uid 1000 zenode \
    && mkdir -p /data \
    && chown zenode /data

USER zenode
VOLUME /data
EXPOSE 8000

CMD ["sh", "-c", "python manage.py migrate --noinput && gunicorn zenode.wsgi --bind 0.0.0.0:8000 --workers 2"]
