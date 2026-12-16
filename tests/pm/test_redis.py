import unittest
from unittest import mock

from mailcow_pm.Redis import address, connect


class RedisTest(unittest.TestCase):
  def test_address(self):
    self.assertEqual(address({}), ('redis-mailcow', 6379))
    self.assertEqual(address({'REDIS_SLAVEOF_IP': '', 'REDIS_SLAVEOF_PORT': ''}), ('redis-mailcow', 6379))
    self.assertEqual(address({'REDIS_SLAVEOF_IP': '10.0.0.5', 'REDIS_SLAVEOF_PORT': '6380'}), ('10.0.0.5', 6380))

  def test_client_gets_the_access_data_of_the_container(self):
    with mock.patch('mailcow_pm.Redis.redis.Redis') as client:
      connect({'REDISPASS': 'secret', 'REDIS_SLAVEOF_IP': '10.0.0.5', 'REDIS_SLAVEOF_PORT': '6380'}, timeout=3)
      connect({'REDISPASS': ''})
    first, second = (call.kwargs for call in client.call_args_list)
    self.assertEqual((first['host'], first['port'], first['password']), ('10.0.0.5', 6380, 'secret'))
    self.assertEqual((first['socket_connect_timeout'], first['socket_timeout']), (3, 3))
    self.assertEqual((second['host'], second['port'], second['password']), ('redis-mailcow', 6379, None))

  def test_client_tries_once(self):
    with mock.patch('mailcow_pm.Redis.redis.Redis') as client:
      connect({})
    self.assertEqual(client.call_args.kwargs['retry'].get_retries(), 0)


if __name__ == '__main__':
  unittest.main()
