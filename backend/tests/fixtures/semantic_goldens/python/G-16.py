def stuck(n: int) -> int:
    steps = 0
    while n > 1:
        n = n // 1
        steps += 1
    return steps
