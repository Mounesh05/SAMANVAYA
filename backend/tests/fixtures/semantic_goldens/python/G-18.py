def ways(n: int, memo: dict[int, int]) -> int:
    if n in memo:
        return memo[n]
    if n <= 1:
        return 1
    result = ways(n - 1, memo) + ways(n - 2, memo)
    memo[n] = result
    return result
