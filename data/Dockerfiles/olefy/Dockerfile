FROM alpine:3.24

LABEL maintainer = "The Infrastructure Company GmbH <info@servercow.de>"

ARG PIP_BREAK_SYSTEM_PACKAGES=1
# renovate: datasource=pypi depName=oletools
ARG OLETOOLS_VERSION=0.60.2
WORKDIR /app

#RUN addgroup -S olefy && adduser -S olefy -G olefy \
RUN apk upgrade --no-cache \
  && apk add --virtual .build-deps gcc musl-dev python3-dev libffi-dev openssl-dev cargo \
  && apk add --update --no-cache python3 py3-pip openssl tzdata libmagic \
  && pip3 install --upgrade pip \
  && pip3 install --upgrade python-magic \
  && pip3 install --upgrade oletools==${OLETOOLS_VERSION} \
  && apk del .build-deps
#  && sed -i 's/template_injection_detected = True/template_injection_detected = False/g' /usr/lib/python3.9/site-packages/oletools/olevba.py

ADD olefy.py /app/

RUN chown -R nobody:nobody /app /tmp

USER nobody

CMD ["python3", "-u", "/app/olefy.py"]
