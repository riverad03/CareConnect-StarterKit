"""The level comes from plain rules, never the model (requirement 2)."""

from __future__ import annotations

import pytest

from conftest import DEFAULTS, LEVELS, RED_FLAGS, URGENT, rules
from triage.rules import Rules, matches, slug


def test_red_flag_gives_the_highest_level_with_a_text_free_id():
    d = rules().decide(["Honestly the SKY IS FALLING today!"])
    assert d.level == "top"
    assert d.rule_ids == ("red_flag:sky_is_falling",)
    assert d.reasons == ("sky is falling",)


def test_phrase_rule_gives_its_level():
    d = rules().decide(["I'm a bit wobbly this morning"])
    assert (d.level, d.rule_ids, d.reasons) == ("mid", ("phrase:wobble",), ("a wobble",))


def test_highest_level_wins_and_only_its_rules_are_reported():
    d = rules().decide(["wobbly", "and I can't stand up"])
    assert d.level == "top"
    assert d.rule_ids == ("red_flag:cant_stand",)


def test_whole_words_only():
    assert matches("can't stand", "I can't stand")
    assert matches("can't stand", "I can\u2019t stand")          # curly apostrophe
    assert not matches("wobbly", "wobblyness")
    assert not matches("sky is falling", "the sky is fallingstar")


def test_defaults_by_intent_category_and_otherwise():
    r = rules()
    assert r.decide([], intent="report_it").level == "low"
    assert r.decide([], handoff_category="alarm").level == "top"
    assert r.decide(["nothing to see"]).level == "low"
    assert r.decide([], intent="report_it").rule_ids == ()


def test_reason_code_default_covers_voice_red_flags():
    r = Rules.from_config(LEVELS, RED_FLAGS, "top", URGENT, "mid", {**DEFAULTS, "reason_codes": {"alarm_code": "top"}})
    assert r.decide([], intent="report_it", reason_code="alarm_code").level == "top"   # no text on voice
    assert r.decide([], intent="report_it", reason_code="other_code").level == "low"


def test_handoff_category_can_only_raise_the_level():
    assert rules().decide(["wobbly"], handoff_category="alarm").level == "top"


def test_undefined_levels_are_refused():
    with pytest.raises(ValueError):
        Rules.from_config(LEVELS, RED_FLAGS, "nope", URGENT, "mid", DEFAULTS)


def test_slug_is_stable_and_text_free():
    assert slug("Can't breathe") == "cant_breathe"
    assert slug("numb on one side") == "numb_on_one_side"
