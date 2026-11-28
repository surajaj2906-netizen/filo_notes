FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 FOLIO_DATA=/data BIND=0.0.0.0 PORT=8040
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --create-home folio && mkdir /data && chown folio:folio /data
COPY . .
USER folio
VOLUME ["/data"]
EXPOSE 8040
CMD ["python","app.py","serve"]

