"""Run with python -I after installing the wheel in an empty environment."""
import io
import os
import sys
from pathlib import Path
from unittest.mock import patch


def offline(event, args):
    if event in {"socket.connect", "socket.getaddrinfo"}:
        raise AssertionError("Unexpected network access")


sys.addaudithook(offline)

from docx import Document

import candidate_fit_preflight
import job_discovery
import mcp_scorer
from docx_generator import create_ats_cover_letter
from evidence_engine.engine import match_texts
from evidence_engine.testing import DeterministicJudge
from final_receipt_verifier import SCHEMA_PATH
from human_voice_audit import DEFAULT_TELLS_PATH
from taxonomy.onet_loader import is_recognized_skill

assert Path(mcp_scorer.__file__).is_relative_to(sys.prefix)
assert candidate_fit_preflight.CANDIDATE_FIT_POLICY_VERSION
assert SCHEMA_PATH.is_file() and DEFAULT_TELLS_PATH.is_file()
assert is_recognized_skill("Python")
result = match_texts(
    "Sample Applicant\nExperience\nEngineer, Example Lab, 2020 - Present\nBuilt Python services and databases.",
    "Software Engineer\nRequirements\n- Python development experience required.",
    llm=DeterministicJudge(), use_dense=False,
)
assert result.status == "OK" and result.matches, result.error
response = io.BytesIO(b'{"jobs":[{"id":123,"title":"Engineer","description":"<b>Python</b>"}]}')
with patch.dict(os.environ, RESUMEHQ_MODE="hosted"), patch("urllib.request.urlopen", return_value=response):
    assert job_discovery.search_remotive("Engineer")[0]["description"] == "Python"
create_ats_cover_letter("sample.docx", "Sample Applicant", {}, "1 May", {"company": "Example Lab"},
                        "Engineer", ["I built Python services."])
assert any("Python" in p.text for p in Document("sample.docx").paragraphs)
