"""The triage decision: a plain phrase match against the scenario's rules. No model.

The level is decided here, so a model can't raise or lower it, and the same
words always give the same level. Matched rules are returned by ID
(red_flag:<phrase slug>, phrase:<rule id>), never as the patient's words.

Matching is whole-word and case-insensitive: a phrase "blue light" matches
"I see a Blue Light!" but not "blue lighting".
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, Optional


def slug(phrase: str) -> str:
    """A stable, text-free ID for a phrase: "can't see" -> "cant_see"."""
    return re.sub(r"[^a-z0-9]+", "_", phrase.lower().replace("'", "")).strip("_")


def _normalize(text: str) -> str:
    # One apostrophe form, so "can’t" (curly) matches "can't".
    return text.lower().replace("\u2019", "'")


def matches(phrase: str, text: str) -> bool:
    pattern = r"(?<![a-z0-9'])" + re.escape(_normalize(phrase)) + r"(?![a-z0-9'])"
    return re.search(pattern, _normalize(text)) is not None


@dataclass(frozen=True)
class Rule:
    rule_id: str        # recorded and logged
    label: str          # shown to the nurse as the reason
    level: str
    phrases: tuple[str, ...]


@dataclass(frozen=True)
class Decision:
    level: str
    rule_ids: tuple[str, ...]   # empty when only a default applied
    reasons: tuple[str, ...]    # labels for the nurse


@dataclass(frozen=True)
class Rules:
    levels: tuple[str, ...]                 # highest first
    rules: tuple[Rule, ...]
    intent_defaults: dict[str, str]
    category_defaults: dict[str, str]
    otherwise: str
    reason_defaults: dict[str, str] = field(default_factory=dict)   # by module 01 reason code (a red flag on voice)

    @classmethod
    def from_config(cls, levels: list[dict], red_flags: list[str], red_flag_level: str, phrase_rules: list[dict],
                    phrase_level: str, defaults: dict) -> "Rules":
        level_ids = tuple(lv["id"] for lv in levels)
        rules = [Rule(f"red_flag:{slug(p)}", p, red_flag_level, (p,)) for p in red_flags]
        rules += [Rule(f"phrase:{u['id']}", u["label"], phrase_level, tuple(u["phrases"])) for u in phrase_rules]
        out = cls(level_ids, tuple(rules), dict(defaults.get("intents") or {}),
                  dict(defaults.get("handoff_categories") or {}), defaults["otherwise"],
                  dict(defaults.get("reason_codes") or {}))
        unknown = {r.level for r in out.rules} | set(out.intent_defaults.values()) | \
            set(out.category_defaults.values()) | set(out.reason_defaults.values()) | {out.otherwise}
        if unknown - set(level_ids):
            raise ValueError(f"triage rules use undefined levels: {sorted(unknown - set(level_ids))}")
        return out

    @property
    def highest(self) -> str:
        return self.levels[0]

    def rank(self, level: str) -> int:
        """0 is the highest level."""
        return self.levels.index(level)

    def decide(self, texts: Iterable[str], intent: Optional[str] = None, handoff_category: Optional[str] = None,
               reason_code: Optional[str] = None) -> Decision:
        texts = [t for t in texts if t]
        hits = [r for r in self.rules if any(matches(p, t) for p in r.phrases for t in texts)]
        candidates = [r.level for r in hits]
        if intent in self.intent_defaults:
            candidates.append(self.intent_defaults[intent])
        if handoff_category in self.category_defaults:
            candidates.append(self.category_defaults[handoff_category])
        if reason_code in self.reason_defaults:
            candidates.append(self.reason_defaults[reason_code])
        level = min(candidates, key=self.rank) if candidates else self.otherwise
        top = [r for r in hits if r.level == level]
        return Decision(level, tuple(r.rule_id for r in top), tuple(dict.fromkeys(r.label for r in top)))
