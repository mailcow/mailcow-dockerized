FROM python:3.13-alpine

LABEL maintainer="The Infrastructure Company GmbH <info@servercow.de>"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt /app/
RUN apk upgrade --no-cache \
  && apk add --no-cache tzdata \
  && pip install --upgrade pip \
  && pip install -r /app/requirements.txt \
  && addgroup -S mcp && adduser -S -G mcp -H -s /sbin/nologin mcp

COPY mailcow_mcp /app/mailcow_mcp

USER mcp

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import os,sys,urllib.request; sys.exit(0) if os.getenv('SKIP_MCP','').strip().lower() not in ('n','no') else urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4)"

CMD ["python", "-m", "mailcow_mcp"]
