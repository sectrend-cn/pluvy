"""Python source encoding declarations (PEP 263) for snapshot reading."""

import codecs
import io
import tokenize
from dataclasses import dataclass

_UTF8 = frozenset({codecs.lookup("utf-8").name, codecs.lookup("utf-8-sig").name})


@dataclass(frozen=True)
class PythonSourceEncoding:
    """Read Python sources with the encoding the interpreter itself would use.

    ``tokenize.detect_encoding`` applies the PEP 263 rules: a UTF-8 byte order mark,
    or a ``coding`` declaration on the first line, or on the second line after a
    comment-only or blank first line. Without either, the source must be UTF-8.
    UTF-8 sources, with or without a byte order mark, are returned unchanged. Declared
    sources are decoded strictly and re-encoded as UTF-8; line breaks are preserved,
    so diagnostic lines do not move.
    A missing, unknown or contradicted declaration fails as ``ValueError``.
    """

    def to_utf8(self, content: bytes) -> bytes:
        """Return UTF-8 content for one Python source or raise ``ValueError``."""
        try:
            declared, _ = tokenize.detect_encoding(io.BytesIO(content).readline)
            codec = codecs.lookup(declared)
        except (SyntaxError, LookupError) as error:
            raise ValueError(f"unreadable Python encoding declaration: {error}") from error
        if codec.name in _UTF8:
            content.decode("utf-8")
            return content
        return content.decode(codec.name).encode("utf-8")
