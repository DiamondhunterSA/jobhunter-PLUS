"""爬虫类按需导入，避免单个来源的依赖问题影响其他来源。"""

from importlib import import_module


class CrawlSourceError(RuntimeError):
    """可展示在抓取状态中的来源错误。"""


_EXPORTS = {
    'BaseCrawler': 'base_crawler',
    'BossCrawler': 'boss_crawler',
    'ShixisengCrawler': 'shixiseng_crawler',
    'NCSSCrawler': 'ncss_crawler',
    'WebsiteCrawler': 'website_crawler',
}
__all__ = list(_EXPORTS)


def __getattr__(name):
    if name not in _EXPORTS:
        raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
    crawler_class = getattr(import_module(f'.{_EXPORTS[name]}', __name__), name)
    globals()[name] = crawler_class
    return crawler_class
