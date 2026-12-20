"""Flow templates render to the intended structure, carry no story wording, and never leak answers (requirements 1-3, 6).

Renders the templates with Terraform's templatefile() (the same function the
module uses) through `terraform console`, using a deliberately different,
non-healthcare story, which proves the templates hold structure only.
Skips if Terraform isn't installed.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

MODULE = Path(__file__).resolve().parents[1]
FLOWS = MODULE / "flows"

pytestmark = pytest.mark.skipif(shutil.which("terraform") is None, reason="terraform not installed")

STORY = {
    "flow_name": "Test Bot",
    "description": "test",
    "intents": [
        {"id": "track_parcel", "label": "Track a parcel", "samples": ["where is my package", "tracking please"], "route_to": "desk",
         "procedure_templates": ["Where is my {procedure}", "Status of {procedure}"]},
        {"id": "speak_human", "label": "Talk to someone", "samples": ["agent please"], "route_to": "desk"},
    ],
    "fallback_intent": {"id": "other", "route_to": "desk"},
    # As infra/flows.tf builds them from the scenario's procedures: the ID is the entity value, the terms its names.
    "procedure_slot": True,
    "procedure_items": [{"id": "crate_small", "terms": ["small crate", "little crate"]}, {"id": "crate_large", "terms": ["large crate"]}],
    "prompts": {
        "ask_intent": "Hello, what do you need?", "intent_retry": "Again please.", "confirm_intent": "You want {intent}?",
        "ask_family_name": "Surname?", "ask_birth_date": "Birthday?", "ask_postal_code": "Postcode?",
        "not_found_retry": "Not found, again.", "verified": "Welcome back, {first_name}!", "handoff": "Passing you on.",
    },
    "verification": {"primary_factors": ["family_name", "birth_date"], "disambiguation_factors": ["postal_code"], "max_attempts": 3},
    "all_factors": ["family_name", "birth_date", "postal_code"],
    "queues": {"desk": "Help Desk (t)"},
    "unverified_route_to": "desk",
    "data_action_category": "Test Category",
    "data_actions": {"verify_patient": "Test - verify", "get_patient_context": "Test - context"},
}

INBOUND = {
    "flow_name": "Test Inbound", "description": "test", "bot_flow_name": "Test Bot",
    "fallback_intent_id": "other", "default_queue": "Help Desk (t)", "self_service": None, "red_flag": None,
    "before_assistant": "",
}
# With red-flag phrases (scenario rules): a match in the first message skips the bot and goes straight to a queue.
INBOUND_RED_FLAG = {**INBOUND, "red_flag": {
    "phrases": ["sky is falling", "can't stand"], "queue": "Urgent (t)", "intent": "report_it", "reason_code": "alarm",
    "message": "Passing you to someone now."}}
# With module 03 deployed (step 2): verified patients asking for these intents go to its bot flow first.
INBOUND_SELF_SERVICE = {**INBOUND, "self_service": {
    "bot_flow_name": "Test Self-Service Bot", "intents": ["intent_a", "intent_b"],
    "queues": {"queue_urgent": "Urgent (t)", "queue_general": "Help Desk (t)"}}, "before_assistant": "The helper will look at that."}

STORY_WORDS = ["refill", "prescription", "medication", "appointment", "maya", "okafor", "careconnect health",
               "patient services", "nurse", "triage", "pharmacy"]
EXPECTED_ATTRIBUTES = {"careconnect.journey_step", "careconnect.intent", "careconnect.verified",
                       "careconnect.patient_ref", "careconnect.reason_code"}


def render(template: str, variables: dict, tmp_path: Path) -> dict:
    vars_file = tmp_path / f"{template}.json"
    vars_file.write_text(json.dumps(variables))
    expression = f'templatefile("{FLOWS / template}", jsondecode(file("{vars_file}")))'
    result = subprocess.run(["terraform", "console"], input=expression, capture_output=True, text=True, cwd=tmp_path, check=False)
    assert result.returncode == 0, result.stderr
    text = result.stdout.strip()
    # terraform console prints multi-line strings as a heredoc.
    match = re.match(r"^<<EOT\n(.*)\nEOT$", text, re.S)
    rendered = match.group(1) if match else json.loads(text)
    return yaml.safe_load(rendered)


@pytest.fixture(scope="module")
def bot(tmp_path_factory):
    return render("bot-flow.yaml.tftpl", STORY, tmp_path_factory.mktemp("bot"))["digitalBot"]


@pytest.fixture(scope="module")
def inbound(tmp_path_factory):
    return render("inbound-message-flow.yaml.tftpl", INBOUND, tmp_path_factory.mktemp("inbound"))["inboundShortMessage"]


def walk(node):
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from walk(v)


@pytest.mark.parametrize("template", ["bot-flow.yaml.tftpl", "inbound-message-flow.yaml.tftpl"])
def test_templates_hold_no_story_wording(template):  # 6.2
    text = (FLOWS / template).read_text().lower()
    found = [w for w in STORY_WORDS if w in text]
    assert found == []


def test_every_intent_is_trained_mapped_and_offered(bot):  # 1.1, 1.2
    nlu = {i["name"]: i for i in bot["settingsNaturalLanguageUnderstanding"]["nluDomainVersion"]["intents"]}
    mapped = {s["intent"]["name"]: s["intent"]["task"]["name"] for s in bot["settingsBotFlow"]["intentSettings"]}
    tasks = {t["task"]["name"] for t in bot["tasks"]}
    for intent in STORY["intents"]:
        texts = [u["segments"][0]["text"] for u in nlu[intent["id"]]["utterances"]]
        assert set(intent["samples"]) <= set(texts)
        assert mapped[intent["id"]] in tasks
    menu = bot["bots"][0]["bot"]["actions"][0]["digitalMenu"]
    buttons = [b["lit"]["value"]["lit"] for b in menu["chooser"]["lit"]["quickReplies"]["lit"]["buttons"]["lit"]]
    assert buttons == [i["label"] for i in STORY["intents"]]


def test_fallback_intent_on_no_match(bot):  # 1.3
    outputs = bot["bots"][0]["bot"]["actions"][0]["digitalMenu"]["outputs"]
    for key in ("maxNoMatches", "maxNoInputs"):
        assert outputs[key]["actions"][0]["jumpToTask"]["targetTaskRef"].endswith("task[intent_fallback]")


def test_retry_loop_matches_max_attempts(bot):  # 2.4
    verify = next(t["task"] for t in bot["tasks"] if t["task"]["name"] == "verify")
    loop = verify["actions"][0]["loop"]
    assert loop["loopCount"]["lit"] == STORY["verification"]["max_attempts"]


def test_data_actions_come_from_variables(bot):  # 6.3
    calls = [n["callData"] for n in walk(bot) if "callData" in n]
    assert calls
    for call in calls:
        assert list(call["category"]) == ["Test Category"]
        assert set(call["category"]["Test Category"]["dataAction"]) <= {"Test - verify", "Test - context"}


def test_answers_never_leave_the_bot(bot):  # 2.6, 3.2
    outputs = {v["stringVariable"]["name"] if "stringVariable" in v else v.get("booleanVariable", {}).get("name")
               for v in bot["variables"] if (v.get("stringVariable") or v.get("booleanVariable") or {}).get("isOutput")}
    assert outputs == {"Flow.out_intent", "Flow.out_route_queue", "Flow.out_verified", "Flow.out_patient_ref", "Flow.out_reason_code",
                       "Flow.out_procedure_id"}
    # No message, and no output assignment, uses a slot (the patient's answers).
    for node in walk(bot):
        if "communicate" in node:
            assert "Slot." not in json.dumps(node["communicate"])
        if "updateData" in node:
            for statement in node["updateData"]["statements"]:
                body = next(iter(statement.values()))
                # The one allowed exception: the procedure entity's value, an ID from the scenario's list.
                if body["variable"].startswith("Flow.out_") and body["variable"] != "Flow.out_procedure_id":
                    assert "Slot." not in json.dumps(body["value"])


def test_participant_data_is_exactly_the_documented_set(inbound):  # 3.1, 3.2
    names, values = set(), []
    for node in walk(inbound):
        if "setParticipantData" in node:
            for attr in node["setParticipantData"]["attributes"]:
                names.add(attr["attribute"]["name"]["lit"])
                values.append(json.dumps(attr["attribute"]["value"]))
    assert names == EXPECTED_ATTRIBUTES
    assert not any("Slot." in v for v in values)


def test_inbound_transfers_after_the_bot(inbound):  # 4.2, 4.3
    actions = [next(iter(a)) for a in inbound["states"][0]["state"]["actions"]]
    assert actions.index("callDigitalBotFlow") < actions.index("transferToAcd") < actions.index("disconnect")


@pytest.fixture(scope="module")
def inbound_self_service(tmp_path_factory):
    return render("inbound-message-flow.yaml.tftpl", INBOUND_SELF_SERVICE, tmp_path_factory.mktemp("inbound_ss"))["inboundShortMessage"]


def test_without_module_03_nothing_changes(inbound):  # module 03 requirement 4.2
    assert not any("Self-service request?" == n.get("decision", {}).get("name") for n in walk(inbound))


def test_self_service_runs_after_verification_and_before_the_transfer(inbound_self_service):  # module 03 design 2
    actions = [next(iter(a)) for a in inbound_self_service["states"][0]["state"]["actions"]]
    names = [a[next(iter(a))].get("name") for a in inbound_self_service["states"][0]["state"]["actions"]]
    assert names.index("Verified?") < names.index("Self-service request?") < actions.index("transferToAcd")
    gate = next(n["decision"] for n in walk(inbound_self_service) if n.get("decision", {}).get("name") == "Self-service request?")
    assert gate["condition"]["exp"].startswith("Flow.verified and (")
    calls = [n["callDigitalBotFlow"] for n in walk(inbound_self_service) if "callDigitalBotFlow" in n]
    assert "Test Self-Service Bot" in calls[1]["digitalBotFlow"]
    route = next(n["updateData"] for n in walk(inbound_self_service) if n.get("updateData", {}).get("name") == "Route to the handoff queue")
    assert '"Urgent (t)"' in route["statements"][0]["string"]["value"]["exp"]


def test_self_service_adds_no_participant_data(inbound_self_service):  # module 03 requirement 4.2
    names = {attr["attribute"]["name"]["lit"] for node in walk(inbound_self_service) if "setParticipantData" in node
             for attr in node["setParticipantData"]["attributes"]}
    assert names == EXPECTED_ATTRIBUTES


def test_self_service_marks_journey_step_2_before_the_ava(inbound_self_service):  # module 11 containment query
    gate = next(n["decision"] for n in walk(inbound_self_service) if n.get("decision", {}).get("name") == "Self-service request?")
    actions = gate["outputs"]["yes"]["actions"]
    assert [next(iter(a)) for a in actions[:3]] == ["setParticipantData", "sendResponse", "callDigitalBotFlow"]
    [attr] = actions[0]["setParticipantData"]["attributes"]
    assert attr["attribute"]["name"]["lit"] == "careconnect.journey_step" and attr["attribute"]["value"]["lit"] == "2"


def test_prompt_placeholders(bot):
    greeting = next(n["communicate"] for n in walk(bot) if "communicate" in n and n["communicate"]["name"] == "Greet the verified patient")
    assert "Flow.v_first_name" in greeting["communication"]["exp"]
    assert "{first_name}" not in greeting["communication"]["exp"]


@pytest.fixture(scope="module")
def inbound_red_flag(tmp_path_factory):
    return render("inbound-message-flow.yaml.tftpl", INBOUND_RED_FLAG, tmp_path_factory.mktemp("inbound_rf"))["inboundShortMessage"]


def test_red_flag_check_runs_first_and_transfers_without_verification(inbound_red_flag):  # module 05 follow-up (16 Nov 2026)
    first = inbound_red_flag["states"][0]["state"]["actions"][0]["decision"]
    assert first["name"] == "Red flag in the first message?"
    exp = first["condition"]["exp"]
    assert 'FindString(Lower(Message.Message.body), "sky is falling") >= 0' in exp
    assert '"can\'t stand"' in exp and " or " in exp
    actions = [next(iter(a)) for a in first["outputs"]["yes"]["actions"]]
    assert actions == ["setParticipantData", "sendResponse", "transferToAcd"]     # the transfer ends the flow
    assert "callDigitalBotFlow" not in json.dumps(first)          # no verification, no self-service
    assert '"Urgent (t)"' in first["outputs"]["yes"]["actions"][2]["transferToAcd"]["targetQueue"]["exp"]


def test_red_flag_routing_uses_only_the_documented_attributes(inbound_red_flag):
    first = inbound_red_flag["states"][0]["state"]["actions"][0]["decision"]
    attrs = {a["attribute"]["name"]["lit"]: a["attribute"]["value"]["lit"]
             for a in first["outputs"]["yes"]["actions"][0]["setParticipantData"]["attributes"]}
    assert set(attrs) <= EXPECTED_ATTRIBUTES
    assert attrs["careconnect.intent"] == "report_it" and attrs["careconnect.reason_code"] == "alarm"
    assert attrs["careconnect.verified"] == "false"


def test_without_red_flags_nothing_changes(inbound):
    assert not any(n.get("decision", {}).get("name") == "Red flag in the first message?" for n in walk(inbound))



# --------------------------------------------------------------------------- voice front door (Slice 4)

VOICE_STORY_INTENTS = [{**i, "voice_samples": ["parcel talk"] if i["id"] == "track_parcel" else []} for i in STORY["intents"]]
VOICE_BOT = {"flow_name": "Test Voice Bot", "description": "test", "tts_voice": "test-voice",
             "intents": VOICE_STORY_INTENTS, "fallback_intent": STORY["fallback_intent"],
             "prompts": {**STORY["prompts"], "voice_ask_intent": "Say what you need.", "voice_confirm_red_flag": "Alarm?"},
             "queues": STORY["queues"],
             "red_flags": ["sky is falling"], "red_flag_intent": "alarm_intent", "red_flag_patterns": ["{phrase}", "I see {phrase}"],
             "symptom_expression": "If(FindString(Lower(Session.LastCollectionUtterance), \"sky is falling\") >= 0, \"sky is falling\", \"\")"}
VOICE_CALL = {
    "flow_name": "Test Voice", "description": "test", "tts_voice": "test-voice", "greeting": "Hello.",
    "handoff": "Passing you on.", "failure": "Sorry.", "prompts": {**STORY["prompts"], "voice_retry_keys": "Again."},
    "bot_flow_name": "Test Voice Bot", "fallback_intent_id": "other", "unverified_queue": "Help Desk (t)",
    "red_flag": {**INBOUND_RED_FLAG["red_flag"], "voice_message": "You said {symptom}. Passing you on."},
    "not_understood": {"queue": "Urgent (t)", "reason_code": "huh", "message": "Passing you to someone."},
    "keypad": [{"factor": "birth_date", "digits": 8, "prompt": "Key your birthday.",
                "expression": "Substring(Flow.k_birth_date, 4, 4)"},
               {"factor": "postal_code", "digits": 5, "prompt": "Key your postcode.", "expression": "Flow.k_postal_code"}],
    "max_attempts": 2, "profile": "keyed", "data_action_category": "Test Category",
    "keypad_inter_digit_seconds": 5, "keypad_no_entry_seconds": 10,
    "data_actions": STORY["data_actions"]}


@pytest.fixture(scope="module")
def voice_bot(tmp_path_factory):
    return render("voice-bot-flow.yaml.tftpl", VOICE_BOT, tmp_path_factory.mktemp("vbot"))["botFlow"]


@pytest.fixture(scope="module")
def voice_call(tmp_path_factory):
    return render("voice-inbound-flow.yaml.tftpl", VOICE_CALL, tmp_path_factory.mktemp("vcall"))["inboundCall"]


def task(flow: dict, name: str) -> dict:
    return next(t["task"] for t in flow["tasks"] if t["task"]["name"] == name)


@pytest.mark.parametrize("template", ["voice-bot-flow.yaml.tftpl", "voice-inbound-flow.yaml.tftpl"])
def test_voice_templates_hold_no_story_wording(template):
    text = (FLOWS / template).read_text(encoding="utf-8").lower()
    quoted = " ".join(re.findall(r'"([^"\n]*)"', text))
    for word in STORY_WORDS:
        assert word not in quoted, f"{template} has story wording '{word}'"


def test_voice_bot_offers_every_intent_and_a_red_flag_intent(voice_bot):
    ask = voice_bot["bots"][0]["bot"]["actions"][0]["askForIntent"]
    assert [i["intent"]["name"] for i in ask["outputs"]["intents"]] == ["track_parcel", "speak_human", "alarm_intent"]
    assert "Say what you need." in ask["question"]["exp"]
    assert "Genesys Enhanced TTS" in voice_bot["supportedLanguages"]["en-us"]["textToSpeech"]
    nlu = {i["name"]: [u["segments"][0]["text"] for u in i["utterances"]]
           for i in voice_bot["settingsNaturalLanguageUnderstanding"]["nluDomainVersion"]["intents"]}
    assert "parcel talk" in nlu["track_parcel"]                       # voice_samples train the voice bot
    assert nlu["alarm_intent"] == ["sky is falling", "I see sky is falling"]


def test_voice_bot_sends_misunderstood_callers_out(voice_bot):
    outputs = voice_bot["bots"][0]["bot"]["actions"][0]["askForIntent"]["outputs"]
    assert outputs["noIntent"]["enabled"] and outputs["maxNoInputs"]["enabled"]
    defaults = {v["booleanVariable"]["name"]: v["booleanVariable"]["initialValue"]["lit"]
                for v in voice_bot["variables"] if "booleanVariable" in v}
    assert defaults == {"Flow.out_red_flag": False, "Flow.out_understood": False}


def test_voice_bot_checks_what_was_said_for_red_flags(voice_bot):
    t = task(voice_bot, "intent_track_parcel")
    find = next(a["updateData"] for a in t["actions"] if a.get("updateData", {}).get("name") == "Find a red-flag phrase in what they said")
    assert find["statements"][0]["string"]["variable"] == "Flow.out_symptom"
    assert "Session.LastCollectionUtterance" in find["statements"][0]["string"]["value"]["exp"]
    check = next(a["decision"] for a in t["actions"] if "decision" in a)
    assert check["condition"]["exp"] == 'Flow.out_symptom != ""'
    assert "Verify" not in json.dumps(voice_bot)                       # verification lives in the call flow


def test_voice_call_routes_red_flags_and_misunderstood_callers_before_verifying(voice_call):
    main = [a[next(iter(a))]["name"] for a in task(voice_call, "Main")["actions"]]
    assert main.index("Voice front door bot") < main.index("Red flag?") < main.index("Understood?") < main.index("Verify the caller")
    red = task(voice_call, "Red flag")["actions"]
    assert red[-2]["transferToAcd"]["targetQueue"]["lit"]["name"] == "Urgent (t)"
    lost = task(voice_call, "Not understood")["actions"]
    attrs = {a["attribute"]["name"]["lit"]: a["attribute"]["value"]["lit"] for a in lost[0]["setParticipantData"]["attributes"]}
    assert attrs["careconnect.reason_code"] == "huh" and lost[-2]["transferToAcd"]["targetQueue"]["lit"]["name"] == "Urgent (t)"


def test_voice_verification_is_keyed_and_uses_the_profile(voice_call):
    loop = task(voice_call, "Verify")["actions"][0]["loop"]
    actions = loop["outputs"]["loop"]["actions"]
    keyed = [a["collectInput"] for a in actions if "collectInput" in a]
    assert [(k["inputData"], k["digits"]["exact"]) for k in keyed] == [("Flow.k_birth_date", 8), ("Flow.k_postal_code", 5)]
    # A missing or short entry is a retry, never a call to the EHR (and never an error that ends verification).
    complete = next(a["decision"] for a in actions if a.get("decision", {}).get("name") == "Every entry complete?")
    assert complete["condition"]["exp"] == "Length(Flow.k_birth_date) == 8 and Length(Flow.k_postal_code) == 5"
    ready = next(a["decision"] for a in actions if a.get("decision", {}).get("name") == "Ready to verify?")
    assert "callData" in ready["outputs"]["yes"]["actions"][0]
    assert voice_call["settingsActionDefaults"]["collectInput"]["noEntryTimeout"]["lit"]["seconds"] == 10
    call = ready["outputs"]["yes"]["actions"][0]["callData"]
    inputs = call["category"]["Test Category"]["dataAction"]["Test - verify"]["inputs"]
    assert inputs["profile"] == {"lit": "keyed"} and set(inputs) == {"birth_date", "postal_code", "profile"}
    assert loop["loopCount"]["lit"] == 2


def test_voice_keyed_answers_never_leave_the_flow(voice_call):
    for node in walk(voice_call):
        for key in ("playAudio", "setParticipantData"):
            if key in node:
                assert "Flow.k_" not in json.dumps(node[key])
        if "transferToAcd" in node:
            assert "Flow.k_" not in json.dumps(node["transferToAcd"])


def test_voice_bot_confirms_with_scenario_wording_not_intent_ids(voice_bot):
    confirms = {s["intent"]["name"]: s["intent"]["confirmation"]["exp"] for s in voice_bot["settingsBotFlow"]["intentSettings"]}
    assert set(confirms) == {"track_parcel", "speak_human", "alarm_intent"}
    assert "Alarm?" in confirms["alarm_intent"] and "alarm_intent" not in confirms["alarm_intent"]
    assert all("task" not in s["intent"] for s in voice_bot["settingsBotFlow"]["intentSettings"])


def test_voice_red_flag_names_the_symptom(voice_call):
    say = task(voice_call, "Red flag")["actions"][1]["playAudio"]["audio"]["exp"]
    assert '"You said " + Flow.symptom + ". Passing you on."' in say and '"Passing you to someone now."' in say


def test_voice_call_attaches_the_documented_data(voice_call):
    names = {attr["attribute"]["name"]["lit"] for node in walk(voice_call) if "setParticipantData" in node
             for attr in node["setParticipantData"]["attributes"]}
    assert names == EXPECTED_ATTRIBUTES | {"careconnect.channel"}
def test_voice_flow_republishes_when_a_queue_is_recreated():
    # The voice flow transfers to literal queue names, which Archy resolves to IDs at publish time.
    # Its update trigger must include the queue IDs, so a recreated queue (same name, new ID) republishes it.
    voice_tf = (MODULE / "infra" / "voice.tf").read_text(encoding="utf-8")
    block = voice_tf.split('resource "genesyscloud_flow" "voice"', 1)[1].split("\n}", 1)[0]
    trigger = block.split("update_trigger_hash", 1)[1].split("\n  #", 1)[0]
    assert "local_file.voice_flow[0].content" in trigger
    assert "genesyscloud_routing_queue.queue[k].id" in trigger

# ---- the procedure is detected once, as an ID, and passed on (no free text)
def test_procedure_entity_is_a_list_built_from_the_scenario(bot):
    nlu = bot["settingsNaturalLanguageUnderstanding"]["nluDomainVersion"]
    [entity_type] = nlu["entityTypes"]
    assert entity_type["mechanism"]["type"] == "List" and entity_type["mechanism"]["restricted"] is True
    items = {i["value"]: i["synonyms"] for i in entity_type["mechanism"]["items"]}
    assert items == {"crate_small": ["small crate", "little crate"], "crate_large": ["large crate"]}   # values are IDs
    assert {"name": "procedure", "type": entity_type["name"]} in nlu["entities"]
    intents = {i["name"]: i for i in nlu["intents"]}
    assert intents["track_parcel"]["entityNameReferences"] == ["procedure"]
    assert intents["speak_human"]["entityNameReferences"] == []
    # Training phrases carry the entity: 2 templates x 3 names, each with the entity segment.
    tagged = [u for u in intents["track_parcel"]["utterances"] if any("entity" in s for s in u["segments"])]
    assert len(tagged) == 6
    assert {"text": "small crate", "entity": {"name": "procedure"}} in tagged[0]["segments"]
def test_bot_outputs_only_the_procedure_id(bot):
    var = next(v["stringVariable"] for v in bot["variables"] if v.get("stringVariable", {}).get("name") == "Flow.out_procedure_id")
    assert var["isOutput"] is True and var["initialValue"]["lit"] == ""
    tasks = {t["task"]["name"]: t["task"] for t in bot["tasks"]}
    sets = lambda task: [n for n in walk(task) if n.get("updateData", {}).get("name") == "Record the procedure ID"]  # noqa: E731
    [update] = sets(tasks["intent_track_parcel"])
    assert "Slot.procedure" in update["updateData"]["statements"][0]["string"]["value"]["exp"]
    assert sets(tasks["intent_speak_human"]) == [] and sets(tasks["intent_fallback"]) == []
def test_no_procedure_entity_without_templates(tmp_path):
    story = {**STORY, "procedure_slot": False, "procedure_items": [],
             "intents": [{k: v for k, v in i.items() if k != "procedure_templates"} for i in STORY["intents"]]}
    nlu = render("bot-flow.yaml.tftpl", story, tmp_path)["digitalBot"]["settingsNaturalLanguageUnderstanding"]["nluDomainVersion"]
    assert nlu["entityTypes"] == [] and all(e["name"] != "procedure" for e in nlu["entities"])
def test_inbound_passes_the_intent_and_procedure_id_only(inbound_self_service):
    call = [n["callDigitalBotFlow"] for n in walk(inbound_self_service) if "callDigitalBotFlow" in n][1]
    inputs = call["digitalBotFlow"]["Test Self-Service Bot"]["ver_latestPublished"]["inputs"]
    assert inputs == {"Flow.patient_ref": {"exp": "Flow.patient_ref"}, "Flow.conversation_id": {"exp": "Message.ConversationId"},
                      "Flow.intent": {"exp": "Flow.intent"}, "Flow.procedure_id": {"exp": "Flow.procedure_id"}}   # IDs only, no Message.Message.body
    bot_call = next(n["callDigitalBotFlow"] for n in walk(inbound_self_service) if "callDigitalBotFlow" in n)
    outputs = bot_call["digitalBotFlow"]["Test Bot"]["ver_latestPublished"]["outputs"]
    assert outputs["Flow.out_procedure_id"] == {"var": "Flow.procedure_id"}
def test_message_before_the_assistant_comes_from_the_scenario(inbound_self_service, inbound):
    gate = next(n["decision"] for n in walk(inbound_self_service) if n.get("decision", {}).get("name") == "Self-service request?")
    actions = gate["outputs"]["yes"]["actions"]
    assert [next(iter(a)) for a in actions[:3]] == ["setParticipantData", "sendResponse", "callDigitalBotFlow"]
    assert "The helper will look at that." in actions[1]["sendResponse"]["messageBody"]["exp"]
    assert not any(n.get("sendResponse", {}).get("name") == "Say the assistant is next" for n in walk(inbound))
