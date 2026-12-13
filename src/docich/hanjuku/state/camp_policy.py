"""Shared camp policy constants."""
from __future__ import annotations

# docich#3659: the #3505 boss-adjacent camp exemption was indefinite, so a
# general camped on the boss castle could neither be recalled nor re-ordered
# toward it (no camp->boss route exists). Bound the exemption: after this many
# consecutive months the monthly pass queues the recall again, returning him
# to the planner's garrison pool so a later boss wave can send him.
BOSS_CAMP_EXEMPT_MONTHS = 3

# v1946 relay budget: a chapter-10 White House wall-surrounds camp needs up
# to four monthly boss_move legs (north corner -> alcove/side -> south road
# -> gate -> boss), which the three-month exemption cannot cover. Chapter
# 10 boss/relay sieges get two extra months (max 5), other chapters keep 3.
CH10_WH_RELAY_EXTRA_MONTHS = 2
