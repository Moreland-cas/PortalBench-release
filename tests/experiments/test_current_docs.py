"""Keep documentation links and executable examples aligned with public interfaces."""
import ast
from collections import Counter
from pathlib import Path
import re
import shlex
from urllib.parse import unquote, urlsplit

import pytest

from pbench.cli.run_suite import parse_args

ROOT = Path(__file__).resolve().parents[2]
DOCS = [ROOT / "README.md", ROOT / "THIRD_PARTY_NOTICES.md", ROOT / "assets/maps/README.md",
        *sorted((ROOT / "pbench/configs").rglob("*.md")), *sorted((ROOT / "docs").rglob("*.md"))]
CURRENT_DOCS = DOCS
LINK_DOCS = DOCS


def _without_code_blocks(text):
    return re.sub(r"^```[^\n]*\n.*?^```\s*$", "", text, flags=re.MULTILINE | re.DOTALL)


def _markdown_anchors(text):
    text = _without_code_blocks(text)
    anchors = set(re.findall(r'<a\s+(?:id|name)=["\']([^"\']+)', text))
    counts = Counter()
    for heading in re.findall(r"^#{1,6}\s+(.+)", text, re.MULTILINE):
        heading = re.sub(r"<[^>]+>", "", heading)
        slug = re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-")
        occurrence = counts[slug]
        counts[slug] += 1
        anchors.add(slug + (f"-{occurrence}" if occurrence else ""))
    return anchors


@pytest.mark.parametrize("path", LINK_DOCS, ids=lambda p: str(p.relative_to(ROOT)))
def test_documented_local_links_and_sections_exist(path):
    text = _without_code_blocks(path.read_text(encoding="utf-8"))
    for target in re.findall(r"(?<!!)\[[^\]\n]+\]\(([^)\s]+)\)", text):
        url = urlsplit(target)
        if url.scheme:
            continue
        destination = (path.parent / unquote(url.path)).resolve() if url.path else path
        assert destination.exists(), target
        if url.fragment and destination.suffix == ".md":
            assert unquote(url.fragment) in _markdown_anchors(destination.read_text(encoding="utf-8")), target


def test_python_control_examples_use_existing_controller_methods():
    from pbench.control import GameController
    from pbench.control.grounded_control import GroundedController

    text = (ROOT / "docs/reference/python_control_api.md").read_text(encoding="utf-8")
    receivers = {"controller": GameController, "extended": GroundedController}
    for block in re.findall(r"```python\n(.*?)```", text, re.DOTALL):
        for node in ast.walk(ast.parse(block)):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name) and node.func.value.id in receivers):
                assert hasattr(receivers[node.func.value.id], node.func.attr), ast.unparse(node.func)
    capabilities = text.split("## Python capability families", 1)[1].split("## Query and projection APIs", 1)[0]
    for name in re.findall(r"^- `([\w]+)(?:\([^`]*\))?`", capabilities, re.MULTILINE):
        assert any(hasattr(controller, name) for controller in receivers.values()), name


def test_documented_session_example_is_accepted_by_evaluator(monkeypatch):
    from pbench.eval.session_loader import build_eval_context_from_memory

    text = (ROOT / "docs/reference/session_recording.md").read_text(encoding="utf-8")
    example = re.search(r"## Session schema example.*?```python\n(.*?)```", text, re.DOTALL).group(1)
    monkeypatch.chdir(ROOT)
    namespace = {}
    exec(compile(example, "<documented-session-example>", "exec"), namespace)
    context = build_eval_context_from_memory(session_payload=namespace["payload"])
    assert context.session.map_id == namespace["spec"]["map_id"]


@pytest.mark.parametrize("path", CURRENT_DOCS, ids=lambda p: str(p.relative_to(ROOT)))
def test_current_docs_do_not_reference_removed_configuration_directories(path):
    text = path.read_text(encoding="utf-8")
    assert not re.search(r"(?:configs/|`)(?:suites|methods)/", text)
    for relative in re.findall(r"pbench/configs/(?:tracks|harnesses|models)/[\w.-]+\.yaml", text):
        assert (ROOT / relative).is_file(), relative


@pytest.mark.parametrize("path", CURRENT_DOCS, ids=lambda p: str(p.relative_to(ROOT)))
def test_documented_batch_commands_parse_with_current_cli(path):
    text = path.read_text(encoding="utf-8").replace("\\\n", " ")
    for block in re.findall(r"```(?:bash|sh)\n(.*?)```", text, re.DOTALL):
        for command in re.findall(r"(?:python(?:3)?|<env_python>)\s+-m\s+pbench\.cli\.run_suite\s+([^\n]+)", block):
            command = re.sub(r"<[^>]+>", "example", command)
            tokens = shlex.split(command)
            tokens = tokens[:next((i for i, token in enumerate(tokens) if token in {">", ">>", "&", "&&", "|"}), len(tokens))]
            if tokens[0] == "resume":
                parse_args(tokens[1:], resume=True)
            else:
                parse_args(tokens, resume=False)
