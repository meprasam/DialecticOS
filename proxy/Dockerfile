FROM python:3.12-slim

WORKDIR /srv/dialectic
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080

COPY proxy/requirements-proxy.txt ./requirements-proxy.txt
RUN pip install --no-cache-dir -r requirements-proxy.txt

COPY core ./core
COPY proxy ./proxy

USER 65534:65534
EXPOSE 8080
CMD ["uvicorn", "proxy.app:app", "--host", "0.0.0.0", "--port", "8080"]
