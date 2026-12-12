import pytest

from evidence_engine.api import to_api_response
from evidence_engine.engine import match_texts
from evidence_engine.models import EvidenceSpan, Requirement, RequirementMatch
from evidence_engine.recommendations.rewrite import generate_recommendations
from evidence_engine.testing import DeterministicJudge


def advice(text, target="SQL", relationship="EXACT_EXPLICIT",
           status="STRONG_EVIDENCE", verified=True, kind="skill"):
    span = EvidenceSpan(evidence_span_id="E1", text=text, start_char=0, end_char=len(text),
                        section="experience", experience_id="J1")
    req = Requirement(requirement_id="R1", source_text=target, source_start_char=0,
                      source_end_char=len(target), normalized_text=target, type=kind,
                      importance="MUST_HAVE")
    match = RequirementMatch(requirement_id="R1", status=status, relationship=relationship,
                             evidence_span_ids=["E1"], score=0.9, citations_verified=verified)
    return generate_recommendations([req], {"R1": match}, {"E1": span})


def test_approved_abbreviation_and_voice_keep_facts_and_role():
    [rec] = advice("Utilized structured query language to review 12 reports in 2023.")
    assert "“SQL”" in rec.recommendation
    assert rec.suggested_text == "Used structured query language to review 12 reports in 2023."
    assert rec.supporting_span_ids == ["E1"] and rec.requires_truth_confirmation


def test_adjacent_tool_does_not_get_renamed_or_promoted():
    [rec] = advice("Utilized Power BI", "Tableau", "ADJACENT_TRANSFERABLE", "MODERATE_EVIDENCE")
    assert rec.suggested_text is None and "actual tool" in rec.recommendation
    assert not advice("Utilized SQL", verified=False)
    assert not advice("Supported SQL dashboard maintenance")


@pytest.mark.parametrize("line,metric", [
    ("Supported Phase 2 studies in 2024", False),
    ("Reviewed 18 cases per week", True), ("Reduced errors by 20%", True),
])
def test_metrics_exclude_dates_and_phases(line, metric):
    [rec] = advice(line, status="WEAK_EVIDENCE")
    assert (rec.type.value == "QUANTIFY_EXISTING_EVIDENCE") == metric


def test_missing_license_and_conflicting_claim_require_verification():
    [rec] = advice("MD", "Medical license", None, "NO_EVIDENCE_FOUND", kind="license")
    assert "Verify" in rec.recommendation and rec.suggested_text is None
    [rec] = advice("Expired license", "License", "CONTRADICTORY",
                   "CONTRADICTORY_EVIDENCE", kind="license")
    assert rec.type.value != "TRUE_QUALIFICATION_GAP"
    assert rec.requires_truth_confirmation


def test_preview_bound_to_original_citation_and_hidden_with_spans(monkeypatch):
    monkeypatch.setattr("evidence_engine.scoring.role_similarity._similarity", lambda *_: 0)
    result = match_texts("EXPERIENCE\nAnalyst | Example | Jan 2018 - Present\n"
                         "- Utilized SQL for trial oversight across 12 sites.",
                         "Trial oversight required.", llm=DeterministicJudge(), use_dense=False)
    payload = to_api_response(result)
    [rec] = payload["rewrite_recommendations"]
    [span] = payload["requirements"][0]["evidence"]
    assert rec["supporting_span_ids"] == [span["evidence_span_id"]]
    assert rec["suggested_text"] == span["text"].replace("Utilized", "Used")
    assert to_api_response(result, include_spans=False)["rewrite_recommendations"][0]["suggested_text"] is None
