def transform_each(items: list[int], transform) -> list[int]:
    out = []
    for item in items:
        out.append(transform(item))
    return out
