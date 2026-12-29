"""Compatibility import for the existing read-only fixture profile semantics.

The full original fixture research module is the single source of these hints.
"""
from .fixture_research import (ResearchRange, ResearchChannelHint, _r,
                               BUILTIN_RESEARCH_HINTS, research_hints, research_baseline)

__all__ = ["ResearchRange", "ResearchChannelHint", "BUILTIN_RESEARCH_HINTS",
           "research_hints", "research_baseline"]
