"""Distribution entry points cannot silently reintroduce identifying self-links."""
from pathlib import Path
import re
from urllib.parse import urlparse

from pbench.harnesses.common.model_client import DEFAULT_VLM_BASE_URL


ROOT = Path(__file__).resolve().parents[2]


def test_public_documentation_github_links_are_only_attributed_third_party_sources():
    allowed = {("p2r3", "ppmod"), ("lavashikk", "pcapture-lib")}
    paths = [ROOT / "README.md", ROOT / "THIRD_PARTY_NOTICES.md",
             *sorted((ROOT / "docs").rglob("*.md")),
             *sorted((ROOT / "assets/maps").glob("*.md")),
             *sorted((ROOT / "pbench/configs").rglob("*.md"))]
    for path in paths:
        text = path.read_text(encoding="utf-8")
        for owner, repository in re.findall(r"https?://github\.com/([\w.-]+)/([\w.-]+)", text):
            assert (owner.lower(), repository.lower()) in allowed, path.relative_to(ROOT)


def test_source_setup_uses_the_attachment_without_requiring_a_hosted_repository():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "PortalBench-source.zip" in text
    assert "anonymous.4open.science" not in text
    assert not re.search(r"git\s+clone\s+https?://", text, re.I)


def test_generic_client_uses_a_public_provider_instead_of_a_private_relay():
    assert urlparse(DEFAULT_VLM_BASE_URL).hostname == "api.openai.com"
