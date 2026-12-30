import unittest

from mailcow_pm.Database import ServiceSettingsTable


class DatabaseTest(unittest.TestCase):
  def test_socket_inside_the_stack(self):
    self.assertEqual(ServiceSettingsTable({}).target(), {'unix_socket': '/var/run/mysqld/mysqld.sock'})
    self.assertEqual(ServiceSettingsTable({'DB_HOST': ''}).target(), {'unix_socket': '/var/run/mysqld/mysqld.sock'})

  def test_db_host_outside_of_the_stack(self):
    self.assertEqual(ServiceSettingsTable({'DB_HOST': 'db.example.net'}).target(), {'host': 'db.example.net', 'port': 3306})
    self.assertEqual(ServiceSettingsTable({'DB_HOST': '10.0.0.7', 'DB_PORT': '3307'}).target(), {'host': '10.0.0.7', 'port': 3307})


if __name__ == '__main__':
  unittest.main()
