"""Shared consumer filters for CFP source collectors."""
from __future__ import annotations

import config as _cfg


def ignored_topics(apply_filters: bool = True) -> list[str]:
    """Return the configured topic exclusions for a source collection."""
    if not apply_filters:
        return []
    return [term.lower() for term in getattr(_cfg, "IGNORE_TOPICS", [])]


def confs_tech_topics(apply_filters: bool = True) -> set[str]:
    """Return configured confs.tech categories, or no category restriction."""
    if not apply_filters:
        return set()
    return {
        topic.strip().lower()
        for topic in getattr(_cfg, "CONFS_TECH_TOPICS", set())
        if topic.strip()
    }
