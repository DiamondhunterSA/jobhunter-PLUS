"""显式下载免费本地模型；网页搜索不会自动下载或调用付费 API。"""
from search_engine import load_model, status

if __name__ == '__main__':
    load_model(allow_download=True)
    print(status())
    raise SystemExit(0 if status()['status'] == 'ready' else 1)
