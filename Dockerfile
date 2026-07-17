FROM python:3.12-slim

WORKDIR /app

# Системные зависимости для faiss-cpu
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Директории для данных (монтируются как volumes)
RUN mkdir -p data/faiss_index data/uploads logs

CMD ["python", "main.py"]
