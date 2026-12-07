"""Spot hybrid or in-office requirements in a posting marked remote (ADR 0017)."""

import re

from jobscouter.formatting import plain_line
from jobscouter.posting import Posting

STRONG, WEAK = "strong", "weak"
EVIDENCE_LIMIT = 200

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n+")
_NEGATION = re.compile(r"\b(?:not|no|never|isn't|aren't|disregard|without)\b", re.I)
_CONDITION = re.compile(
    r"\b(?:if|within\s+(?:a\s+)?(?:reasonable\s+)?commut\w*\s+distance|commutable|local\s+to"
    r"|who\s+live|those\s+who|for\s+those|preference|preferred|prefer|ideally|optional"
    r"|encouraged|welcome|open\s+to)\b",
    re.I,
)
_DAYS_A_WEEK = re.compile(
    r"\b(?:\d|one|two|three|four|five)(?:\s*(?:-|–|to|or)\s*(?:\d|two|three|four|five))?"
    r"\s*\+?\s*days?\s*(?:a|per|each|every|/)\s*week\b",
    re.I,
)
_AT_THE_OFFICE = re.compile(
    r"\b(?:offices?|on[- ]?site|in[- ]office|in[- ]person|hubs?|come\s+in)\b", re.I
)
_HYBRID_ROLE = re.compile(
    r"\b(?:this|the)\s+(?:role|position|job)\s+is\s+(?:a\s+)?hybrid\b|\bhybrid\s+(?:role|position)\b",
    re.I,
)
_ONSITE_ROLE = re.compile(
    r"\b(?:role|position|job)\s+is\s+(?:fully\s+|100%\s+)?"
    r"(?:on[- ]?site|in[- ]office|in[- ]person|office[- ]based)\b",
    re.I,
)
_MUST_COMMUTE = re.compile(
    r"\b(?:must|requires?|required|requiring|need\s+to)\b.{0,60}\bcommut\w*\s+distance", re.I
)
_RELOCATE = re.compile(
    r"\b(?:must|required\s+to|willing\s+to|need\s+to)\s+(?:be\s+willing\s+to\s+)?relocate\b", re.I
)
_OFFICE_LOCATION = re.compile(r"\b(?:hybrid|on[- ]?site|in[- ]office|office[- ]based)\b", re.I)
_RANK = {None: 0, WEAK: 1, STRONG: 2}


def check_workplace(posting: Posting) -> tuple[str | None, str]:
    best: tuple[str | None, str] = (None, "")
    if _OFFICE_LOCATION.search(posting.location):
        level = WEAK if re.search(r"\bremote\b", posting.location, re.I) else STRONG
        best = (level, plain_line(posting.location, EVIDENCE_LIMIT))
    for raw in _SENTENCE_END.split(posting.description):
        sentence = " ".join(raw.split())
        level = _sentence_level(sentence)
        if _RANK[level] > _RANK[best[0]]:
            best = (level, plain_line(sentence, EVIDENCE_LIMIT))
        if best[0] == STRONG:
            break
    return best


def _sentence_level(sentence: str) -> str | None:
    if _NEGATION.search(sentence):
        return None
    conditional = bool(_CONDITION.search(sentence))
    if _MUST_COMMUTE.search(sentence):
        return STRONG
    stated = _HYBRID_ROLE.search(sentence) or _ONSITE_ROLE.search(sentence)
    in_office_days = _DAYS_A_WEEK.search(sentence) and _AT_THE_OFFICE.search(sentence)
    if stated or in_office_days:
        return WEAK if conditional else STRONG
    if _RELOCATE.search(sentence):
        return WEAK
    return None
