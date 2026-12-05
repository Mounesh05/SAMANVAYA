"""
One-off fix: give every team the organisation it belongs to.

Teams were created without an org_id, so team reads could not be limited to the caller's
organisation. Reads are now organisation-scoped, and a team without org_id is visible to nobody.
The organisation comes from the team's people: its lead, its members (users.team_id) and the
projects that name it. It is set only when they all agree; anything else is listed and left alone.

Run from the backend folder:

    python -m scripts.backfill_team_org           # review only (dry run)
    python -m scripts.backfill_team_org --apply   # apply after confirming
"""

import asyncio
import sys
from typing import List, Tuple

MISSING = {"$in": [None, ""]}


async def plan(db) -> Tuple[List[dict], List[dict]]:
    """(teams with exactly one organisation, teams with none or several)."""
    teams = await db["teams"].find({"$or": [{"org_id": {"$exists": False}}, {"org_id": MISSING}]},
                                   {"_id": 0, "team_id": 1, "name": 1, "team_lead_id": 1}).to_list(length=None)
    found, unclear = [], []
    for team in teams:
        people = {"$or": [{"team_id": team["team_id"]}] + (
            [{"employee_id": team["team_lead_id"]}] if team.get("team_lead_id") else [])}
        orgs = {u.get("org_id") for u in await db["users"].find(people, {"org_id": 1}).to_list(length=None)}
        orgs |= {p.get("org_id") for p in await db["projects"].find({"team_id": team["team_id"]}, {"org_id": 1})
                 .to_list(length=None)}
        orgs.discard(None)
        orgs.discard("")
        (found if len(orgs) == 1 else unclear).append({**team, "orgs": sorted(orgs)})
    return found, unclear


async def apply(db, found: List[dict]) -> int:
    changed = 0
    for team in found:
        result = await db["teams"].update_one(
            {"team_id": team["team_id"], "$or": [{"org_id": {"$exists": False}}, {"org_id": MISSING}]},
            {"$set": {"org_id": team["orgs"][0]}})
        changed += result.modified_count
    return changed


async def main(argv: List[str]) -> int:
    from core.database import get_db
    db = get_db()
    found, unclear = await plan(db)
    for team in found:
        print(f"  {team['team_id']} ({team.get('name')}) -> {team['orgs'][0]}")
    for team in unclear:
        print(f"  LEFT ALONE {team['team_id']} ({team.get('name')}): organisations {team['orgs'] or 'none found'}")
    if "--apply" not in argv:
        print(f"Dry run: {len(found)} team(s) would be set. Re-run with --apply.")
        return 0
    print(f"Updated {await apply(db, found)} team(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(sys.argv[1:])))
