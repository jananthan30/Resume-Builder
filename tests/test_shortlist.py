import pytest

from evidence_engine.evidence.contradiction import deterministic_relationship_floor
from evidence_engine.evidence.relationships import load_relation_map, verify_relationship
from evidence_engine.models import Relationship, Requirement
from evidence_engine.scoring.role_similarity import _seniority_of
from evidence_engine.scoring.shortlist import rank_shortlist
from evidence_engine.testing import DeterministicJudge

RESUME = ("EXPERIENCE\nClinical Scientist | Example | Jan 2018 - Present\n"
          "- Led trial oversight at three sites.\n- Built Power BI reports.\nEDUCATION\nMD")


def requirement(text, kind="tool"):
    return Requirement(requirement_id="R1", source_text=text, source_start_char=0,
                       source_end_char=len(text), normalized_text=text,
                       type=kind, importance="MUST_HAVE")


@pytest.mark.parametrize("title,level", [
    ("Senior Software Engineer", 4), ("Sr. Analyst", 4), ("Staff Engineer", 5),
    ("Internal Auditor", None), ("International Director", 7), ("Jr. Analyst", 2),
    ("Vice President of Engineering", 8), ("Engineer Intern", 1),
])
def test_title_modifiers(title, level):
    assert _seniority_of(title) == level


@pytest.mark.parametrize("text", [
    "MD, clinical scientist", "Active medical license pending",
    "Previously held a medical license", "No active medical license",
])
def test_overconfident_license_claim_never_passes(text):
    rel, _ = deterministic_relationship_floor(
        requirement("Active medical license", "license"), text, Relationship.EXACT_EXPLICIT)
    assert rel == Relationship.NONE


def test_adjacent_tools_are_partial_unless_both_are_named():
    req = requirement("Tableau")
    relations = load_relation_map()
    for text, expected in [("Built Power BI reports", Relationship.ADJACENT_TRANSFERABLE),
                           ("Built Tableau and Power BI reports", Relationship.EXACT_EXPLICIT)]:
        assert verify_relationship(Relationship.EXACT_EXPLICIT, req, text, relations)[0] == expected
    assert "phase ii" not in relations.concepts_in("Phase III")


def test_ranked_by_documented_requirements_and_preferences(monkeypatch):
    monkeypatch.setattr("evidence_engine.scoring.role_similarity._similarity", lambda *_: 0)
    required = "Trial oversight required."
    jobs = [
        {"description": "", "job_fit_score": 100},
        {"description": "Active medical license required.", "job_fit_score": 99},
        {"description": required, "job_fit_score": 90},
        {"description": required + "\nPower BI reports preferred.", "job_fit_score": 1},
    ]
    rows = rank_shortlist(jobs, RESUME, llm=DeterministicJudge(), use_dense=False)
    assert [r["rank"] for r in rows] == [1, 2, 3, 4]
    assert [r["assessment"]["status"] for r in rows] == [
        "eligible", "eligible", "clarify", "unavailable"]
    assert rows[0]["job_fit_score"] == 1
    assert rows[0]["assessment"]["excerpt"] in RESUME
    assert "license" in rows[2]["assessment"]["gap"]
    assert rows[2]["assessment"]["eligibility"] == "UNVERIFIED"


def test_timeout_is_not_a_neutral_score(monkeypatch):
    def timeout(*args, **kwargs):
        raise TimeoutError("private detail")

    monkeypatch.setattr("evidence_engine.scoring.shortlist.match_texts", timeout)
    rows = rank_shortlist([{"description": "Trial oversight required."}], RESUME)
    assert rows[0]["assessment"] == {"status": "unavailable"}


@pytest.mark.parametrize("description, expected", [
    ("Independent financial reporting required.", "clarify"),
    ("Independent cost analysis required.", "eligible"),
    ("Minimum of 4 years of financial reporting required.", "clarify"),
    ("Minimum of 1 year of financial reporting required.", "eligible"),
])
def test_scope_is_not_implied_by_topic(monkeypatch, description, expected):
    monkeypatch.setattr("evidence_engine.scoring.role_similarity._similarity", lambda *_: 0)
    resume = ("EXPERIENCE\nAnalyst | Sample | Jan 2021 - Dec 2023\n"
              "- Assisted with financial reporting.\n"
              "- Independently conducted cost analysis.\n"
              "Associate | Example | Jan 2010 - Dec 2019\n"
              "- Prepared travel itineraries.\nEDUCATION\nBA")
    [row] = rank_shortlist([{"description": description}], resume,
                           llm=DeterministicJudge(), use_dense=False)
    assert row["assessment"]["status"] == expected


@pytest.mark.parametrize("claim,status", [
    ("Managed Power BI.", "eligible"),
    ("Managed power systems.", "clarify"),
    ("Built Tableau reports.", "clarify"),
])
def test_offline_judge_preserves_short_acronym_in_tool_name(claim, status):
    resume = ("EXPERIENCE\nAnalyst | Example | Jan 2018 - Dec 2025\n"
              f"- {claim}\n- Managed database views.\n")
    result = rank_shortlist(
        [{"id": "a", "description": "Power BI required.\nDatabase views required."}],
        resume, llm=DeterministicJudge(), use_dense=False)
    assert result[0]["assessment"]["status"] == status
