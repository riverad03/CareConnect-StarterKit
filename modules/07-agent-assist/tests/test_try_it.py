"""Unit tests for the module 07 driver (assist.try_it): moto DynamoDB, fake SSM, and an EventBridge fake that runs the real functions."""
from __future__ import annotations

import argparse
import json

from conftest import ASSIST, BUS, LABEL, NOW, SCENARIO, TRANSCRIPTS, Clock, FakeEvents, FakeModel, FakeRetrieve, Result
from careconnect_lib.contracts import errors
from assist import suggest, summarize, try_it
from assist.common import AssistStore, TranscriptReader

INSIGHTS_BUS = "careconnect-try-06-insights"
OUTPUTS = {
    "/careconnect/try/06-transcription-sentiment": {"transcript_table_name": TRANSCRIPTS, "insights_bus_name": INSIGHTS_BUS},
    "/careconnect/try/07-agent-assist": {"assist_table_name": ASSIST},
}
SUGGESTION_TEXT = "SUGGESTION-TEXT-never-printed"
SUMMARY_TEXT = "SUMMARY-TEXT-never-printed"


class FakeSSM:
    def __init__(self, values):
        self.values = values

    def get_parameters_by_path(self, Path, Recursive=False, NextToken=None):  # noqa: N803 - boto3 names
        return {"Parameters": [{"Name": f"{Path}/{k}", "Value": v} for k, v in self.values.get(Path, {}).items()]}


class FakeBus:
    """module 06's insights bus with module 07's two rules: runs the real suggest and summary steps."""
    def __init__(self, suggest_rt, summary_rt):
        self.suggest_rt, self.summary_rt = suggest_rt, summary_rt
        self.entries = []

    def put_events(self, Entries):  # noqa: N803
        for entry in Entries:
            self.entries.append(entry)
            detail = json.loads(entry["Detail"])
            if entry["DetailType"] == "UtteranceAnalyzed":
                suggest.on_utterance(detail, self.suggest_rt)
            elif entry["DetailType"] == "CallEnded":
                summarize.on_call_ended(detail, self.summary_rt)
        return {"FailedEntryCount": 0}


class FakeSession:
    def __init__(self, values, dynamodb, bus):
        self.clients = {"ssm": FakeSSM(values), "dynamodb": dynamodb, "events": bus}

    def client(self, name):
        return self.clients[name]


class Ticking:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        self.t += 1
        return self.t


def runtimes(dynamodb):
    suggest_model, summary_model = FakeModel(), FakeModel()
    suggest_model.reply = Result(json.dumps({"suggestions": [{"text": SUGGESTION_TEXT, "sources": ["p1"]}]}))
    summary_model.reply = Result(json.dumps({"reason": SUMMARY_TEXT, "reported": "x", "follow_ups": []}))
    clock = Clock()
    suggest_rt = suggest.Runtime(reader=TranscriptReader(TRANSCRIPTS, dynamodb), store=AssistStore(ASSIST, dynamodb, clock=clock),
                                 retrieve=FakeRetrieve(), model=suggest_model, put_events=FakeEvents(), bus=BUS,
                                 scenario=SCENARIO, ai_label=LABEL, now=lambda: NOW)
    summary_rt = summarize.Runtime(reader=TranscriptReader(TRANSCRIPTS, dynamodb), store=AssistStore(ASSIST, dynamodb, clock=clock),
                                   model=summary_model, put_events=FakeEvents(), bus=BUS, scenario=SCENARIO, ai_label=LABEL,
                                   now=lambda: NOW)
    return suggest_rt, summary_rt


def args(**overrides):
    values = {"deployment": "try", "region": "test-region", "wait": 10}
    values.update(overrides)
    return argparse.Namespace(**values)


def test_plays_module_06_and_reads_back_suggestions_and_summary(dynamodb, capsys):
    bus = FakeBus(*runtimes(dynamodb))
    lines = []
    assert try_it.run(args(), session=FakeSession(OUTPUTS, dynamodb, bus), out=lines.append,
                      clock=Ticking(), sleep=lambda _: None) == 0

    conversation_id = json.loads(bus.entries[0]["Detail"])["conversation_id"]
    items = dynamodb.query(TableName=TRANSCRIPTS, KeyConditionExpression="pk = :pk",
                           ExpressionAttributeValues={":pk": {"S": f"CALL#{conversation_id}"}})["Items"]
    assert [i["sk"]["S"] for i in items] == ["UTT#0000004200#try-0001", "UTT#0000009800#try-0002", "UTT#0000015400#try-0003"]
    assert [i["channel"]["S"] for i in items] == ["patient", "nurse", "patient"]

    assert [(e["Source"], e["DetailType"], e["EventBusName"]) for e in bus.entries] == [
        ("careconnect.transcripts", "UtteranceAnalyzed", INSIGHTS_BUS)] * 2 + [("careconnect.transcripts", "CallEnded", INSIGHTS_BUS)]

    text = "\n".join(lines) + capsys.readouterr().out
    assert f"conversation {conversation_id}: wrote 3 UTT# items" in text
    assert "published 2 UtteranceAnalyzed and 1 CallEnded" in text
    # One suggestion: the second patient line falls inside the throttle window.
    assert "assist table: 1 SUG# items, red_flag no, summary ready" in text
    for fragment in [t for _, _, t in try_it.SAMPLE_UTTERANCES] + ["ankle", SUGGESTION_TEXT, SUMMARY_TEXT]:
        assert fragment not in text


def test_events_validate_and_hold_no_story_words():
    entries = try_it.build_events(INSIGHTS_BUS, "11111111-2222-4333-8444-555555555555", NOW)
    analyzed = json.loads((try_it.SCHEMAS / "utterance_analyzed.schema.json").read_text())
    ended = json.loads((try_it.SCHEMAS / "call_ended.schema.json").read_text())
    for entry in entries[:-1]:
        assert errors(analyzed, json.loads(entry["Detail"])) == []
    assert errors(ended, json.loads(entries[-1]["Detail"])) == []
    blob = json.dumps(entries).casefold() + json.dumps(try_it.SAMPLE_UTTERANCES).casefold()
    for term in ("refill", "lab result", "callback", "call back"):
        assert term not in blob


def test_summary_not_ready_in_time_exits_1(dynamodb):
    class SilentBus:
        def put_events(self, Entries):  # noqa: N803
            return {"FailedEntryCount": 0}

    lines = []
    assert try_it.run(args(wait=5), session=FakeSession(OUTPUTS, dynamodb, SilentBus()), out=lines.append,
                      clock=Ticking(), sleep=lambda _: None) == 1
    assert lines[-1] == "assist table: 0 SUG# items, red_flag no, summary not yet"


def test_missing_outputs_exit_2(dynamodb):
    lines = []
    only_07 = {"/careconnect/try/07-agent-assist": {"assist_table_name": ASSIST}}
    assert try_it.run(args(), session=FakeSession(only_07, dynamodb, None), out=lines.append) == 2
    assert "module 06 isn't deployed for try" in lines[0] and "scripts/try.py 07-agent-assist" in lines[0]
    lines.clear()
    only_06 = {k: v for k, v in OUTPUTS.items() if "06" in k}
    assert try_it.run(args(), session=FakeSession(only_06, dynamodb, None), out=lines.append) == 2
    assert "module 07 isn't deployed for try" in lines[0]
