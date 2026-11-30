from __future__ import annotations

import copy
import json
import unittest

from scripts.evidence_provenance import deterministic_source_id
from scripts.source_identity_provenance import (
    CONFLICT,
    CONSISTENT,
    INCOMPLETE,
    INPUT_INVALID,
    MATCH,
    MISSING,
    NO_REFERENCES,
    REFERENCE_CONFLICT,
    REFERENCE_FIELD_MISSING,
    ROW_INVALID,
    SOURCE_CONFLICT,
    SOURCE_FIELD_INVALID,
    SOURCE_FIELD_MISSING,
    SOURCE_ID_COLLISION,
    SOURCE_IDENTITY_FIELDS,
    SOURCE_ID_MISMATCH,
    SOURCE_ID_MISSING,
    SOURCE_NOT_REGISTERED,
    SOURCE_REF_MISMATCH,
    SOURCE_UNVERIFIED,
    check_source_identity_provenance,
)

# Synthetic sources only (no real company data or URLs).
SOURCE_A = {
    "source_type": "IR",
    "publisher": "Synthetic Corp",
    "published_at": "2026-05-12T15:00:00+09:00",
    "canonical_ref": "synthetic://ir/2026-q4-results",
}
SOURCE_B = {
    "source_type": "NEWS",
    "publisher": "Synthetic Wire",
    "published_at": "2026-05-13T08:30:00Z",
    "canonical_ref": "synthetic://news/0001",
}


def with_id(source: dict, **overrides) -> dict:
    row = {**source, **overrides}
    if "source_id" not in overrides:
        row["source_id"] = deterministic_source_id(**{k: row[k] for k in SOURCE_IDENTITY_FIELDS}, content_hash=row.get("content_hash"))
    return row


ID_A = with_id(SOURCE_A)["source_id"]
ID_B = with_id(SOURCE_B)["source_id"]


def ref(ref_id: str = "ev-1", source_id: str | None = ID_A, **overrides) -> dict:
    row = {"ref_id": ref_id, "source_id": source_id, "entity_type": "SECURITY", "entity_id": "9001"}
    row.update(overrides)
    return row


def codes(result: dict) -> list[str]:
    return [reason["reason"] for reason in result["reasons"]]


def check(sources=None, references=None) -> dict:
    return check_source_identity_provenance(
        sources=[with_id(SOURCE_A), with_id(SOURCE_B)] if sources is None else sources,
        references=[ref(), ref("ev-2", ID_B, source_ref=SOURCE_B["canonical_ref"])] if references is None else references,
    )


class SourceIdentityProvenanceTests(unittest.TestCase):
    # --- normal ------------------------------------------------------------

    def test_consistent_sources_and_references_match(self):
        result = check()
        self.assertEqual(CONSISTENT, result["status"])
        self.assertEqual([], result["reasons"])
        self.assertEqual([MATCH, MATCH], [e["state"] for e in result["sources"]])
        self.assertEqual([MATCH, MATCH], [e["state"] for e in result["references"]])
        self.assertEqual({"MATCH": 2, "MISSING": 0, "CONFLICT": 0}, result["counts"]["references"])

    def test_equivalent_timestamp_spelling_keeps_same_identity(self):
        # The canonical id normalizes instants; the supplied id still matches.
        same_instant = with_id(SOURCE_B, published_at="2026-05-13T17:30:00+09:00", source_id=ID_B)
        result = check(sources=[with_id(SOURCE_A), same_instant])
        self.assertEqual(CONSISTENT, result["status"])

    def test_identical_duplicate_rows_are_not_a_conflict(self):
        result = check(
            sources=[with_id(SOURCE_A), with_id(SOURCE_A), with_id(SOURCE_B)],
            references=[ref(), ref()],
        )
        self.assertEqual(CONSISTENT, result["status"])

    # --- missing -------------------------------------------------------------

    def test_missing_source_id_is_not_filled_in(self):
        row = dict(SOURCE_A)  # recomputable, but no source_id supplied
        result = check(sources=[row, with_id(SOURCE_B)], references=[ref("ev-2", ID_B)])
        self.assertEqual(INCOMPLETE, result["status"])
        self.assertEqual([SOURCE_ID_MISSING], codes(result))
        self.assertIsNone(result["sources"][0]["source_id"])
        self.assertNotIn(ID_A, json.dumps(result))

    def test_missing_or_blank_source_fields_cannot_be_verified(self):
        for broken in ({"publisher": None}, {"publisher": ""}, {"publisher": " Synthetic Corp"}, {"canonical_ref": 7}):
            with self.subTest(broken=broken):
                row = {**with_id(SOURCE_A), **broken}
                result = check(sources=[row, with_id(SOURCE_B)])
                self.assertEqual(INCOMPLETE, result["status"])
                self.assertIn(SOURCE_FIELD_MISSING, codes(result))
                self.assertEqual(MISSING, result["sources"][0]["state"])
                # The reference to the unverifiable source is not a match.
                self.assertEqual(MISSING, result["references"][0]["state"])
                self.assertIn(SOURCE_UNVERIFIED, codes(result))

    def test_invalid_source_fields_cannot_be_verified(self):
        for broken in ({"published_at": "2026-05-12T15:00:00"}, {"source_type": "BLOG"}, {"content_hash": 123}):
            with self.subTest(broken=broken):
                row = {**with_id(SOURCE_A), **broken}
                result = check(sources=[row, with_id(SOURCE_B)])
                self.assertEqual(INCOMPLETE, result["status"])
                self.assertIn(SOURCE_FIELD_INVALID, codes(result))
                self.assertNotIn(SOURCE_ID_MISMATCH, codes(result))

    def test_reference_without_source_id_is_not_matched_by_source_ref(self):
        result = check(references=[ref(source_id=None, source_ref=SOURCE_A["canonical_ref"])])
        self.assertEqual(INCOMPLETE, result["status"])
        self.assertEqual([REFERENCE_FIELD_MISSING], codes(result))
        self.assertEqual(["source_id"], result["reasons"][0]["fields"])
        self.assertIsNone(result["references"][0]["source_id"])

    def test_unregistered_source_id(self):
        result = check(references=[ref(source_id="source:000000000000000000000000")])
        self.assertEqual(INCOMPLETE, result["status"])
        self.assertEqual([SOURCE_NOT_REGISTERED], codes(result))

    def test_no_references_is_incomplete(self):
        result = check(references=[])
        self.assertEqual(INCOMPLETE, result["status"])
        self.assertEqual([NO_REFERENCES], codes(result))

    # --- article year is never a security code --------------------------------

    def test_article_year_is_not_used_as_security_code(self):
        row = ref(entity_id=None, title="Synthetic Corp 2026年3月期 決算短信", summary="2026年の業績")
        result = check(references=[row])
        self.assertEqual(INCOMPLETE, result["status"])
        self.assertEqual([REFERENCE_FIELD_MISSING], codes(result))
        self.assertEqual(["entity_id"], result["reasons"][0]["fields"])
        entry = result["references"][0]
        self.assertIsNone(entry["entity_id"])
        self.assertNotIn("title", entry)
        self.assertNotIn("2026", json.dumps(result["references"]))

    def test_numeric_entity_id_is_not_accepted(self):
        result = check(references=[ref(entity_id=2026)])
        self.assertEqual(INCOMPLETE, result["status"])
        self.assertEqual(["entity_id"], result["reasons"][0]["fields"])

    def test_explicit_entity_id_is_kept_exactly(self):
        result = check(references=[ref(entity_id="2026")])  # explicit string code is the caller's fact
        self.assertEqual(CONSISTENT, result["status"])
        self.assertEqual("2026", result["references"][0]["entity_id"])
        self.assertEqual(INCOMPLETE, check(references=[ref(entity_id=" 9001")])["status"])

    # --- conflicts -------------------------------------------------------------

    def test_supplied_source_id_differs_from_canonical_identity(self):
        row = with_id(SOURCE_A, source_id=ID_B)
        result = check(sources=[row], references=[ref(source_id=ID_B)])
        self.assertEqual(CONFLICT, result["status"])
        self.assertIn(SOURCE_ID_MISMATCH, codes(result))
        self.assertEqual(ID_A, result["sources"][0]["reasons"][0]["expected_source_id"])
        self.assertIn(SOURCE_CONFLICT, codes(result))
        self.assertEqual(CONFLICT, result["references"][0]["state"])

    def test_same_source_id_with_different_metadata_collides(self):
        other = {**with_id(SOURCE_A), "publisher": "Synthetic Corp Holdings"}
        result = check(sources=[with_id(SOURCE_A), other, with_id(SOURCE_B)])
        self.assertEqual(CONFLICT, result["status"])
        self.assertIn(SOURCE_ID_COLLISION, codes(result))
        self.assertEqual(CONFLICT, result["sources"][0]["state"])
        self.assertEqual(MATCH, result["sources"][2]["state"])
        self.assertEqual([CONFLICT, MATCH], [e["state"] for e in result["references"]])

    def test_content_hash_distinguishes_replaced_document(self):
        replaced = with_id(SOURCE_A, content_hash="sha256:synthetic-v2")
        self.assertNotEqual(ID_A, replaced["source_id"])
        self.assertEqual(CONSISTENT, check(sources=[with_id(SOURCE_A), replaced, with_id(SOURCE_B)])["status"])
        mislabeled = {**replaced, "source_id": ID_A}
        result = check(sources=[with_id(SOURCE_A), mislabeled, with_id(SOURCE_B)])
        self.assertEqual(CONFLICT, result["status"])
        self.assertIn(SOURCE_ID_COLLISION, codes(result))

    def test_reference_source_ref_differs_from_registered_canonical_ref(self):
        result = check(references=[ref(source_ref="synthetic://ir/other")])
        self.assertEqual(CONFLICT, result["status"])
        self.assertEqual([SOURCE_REF_MISMATCH], codes(result))
        self.assertEqual(SOURCE_A["canonical_ref"], result["reasons"][0]["canonical_ref"])

    def test_same_ref_id_with_different_content(self):
        result = check(references=[ref(), ref(entity_id="9002")])
        self.assertEqual(CONFLICT, result["status"])
        self.assertEqual([REFERENCE_CONFLICT, REFERENCE_CONFLICT], codes(result))
        self.assertEqual([0, 1], result["reasons"][0]["indexes"])

    def test_conflict_wins_over_missing(self):
        result = check(references=[ref(source_ref="synthetic://ir/other"), ref("ev-3", source_id=None)])
        self.assertEqual(CONFLICT, result["status"])

    # --- invalid input / contract properties ----------------------------------

    def test_invalid_inputs_are_incomplete_not_errors(self):
        result = check_source_identity_provenance(sources=None, references="ev-1")
        self.assertEqual(INCOMPLETE, result["status"])
        self.assertEqual([INPUT_INVALID, INPUT_INVALID], codes(result))
        result = check(sources=["x", with_id(SOURCE_A)], references=[7, ref()])
        self.assertEqual(INCOMPLETE, result["status"])
        self.assertEqual([ROW_INVALID, ROW_INVALID], codes(result))
        # Only invalid reference rows: the rows are reported, not "no references".
        result = check(references=[7, "ev-1"])
        self.assertEqual(INCOMPLETE, result["status"])
        self.assertEqual([ROW_INVALID, ROW_INVALID], codes(result))
        self.assertNotIn(NO_REFERENCES, codes(result))

    def test_inputs_not_mutated_and_deterministic(self):
        sources = [with_id(SOURCE_A), dict(SOURCE_B)]
        references = [ref(title="2026年"), ref("ev-2", ID_B)]
        frozen = copy.deepcopy((sources, references))
        first = check_source_identity_provenance(sources=sources, references=references)
        self.assertEqual(frozen, (sources, references))
        self.assertEqual(first, check_source_identity_provenance(sources=sources, references=references))

    # --- review 6113055746 regressions -----------------------------------

    def test_same_instant_with_different_offsets_is_not_a_collision(self):
        # Same source_id, same instant, two offset spellings in ONE input.
        utc_row = with_id(SOURCE_B)
        jst_row = with_id(SOURCE_B, published_at="2026-05-13T17:30:00+09:00", source_id=ID_B)
        result = check(sources=[with_id(SOURCE_A), utc_row, jst_row])
        self.assertEqual(CONSISTENT, result["status"])
        self.assertNotIn(SOURCE_ID_COLLISION, codes(result))
        self.assertEqual([MATCH, MATCH, MATCH], [e["state"] for e in result["sources"]])
        # The raw spellings are shown as supplied, not rewritten.
        self.assertEqual(
            ["2026-05-13T08:30:00Z", "2026-05-13T17:30:00+09:00"],
            [e["published_at"] for e in result["sources"][1:]],
        )

    def test_different_instants_with_same_source_id_still_collide(self):
        other = with_id(SOURCE_B, published_at="2026-05-13T18:30:00+09:00", source_id=ID_B)
        result = check(sources=[with_id(SOURCE_A), with_id(SOURCE_B), other])
        self.assertEqual(CONFLICT, result["status"])
        self.assertIn(SOURCE_ID_COLLISION, codes(result))

    def test_utc_overflow_is_isolated_as_row_invalid(self):
        broken = {**SOURCE_A, "published_at": "0001-01-01T00:00:00+09:00", "source_id": "src-overflow"}
        result = check(sources=[broken, with_id(SOURCE_B)], references=[ref("ev-2", ID_B)])
        self.assertEqual(INCOMPLETE, result["status"])
        first = result["sources"][0]
        self.assertEqual(MISSING, first["state"])
        self.assertIn(SOURCE_FIELD_INVALID, [r["reason"] for r in first["reasons"]])
        # The other row is still processed.
        self.assertEqual(MATCH, result["sources"][1]["state"])
        self.assertEqual(MATCH, result["references"][0]["state"])

    def test_unencodable_text_is_isolated_as_row_invalid(self):
        broken = {**SOURCE_A, "publisher": "Synthetic \ud800 Corp", "source_id": "src-surrogate"}
        result = check(sources=[broken, with_id(SOURCE_B)], references=[ref("ev-2", ID_B)])
        self.assertEqual(INCOMPLETE, result["status"])
        self.assertEqual(MISSING, result["sources"][0]["state"])
        self.assertIn(SOURCE_FIELD_INVALID, [r["reason"] for r in result["sources"][0]["reasons"]])
        self.assertEqual(MATCH, result["sources"][1]["state"])
        json.dumps(result, ensure_ascii=True)

    def test_output_has_no_internal_keys(self):
        result = check()
        for entry in result["sources"]:
            self.assertFalse([k for k in entry if k.startswith("_")])

    def test_display_only_without_signal_fields(self):
        result = check()
        self.assertTrue(result["display_only"])
        self.assertIn("売買判断の基準ではありません", result["disclaimer"])
        text = json.dumps(result).lower()
        for word in ("buy", "sell", "hold", "signal", "threshold", "score"):
            self.assertNotIn(f'"{word}', text)


if __name__ == "__main__":
    unittest.main()
