FROM alpine:3.24

LABEL maintainer = "The Infrastructure Company GmbH <info@servercow.de>"

ARG PIP_BREAK_SYSTEM_PACKAGES=1
# the release data/conf/acme/dns-apis.json was reviewed against ("reviewed")
ARG ACME_SH_VERSION=3.1.7

RUN apk upgrade --no-cache \
  && apk add --update --no-cache \
  bash \
  curl \
  openssl \
  bind-tools \
  jq \
  mariadb-client \
  redis \
  tzdata \
  python3 \
  py3-pip \
  acme-tiny \
  git \
  socat \
  && git clone --depth 1 --branch "${ACME_SH_VERSION}" https://github.com/acmesh-official/acme.sh.git /opt/acme.sh \
  && chmod +x /opt/acme.sh/acme.sh \
  && mkdir -p /var/lib/acme/acme-sh

ENV ACME_SH_BIN=/opt/acme.sh/acme.sh \
    ACME_SH_HOME=/opt/acme.sh \
    ACME_SH_CONFIG_HOME=/var/lib/acme/acme-sh \
    CURL_HOME=/etc/curl

COPY --from=pm requirements.txt /opt/mailcow-pm/requirements.txt
RUN pip3 install --no-cache-dir -r /opt/mailcow-pm/requirements.txt

COPY acme.sh /srv/acme.sh
COPY functions.sh /srv/functions.sh
COPY obtain-certificate.sh /srv/obtain-certificate.sh
COPY obtain-certificate-dns.sh /srv/obtain-certificate-dns.sh
COPY load-dns-config.sh /srv/load-dns-config.sh
COPY reload-configurations.sh /srv/reload-configurations.sh
COPY expand6.sh /srv/expand6.sh
COPY acme-status.py /srv/acme-status.py
COPY curlrc /etc/curl/.curlrc
COPY mailcow-pm.json /etc/mailcow-pm/manifest.json
COPY --from=pm mailcow-pm /opt/mailcow-pm/mailcow-pm
COPY --from=pm mailcow_pm /opt/mailcow-pm/mailcow_pm

RUN chmod +x /srv/*.sh /srv/*.py /opt/mailcow-pm/mailcow-pm \
  && ln -s /opt/mailcow-pm/mailcow-pm /usr/local/bin/mailcow-pm

CMD ["mailcow-pm", "start"]
