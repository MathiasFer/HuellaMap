FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 MODEL_DIR=/models
RUN useradd --uid 10001 --no-create-home app
WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir . && rm -rf build src
# The model is part of the image: the service starts without internet and always uses the same one.
RUN python -c "from dedup.adapters.embeddings import LocalEmbedder; LocalEmbedder().embed('prueba')" && chmod -R a+rX /models
ENV HF_HUB_OFFLINE=1
USER app
EXPOSE 8080
# posts | reports | migrate | reindex | forget. The API is: uvicorn dedup.api:app --host 0.0.0.0 --port 8080
ENTRYPOINT ["python", "-m", "dedup"]
CMD ["posts"]
