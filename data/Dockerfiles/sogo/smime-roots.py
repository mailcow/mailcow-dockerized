#!/usr/bin/env python3
"""Writes the roots of Mozilla's certdata.txt that are trusted for S/MIME but not for TLS
(ca-certificates ships TLS roots only) as OpenSSL trusted certificates for emailProtection.
Usage: smime-roots.py <certdata.txt> <directory>"""
import os
import re
import subprocess
import sys

OCTAL = re.compile(r'\\([0-7]{3})')
OBJECT_START = re.compile(r'CKA_CLASS CK_OBJECT_CLASS (\S+)')
MULTILINE = re.compile(r'(CKA_\w+) MULTILINE_OCTAL')
ATTRIBUTE = re.compile(r'(CKA_\w+) \S+ (.*)')
TRUSTED = 'CKT_NSS_TRUSTED_DELEGATOR'


def read_objects(path):
  objects, obj, key, value = [], None, None, b''
  with open(path, encoding='utf-8') as certdata:
    for line in certdata:
      line = line.rstrip('\n')
      if key:
        if line == 'END':
          obj[key] = value
          key = None
        else:
          value += bytes(int(octet, 8) for octet in OCTAL.findall(line))
      elif match := OBJECT_START.fullmatch(line):
        obj = {'CKA_CLASS': match[1]}
        objects.append(obj)
      elif obj and (match := MULTILINE.fullmatch(line)):
        key, value = match[1], b''
      elif obj and (match := ATTRIBUTE.fullmatch(line)):
        obj[match[1]] = match[2]
  return objects


def main(certdata, directory):
  objects = read_objects(certdata)
  certs = {(o['CKA_ISSUER'], o['CKA_SERIAL_NUMBER']): o for o in objects if o['CKA_CLASS'] == 'CKO_CERTIFICATE'}
  count = 0
  for trust in (o for o in objects if o['CKA_CLASS'] == 'CKO_NSS_TRUST'):
    if trust.get('CKA_TRUST_EMAIL_PROTECTION') != TRUSTED or trust.get('CKA_TRUST_SERVER_AUTH') == TRUSTED:
      continue
    cert = certs.get((trust['CKA_ISSUER'], trust['CKA_SERIAL_NUMBER']))
    if cert is None:
      sys.exit(f'No certificate for trust object {trust["CKA_LABEL"]}')
    if cert.get('CKA_NSS_EMAIL_DISTRUST_AFTER', 'CK_FALSE') != 'CK_FALSE':
      continue
    name = re.sub(r'[^A-Za-z0-9.-]+', '_', cert['CKA_LABEL']).strip('_')
    path = os.path.join(directory, f'SMIME_{name}.pem')
    if os.path.exists(path):
      path = os.path.join(directory, f'SMIME_{name}_{count}.pem')
    subprocess.run(['openssl', 'x509', '-inform', 'DER', '-addtrust', 'emailProtection', '-out', path],
                   input=cert['CKA_VALUE'], check=True)
    count += 1
  if not count:
    sys.exit(f'No S/MIME roots found in {certdata}')
  print(f'Added {count} S/MIME roots to {directory}')


if __name__ == '__main__':
  if len(sys.argv) != 3 or not os.path.isdir(sys.argv[2]):
    sys.exit(f'Usage: {sys.argv[0]} <certdata.txt> <directory>')
  main(sys.argv[1], sys.argv[2])
