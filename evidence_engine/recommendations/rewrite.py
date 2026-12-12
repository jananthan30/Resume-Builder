"""Prioritized, review-only suggestions bound to cited evidence."""
from __future__ import annotations

import re

from evidence_engine.evidence.relationships import load_relation_map
from evidence_engine.models import (
    EvidenceSpan,
    EvidenceStatus,
    Importance,
    Relationship,
    Requirement,
    RequirementMatch,
    RequirementType,
    RewriteRecommendation,
    RewriteType,
)

_CREDENTIALS = {RequirementType.LICENSE, RequirementType.CERTIFICATION, RequirementType.DEGREE}
_DIRECT = {Relationship.EXACT_EXPLICIT, Relationship.EQUIVALENT_SYNONYM,
           Relationship.ABBREVIATION_EQUIVALENT}
_SUPPORTED = {EvidenceStatus.STRONG_EVIDENCE, EvidenceStatus.MODERATE_EVIDENCE}
# Years, version numbers, and "Phase 2" are not outcomes.
_METRIC = re.compile(r"(?:[$€£]\s*\d|\b\d+(?:[.,]\d+)?\s*(?:%|percent\b|hours?\b|days?\b|"
                     r"patients?\b|sites?\b|cases?\b|reports?\b|users?\b))", re.I)
_PLAIN = {"Utilized": "Used", "Utilised": "Used", "Leveraged": "Used",
          "In order to": "To"}


def plain_language_preview(span: EvidenceSpan) -> str | None:
    """Only change a known opening phrase. Preserve the remaining text verbatim."""
    if span.section != "experience" or not span.experience_id:
        return None
    for phrase, replacement in _PLAIN.items():
        if span.text.startswith(phrase + " "):
            return replacement + span.text[len(phrase):]
    return None


def _keyword(req, span, relations):
    # Only the posting's literal wording and curated equivalents qualify.
    # Do not import a sibling tool, broader concept, or model-generated phrase.
    source = relations.concepts_in(span.text)
    targets = relations.concepts_in(req.source_text) - source
    for term in sorted(targets, key=lambda t: (-len(t), t)):
        if any(relations.are_abbreviations(s, term) or relations.are_synonyms(s, term)
               for s in source):
            literal = re.search(rf"(?<!\w){re.escape(term)}(?!\w)", req.source_text, re.I)
            if literal:
                return literal.group()
    return None


def generate_recommendations(
    requirements: list[Requirement],
    matches: dict[str, RequirementMatch],
    spans_by_id: dict[str, EvidenceSpan],
) -> list[RewriteRecommendation]:
    recs: list[RewriteRecommendation] = []
    relations = load_relation_map()
    used = set()
    order = {Importance.HARD_GATE: 0, Importance.MUST_HAVE: 1, Importance.CORE: 2,
             Importance.PREFERRED: 3, Importance.OPTIONAL: 4}
    for req in sorted(requirements, key=lambda r: order[r.importance]):
        match = matches.get(req.requirement_id)
        if match is None:
            continue
        ids = [sid for sid in match.evidence_span_ids if sid in spans_by_id
               and match.citations_verified]
        span = spans_by_id[ids[0]] if ids else None
        supported = match.status in _SUPPORTED
        direct = match.relationship in _DIRECT
        priority = "HIGH" if req.hard_gate or req.importance == Importance.MUST_HAVE else "MEDIUM"
        rtype = RewriteType.ADD_MISSING_CONTEXT
        preview = None
        name = req.normalized_text
        if match.status == EvidenceStatus.CONTRADICTORY_EVIDENCE:
            priority = "HIGH"
            body = f"Resolve the conflicting evidence for {name} before editing this claim."
        elif match.status == EvidenceStatus.UNDETERMINED:
            body = f"Check the original document for {name}. The evidence was unclear."
        elif req.hard_gate or req.type in _CREDENTIALS:
            if supported and direct and span:
                continue
            if req.type in _CREDENTIALS:
                section = "Education" if req.type == RequirementType.DEGREE else "Certifications and licenses"
                body = (f"Verify {name} first. In {section}, use the exact credential title, "
                        "issuer and dates. Keep unfinished training clearly labeled.")
            else:
                body = f"Confirm {name} separately before making any changes."
        elif match.relationship in (Relationship.ADJACENT_TRANSFERABLE,
                                     Relationship.CONTEXTUAL_IMPLICATION):
            rtype = RewriteType.CLARIFY_EXISTING_EVIDENCE
            body = (f"For {name}, describe the related work in its original role. "
                    "Keep the actual tool and your level of responsibility. "
                    "Only name the requested skill if you used it.")
        elif supported:
            if not direct or not span or span.evidence_span_id in used:
                continue
            if req.type in (RequirementType.WORK_AUTHORIZATION, RequirementType.LOCATION,
                            RequirementType.TRAVEL) or span.section not in ("experience", "skills"):
                continue
            keyword = _keyword(req, span, relations)
            tips = []
            if keyword:
                tips.append(f"If equivalent in this context, add “{keyword}” once beside "
                            f"the existing term in {span.section.title()}.")
            preview = plain_language_preview(span)
            if preview:
                tips.append("Use a shorter opening and keep the rest of the bullet intact.")
            if not tips:
                continue
            priority = "MEDIUM"
            rtype = RewriteType.CLARIFY_EXISTING_EVIDENCE
            body = " ".join(tips)
            ids = ids[:1]
            used.add(span.evidence_span_id)
        elif span:
            if _METRIC.search(span.text):
                rtype = RewriteType.QUANTIFY_EXISTING_EVIDENCE
                body = (f"For {name}, explain what the existing figure measured and "
                        "what you did. Keep its original value, unit and time period.")
            else:
                rtype = RewriteType.CLARIFY_EXISTING_EVIDENCE
                body = (f"For {name}, state your part in the work and what changed. "
                        "Keep the example under the role where it happened.")
        else:
            rtype = RewriteType.SURFACE_HIDDEN_EVIDENCE
            body = (f"Can you document {name}? If so, add a specific example under the "
                    "relevant role. Otherwise leave it out.")

        recs.append(RewriteRecommendation(
            recommendation_id=f"REC-{len(recs) + 1}", requirement_id=req.requirement_id,
            type=rtype, priority=priority, supporting_span_ids=ids,
            suggested_text=preview, reason=req.source_text, recommendation=body, requires_truth_confirmation=True,
        ))
    recs.sort(key=lambda rec: rec.priority != "HIGH")
    return recs
