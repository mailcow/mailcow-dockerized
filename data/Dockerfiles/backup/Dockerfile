FROM debian:trixie-slim

RUN apt-get update && apt-get upgrade -y && apt-get install -y --no-install-recommends pigz zstd \
  && rm -rf /var/lib/apt/lists/*
