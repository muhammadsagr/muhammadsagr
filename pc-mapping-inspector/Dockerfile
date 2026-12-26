# هدفان: app لخدمتي web وworker، وproxy لـ nginx ومعه الملفات الثابتة نفسها.
FROM python:3.12-slim AS app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UPLOAD_ROOT=/data/uploads
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin pcmi \
    && install -d -o pcmi -g pcmi -m 700 /data/uploads
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
# قيم للبناء فقط، لا تبقى في الصورة
RUN SECRET_KEY=build POSTGRES_PASSWORD=build python manage.py collectstatic --noinput
USER pcmi
EXPOSE 8000
CMD ["gunicorn", "--config", "deploy/gunicorn.conf.py", "config.wsgi"]

FROM nginx:1.28-alpine AS proxy
COPY deploy/nginx.conf /etc/nginx/nginx.conf
COPY deploy/proxy_headers /etc/nginx/proxy_headers
COPY deploy/site.conf.template /etc/nginx/templates/site.conf.template
COPY --chmod=755 deploy/site.envsh /docker-entrypoint.d/10-site.envsh
COPY --from=app /app/staticfiles /srv/static
RUN rm /etc/nginx/conf.d/default.conf && chown nginx /etc/nginx/conf.d /var/cache/nginx
USER nginx
EXPOSE 8080 8443
