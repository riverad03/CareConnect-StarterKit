"""Sentiment and clinical entities for one utterance. Calls Comprehend and Comprehend Medical in parallel.

What's kept from Comprehend Medical: medications, medical conditions (with the
symptom / sign / diagnosis traits) and tests or treatments, above a confidence
threshold. Protected health information (names, dates, addresses, IDs) is
dropped here and never stored as an entity.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Optional

KEPT_CATEGORIES = ("MEDICATION", "MEDICAL_CONDITION", "TEST_TREATMENT_PROCEDURE")
KEPT_TRAITS = ("SYMPTOM", "SIGN", "DIAGNOSIS", "NEGATION")
MIN_CONFIDENCE = 0.6
SENTIMENT_MAX_BYTES = 5000       # Comprehend DetectSentiment limit
MEDICAL_MAX_BYTES = 20000        # Comprehend Medical DetectEntitiesV2 limit


@dataclass
class Insight:
    sentiment: Optional[dict] = None           # {"label": "NEGATIVE", "scores": {...}}; patient utterances only
    entities: list[dict] = field(default_factory=list)
    truncated: bool = False

    def entity_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for e in self.entities:
            counts[e["category"]] = counts.get(e["category"], 0) + 1
        return counts


def _truncate(text: str, limit: int) -> tuple[str, bool]:
    raw = text.encode("utf-8")
    if len(raw) <= limit:
        return text, False
    return raw[:limit].decode("utf-8", errors="ignore"), True


def keep_entities(response: dict, min_confidence: float = MIN_CONFIDENCE) -> list[dict]:
    kept = []
    for e in response.get("Entities", []):
        if e.get("Category") not in KEPT_CATEGORIES or float(e.get("Score", 0)) < min_confidence:
            continue
        kept.append({
            "category": e["Category"], "type": e.get("Type", ""), "text": e.get("Text", ""),
            "score": round(float(e["Score"]), 3),
            "traits": sorted({t["Name"] for t in e.get("Traits", []) if t.get("Name") in KEPT_TRAITS and float(t.get("Score", 0)) >= min_confidence}),
        })
    return kept


class Analyzer:
    def __init__(self, comprehend: Any, medical: Any, min_confidence: float = MIN_CONFIDENCE, pool: Optional[ThreadPoolExecutor] = None):
        self.comprehend = comprehend
        self.medical = medical
        self.min_confidence = min_confidence
        self.pool = pool or ThreadPoolExecutor(max_workers=4)

    def _sentiment(self, text: str) -> dict:
        r = self.comprehend.detect_sentiment(Text=text, LanguageCode="en")
        scores = r.get("SentimentScore", {})
        return {"label": r["Sentiment"], "scores": {k.lower(): round(float(v), 4) for k, v in scores.items()}}

    def _entities(self, text: str) -> list[dict]:
        return keep_entities(self.medical.detect_entities_v2(Text=text), self.min_confidence)

    def analyze(self, text: str, patient: bool) -> Insight:
        """Both services at once; sentiment only for the patient's utterances."""
        medical_text, cut_medical = _truncate(text, MEDICAL_MAX_BYTES)
        sentiment_text, cut_sentiment = _truncate(text, SENTIMENT_MAX_BYTES)
        entities_future = self.pool.submit(self._entities, medical_text)
        sentiment = self._sentiment(sentiment_text) if patient else None
        return Insight(sentiment=sentiment, entities=entities_future.result(),
                       truncated=cut_medical or (patient and cut_sentiment))
