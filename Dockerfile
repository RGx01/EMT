# The base image is named here, as Home Assistant now asks (build.yaml is deprecated, 14 Dec 2026). Alpine 3.22,
# whose python3 is 3.12, the version CI tests; a bump here is a Python bump (requirements.txt, tests.yml).
# A plain FROM, not ARG BUILD_FROM: a Supervisor that still passes BUILD_FROM would pass its own default.
FROM ghcr.io/home-assistant/base:3.22
LABEL org.opencontainers.image.source="https://github.com/RGx01/EMT"
 
# System Python
RUN apk add --no-cache python3 py3-pip
 
# Python deps first — this layer is cached unless requirements.txt changes,
# so day-to-day source edits no longer reinstall aiohttp/flask/waitress.
COPY requirements.txt /tmp/requirements.txt
RUN pip3 install --no-cache-dir --break-system-packages -r /tmp/requirements.txt
 
# App source
WORKDIR /app
COPY . /app/
RUN sed -i 's/\r//' /app/run.sh && chmod +x /app/run.sh
 
CMD ["/app/run.sh"]
 