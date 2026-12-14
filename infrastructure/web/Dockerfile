# Built from a release directory by scripts/build-web-image.sh: the tested web bundle plus this configuration.
FROM nginx:1.27.3-alpine@sha256:814a8e88df978ade80e584cc5b333144b9372a8e3c98872d07137dbf3b44d0e4
ENV NGINX_ENVSUBST_FILTER=^API_URL$
RUN rm /etc/nginx/conf.d/default.conf
COPY default.conf.template /etc/nginx/templates/
COPY --chmod=a+rX www /usr/share/nginx/html
EXPOSE 8080
