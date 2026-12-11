FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN useradd -u 10001 -r -M -s /usr/sbin/nologin indexd \
    && mkdir -p /data/indexes \
    && chown -R 10001:10001 /data

COPY indexd.py SPEC.md /opt/indexd/

USER 10001
EXPOSE 9200
CMD ["python3", "/opt/indexd/indexd.py"]
