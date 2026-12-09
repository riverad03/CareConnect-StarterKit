"""The EventBridge rule filters and trims as intended (requirements 1.4, 1.5; eval E6).

Uses infra/acw-rule.json, the same file Terraform reads, and a Genesys-shaped
sample event full of synthetic fields that must never reach the function.

- A small local matcher covers the pattern syntax the rule uses (exact values
  and prefix). With AWS credentials and CARECONNECT_SANDBOX=1, the same
  checks also run through EventBridge's TestEventPattern API.
- A small local transformer applies input_paths and input_template the way
  EventBridge documents it (strings quoted, numbers raw, missing paths left out).
"""

from __future__ import annotations

import copy
import json
import os
import re
from pathlib import Path

import pytest

from careconnect_lib.contracts import errors
from followup.handler import schema

MODULE = Path(__file__).resolve().parents[1]
RULE = json.loads((MODULE / "infra" / "acw-rule.json").read_text(encoding="utf-8"))
SAMPLE = json.loads((Path(__file__).parent / "samples" / "acw_event.json").read_text(encoding="utf-8"))
CARECONNECT_CODE = SAMPLE["detail"]["eventBody"]["wrapupCode"]
OTHER_CODE = "99999999-4b6f-4c0d-9e3a-7f8b9c0d1e2f"
SENSITIVE = ["SYNTHETIC-ANI", "SYNTHETIC-DNIS", "SYNTHETIC-ADDRESS", "SYNTHETIC-CALLBACK", "SYNTHETIC-NOTES",
             SAMPLE["detail"]["eventBody"]["queueId"], SAMPLE["detail"]["eventBody"]["userId"]]


def pattern(codes: list[str]) -> dict:
    """What Terraform renders: the file's pattern with the CareConnect code IDs filled in."""
    rendered = copy.deepcopy(RULE["pattern"])
    rendered["detail"]["eventBody"]["wrapupCode"] = codes
    return rendered


def matches(pat: dict, event: dict) -> bool:
    for key, expected in pat.items():
        if key not in event:
            return False
        value = event[key]
        if isinstance(expected, dict):
            if not isinstance(value, dict) or not matches(expected, value):
                return False
            continue
        ok = False
        for option in expected:
            if isinstance(option, dict) and "prefix" in option:
                ok = ok or (isinstance(value, str) and value.startswith(option["prefix"]))
            else:
                ok = ok or value == option
        if not ok:
            return False
    return True


def resolve(event: dict, path: str):
    node = event
    for part in path.removeprefix("$.").split("."):
        if not isinstance(node, dict) or part not in node:
            return None, False
        node = node[part]
    return node, True


def transform(event: dict) -> dict:
    values = {}
    for name, path in RULE["input_paths"].items():
        value, found = resolve(event, path)
        if found:
            values[name] = value
    def substitute(match):
        name = match.group(1)
        if name not in values:
            return match.group(0)  # EventBridge leaves a missing variable out; the result won't parse
        return json.dumps(values[name])
    return json.loads(re.sub(r"<([a-z_]+)>", substitute, RULE["input_template"]))


def with_body(**changes) -> dict:
    event = copy.deepcopy(SAMPLE)
    event["detail"]["eventBody"].update(changes)
    return event


# ----------------------------------------------------------------- filter

def test_careconnect_code_matches():
    assert matches(pattern([CARECONNECT_CODE]), SAMPLE)


def test_other_codes_and_topics_and_sources_are_dropped():
    assert not matches(pattern([CARECONNECT_CODE]), with_body(wrapupCode=OTHER_CODE))
    other_topic = dict(copy.deepcopy(SAMPLE), **{"detail-type": "v2.detail.events.conversation.{id}.user.end"})
    assert not matches(pattern([CARECONNECT_CODE]), other_topic)
    spoofed = dict(copy.deepcopy(SAMPLE), source="careconnect.test")
    assert not matches(pattern([CARECONNECT_CODE]), spoofed)


def test_pattern_file_has_no_codes_of_its_own():
    assert RULE["pattern"]["detail"]["eventBody"]["wrapupCode"] == []


# ----------------------------------------------------------------- trim

def test_transformed_event_has_only_contract_fields_and_validates():
    trimmed = transform(SAMPLE)
    assert set(trimmed) == {"event_id", "conversation_id", "participant_id", "wrapup_code_id", "event_time_ms"}
    assert errors(schema("acw_event"), trimmed) == []
    text = json.dumps(trimmed)
    for token in SENSITIVE:
        assert token not in text


def test_event_time_stays_a_number():
    assert transform(SAMPLE)["event_time_ms"] == 1793199845123


def test_template_references_only_declared_paths():
    used = set(re.findall(r"<([a-z_]+)>", RULE["input_template"]))
    assert used == set(RULE["input_paths"])
    assert all(not p.endswith(("wrapupNotes", "ani", "dnis", "addressFrom", "addressTo", "callbackNumbers"))
               for p in RULE["input_paths"].values())


# ----------------------------------------------------------------- against EventBridge itself

@pytest.mark.sandbox
@pytest.mark.skipif(os.environ.get("CARECONNECT_SANDBOX") != "1", reason="set CARECONNECT_SANDBOX=1 (needs AWS credentials)")
def test_eventbridge_agrees_with_local_matcher():
    import boto3

    client = boto3.client("events")
    pat = json.dumps(pattern([CARECONNECT_CODE]))
    for event, expected in [(SAMPLE, True), (with_body(wrapupCode=OTHER_CODE), False)]:
        result = client.test_event_pattern(EventPattern=pat, Event=json.dumps(event))["Result"]
        assert result is expected and matches(json.loads(pat), event) is expected
