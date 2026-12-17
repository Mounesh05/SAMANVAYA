from collections import deque


def reachable(adjacency: dict[int, list[int]], origin: int) -> set[int]:
    seen = {origin}
    frontier = deque([origin])
    while frontier:
        current = frontier.popleft()
        for nxt in adjacency[current]:
            if nxt not in seen:
                seen.add(nxt)
                frontier.append(nxt)
    return seen
