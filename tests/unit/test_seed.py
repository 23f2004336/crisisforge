"""The shipped extraction seed: valid submissions, no human decisions, no contact details."""

import json
import re
from pathlib import Path

from crisisforge_core.assumptions.schema import AssumptionSubmission
from crisisforge_core.ingest.redact import pii_indices

SEED = Path(__file__).resolve().parents[2] / "data" / "seed" / "leon_valley_tx_extraction.json"


def test_seed_is_valid_and_carries_no_decisions_or_contacts():
    seed = json.loads(SEED.read_text(encoding="utf-8"))
    items = seed["assumptions"]
    assert [i["assumption_id"] for i in items] == list(range(1, len(items) + 1))
    for i in items:
        assert set(i) == {"assumption_id", "payload"}            # no status, reviewer, location or route
        sub = AssumptionSubmission.model_validate(i["payload"])
        for text in (sub.statement, sub.subject, sub.quote):
            assert not pii_indices(text.split()), (i["assumption_id"], text)
            assert not re.search(r"\d{3}-\d{4}|@", text)
