FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY notifications_app ./notifications_app
CMD ["sh", "-c", "python -m notifications_app.migrate && exec uvicorn notifications_app.main:app --host 0.0.0.0 --port 8005 --no-access-log"]
