FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN useradd --uid 10001 --no-create-home app
WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir . && rm -rf build src
USER app
EXPOSE 8080
# The worker. The API is: uvicorn enrichment.api:app --host 0.0.0.0 --port 8080
CMD ["python", "-m", "enrichment"]
