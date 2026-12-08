"""Sprint delivery risk from the earned-value Schedule Performance Index (SPI).

SPI = completed share of the points / elapsed share of the sprint (AgileEVM: Sulaiman, Barton and
Blackburn, AGILE 2006). Below 1 means behind schedule. The 0.8 limit and the one-level rise for
blocked work are Samanvaya defaults, not published or locally validated values.
"""

from datetime import date, datetime, timezone

SPI_HIGH_RISK = 0.8
LEVELS = ["LOW", "MEDIUM", "HIGH", "CRITICAL"]


def _day(value: str) -> date:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).date()


def elapsed_share(start: str | None, end: str | None, status: str, today: date | None = None) -> float | None:
    """Share of the sprint's days that are over; None before the first full day or without dates."""
    if status == "completed":
        return 1.0
    if status != "active" or not start or not end:
        return None
    first, days = _day(start), (_day(end) - _day(start)).days + 1
    over = ((today or datetime.now(timezone.utc).date()) - first).days
    return min(1.0, over / days) if over > 0 and days > 0 else None


def assess(completed_points: float, total_points: float, blocked: int, elapsed: float | None) -> dict:
    factors, missing = [], []
    spi = round(completed_points / total_points / elapsed, 2) if total_points and elapsed else None
    level = 0
    if spi is None:
        missing.append("Schedule index (needs planned work and at least one full day of an active sprint)")
    elif spi < 1:
        level = 2 if spi < SPI_HIGH_RISK else 1
        factors.append(f"Behind schedule: {completed_points / total_points:.0%} of points done, {elapsed:.0%} of time used")
    if blocked:
        level += 1
        factors.append(f"{blocked} {'item' if blocked == 1 else 'items'} blocked")
    return {
        "risk_level": LEVELS[level],
        "risk_score": None,  # the index and the level are the result; no 0-100 number is claimed
        "schedule_performance_index": spi,
        "elapsed_pct": None if elapsed is None else round(elapsed * 100, 1),
        "risk_factors": factors,
        "missing_evidence": missing,
    }
