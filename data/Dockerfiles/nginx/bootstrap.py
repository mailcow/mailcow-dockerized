import filecmp
import os
import re
import socket
import subprocess
import time
from jinja2 import Environment, FileSystemLoader

def includes_conf(env, template_vars):
  server_name = "server_name.active"
  listen_plain = "listen_plain.active"
  listen_ssl = "listen_ssl.active"

  server_name_config = f"server_name {template_vars['MAILCOW_HOSTNAME']} autodiscover.* autoconfig.* {' '.join(template_vars['ADDITIONAL_SERVER_NAMES'])};"
  listen_plain_config = f"listen {template_vars['HTTP_PORT']};"
  listen_ssl_config = f"listen {template_vars['HTTPS_PORT']};"
  if template_vars['ENABLE_IPV6']:
    listen_plain_config += f"\nlisten [::]:{template_vars['HTTP_PORT']};"
    listen_ssl_config += f"\nlisten [::]:{template_vars['HTTPS_PORT']} ssl;"
  listen_ssl_config += "\nhttp2 on;"

  with open(f"/etc/nginx/conf.d/{server_name}", "w") as f:
    f.write(server_name_config)

  with open(f"/etc/nginx/conf.d/{listen_plain}", "w") as f:
    f.write(listen_plain_config)

  with open(f"/etc/nginx/conf.d/{listen_ssl}", "w") as f:
    f.write(listen_ssl_config)

def sites_default_conf(env, template_vars):
  config_name = "sites-default.conf"
  template = env.get_template(f"{config_name}.j2")
  config = template.render(template_vars)

  with open(f"/etc/nginx/includes/{config_name}", "w") as f:
    f.write(config)

def nginx_conf(env, template_vars):
  config_name = "nginx.conf"
  template = env.get_template(f"{config_name}.j2")
  config = template.render(template_vars)

  with open(f"/etc/nginx/{config_name}", "w") as f:
    f.write(config)

def acme_cert_dir(ssl_dir):
  # the server certificate is a copy from a certificate folder of the ACME client; with an own certificate of the admin
  # the folders are left out (SNI), the ACME client does not renew them anymore
  for d in os.listdir(ssl_dir):
    folder = os.path.join(ssl_dir, d)
    try:
      if os.path.isfile(os.path.join(folder, 'domains')) and \
         filecmp.cmp(os.path.join(folder, 'cert.pem'), os.path.join(ssl_dir, 'cert.pem'), shallow=False):
        return folder
    except OSError:
      continue
  return None

def mcp_network_address():
  # The address of this container on mcp-network, by its alias there (docker-compose.yml). Never without it: the public
  # ports would be open to mcp-mailcow
  while True:
    try:
      return socket.gethostbyname("nginx-mcp")
    except OSError as e:
      print(f"Waiting for the address on mcp-network... ({e})", flush=True)
      time.sleep(1)

def prepare_template_vars():
  ipv4_network = os.getenv("IPV4_NETWORK", "172.22.1")
  additional_server_names = os.getenv("ADDITIONAL_SERVER_NAMES", "")
  trusted_proxies = os.getenv("TRUSTED_PROXIES", "")
  # nginx size syntax, invalid values fall back to the default
  max_body_size = os.getenv("NGINX_MAX_BODY_SIZE", "128m").strip()
  if not re.fullmatch(r'[0-9]+[kKmMgG]?', max_body_size):
    print(f"Invalid NGINX_MAX_BODY_SIZE '{max_body_size}', using 128m")
    max_body_size = "128m"

  template_vars = {
    'IPV4_NETWORK': ipv4_network,
    'IPV6_NETWORK': os.getenv("IPV6_NETWORK", "fd4d:6169:6c63:6f77::/64"),
    'TRUSTED_PROXIES': [item.strip() for item in trusted_proxies.split(",") if item.strip()],
    'SKIP_RSPAMD': os.getenv("SKIP_RSPAMD", "n").lower() in ("y", "yes"),
    'SKIP_SOGO': os.getenv("SKIP_SOGO", "n").lower() in ("y", "yes"),
    # The MCP server is opt-in: anything but n means skipped
    'SKIP_MCP': os.getenv("SKIP_MCP", "").strip().lower() not in ("n", "no"),
    'NGINX_USE_PROXY_PROTOCOL': os.getenv("NGINX_USE_PROXY_PROTOCOL", "n").lower() in ("y", "yes"),
    'MAILCOW_HOSTNAME': os.getenv("MAILCOW_HOSTNAME", ""),
    'ADDITIONAL_SERVER_NAMES': [item.strip() for item in additional_server_names.split(",") if item.strip()],
    'HTTP_PORT': os.getenv("HTTP_PORT", "80"),
    'HTTPS_PORT': os.getenv("HTTPS_PORT", "443"),
    'SOGOHOST': os.getenv("SOGOHOST", ipv4_network + ".248"),
    'RSPAMDHOST': os.getenv("RSPAMDHOST", "rspamd-mailcow"),
    'PHPFPMHOST': os.getenv("PHPFPMHOST", "php-fpm-mailcow"),
    'ENABLE_IPV6': os.getenv("ENABLE_IPV6", "true").lower() != "false",
    'HTTP_REDIRECT': os.getenv("HTTP_REDIRECT", "n").lower() in ("y", "yes"),
    'NGINX_MAX_BODY_SIZE': max_body_size,
  }

  template_vars['MCP_NETWORK_ADDRESS'] = None if template_vars['SKIP_MCP'] else mcp_network_address()

  ssl_dir = '/etc/ssl/mail/'
  acme_dir = acme_cert_dir(ssl_dir)
  template_vars['valid_cert_dirs'] = []
  for d in os.listdir(ssl_dir) if acme_dir else []:
    full_path = os.path.join(ssl_dir, d)
    if not os.path.isdir(full_path):
      continue

    cert_path = os.path.join(full_path, 'cert.pem')
    key_path = os.path.join(full_path, 'key.pem')
    domains_path = os.path.join(full_path, 'domains')

    if os.path.isfile(cert_path) and os.path.isfile(key_path) and os.path.isfile(domains_path):
      with open(domains_path, 'r') as file:
        domains = file.read().strip()
      domains_list = domains.split()
      if domains_list and template_vars["MAILCOW_HOSTNAME"] not in domains_list:
        template_vars['valid_cert_dirs'].append({
          'cert_path': full_path + '/',
          'domains': domains
        })

  return template_vars

def main():
  env = Environment(loader=FileSystemLoader('./etc/nginx/conf.d/templates'))

  # Render config
  print("Render config")
  template_vars = prepare_template_vars()
  sites_default_conf(env, template_vars)
  nginx_conf(env, template_vars)
  includes_conf(env, template_vars)


if __name__ == "__main__":
  main()
