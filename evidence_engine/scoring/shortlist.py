"""Rank an existing shortlist against the same untailored resume."""
from __future__ import annotations

import re

from evidence_engine.engine import match_texts
from evidence_engine.evidence.provenance import verify_match_result
from evidence_engine.models import (
    EligibilityStatus,
    EvidenceStatus,
    Importance,
    ParseQuality,
    Relationship,
)
from evidence_engine.parsing.resume import parse_resume
from evidence_engine.policy import load_policy
from evidence_engine.scoring.experience import calculate_durations

_ORDER = ("eligible", "clarify", "mismatch", "unavailable")
_DIRECT = {Relationship.EXACT_EXPLICIT, Relationship.EQUIVALENT_SYNONYM,
           Relationship.ABBREVIATION_EQUIVALENT, Relationship.CHILD_SUPPORTS_PARENT}


def _supports_scope(req, match, result, resume, spans):
    """Do not promote a partial duration or assisted work to full coverage."""
    citations = set(match.evidence_span_ids)
    direct = [j for j in result.judgments if j.requirement_id == req.requirement_id
              and j.evidence_span_id in citations and j.relationship in _DIRECT]
    if re.search(r"\bindependent(?:ly)?\b", req.source_text, re.I):
        direct = [j for j in direct if re.search(
            r"\b(?:independent(?:ly)?|autonomously|solely responsible)\b",
            spans[j.evidence_span_id].text, re.I)]
        if not direct:
            return False
    if req.minimum_years:
        # Union dated roles for this requirement only. Unrelated work and
        # overlapping positions must not inflate the duration.
        years = calculate_durations(parse_resume(resume), direct, spans, load_policy(),
                                    result.evaluated_month_index).strict_relevant_years
        if years < req.minimum_years:
            return False
    return True


def _assessment(result, resume, description):
    if result.status != "OK" or not result.requirements or verify_match_result(
            result, resume, description):
        return {"status": "unavailable"}
    matches = {m.requirement_id: m for m in result.matches}
    spans = {s.evidence_span_id: s for s in result.evidence_spans}
    gates = {g.requirement_id: g.status for g in result.eligibility.gates}
    supported, gaps, conflicts = [], [], []
    required = [r for r in result.requirements
                if r.hard_gate or r.importance in (Importance.MUST_HAVE, Importance.HARD_GATE)]
    # Some descriptions contain responsibilities but no minimum qualifications.
    checks = required or [r for r in result.requirements if r.importance == Importance.CORE]
    if not checks:
        return {"status": "unavailable"}
    for req in checks:
        m = matches.get(req.requirement_id)
        if not m or m.status == EvidenceStatus.UNDETERMINED or not m.citations_verified:
            return {"status": "unavailable"}
        if m.status == EvidenceStatus.CONTRADICTORY_EVIDENCE and m.evidence_span_ids:
            conflicts.append(req)
        elif (m.status in (EvidenceStatus.STRONG_EVIDENCE, EvidenceStatus.MODERATE_EVIDENCE)
              and m.relationship in _DIRECT and m.evidence_span_ids
              and _supports_scope(req, m, result, resume, spans)
              and (not req.hard_gate or gates.get(req.requirement_id) == EligibilityStatus.PASS)):
            supported.append(m)
        else:
            gaps.append(req)
    scores = result.score_breakdown
    status = "eligible"
    if conflicts:
        status = "mismatch"
    elif gaps or result.parse_quality == ParseQuality.LOW:
        status = "clarify"
    summary = {
        "status": status, "eligibility": result.eligibility.status.value,
        "qualification": scores.qualification_evidence_score,
        "quality": scores.evidence_quality,
        "coverage": len(supported) / len(checks),
        "preferred": scores.preferred_score,
    }
    if supported:
        best = max(supported, key=lambda m: m.score or 0)
        summary["excerpt"] = spans[best.evidence_span_ids[0]].text
    if conflicts or gaps:
        gap = min(conflicts or gaps, key=lambda r: (
            not r.hard_gate, matches[r.requirement_id].score or 0))
        summary["gap"] = gap.normalized_text
    elif status == "clarify":
        summary["gap"] = "Check how your resume was parsed."
    return summary


def rank_shortlist(jobs: list[dict], resume: str, *, llm=None, use_dense=True) -> list[dict]:
    """Assess each description independently. Never rank by legacy diagnostics."""
    ranked = []
    for job in jobs:
        description = job.get("description") or ""
        assessment = {"status": "unavailable"}
        if resume.strip() and description.strip():
            try:
                result = match_texts(resume, description, llm=llm, use_dense=use_dense)
                assessment = _assessment(result, resume, description)
            except Exception:
                # A provider failure on one posting must not suppress other jobs
                # or disclose provider errors and input text to the caller.
                pass
        ranked.append({**job, "assessment": assessment})

    def order(job):
        a = job["assessment"]
        return (-_ORDER.index(a["status"]), a.get("coverage", 0),
                a.get("preferred", 0), job.get("posted_date") or "")

    ranked.sort(key=order, reverse=True)
    return [dict(job, rank=i) for i, job in enumerate(ranked, 1)]
