import json
import socket
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from jsonschema import Draft202012Validator

import candidate_fit_preflight as fit
import job_discovery
import scorer_server as server
from cloud import client

SCHEMA = Draft202012Validator(json.loads(Path("schemas/candidate-fit-report.schema.json").read_text()))


@pytest.mark.parametrize("score", [49, 50, 60, 69, 70])
@pytest.mark.parametrize("condition", ["clear", "missing", "untrusted", "disqualified", "unavailable"])
def test_fit_boundary(monkeypatch, score, condition):
    monkeypatch.setattr(
        "evidence_engine.engine.match_texts",
        lambda *a, **kw: SimpleNamespace(status="ERROR" if condition == "unavailable" else "OK"),
    )
    monkeypatch.setattr("evidence_engine.bundle.build_bundle", lambda _: {"fixture": True})
    monkeypatch.setattr(fit, "_evidence_trustworthy", lambda *a: condition != "untrusted")
    knockout = dict(code="LICENSE", category="license", requirement="license", candidate_has="expired")
    monkeypatch.setattr(
        "evidence_engine.bundle.replay_bundle",
        lambda *a: dict(
            component_scores=dict.fromkeys(fit._COMPONENT_KEYS, score),
            score=score,
            eligibility={"missing": "UNVERIFIED", "disqualified": "FAIL"}.get(condition, "PASS"),
            hard_knockouts=[knockout] if condition == "disqualified" else [],
            unverified_requirements=[dict(requirement="license", reason="unknown")] if condition == "missing" else [],
        ),
    )
    report = fit.assess_candidate_fit("Sample", "Example", run_id="r", case_id="c", as_of_date="2026-01-01")
    assert report["passed"] == (score >= 50 and condition in ("clear", "missing"))
    assert fit.WEB_REWRITE_FIT_FLOOR == 70
    SCHEMA.validate(report)
    assert not SCHEMA.is_valid(dict(report, threshold=49))


def test_local_only(monkeypatch):
    monkeypatch.delenv("RESUMEHQ_MODE", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "synthetic")
    calls = Mock(side_effect=OSError)
    monkeypatch.setattr(socket.socket, "connect", calls)
    monkeypatch.setattr(socket, "getaddrinfo", calls)
    monkeypatch.setattr(client, "urlopen", calls)
    monkeypatch.setattr(client, "CLOUD_RETRIES", 0)
    monkeypatch.setattr("urllib.request.urlopen", calls)
    client.cloud_score("/score", "test", "role")
    monkeypatch.setattr(client, "CLOUD_API_KEY", "fixture")
    client.cloud_get_resume()
    client.cloud_save_resume("sample")
    client.cloud_health()
    job_discovery.discover_jobs("sample", "engineer")
    calls.assert_not_called()


def test_discovery_identity(monkeypatch):
    calls = []
    monkeypatch.setattr(job_discovery, "discover_jobs", lambda **kw: calls.append(kw) or {"jobs": []})
    monkeypatch.setattr(server, "_log_score_usage", lambda *a: None)
    cache = {}
    monkeypatch.setattr(server, "_get_cached", cache.get)
    monkeypatch.setattr(server, "_set_cached", cache.__setitem__)
    for user, suffix, limit in [(1, "a", 3), (1, "a", 3), (1, "b", 3), (1, "b", 4), (2, "b", 4)]:
        req = server.JobDiscoverRequest(resume_text="x" * 500 + suffix, job_title="Test", max_results=limit)
        server.discover_jobs_endpoint(req, {"user_id": user})
    assert len(calls) == 4


def test_cache_versions():
    req = server.JobDiscoverRequest(resume_text="sample", job_title="test")
    auth = dict(user_id=1)
    key = server.discovery_key(req, auth)
    assert key != server.discovery_key(req, auth, sources="changed")
    assert key != server.discovery_key(req, dict(auth, profile_version=2))
    assert key != server.discovery_key(req, dict(auth, preferences_version=2))
    assert server.discovery_key(req, "anonymous") is None


def test_hosted_opt_in(monkeypatch):
    from unittest.mock import MagicMock

    response = MagicMock()
    response.__enter__.return_value.read.return_value = b'{"total_score": 42}'
    monkeypatch.setenv("RESUMEHQ_MODE", "hosted")
    monkeypatch.setattr(client, "CLOUD_API_URL", "https://fixture.invalid")
    monkeypatch.setattr(client, "urlopen", lambda *a, **kw: response)
    assert client.cloud_score("/score", "sample", "role")["_processor"] == "fixture.invalid"


def test_local_model(monkeypatch):
    from data_routing import local_model_url

    monkeypatch.setenv("RESUMEHQ_MODE", "local-only")
    for url in ("https://evil.invalid", "http://localhost@evil.invalid", "http://127.0.0.1.evil.invalid"):
        with pytest.raises(ValueError):
            local_model_url(url)
    assert local_model_url("http://localhost:8080/v1") == "http://127.0.0.1:8080/v1"


def test_real_model_selection_in_isolated_process():
    import subprocess
    import sys

    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import os
os.environ.update(RESUMEHQ_MODE="local-only", EVIDENCE_LOCAL_BASE_URL="http://localhost:8080/v1")
def reject(event, args):
    if event in ("socket.connect", "socket.getaddrinfo"):
        raise AssertionError(event)
import sys
sys.addaudithook(reject)
from evidence_engine.llm import build_client
from evidence_engine.engine import match_texts
assert build_client("local:fixture").base_url == "http://127.0.0.1:8080/v1"
result = match_texts("sample", "role")
assert result.status == "ERROR" and "local:" in result.error
try:
    build_client("anthropic:example")
except ValueError:
    pass
else:
    raise AssertionError("hosted fallback enabled")
""",
        ],
        check=True,
    )


def test_archival_validation_is_not_authorization():
    from multi_agent_team import validate_archived_fit_v3, validate_candidate_fit_report

    ctx = dict(run_id="r", case_id="c", master_resume="Sample", job_description="Example")
    report = fit.assess_candidate_fit("Sample", "Example", run_id="r", case_id="c", as_of_date="2026-01-01")
    report["policy_version"] = "candidate-fit-policy-v3"
    assert validate_archived_fit_v3(report, **ctx)
    assert validate_candidate_fit_report(report, **ctx) == (False, False)


def test_offline_legacy_scoring(monkeypatch):
    import ats_scorer
    import hr_scorer
    from job_fit_scorer import calculate_job_fit

    calls = Mock(side_effect=OSError)
    monkeypatch.setattr(socket.socket, "connect", calls)
    monkeypatch.setattr(socket, "getaddrinfo", calls)
    monkeypatch.setenv("RESUMEHQ_MODE", "local-only")
    monkeypatch.setattr(ats_scorer, "SBERT_AVAILABLE", False)
    resume = """Sample Applicant
SUMMARY
Software engineer building Python services.
EXPERIENCE
Software Engineer | Example Lab | January 2020 - Present
- Built Python services and SQL pipelines for reporting.
- Automated release checks for a team of five engineers.
EDUCATION
BS Computer Science | Example University | 2019
SKILLS
Python, SQL, Git, Linux"""
    jd = """Software Engineer
Responsibilities
- Build Python services and SQL data pipelines.
Requirements
- 3 years of software engineering experience required.
- Proficiency in Python and SQL required.
- Bachelor degree in computer science or equivalent experience."""
    ats = ats_scorer.calculate_ats_score(resume, jd)
    hr = hr_scorer.calculate_hr_score_from_text(resume, jd)
    fit_result = calculate_job_fit(resume, jd, semantic_enabled=False, use_profile_cache=False)
    assert 0 < ats["total_score"] <= 100
    assert 0 < hr.overall_score <= 100
    assert 0 < fit_result.overall_score <= 100
    calls.assert_not_called()
