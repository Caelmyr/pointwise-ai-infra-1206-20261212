FROM python:3.11-slim

WORKDIR /app
COPY . /app
ENV PYTHONPATH=/app/src
ENV PYTHONUNBUFFERED=1
EXPOSE 24424
CMD ["python3", "-m", "axlewatch", "--db", "/tmp/axlewatch.db", "serve", "--host", "0.0.0.0", "--port", "24424"]
