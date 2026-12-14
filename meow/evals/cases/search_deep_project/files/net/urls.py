def join(base, path):
    return base.rstrip("/") + "/" + path.lstrip("/")


def with_query(url, **params):
    pairs = "&".join(f"{k}={v}" for k, v in sorted(params.items()))
    return f"{url}?{pairs}" if pairs else url
