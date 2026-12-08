FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY polyglot ./polyglot
ENV POLYGLOT_ROOT=/app PYTHONUNBUFFERED=1
EXPOSE 8090
CMD ["python", "-m", "polyglot.proxy"]
