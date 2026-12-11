"""官网读取适配器的公共契约。"""
from dataclasses import dataclass


class NeedsLogin(Exception):
    pass


class UnsupportedSource(Exception):
    pass


@dataclass
class SyncResult:
    applications: list
    complete: bool = True


class BaseAdapter:
    def prepare(self, page):
        """导航之前注册响应监听；纯 DOM 适配器无需准备。"""

    def assert_ready(self, page):
        raise NotImplementedError

    def collect(self, page):
        raise NotImplementedError
