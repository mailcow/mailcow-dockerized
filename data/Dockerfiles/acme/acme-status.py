#!/usr/bin/env python3
# Certificates of the acme container for `mailcow-pm status`
import calendar
import glob
import hashlib
import json
import os
import re
import ssl
import subprocess
import time

ACME_BASE = '/var/lib/acme'
LE_DIRECTORY = 'https://acme-v02.api.letsencrypt.org/directory'
LE_STAGING_DIRECTORY = 'https://acme-staging-v02.api.letsencrypt.org/directory'
PEM = re.compile(r'-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----', re.S)
KEY = re.compile(r'^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=')
# algorithm of the public key in the DER form: rsaEncryption and id-ecPublicKey with their tag and length
RSA_KEY = bytes.fromhex('06092a864886f70d010101')
EC_KEY = bytes.fromhex('06072a8648ce3d0201')
NAMES = {'countryName': 'C', 'stateOrProvinceName': 'ST', 'localityName': 'L', 'organizationName': 'O',
         'organizationalUnitName': 'OU', 'commonName': 'CN'}


def timestamp(value):
  return calendar.timegm(time.strptime(value.strip(), '%b %d %H:%M:%S %Y %Z'))


def details(pem):
  """Type, validity and names of a certificate in PEM form"""
  try:
    text = subprocess.run(['openssl', 'x509', '-noout', '-startdate', '-enddate', '-issuer', '-subject', '-text'],
                          input=pem, capture_output=True, text=True, timeout=10, check=True).stdout
  except (OSError, subprocess.SubprocessError):
    return None
  result = {'type': 'ECDSA' if 'id-ecPublicKey' in text else 'RSA'}
  for line in text.splitlines():
    for field in ('notBefore', 'notAfter', 'issuer', 'subject'):
      if line.startswith(field + '='):
        value = line[len(field) + 1:].strip()
        result[field] = timestamp(value) if field.startswith('not') else value
  return result


def file_details(path):
  """Type, validity and issuer of the first certificate of a file; without a process per file, as SNI setups have
  hundreds of certificates. openssl is the fallback."""
  try:
    with open(path) as f:
      pem = PEM.search(f.read())
    der = ssl.PEM_cert_to_DER_cert(pem.group(0))
    key = 'ECDSA' if EC_KEY in der else 'RSA' if RSA_KEY in der else None
    decoded = ssl._ssl._test_decode_cert(path)
    if key is None:
      raise ValueError('unknown key type')
    return {'type': key, 'notBefore': int(ssl.cert_time_to_seconds(decoded['notBefore'])),
            'notAfter': int(ssl.cert_time_to_seconds(decoded['notAfter'])),
            'issuer': ', '.join(f'{NAMES.get(name, name)}={value}' for rdn in decoded['issuer'] for name, value in rdn)}
  except Exception:
    text = read(path)
    return details(text) if text else None


def read(path):
  try:
    with open(path) as f:
      return f.read()
  except (OSError, UnicodeDecodeError):
    return None


def renew_at(info):
  """When the acme container renews the certificate: a third of its lifetime before the end, at most 30 days"""
  if not info.get('notBefore') or not info.get('notAfter'):
    return None
  return info['notAfter'] - min((info['notAfter'] - info['notBefore']) // 3, 2592000)


def acme_server():
  if re.match(r'^([yY][eE][sS]|[yY])+$', os.environ.get('LE_STAGING', '')):
    return LE_STAGING_DIRECTORY
  return os.environ.get('DIRECTORY_URL') or LE_DIRECTORY


def keys(text):
  """Names of KEY=value lines, without the values"""
  names = []
  for line in (text or '').splitlines():
    match = KEY.match(line)
    if match and not line.lstrip().startswith('#') and match.group(1) not in names:
      names.append(match.group(1))
  return names


def certificates():
  server = read(os.path.join(ACME_BASE, 'cert.pem'))
  result = []
  for folder in sorted(glob.glob(os.path.join(ACME_BASE, '*/'))):
    domains = read(os.path.join(folder, 'domains'))
    cert = read(os.path.join(folder, 'cert.pem'))
    if domains is None or cert is None:
      continue
    entry = {'name': os.path.basename(folder.rstrip('/')), 'domains': domains.split(), 'server': cert == server, 'certificates': []}
    info = file_details(os.path.join(folder, 'cert.pem'))
    if info is not None:
      recorded = read(os.path.join(folder, 'acme-server'))
      entry['certificates'].append({'type': info['type'], 'not_after': info.get('notAfter'), 'issuer': info.get('issuer'),
                                    'renew_at': renew_at(info), 'acme_server': recorded.strip() if recorded else None})
    result.append(entry)
  return result


def public_key(path):
  """Public key of a private key in DER form"""
  try:
    return subprocess.run(['openssl', 'pkey', '-in', path, '-pubout', '-outform', 'DER'], capture_output=True, timeout=10,
                          check=True).stdout
  except (OSError, subprocess.SubprocessError):
    return None


def key_type():
  """Key type of the certificates, as acme_key_type in functions.sh"""
  configured = os.environ.get('ACME_KEY_TYPE', '').lower()
  if configured in ('rsa', 'ecdsa', 'ec'):
    return 'rsa' if configured == 'rsa' else 'ecdsa'
  server = read(os.path.join(ACME_BASE, 'cert.pem'))
  if server and server != read('/var/lib/ssl-example/cert.pem'):
    info = file_details(os.path.join(ACME_BASE, 'cert.pem'))
    return 'ecdsa' if info and info['type'] == 'ECDSA' else 'rsa'
  return 'ecdsa' if re.match(r'^([yY][eE][sS]|[yY])+$', os.environ.get('ACME_DNS_CHALLENGE', '')) else 'rsa'


def tlsa():
  """TLSA records of the hostname and those of both keys of the server certificate (3 1 1), as prepare_cert_keys picks
  them: the key of the folder, the current key for its type, otherwise the shared key"""
  host = os.environ.get('MAILCOW_HOSTNAME', '')
  server = read(os.path.join(ACME_BASE, 'cert.pem'))
  folder = next((f for f in glob.glob(os.path.join(ACME_BASE, '*/')) if os.path.isfile(os.path.join(f, 'domains'))
                 and server is not None and read(os.path.join(f, 'cert.pem')) == server), None)
  keys = {}
  current = public_key(os.path.join(folder, 'key.pem')) if folder else None
  for name, shared in (('rsa', 'key.pem'), ('ecdsa', 'ecdsa-key.pem')):
    der = public_key(os.path.join(folder, name + '-key.pem')) if folder else None
    if der is None and current is not None and (EC_KEY in current) == (name == 'ecdsa'):
      der = current
    if der is None:
      der = public_key(os.path.join(ACME_BASE, 'acme', shared))
    if der:
      keys[name] = '3 1 1 ' + hashlib.sha256(der).hexdigest()
  records = []
  if host:
    try:
      answer = subprocess.run(['dig', '+short', '+time=2', '+tries=1', 'TLSA', '_25._tcp.' + host], capture_output=True,
                              text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
      answer = ''
    for line in answer.splitlines():
      parts = line.split()
      if len(parts) >= 4 and all(part.isdigit() for part in parts[:3]):
        records.append(' '.join(parts[:3]) + ' ' + ''.join(parts[3:]).lower())
  return {'host': host, 'records': records, 'keys': keys}


def ca_certificates():
  """The CA certificate of an own ACME service, from the mailcow UI or /etc/acme/ca.pem"""
  text, source = os.environ.get('ACME_CA_CERT', ''), 'ui'
  if not text.strip():
    text, source = read('/etc/acme/ca.pem') or '', 'file'
  result = []
  for pem in PEM.findall(text):
    info = details(pem + '\n')
    if info is not None:
      result.append({'subject': info.get('subject'), 'not_after': info.get('notAfter'), 'source': source})
  return result


def main():
  print(json.dumps({
    'certificates': certificates(),
    'mailcow_hostname': os.environ.get('MAILCOW_HOSTNAME', ''),
    'skip_lets_encrypt': os.environ.get('SKIP_LETS_ENCRYPT', 'n'),
    'acme_server': acme_server(),
    'key_type': key_type(),
    'tlsa': tlsa(),
    'ca_certificates': ca_certificates(),
    'dns_credentials': {'file': keys(read('/etc/acme/dns-01.conf')), 'ui': keys(os.environ.get('ACME_DNS_CREDENTIALS'))},
  }))


main()
