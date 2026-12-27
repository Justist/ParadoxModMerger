"""Source-preserving parser for Paradox (Clausewitz) script as used by EU4.

Ideas adopted from the two reference projects:

* Pyrony ``clausewitz.py``: quoted/unquoted scalars, bare values and anonymous
  blocks, line/column errors, and strict failure instead of partial trees.
* Stellaris-Bridge ``cwblock.py``: an ordered multi-map in which keys may repeat.

Differences: every node keeps source offsets and token ranges (so later phases can
slice, fingerprint or edit the original text), strings are only unescaped for
``\"`` and ``\\`` (Pyrony's ``unicode_escape`` decoding corrupts non-ASCII text),
and block nesting is handled iteratively so deeply nested files cannot hit the
interpreter recursion limit.
"""
from __future__ import annotations

import hashlib
import re
from bisect import bisect_right
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple


class ParseError(ValueError):
    """A syntax error carrying its source location."""
    
    def __init__(self, message: str, line: int, column: int, path: Optional[Path] = None):
        super().__init__(f"{path or '<text>'}:{line}:{column}: {message}")
        self.message, self.line, self.column, self.path = message, line, column, path


@dataclass(frozen=True, slots=True)
class Token:
    kind: str  # word | string | meta | op | open | close
    text: str
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class Scalar:
    text: str  # without surrounding quotes
    quoted: bool
    start: int
    end: int


@dataclass(slots=True)
class Entry:
    """``key op value``, a bare value (key is None) or an anonymous block."""
    
    key: Optional[Scalar]
    op: Optional[str]
    value: "Scalar | Block"
    start: int
    end: int
    first: int  # index of the first token
    last: int  # index of the last token (inclusive)


@dataclass(slots=True)
class Block:
    entries: List[Entry]
    start: int
    end: int
    
    def find(self, key: str) -> Optional[Entry]:
        """First entry with this (case-insensitive) key."""
        wanted = key.casefold()
        return next(
            (
                entry
                for entry in self.entries
                if entry.key is not None and entry.key.text.casefold() == wanted
            ),
            None,
        )
    
    def scalar(self, *keys: str) -> Optional[str]:
        """Text of the first scalar-valued entry whose key is one of ``keys``."""
        wanted = {key.casefold() for key in keys}
        return next(
            (
                entry.value.text
                for entry in self.entries
                if (
                    entry.key is not None
                    and entry.key.text.casefold() in wanted
                    and isinstance(entry.value, Scalar)
                )
            ),
            None,
        )


@dataclass(slots=True)
class ParsedFile:
    text: str
    tokens: List[Token]
    root: Block
    line_starts: List[int]
    
    def line_of(self, offset: int) -> int:
        return bisect_right(self.line_starts, offset)
    
    def fingerprint(self, entry: Entry) -> str:
        """Hash of an entry's token stream: ignores whitespace and comments."""
        digest = hashlib.blake2b(digest_size=10)
        for token in self.tokens[entry.first:entry.last + 1]:
            digest.update(token.text.encode("utf-8", "surrogatepass"))
            digest.update(b"\0")
        return digest.hexdigest()


_TOKEN = re.compile("|".join((
        r"(?P<space>\s+)",
        r"(?P<comment>#[^\n]*)",
        r'(?P<string>"(?:\\[\s\S]|[^"\\])*")',
        r"(?P<optional>\[\[!?[A-Za-z0-9_]+\])",
        r"(?P<open>\{)",
        r"(?P<close>\})",
        r"(?P<op>>=|<=|!=|==|\?=|=|>|<)",
        r"(?P<meta>@\[[^\]\n]*\])",
        r'(?P<word>[^\s{}=<>!?"#]+)',
)))
_SCALARS = frozenset({"word", "string", "meta", "optional"})


def _error(text: str, offset: int, message: str, path: Optional[Path]) -> ParseError:
    line = text.count("\n", 0, offset) + 1
    column = offset - (text.rfind("\n", 0, offset) + 1) + 1
    return ParseError(message, line, column, path)


def unquote(text: str) -> str:
    return re.sub(r'\\(["\\])', r"\1", text[1:-1])


def lex(text: str, path: Optional[Path] = None) -> List[Token]:
    tokens: List[Token] = []
    position, length, match = 0, len(text), _TOKEN.match
    while position < length:
        found = match(text, position)
        if found is None:
            if text[position] == '"':
                raise _error(text, position, "unterminated quoted string", path)
            raise _error(text, position, f"unexpected character {text[position]!r}", path)
        kind = found.lastgroup
        if kind is not None and kind not in ("space", "comment"):
            tokens.append(Token(kind, found.group(), position, found.end()))
        position = found.end()
    return tokens


def _scalar(token: Token) -> Scalar:
    quoted = token.kind == "string"
    return Scalar(unquote(token.text) if quoted else token.text, quoted, token.start, token.end)


def parse(text: str, path: Optional[Path] = None) -> ParsedFile:
    """Parse ``text`` completely or raise :class:`ParseError`."""
    if text.startswith("\ufeff"):
        text = text[1:]
    tokens = lex(text, path)
    root = current = Block([], 0, len(text))
    stack: List[Tuple[Block, Optional[Scalar], Optional[str], int, int, Token]] = []
    index, count = 0, len(tokens)
    while index < count:
        token = tokens[index]
        if token.kind == "close":
            if not stack:
                raise _error(text, token.start, "unmatched closing brace", path)
            parent, key, op, first, start, _ = stack.pop()
            current.end = token.end
            parent.entries.append(Entry(key, op, current, start, token.end, first, index))
            current, index = parent, index + 1
        elif token.kind == "open":
            stack.append((current, None, None, index, token.start, token))
            current, index = Block([], token.start, token.end), index + 1
        elif token.kind in _SCALARS:
            following = tokens[index + 1] if index + 1 < count else None
            if following is not None and following.kind == "op":
                if index + 2 >= count:
                    raise _error(text, following.start, "missing value after operator", path)
                value = tokens[index + 2]
                if value.kind == "open":
                    stack.append((current, _scalar(token), following.text, index,
                                  token.start, value))
                    current, index = Block([], value.start, value.end), index + 3
                elif value.kind in _SCALARS:
                    current.entries.append(Entry(_scalar(token), following.text, _scalar(value),
                        token.start, value.end, index, index + 2))
                    index += 3
                else:
                    raise _error(text, value.start, "expected a value after the operator", path)
            else:
                current.entries.append(Entry(None, None, _scalar(token), token.start,
                    token.end, index, index))
                index += 1
        else:
            raise _error(text, token.start, f"unexpected {token.text!r}", path)
    if stack:
        raise _error(text, stack[-1][5].start, "unclosed block", path)
    line_starts = [0] + [m.end() for m in re.finditer("\n", text)]
    return ParsedFile(text, tokens, root, line_starts)
