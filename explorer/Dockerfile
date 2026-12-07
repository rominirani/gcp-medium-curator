FROM python:3.12-slim

RUN useradd --create-home --uid 10001 appuser
WORKDIR /app

COPY server.py .
COPY static/ ./static/

RUN chown -R appuser:appuser /app
USER appuser

ENV HOST=0.0.0.0
ENV PORT=8080
ENV PYTHONUNBUFFERED=1

EXPOSE 8080
CMD ["python3", "server.py"]
