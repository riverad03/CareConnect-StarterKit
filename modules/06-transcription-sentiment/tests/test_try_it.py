"""Unit tests for the module 06 driver (transcripts.try_it): moto DynamoDB, fake SSM, and a fake Lambda that runs the real analyzer."""
from __future__ import annotations

import argparse
import io
import json

from conftest import TABLE
from careconnect_lib.contracts import errors
from transcripts import handler, try_it

FUNCTION = "careconnect-try-06-analyzer"
OUTPUTS = {"transcript_table_name": TABLE, "analyzer_function_name": FUNCTION, "insights_bus_name": "careconnect-try-06-insights"}


class FakeSSM:
    def __init__(self, values):
        self.values = values

    def get_parameters_by_path(self, Path, Recursive=False, NextToken=None):  # noqa: N803 - boto3 names
        return {"Parameters": [{"Name": f"{Path}/{k}", "Value": v} for k, v in self.values.items()]}


class RecordingDynamoDB:
    """The driver's own DynamoDB client: records its writes, passes everything to moto."""
    def __init__(self, client):
        self.client = client
        self.puts = []

    def put_item(self, **kwargs):
        self.puts.append(kwargs)
        return self.client.put_item(**kwargs)

    def __getattr__(self, name):
        return getattr(self.client, name)


class FakeLambda:
    """Invokes the real analyzer (handler.process) with the test runtime."""
    def __init__(self, rt, fail=False):
        self.rt = rt
        self.fail = fail
        self.calls = []

    def invoke(self, FunctionName, Payload):  # noqa: N803
        event = json.loads(Payload)
        self.calls.append((FunctionName, event))
        if self.fail:
            body = {"errorType": "RuntimeError", "errorMessage": "SAMPLE-TEXT-never-printed"}
            return {"FunctionError": "Unhandled", "Payload": io.BytesIO(json.dumps(body).encode())}
        return {"Payload": io.BytesIO(json.dumps(handler.process(event, self.rt)).encode())}


class FakeSession:
    def __init__(self, values, dynamodb, lam):
        self.clients = {"ssm": FakeSSM(values), "dynamodb": dynamodb, "lambda": lam}

    def client(self, name):
        return self.clients[name]


def args():
    return argparse.Namespace(deployment="try", region="test-region")


def sample_fragments():
    return [text for _, _, text in try_it.SAMPLE_UTTERANCES] + ["knee", "swelling", "pain"]


def test_marks_only_its_own_conversation_and_reads_back(rt, dynamodb, genesys, capsys):
    mine = RecordingDynamoDB(dynamodb)
    lam = FakeLambda(rt)
    lines = []
    assert try_it.run(args(), session=FakeSession(OUTPUTS, mine, lam), out=lines.append) == 0

    # D8: one put_item, the CONV# marker for the driver's own new conversation ID.
    (put,) = mine.puts
    conversation_id = lam.calls[0][1]["detail"]["eventBody"]["conversationId"]
    assert put["Item"]["pk"] == {"S": f"CONV#{conversation_id}"} and put["Item"]["sk"] == {"S": "META"}
    assert put["Item"]["careconnect"] == {"BOOL": True}
    assert all(e["detail"]["eventBody"]["conversationId"] == conversation_id for _, e in lam.calls)
    assert genesys.calls == 0   # the marker means no Genesys Cloud lookup for this conversation
    assert [name for name, _ in lam.calls] == [FUNCTION] * 3

    text = "\n".join(lines) + capsys.readouterr().out
    assert f"conversation {conversation_id}: marked as a CareConnect call (this ID only)" in text
    assert "analyzer: utterance try-0001 -> analyzed" in text
    assert "analyzer: session end -> ended" in text
    assert "transcript table: 2 UTT# items, call sentiment NEUTRAL, ended: yes" in text
    for fragment in sample_fragments():
        assert fragment not in text


def test_events_validate_and_hold_no_story_words():
    schema = json.loads((try_it.SCHEMAS / "transcription_event.schema.json").read_text())
    events = try_it.build_events("11111111-2222-4333-8444-555555555555")
    assert len(events) == 3
    for event in events:
        assert errors(schema, event["detail"]["eventBody"]) == []
    channels = [e["detail"]["eventBody"]["transcripts"][0]["channel"] for e in events[:2]]
    assert channels == ["EXTERNAL", "INTERNAL"]
    assert events[2]["detail"]["eventBody"]["status"]["status"] == "SESSION_ENDED"
    blob = json.dumps(events).casefold()
    for term in ("refill", "lab result", "callback", "call back"):
        assert term not in blob


def test_analyzer_error_prints_the_type_only(rt, dynamodb, capsys):
    lines = []
    session = FakeSession(OUTPUTS, RecordingDynamoDB(dynamodb), FakeLambda(rt, fail=True))
    assert try_it.run(args(), session=session, out=lines.append) == 1
    text = "\n".join(lines) + capsys.readouterr().out
    assert "analyzer failed on utterance try-0001 (RuntimeError)" in text
    assert "SAMPLE-TEXT" not in text


def test_missing_outputs_exit_2(rt, dynamodb):
    lines = []
    mine = RecordingDynamoDB(dynamodb)
    session = FakeSession({"transcript_table_name": TABLE}, mine, FakeLambda(rt))
    assert try_it.run(args(), session=session, out=lines.append) == 2
    assert "module 06 isn't deployed for try" in lines[0] and "scripts/try.py 06-transcription-sentiment" in lines[0]
    assert mine.puts == []
