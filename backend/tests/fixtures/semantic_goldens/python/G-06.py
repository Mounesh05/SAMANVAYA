def locate(sorted_values: list[int], wanted: int) -> int:
    lo, hi = 0, len(sorted_values) - 1
    while lo <= hi:
        mid = (lo + hi) // 2
        if sorted_values[mid] == wanted:
            return mid
        elif sorted_values[mid] < wanted:
            lo = mid + 1
        else:
            hi = mid - 1
    return -1
