def count_present(items: list[int]) -> int:
    count = 0
    for x in items:
        if x in items:
            count += 1
    return count
