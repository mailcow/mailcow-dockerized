class ServiceSettingsTable:
  """Rows of the table service_settings for a service and the global scope, read from DB_HOST outside of the stack,
  otherwise through the MariaDB socket"""

  def __init__(self, env, socket='/var/run/mysqld/mysqld.sock'):
    self.env = env
    self.socket = socket

  def target(self):
    if self.env.get('DB_HOST'):
      return {'host': self.env['DB_HOST'], 'port': int(self.env.get('DB_PORT') or 3306)}
    return {'unix_socket': self.socket}

  def __call__(self, service):
    import pymysql
    connection = pymysql.connect(**self.target(), user=self.env.get('DBUSER'), password=self.env.get('DBPASS'),
                                 database=self.env.get('DBNAME'), charset='utf8mb4', connect_timeout=5, read_timeout=10)
    try:
      with connection.cursor() as cursor:
        cursor.execute("SELECT `service`, `name`, `value` FROM `service_settings` WHERE `service` IN (%s, 'global')", (service,))
        return [tuple(row) for row in cursor.fetchall()]
    except pymysql.err.ProgrammingError as e:
      # init_db creates the table, until then nothing is set
      if e.args and e.args[0] == 1146:
        return []
      raise
    finally:
      connection.close()
