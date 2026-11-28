def sort_range(values: list[int], lo: int, hi: int) -> None:
    if hi - lo <= 1:
        return
    mid = (lo + hi) // 2
    sort_range(values, lo, mid)
    sort_range(values, mid, hi)
    buffer = []
    i = lo
    j = mid
    while i < mid and j < hi:
        if values[i] <= values[j]:
            buffer.append(values[i])
            i += 1
        else:
            buffer.append(values[j])
            j += 1
    while i < mid:
        buffer.append(values[i])
        i += 1
    while j < hi:
        buffer.append(values[j])
        j += 1
    for k in range(len(buffer)):
        values[lo + k] = buffer[k]


def sort_all(values: list[int]) -> None:
    sort_range(values, 0, len(values))
