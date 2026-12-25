"""Verify user guidance against the shipped CLI, repository links and contract text."""

import re
import shlex
from pathlib import Path

import pytest

from pluvy.cli import _arguments
from pluvy.policy.contracts import CheckerDefinition, CheckerState
from pluvy.policy.models import Policy

REPOSITORY_ROOT = Path(__file__).resolve().parent.parent
GUIDE_PATH = REPOSITORY_ROOT / "docs/getting-started.md"
README_PATH = REPOSITORY_ROOT / "README.md"
SKILL_PATH = REPOSITORY_ROOT / ".agents/skills/pluvy/SKILL.md"
FEEDBACK_SKILL_PATH = REPOSITORY_ROOT / ".agents/skills/pluvy-feedback/SKILL.md"
ISSUE_TEMPLATE_PATH = REPOSITORY_ROOT / ".github/ISSUE_TEMPLATE/false-positive.md"
ISSUE_TEMPLATE_FENCE = "````markdown"
ISSUE_TEMPLATE_CLOSING_FENCE = "````"
ISSUE_TEMPLATE_ANCHOR = "## Diagnostic"
ISSUE_TEMPLATE_NAME = "False positive report"
ISSUE_TEMPLATE_FRONTMATTER_KEYS = frozenset({"name", "about", "title"})
ISSUE_TEMPLATE_FORBIDDEN_KEYS = ("labels:", "assignees:")
AGENT_REFERENCE_PATH = SKILL_PATH.parent / "references/agent-integration.md"
AGENT_REFERENCE_LINK = "../.agents/skills/pluvy/references/agent-integration.md"
CHECKER_REFERENCE_PATH = SKILL_PATH.parent / "references/checkers.md"
CHECKER_REFERENCE_LINK = "references/checkers.md"
SUPPRESSION_REFERENCE_PATH = SKILL_PATH.parent / "references/comment-suppressions.md"
POLICY_SAMPLE_PATH = SKILL_PATH.parent / "references/policy-sample.md"
CHECKER_DOCUMENT_DIRECTORY = SKILL_PATH.parent / "references/checkers"
_RUN_LEVEL_DIAGNOSTIC_IDS = frozenset({"policy.include"})


def _checker_ids(states: tuple[CheckerState, ...]) -> frozenset[str]:
    """Collect registered checker identities."""
    return frozenset(state.definition.name for state in states)


def _diagnostic_ids(states: tuple[CheckerState, ...]) -> frozenset[str]:
    """Collect registered diagnostics and the run-level policy.include warning."""
    return (
        frozenset(rule for state in states for rule in state.definition.rule_ids)
        | _RUN_LEVEL_DIAGNOSTIC_IDS
    )


def _size_diagnostic_ids(states: tuple[CheckerState, ...]) -> frozenset[str]:
    """Collect the diagnostics owned by the function_size checker."""
    return frozenset(
        rule
        for state in states
        if state.definition.name == "function_size"
        for rule in state.definition.rule_ids
    )


def _checker_document_paths(states: tuple[CheckerState, ...]) -> tuple[Path, ...]:
    """Map registered checker identities to their documentation paths."""
    return tuple(
        CHECKER_DOCUMENT_DIRECTORY / f"{identifier}.md"
        for identifier in sorted(_checker_ids(states))
    )


def _checker_document_links(states: tuple[CheckerState, ...]) -> tuple[str, ...]:
    """Map registered checker identities to their checker index links."""
    return tuple(f"checkers/{identifier}.md" for identifier in sorted(_checker_ids(states)))


RUNTIME_CHECKER_STATES: tuple[CheckerState, ...] = Policy().checkers.checker_states()
CHECKER_IDS = _checker_ids(RUNTIME_CHECKER_STATES)
DIAGNOSTIC_IDS = _diagnostic_ids(RUNTIME_CHECKER_STATES)
SIZE_DIAGNOSTIC_IDS = _size_diagnostic_ids(RUNTIME_CHECKER_STATES)
CHECKER_DOCUMENT_PATHS = _checker_document_paths(RUNTIME_CHECKER_STATES)
CHECKER_DOCUMENT_LINKS = _checker_document_links(RUNTIME_CHECKER_STATES)
_NEW_CHECKER = CheckerDefinition("project.module_size", ("module.lines",))

CONTRACT_ANCHORS = frozenset(
    {
        "quick-start",
        "installation",
        "configuration",
        "running",
        "triage",
        "per-task-gating",
        "agent-integration",
    }
)

POINTER_SNIPPET = (
    "<!-- pluvy skill pointer -->\n"
    "When adopting, configuring, or running pluvy, or triaging its findings,\n"
    "first read `.agents/skills/pluvy/SKILL.md` and follow it.\n"
)

COMMAND_IN_CODE_SPAN = re.compile(r"`(pluvy[^`]*)`")
PLACEHOLDER = re.compile(r"<[^<>]+>")
LINK_TARGET = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
SECOND_LEVEL_HEADING = re.compile(r"^##[ \t]+(.+?)[ \t]*$", re.MULTILINE)
TRIAGE_HEADING = re.compile(r"^## Triage$", re.MULTILINE)

STALE_SUPPRESSION_WORDING = (
    "Other languages have no suppression mechanism",
    "JavaScript family only",
    "仅 JavaScript 家族",
)
SUPPRESSION_LANGUAGES = ("Python", "Go", "Java", "Rust", "JavaScript")


def _documented_commands(text: str) -> list[str]:
    """Return each shell command in the text that names the gate executable with arguments."""
    commands: list[str] = []
    fenced = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            fenced = not fenced
            continue
        if fenced:
            commands.extend([stripped] if stripped.startswith("pluvy ") else [])
            continue
        commands.extend(
            candidate.strip()
            for candidate in COMMAND_IN_CODE_SPAN.findall(line)
            if " " in candidate.strip()
        )
    return list(dict.fromkeys(commands))


def _arguments_for(command: str) -> list[str]:
    """Replace documented placeholders and split one command into parser arguments."""
    return shlex.split(PLACEHOLDER.sub("PLACEHOLDER", command))[1:]


def _accepts(arguments: list[str]) -> bool:
    """Report whether the parser accepts exactly one mode.

    Bare --help, -V and --version are the sole exits.
    """
    try:
        options = _arguments(arguments)
    except SystemExit as exit_error:
        return arguments in (["--help"], ["-V"], ["--version"]) and exit_error.code == 0
    return sum((options.all_files, options.staged, options.base is not None)) == 1


def _rejected_commands(path: Path) -> list[str]:
    return [
        command
        for command in _documented_commands(path.read_text(encoding="utf-8"))
        if not _accepts(_arguments_for(command))
    ]


def _slug(heading: str) -> str:
    return re.sub(r"[^a-z0-9\s-]", "", heading.lower()).replace(" ", "-")


def _second_level_slugs(text: str) -> set[str]:
    return {_slug(heading) for heading in SECOND_LEVEL_HEADING.findall(text)}


def _relative_links(path: Path) -> list[str]:
    targets = LINK_TARGET.findall(path.read_text(encoding="utf-8"))
    return [target for target in targets if "://" not in target and not target.startswith("#")]


def _resolves(target: str, document: Path) -> bool:
    """Report whether a link resolves against the directory holding its own document."""
    relative = target.split("#", 1)[0]
    if not relative:
        return True
    return (document.parent / relative).exists()


def _missing_links(path: Path) -> list[str]:
    return [target for target in _relative_links(path) if not _resolves(target, path)]


def _missing_checker_documents(paths: tuple[Path, ...]) -> list[Path]:
    """Return checker documents that are absent from disk."""
    return [path for path in paths if not path.is_file()]


def _missing_checker_document_links(links: tuple[str, ...], document: Path) -> list[str]:
    """Return expected checker links absent from one reference document."""
    present = _relative_links(document)
    return [link for link in links if link not in present]


def _checker_documents_missing_own_name(documents: tuple[Path, ...]) -> list[str]:
    """Return checker document stems whose document does not name its own checker."""
    return [
        document.stem
        for document in documents
        if not document.is_file()
        or f"`{document.stem}`" not in document.read_text(encoding="utf-8")
    ]


def _undocumented_identifiers(text: str, identifiers: frozenset[str]) -> list[str]:
    """Return sorted identifiers absent from one reference document."""
    return [identifier for identifier in sorted(identifiers) if f"`{identifier}`" not in text]


def _mentions_language(text: str, language: str) -> bool:
    """Match a language name as its own token, so JavaScript never satisfies Java."""
    return re.search(rf"(?<![A-Za-z]){re.escape(language)}(?![A-Za-z])", text) is not None


def _split_frontmatter(path: Path) -> tuple[str, str]:
    """Return the frontmatter and the body of one configuration issue template."""
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    assert lines[0].strip() == "---"
    closing = next(index for index in range(1, len(lines)) if lines[index].strip() == "---")
    return "".join(lines[1:closing]), "".join(lines[closing + 1 :])


def _frontmatter_keys(path: Path) -> list[str]:
    """Return the frontmatter key names of one configuration issue template."""
    frontmatter, _ = _split_frontmatter(path)
    return [line.split(":", 1)[0].strip() for line in frontmatter.splitlines()]


def _skill_issue_template_block() -> str:
    """Return the issue template body embedded in the feedback skill without its fence."""
    lines = FEEDBACK_SKILL_PATH.read_text(encoding="utf-8").splitlines()
    openings = [index for index, line in enumerate(lines) if line.strip() == ISSUE_TEMPLATE_FENCE]
    assert len(openings) == 1
    start = openings[0] + 1
    closing = next(
        (
            index
            for index in range(start, len(lines))
            if lines[index].strip() == ISSUE_TEMPLATE_CLOSING_FENCE
        ),
        None,
    )
    assert closing is not None
    block = "\n".join(lines[start:closing])
    assert ISSUE_TEMPLATE_ANCHOR in block
    return block


def _triage_section(path: Path) -> str:
    """Return the Triage section body so its wording can be checked in isolation."""
    text = path.read_text(encoding="utf-8")
    heading = TRIAGE_HEADING.search(text)
    assert heading is not None
    remainder = text[heading.end() :]
    following = SECOND_LEVEL_HEADING.search(remainder)
    return remainder if following is None else remainder[: following.start()]


def test_guide_commands_parse_with_shipped_cli() -> None:
    assert _documented_commands(GUIDE_PATH.read_text(encoding="utf-8"))
    assert _rejected_commands(GUIDE_PATH) == []


def test_skill_commands_parse_with_shipped_cli() -> None:
    assert SKILL_PATH.is_file()
    assert _documented_commands(SKILL_PATH.read_text(encoding="utf-8"))
    assert _rejected_commands(SKILL_PATH) == []


def test_feedback_skill_commands_parse_with_shipped_cli() -> None:
    assert FEEDBACK_SKILL_PATH.is_file()
    assert _documented_commands(FEEDBACK_SKILL_PATH.read_text(encoding="utf-8"))
    assert _rejected_commands(FEEDBACK_SKILL_PATH) == []


@pytest.mark.parametrize("document", [SKILL_PATH, FEEDBACK_SKILL_PATH])
def test_skills_document_the_version_command(document: Path) -> None:
    text = document.read_text(encoding="utf-8")
    assert "pluvy --version" in _documented_commands(text)
    assert "no version flag" not in text.lower()


def test_feedback_skill_targets_the_issue_tracker() -> None:
    assert "https://github.com/sectrend-cn/pluvy/issues/new" in FEEDBACK_SKILL_PATH.read_text(
        encoding="utf-8"
    )


def test_feedback_issue_template_mirrors_the_skill() -> None:
    block = _skill_issue_template_block()
    commands = _documented_commands(block)
    assert commands
    assert [command for command in commands if not _accepts(_arguments_for(command))] == []
    assert ISSUE_TEMPLATE_PATH.is_file()
    mirror = ISSUE_TEMPLATE_PATH.read_text(encoding="utf-8")
    headings = SECOND_LEVEL_HEADING.findall(block)
    assert headings
    assert set(SECOND_LEVEL_HEADING.findall(mirror)) == set(headings)
    frontmatter, body = _split_frontmatter(ISSUE_TEMPLATE_PATH)
    assert body.strip() == block.strip()
    names = [
        line.split(":", 1)[1].strip()
        for line in frontmatter.splitlines()
        if line.startswith("name:")
    ]
    assert names == [ISSUE_TEMPLATE_NAME]
    assert ISSUE_TEMPLATE_NAME in FEEDBACK_SKILL_PATH.read_text(encoding="utf-8")
    keys = _frontmatter_keys(ISSUE_TEMPLATE_PATH)
    assert len(keys) == len(ISSUE_TEMPLATE_FRONTMATTER_KEYS)
    assert set(keys) == ISSUE_TEMPLATE_FRONTMATTER_KEYS
    assert [key for key in ISSUE_TEMPLATE_FORBIDDEN_KEYS if key in mirror] == []
    assert _relative_links(ISSUE_TEMPLATE_PATH) == []


def test_guide_quotes_pointer_snippet_verbatim() -> None:
    assert POINTER_SNIPPET in GUIDE_PATH.read_text(encoding="utf-8")


def test_skill_quotes_pointer_snippet_verbatim() -> None:
    assert SKILL_PATH.is_file()
    assert POINTER_SNIPPET in SKILL_PATH.read_text(encoding="utf-8")


def test_guide_exposes_exactly_the_contract_anchors() -> None:
    assert _second_level_slugs(GUIDE_PATH.read_text(encoding="utf-8")) == CONTRACT_ANCHORS


def test_guide_repository_links_resolve() -> None:
    assert _missing_links(GUIDE_PATH) == []


def test_guide_links_the_agent_reference() -> None:
    assert AGENT_REFERENCE_PATH.is_file()
    assert AGENT_REFERENCE_LINK in _relative_links(GUIDE_PATH)
    assert _resolves(AGENT_REFERENCE_LINK, GUIDE_PATH)


@pytest.mark.parametrize(
    "document",
    [
        SKILL_PATH,
        FEEDBACK_SKILL_PATH,
        AGENT_REFERENCE_PATH,
        CHECKER_REFERENCE_PATH,
        SUPPRESSION_REFERENCE_PATH,
        POLICY_SAMPLE_PATH,
        *CHECKER_DOCUMENT_PATHS,
    ],
)
def test_skill_bundle_repository_links_resolve(document: Path) -> None:
    assert document.is_file()
    assert _missing_links(document) == []


def test_checker_reference_index_links_every_checker_document() -> None:
    assert _missing_checker_documents(CHECKER_DOCUMENT_PATHS) == []
    assert _missing_checker_document_links(CHECKER_DOCUMENT_LINKS, CHECKER_REFERENCE_PATH) == []


@pytest.mark.parametrize("document", CHECKER_DOCUMENT_PATHS)
def test_checker_document_names_its_own_checker(document: Path) -> None:
    assert _checker_documents_missing_own_name((document,)) == []


def test_function_size_document_names_every_size_diagnostic() -> None:
    text = (CHECKER_DOCUMENT_DIRECTORY / "function_size.md").read_text(encoding="utf-8")
    assert _undocumented_identifiers(text, SIZE_DIAGNOSTIC_IDS) == []


def test_skill_links_the_checker_reference() -> None:
    assert CHECKER_REFERENCE_PATH.is_file()
    assert CHECKER_REFERENCE_LINK in _relative_links(SKILL_PATH)
    assert _resolves(CHECKER_REFERENCE_LINK, SKILL_PATH)


def test_checker_reference_documents_every_checker_and_diagnostic() -> None:
    text = CHECKER_REFERENCE_PATH.read_text(encoding="utf-8")
    assert _undocumented_identifiers(text, CHECKER_IDS) == []
    assert _undocumented_identifiers(text, DIAGNOSTIC_IDS) == []


def test_registry_derived_contract_sets_keep_expected_sizes() -> None:
    """Guard against silently shrinking the runtime-derived contract sets."""
    assert len(CHECKER_IDS) == 22, sorted(CHECKER_IDS)
    assert len(DIAGNOSTIC_IDS) == 30, sorted(DIAGNOSTIC_IDS)
    assert len(SIZE_DIAGNOSTIC_IDS) == 5, sorted(SIZE_DIAGNOSTIC_IDS)


def test_new_checker_registration_enters_document_contract() -> None:
    """Prove a runtime-registered checker enters every derived document check."""
    states = (*RUNTIME_CHECKER_STATES, _NEW_CHECKER.configure(True))
    checker_ids = _checker_ids(states)
    diagnostic_ids = _diagnostic_ids(states)
    documents = _checker_document_paths(states)
    links = _checker_document_links(states)
    new_document = CHECKER_DOCUMENT_DIRECTORY / f"{_NEW_CHECKER.name}.md"
    new_link = f"checkers/{_NEW_CHECKER.name}.md"
    assert _NEW_CHECKER.name in checker_ids
    assert "module.lines" in diagnostic_ids
    assert new_document in documents
    assert new_link in links
    assert new_document in _missing_checker_documents(documents)
    assert new_link in _missing_checker_document_links(links, CHECKER_REFERENCE_PATH)
    assert _NEW_CHECKER.name in _checker_documents_missing_own_name(documents)
    reference_text = CHECKER_REFERENCE_PATH.read_text(encoding="utf-8")
    assert _NEW_CHECKER.name in _undocumented_identifiers(reference_text, checker_ids)
    assert "module.lines" in _undocumented_identifiers(reference_text, diagnostic_ids)


def test_link_resolution_ignores_the_repository_root() -> None:
    assert (REPOSITORY_ROOT / "README.md").is_file()
    assert not (GUIDE_PATH.parent / "README.md").exists()
    assert not _resolves("README.md", GUIDE_PATH)


def test_readme_links_the_guide() -> None:
    assert "docs/getting-started.md" in _relative_links(README_PATH)


@pytest.mark.parametrize("document", [GUIDE_PATH, SKILL_PATH])
def test_guidance_covers_suppression_in_every_supported_language(document: Path) -> None:
    text = document.read_text(encoding="utf-8")
    assert [phrase for phrase in STALE_SUPPRESSION_WORDING if phrase in text] == []
    triage = _triage_section(document)
    assert [
        language for language in SUPPRESSION_LANGUAGES if not _mentions_language(triage, language)
    ] == []


def test_skill_description_announces_suppression_for_every_supported_language() -> None:
    frontmatter = SKILL_PATH.read_text(encoding="utf-8").split("---")[1]
    assert "line suppression" in frontmatter
    assert "every supported language" in frontmatter
    assert "JS-family line suppression" not in frontmatter
