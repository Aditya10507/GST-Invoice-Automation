FROM python:3.11-slim

WORKDIR /app

# Install system dependencies required by PyMuPDF and LiteParse
RUN apt-get update && apt-get install -y \
    libgl1 \
    libglib2.0-0 \
    libgomp1 \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements and install Python packages with a longer timeout
COPY requirements.txt .
RUN pip install --no-cache-dir --default-timeout=1000 -r requirements.txt

# Copy the entire project into the container
COPY . .

# Persistent data lives in /app/data (mounted by docker-compose).
RUN mkdir -p /app/data

# Set working directory to Backend so 'main:app' works
WORKDIR /app/Backend

EXPOSE 8000

# Run the application
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]