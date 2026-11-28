def drain_largest(items: list[int]) -> list[int]:
    rest = list(items)
    out = []
    while rest:
        rest.sort()
        out.append(rest.pop())
    return out
