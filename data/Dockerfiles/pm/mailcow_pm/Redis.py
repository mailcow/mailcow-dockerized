import redis
from redis.backoff import NoBackoff
from redis.retry import Retry

RedisError = redis.RedisError


def address(env):
  """Redis of mailcow as the other containers reach it: the master of a replica setup, otherwise redis-mailcow"""
  return env.get('REDIS_SLAVEOF_IP') or 'redis-mailcow', int(env.get('REDIS_SLAVEOF_PORT') or 6379)


def connect(env, timeout=5):
  """Client for the Redis of mailcow with the access data of the container. It tries once, the caller decides
  about another attempt."""
  host, port = address(env)
  return redis.Redis(host=host, port=port, password=env.get('REDISPASS') or None, socket_connect_timeout=timeout,
                     socket_timeout=timeout, retry=Retry(NoBackoff(), 0))
