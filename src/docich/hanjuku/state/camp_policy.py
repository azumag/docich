"""Shared camp policy constants."""
from __future__ import annotations

# docich#3659: the #3505 boss-adjacent camp exemption was indefinite, so a
# general camped on the boss castle could neither be recalled nor re-ordered
# toward it (no camp->boss route exists). Bound the exemption: after this many
# consecutive months the monthly pass queues the recall again, returning him
# to the planner's garrison pool so a later boss wave can send him.
BOSS_CAMP_EXEMPT_MONTHS = 3
