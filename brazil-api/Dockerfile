FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --create-home --uid 10001 app
COPY --chown=app:app main.py broadcast_adapter.py .
USER app
EXPOSE 6901
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "6901"]
