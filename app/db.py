"""数据库连接工厂。业务请求只使用 new_douban_app 对应的 connect("app")。"""
from contextlib import contextmanager
from typing import Callable, Iterator

import psycopg2

from scripts.db_config import connect

ConnectionFactory = Callable[[], psycopg2.extensions.connection]


def default_connection_factory():
    return connect("app")


@contextmanager
def connection(factory: ConnectionFactory) -> Iterator[psycopg2.extensions.connection]:
    """一次请求/一次服务调用独占一个连接，使用后始终关闭。"""
    conn = factory()
    try:
        yield conn
    finally:
        conn.close()
