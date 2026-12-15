
FROM python:3.13.15-slim-bookworm

WORKDIR /app

# Install Tesseract OCR and required language packs
RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr \
    tesseract-ocr-eng \
    tesseract-ocr-hin \
    tesseract-ocr-por \
    tesseract-ocr-jpn \
    tesseract-ocr-fra \
    tesseract-ocr-deu \
    tesseract-ocr-spa \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy backend application
COPY . .

# Configure OCR
ENV TESSERACT_CMD=/usr/bin/tesseract
ENV TESSERACT_LANG=eng+hin+por+jpn+fra+deu+spa
ENV OCR_MIN_CONFIDENCE=35
ENV OCR_DPI=200
ENV MAX_OCR_PDF_PAGES=100

# Start FastAPI
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-10000}"]

