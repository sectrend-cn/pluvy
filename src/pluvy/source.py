"""Language identities and immutable source snapshots."""

from dataclasses import dataclass
from typing import ClassVar, Protocol


@dataclass(frozen=True)
class Language:
    """Open language identity; plugins declare new values without editing an enum."""

    value: str
    PYTHON: ClassVar["Language"]
    GO: ClassVar["Language"]
    JAVA: ClassVar["Language"]
    JAVASCRIPT: ClassVar["Language"]
    TYPESCRIPT: ClassVar["Language"]
    TSX: ClassVar["Language"]
    RUST: ClassVar["Language"]

    def __post_init__(self) -> None:
        if not self.value or not self.value.isidentifier():
            raise ValueError("Language identities must be nonempty identifiers")

    def __str__(self) -> str:
        return self.value


Language.PYTHON = Language("python")
Language.GO = Language("go")
Language.JAVA = Language("java")
Language.JAVASCRIPT = Language("javascript")
Language.TYPESCRIPT = Language("typescript")
Language.TSX = Language("tsx")
Language.RUST = Language("rust")


class SourceEncoding(Protocol):
    """Convert stored source bytes into the UTF-8 content every snapshot carries.

    ``to_utf8`` returns UTF-8 content or raises ``ValueError`` when the bytes cannot
    be read as source text of the owning language.
    """

    def to_utf8(self, content: bytes) -> bytes: ...


@dataclass(frozen=True)
class Utf8Encoding:
    """Accept only content that is already valid UTF-8, unchanged."""

    def to_utf8(self, content: bytes) -> bytes:
        """Return the content after proving it decodes strictly as UTF-8."""
        content.decode("utf-8")
        return content


@dataclass(frozen=True)
class LanguageDefinition:
    """A language plugin owns identity, file discovery and source text encoding."""

    language: Language
    suffixes: tuple[str, ...]
    encoding: SourceEncoding = Utf8Encoding()


@dataclass(frozen=True)
class Source:
    """An exact UTF-8 source snapshot, independent of its storage location."""

    path: str
    content: bytes
    language: Language
    changed_lines: frozenset[int] | None = None
