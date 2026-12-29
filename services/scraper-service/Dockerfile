# La versión de la imagen debe coincidir con la de playwright en pyproject.toml.
FROM mcr.microsoft.com/playwright/python:v1.49.1-noble

ENV HUELLAMAP_HOME=/app PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir . && rm -rf build && mkdir data && chown pwuser data

USER pwuser
EXPOSE 8080
# La sesión y las fuentes autorizadas se montan al ejecutar; nunca van en la imagen.
ENTRYPOINT ["python", "-m", "huellamap_scraper"]
CMD ["collect", "--headless"]
