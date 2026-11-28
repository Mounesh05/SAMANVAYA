def growth(n: int) -> int:
    if n <= 1:
        return n
    return growth(n - 1) + growth(n - 2)
