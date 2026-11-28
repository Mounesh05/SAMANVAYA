def combined_total(first: list[int], second: list[int]) -> int:
    total = 0
    for value in first:
        total += value
    for value in second:
        total += value
    return total
