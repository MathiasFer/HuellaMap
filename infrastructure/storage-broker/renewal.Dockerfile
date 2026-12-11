FROM python@sha256:f78d4aeebc7903c6a445e7480e2d765dc0f67e6d235564e66f1f556172e60612
WORKDIR /opt/renewal
RUN pip install --no-cache-dir cryptography==46.0.3
COPY client_certificate.py renew_task_identity.py ./
USER 10001:10001
ENTRYPOINT ["python", "/opt/renewal/renew_task_identity.py", "--watch"]
