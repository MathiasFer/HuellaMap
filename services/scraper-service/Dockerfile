# La versión de la imagen debe coincidir con la de playwright en pyproject.toml.
FROM mcr.microsoft.com/playwright/python:v1.49.1-noble

ENV HUELLAMAP_HOME=/app PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml groups.json ./
COPY src ./src
RUN pip install --no-cache-dir . && mkdir data && chown pwuser data

USER pwuser
ENTRYPOINT ["python", "-m", "huellamap_scraper", "--headless"]
