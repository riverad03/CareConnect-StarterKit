"""Passage index (spec 04-evidence-investigation, task 2.4): scoped lexical search.
Runs against the in-memory index and against DynamoDB on a moto table. Self-contained (E2).
"""
from __future__ import annotations
import json
import boto3
import pytest
from moto import mock_aws
from investigation.index import DynamoPassageIndex, InvalidCursor, MAX_LIMIT, MemoryPassageIndex, forms, terms
from investigation.ingest import ingest
A = "sk_" + "0123456789abcdef" * 2  # pragma: allowlist secret (a made-up subject key)
B = "sk_" + "fedcba9876543210" * 2  # pragma: allowlist secret (a made-up subject key)
@pytest.fixture(params=["memory", "dynamodb"])
def index(request, monkeypatch):
    if request.param == "memory":
        yield MemoryPassageIndex()
        return
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with mock_aws():
        client = boto3.client("dynamodb", region_name="us-east-1")
        client.create_table(TableName="investigation", BillingMode="PAY_PER_REQUEST",
                            KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
                            AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}, {"AttributeName": "sk", "AttributeType": "S"}])
        yield DynamoPassageIndex("investigation", client)
        return
def add(index, text, doc_id="note_one", version=1, subject=A, source_type="progress_note", date="2025-11-02"):
    canonical, manifest = ingest(doc_id, version, subject, source_type, date, text)
    return index.add(manifest, canonical)
def ids(hits):
    return [(h.doc_id, h.version, h.passage_id) for h in hits]
# ------------------------------------------------------------------ terms
def test_terms_are_lowercase_words_without_stopwords_or_single_letters():
    assert terms("The Patient has Osteoarthritis of the KNEE, a 2nd-degree case_x.") == frozenset(
        {"patient", "osteoarthritis", "knee", "2nd", "degree", "case"})
def test_terms_ignore_case_accents_composition_and_punctuation():
    assert terms("Caf\u00e9, CAFE\u0301!") == frozenset({"caf\u00e9"})
    assert terms("...") == frozenset() and terms("") == frozenset() and terms("a an the of") == frozenset()
# ------------------------------------------------------------------ ranking and filters
def test_more_shared_words_rank_first_then_newer_then_a_fixed_order(index):
    add(index, "knee pain noted.", doc_id="note_a", date="2025-01-01")
    add(index, "knee osteoarthritis confirmed by imaging.", doc_id="note_b", date="2025-03-01")
    add(index, "knee osteoarthritis follow up.", doc_id="note_c", date="2025-06-01")
    hits, _ = index.search(A, "knee osteoarthritis")
    assert ids(hits) == [("note_c", 1, "p1"), ("note_b", 1, "p1"), ("note_a", 1, "p1")]
    assert [h.score for h in hits] == [2, 2, 1]
def test_every_version_is_searchable_so_a_correction_can_be_found(index):
    add(index, "knee osteoarthritis diagnosed.", version=1, date="2025-01-01")
    add(index, "knee osteoarthritis diagnosis withdrawn.", version=2, date="2025-02-01")
    hits, _ = index.search(A, "osteoarthritis knee")
    assert [(h.version, h.date) for h in hits] == [(2, "2025-02-01"), (1, "2025-01-01")]
def test_source_types_filter(index):
    add(index, "knee osteoarthritis.", doc_id="note_a", source_type="progress_note")
    add(index, "knee osteoarthritis.", doc_id="ref_a", source_type="referral")
    assert ids(index.search(A, "knee", source_types=["referral"])[0]) == [("ref_a", 1, "p1")]
    assert len(index.search(A, "knee", source_types=["referral", "progress_note"])[0]) == 2
    assert index.search(A, "knee", source_types=["lab"])[0] == []
def test_a_hit_points_at_the_passage_not_at_text(index):
    add(index, "Intro.\n\nKnee osteoarthritis here.")
    (hit,), _ = index.search(A, "osteoarthritis")
    assert (hit.passage_id, hit.start, hit.end) == ("p2", 8, 33) and not hasattr(hit, "text")
def test_a_query_matches_whole_words_only(index):
    add(index, "osteoarthritis of the knee.")
    assert index.search(A, "arthritis")[0] == [] and index.search(A, "osteo")[0] == []
# ------------------------------------------------------------------ scope: one subject at a time (T08)
def test_a_search_never_returns_another_subjects_passage(index):
    add(index, "knee osteoarthritis confirmed.", subject=A, doc_id="note_a")
    add(index, "knee osteoarthritis confirmed.", subject=B, doc_id="note_b")
    assert ids(index.search(A, "knee osteoarthritis")[0]) == [("note_a", 1, "p1")]
    assert ids(index.search(B, "knee osteoarthritis")[0]) == [("note_b", 1, "p1")]
def test_a_crafted_query_can_not_reach_another_subject(index):
    add(index, "secret finding here.", subject=B, doc_id="note_b")
    for query in (f"secret {B}", f"SUBJECT#{B} secret", "secret OR sk_", "* secret", "secret' OR '1'='1"):
        assert index.search(A, query)[0] == []
def test_an_unknown_subject_finds_nothing(index):
    add(index, "knee osteoarthritis.")
    assert index.search("sk_" + "1" * 32, "knee")[0] == []
def test_the_same_document_id_for_two_subjects_stays_separate(index):
    add(index, "left knee noted.", subject=A)
    add(index, "right shoulder noted.", subject=B)
    assert [h.passage_id for h in index.search(A, "knee")[0]] == ["p1"] and index.search(A, "shoulder")[0] == []
# ------------------------------------------------------------------ paging
def seven(index):
    for n in range(7):
        add(index, "knee osteoarthritis note.", doc_id=f"note_{n}", date=f"2025-0{n + 1}-01")
def test_pages_cover_every_hit_once_and_end(index):
    seven(index)
    seen, cursor, pages = [], None, 0
    while True:
        hits, cursor = index.search(A, "knee osteoarthritis", limit=3, cursor=cursor)
        seen += ids(hits)
        pages += 1
        if cursor is None:
            break
    assert pages == 3 and len(seen) == 7 and len(set(seen)) == 7
    assert seen == ids(index.search(A, "knee osteoarthritis", limit=MAX_LIMIT)[0])      # the same order as one big page
def test_a_cursor_only_works_for_the_search_that_made_it(index):
    seven(index)
    _, cursor = index.search(A, "knee osteoarthritis", limit=3)
    with pytest.raises(InvalidCursor):
        index.search(A, "osteoarthritis", limit=3, cursor=cursor)                          # another query
    with pytest.raises(InvalidCursor):
        index.search(A, "knee osteoarthritis", source_types=["referral"], limit=3, cursor=cursor)   # another filter
    assert len(index.search(A, "osteoarthritis knee", limit=3, cursor=cursor)[0]) == 3     # same words, any order: same search
@pytest.mark.parametrize("cursor", ["", "not-a-cursor", "e30", "eyJvIjogLTEsICJxIjogIngifQ", "AAAA"])
def test_a_bad_cursor_is_refused(index, cursor):
    seven(index)
    with pytest.raises(InvalidCursor):
        index.search(A, "knee osteoarthritis", limit=3, cursor=cursor or "x")
@pytest.mark.parametrize("limit", [0, -1, MAX_LIMIT + 1, True, 2.5, "3"])
def test_limit_must_be_a_small_whole_number(index, limit):
    with pytest.raises(ValueError, match="limit"):
        index.search(A, "knee", limit=limit)
@pytest.mark.parametrize("query", ["", "   ", "the of and", "a", "!!!", None])
def test_a_query_needs_searchable_words(index, query):
    with pytest.raises(ValueError, match="searchable"):
        index.search(A, query)
# ------------------------------------------------------------------ adding
def test_adding_twice_changes_nothing(index):
    assert add(index, "knee osteoarthritis.") == 1
    assert add(index, "knee osteoarthritis.") == 1
    assert len(index.search(A, "knee")[0]) == 1
def test_a_passage_with_no_searchable_words_is_not_indexed(index):
    assert add(index, "knee osteoarthritis.\n\n... !!! ...\n\nthe of a") == 1
def test_the_index_keeps_words_not_sentences():
    """Looks inside the DynamoDB items: no passage text, no run of words in order."""
    with mock_aws():
        import os
        os.environ.update(AWS_ACCESS_KEY_ID="testing", AWS_SECRET_ACCESS_KEY="testing", AWS_DEFAULT_REGION="us-east-1")
        client = boto3.client("dynamodb", region_name="us-east-1")
        client.create_table(TableName="t", BillingMode="PAY_PER_REQUEST",
                            KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
                            AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}, {"AttributeName": "sk", "AttributeType": "S"}])
        sentence = "The knee osteoarthritis was confirmed by the orthopedic specialist"
        add(DynamoPassageIndex("t", client), sentence)
        stored = json.dumps(client.scan(TableName="t")["Items"])
        assert sentence not in stored and "knee osteoarthritis" not in stored and "confirmed by" not in stored
        assert "orthopedic" in stored            # the words are there: a bag of terms

# ------------------------------------------------------------------ plural and singular
def test_a_query_word_finds_its_plural_and_its_singular(index):
    add(index, "The patient has focal seizures on EEG.", doc_id="note_a")
    add(index, "I find no seizure activity.", doc_id="note_b")
    assert {h.doc_id for h in index.search(A, "seizure")[0]} == {"note_a", "note_b"}
    assert {h.doc_id for h in index.search(A, "seizures")[0]} == {"note_a", "note_b"}
def test_a_query_word_counts_once_whichever_form_matched(index):
    add(index, "seizure seizures noted.", doc_id="note_a")
    add(index, "seizure noted.", doc_id="note_b")
    hits, _ = index.search(A, "seizure")
    assert [h.score for h in hits] == [1, 1]
def test_plural_matching_stays_inside_the_subject(index):
    add(index, "focal seizures.", subject=B)
    assert index.search(A, "seizure")[0] == []
def test_forms_are_only_the_plain_plural_and_singular():
    assert forms("seizure") == {"seizure", "seizures"} and forms("seizures") == {"seizures", "seizure", "seizuress"}
    assert forms("studies") >= {"studies", "study"} and forms("study") >= {"study", "studies"}
    assert "glas" not in forms("glass") and "ct" not in forms("cts")
