"""Network policy shared by the scorer, matching engine and MCP tools."""

import os
from urllib.parse import urlsplit


def hosted() -> bool:
    # An API key or a preconfigured URL alone is never consent.
    return os.getenv("RESUMEHQ_MODE", "").strip() == "hosted"


def local_model_url(url: str) -> str:
    parts = urlsplit(url)
    if (
        parts.scheme not in {"http", "https"}
        or parts.hostname not in {"localhost", "127.0.0.1", "::1"}
        or parts.username is not None
        or parts.query
        or parts.fragment
        or "\\" in url
    ):
        raise ValueError("Use a loopback EVIDENCE_LOCAL_BASE_URL for the local provider.")
    host = "[::1]" if parts.hostname == "::1" else "127.0.0.1"
    port = f":{parts.port}" if parts.port else ""
    return f"{parts.scheme}://{host}{port}{parts.path}"


LOCAL_SETUP = "Local-only mode. Configure EVIDENCE_EXTRACTOR_MODEL=local:<model> with a loopback server."
