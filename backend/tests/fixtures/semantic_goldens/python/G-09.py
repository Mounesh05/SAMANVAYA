def bit_length(n: int) -> int:
    if n <= 1:
        return 0
    return 1 + bit_length(n // 2)
