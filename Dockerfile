FROM python:3.10-slim

WORKDIR /app

COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/ ./backend/
COPY frontend/ ./frontend/
COPY data/ ./data/

WORKDIR /app/backend

EXPOSE 8080

CMD ["python", "-c", "import os,uvicorn; port=int(os.getenv('PORT','8080')); uvicorn.run('main:app', host='0.0.0.0', port=port)"]
