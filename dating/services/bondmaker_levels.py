"""Bondmaker levels: one level for every MATCHES_PER_LEVEL accepted matches."""

from dataclasses import dataclass

MATCHES_PER_LEVEL = 50

# A match counts from acceptance; "Mark as successful" moves it on to completed,
# which must not take the level back down.
COUNTED_STATUSES = ("accepted", "completed")


@dataclass(frozen=True)
class LevelProgress:
    level: int
    matches_in_level: int
    matches_to_next_level: int
    progress_percentage: int


def level_for(total_matches: int) -> int:
    return max(0, total_matches) // MATCHES_PER_LEVEL + 1


def progress_for(total_matches: int) -> LevelProgress:
    total = max(0, total_matches)
    in_level = total % MATCHES_PER_LEVEL
    return LevelProgress(
        level=level_for(total),
        matches_in_level=in_level,
        matches_to_next_level=MATCHES_PER_LEVEL - in_level,
        progress_percentage=int(in_level * 100 / MATCHES_PER_LEVEL),
    )
