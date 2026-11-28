def pair_products(rows: list[int], cols: list[int]) -> int:
    acc = 0
    for r in rows:
        for c in cols:
            acc += r * c
    return acc
