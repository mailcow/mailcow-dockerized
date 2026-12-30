import redis
from redis.backoff import NoBackoff
from redis.retry import Retry

RedisError = redis.RedisError


def address(env):
  """Redis of mailcow: REDIS_HOST outside of the stack, otherwise redis-mailcow"""
  return env.get('REDIS_HOST') or 'redis-mailcow', int(env.get('REDIS_PORT') or 6379)


def connect(env, timeout=5):
  """Client for the Redis of mailcow with the access data of the container. It tries once, the caller decides
  about another attempt."""
  host, port = address(env)
  return redis.Redis(host=host, port=port, password=env.get('REDISPASS') or None, socket_connect_timeout=timeout,
                     socket_timeout=timeout, retry=Retry(NoBackoff(), 0))
