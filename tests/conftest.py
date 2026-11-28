"""Session-wide guard: every Rust fixture must parse without syntax errors."""

from collections.abc import Iterator

import pytest
from tree_sitter import Tree

from pluvy.parsing import treesitter
from pluvy.source import Source

_RECOVERED_TEST = b"fn broken( {"
_RUST_SUFFIX = ".rs"
_recovered: list[tuple[str, bytes]] = []


_RECOVERY_TEST = "tests/test_rust.py::test_rust_recovered_syntax_warns_and_keeps_type_findings"


@pytest.fixture(scope="session", autouse=True)
def _rust_parse_guard(request: pytest.FixtureRequest) -> Iterator[None]:
    """Record every recovered Rust parse and fail the session on an unintended one."""
    original = treesitter.TreeParser.tree

    def recording(self: treesitter.TreeParser, source: Source) -> Tree:
        tree = original(self, source)
        if source.path.endswith(_RUST_SUFFIX) and tree.root_node.has_error:
            _recovered.append((source.path, source.content))
        return tree

    patch = pytest.MonkeyPatch()
    patch.setattr(treesitter.TreeParser, "tree", recording)
    yield
    patch.undo()
    recovered = tuple(_recovered)
    _recovered.clear()
    unexpected = tuple(
        (path, content) for path, content in recovered if _RECOVERED_TEST not in content
    )
    assert not unexpected, tuple((path, content[:120]) for path, content in unexpected)
    if any(item.nodeid == _RECOVERY_TEST for item in request.session.items):
        assert recovered, "the recovery test must still exercise a recovered parse"
