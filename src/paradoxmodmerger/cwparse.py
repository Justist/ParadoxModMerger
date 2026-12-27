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
    value: Scalar | Block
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
        return next((entry for entry in self.entries if entry.key is not None and entry.key.text.casefold() == wanted),
            None, )
    
    def scalar(self, *keys: str) -> Optional[str]:
        """Text of the first scalar-valued entry whose key is one of ``keys``."""
        wanted = {key.casefold() for key in keys}
        return next((entry.value.text for entry in self.entries if
                     (entry.key is not None and entry.key.text.casefold() in wanted and isinstance(entry.value,
                         Scalar))), None, )


@dataclass(slots=True)
class ParsedFile:
    text: str
    tokens: list[Token]
    root: Block
    line_starts: list[int]
    
    def line_of(self, offset: int) -> int:
        return bisect_right(self.line_starts, offset)
    
    def fingerprint(self, entry: Entry) -> str:
        """Hash of an entry's token stream: ignores whitespace and comments."""
        digest = hashlib.blake2b(digest_size=10)
        for token in self.tokens[entry.first:entry.last + 1]:
            digest.update(token.text.encode("utf-8", "surrogatepass"))
            digest.update(b"\0")
        return digest.hexdigest()


_TOKEN = re.compile(
    "|".join((r"(?P<space>\s+)", r"(?P<comment>#[^\n]*)", r'(?P<string>"(?:\\.|[^"\\\n])*")', r"(?P<open>\{)",
              r"(?P<close>\})", r"(?P<op>>=|<=|!=|==|\?=|=|>|<)", r"(?P<meta>@\[[^\]\n]*\])",
              r'(?P<word>[^\s{}=<>!?"#]+)',)))
_SCALARS = frozenset({"word", "string", "meta"})


def _error(text: str, offset: int, message: str, path: Optional[Path]) -> ParseError:
    line = text.count("\n", 0, offset) + 1
    column = offset - (text.rfind("\n", 0, offset) + 1) + 1
    return ParseError(message, line, column, path)


def unquote(text: str) -> str:
    return re.sub(r'\\(["\\])', r"\1", text[1:-1])


def lex(text: str, path: Optional[Path] = None) -> list[Token]:
    tokens: list[Token] = []
    position, length, match = 0, len(text), _TOKEN.match
    while position < length:
        found = match(text, position)
        if found is None:
            if text[position] == '"':
                raise _error(text, position, "unterminated quoted string", path)
            raise _error(text, position, f"unexpected character {text[position]!r}", path)
        kind = found.lastgroup
        if kind and kind not in ("space", "comment"):
            tokens.append(Token(kind, found.group(), position, found.end()))
        position = found.end()
    return tokens


def _scalar(token: Token) -> Scalar:
    quoted = token.kind == "string"
    return Scalar(unquote(token.text) if quoted else token.text, quoted, token.start, token.end)


def _line_starts(text: str) -> list[int]:
    """Return the source offset of the first character on each line."""
    return [0, *(match.end() for match in re.finditer("\n", text))]


def _append_entry(
        block: Block,
        key: Optional[Scalar],
        operator: Optional[str],
        value: Scalar | Block,
        first: int,
        last: int,
) -> None:
    """Append an entry using the source range covered by its value."""
    end = value.end
    start = key.start if key is not None else value.start
    block.entries.append(Entry(key, operator, value, start, end, first, last))


def _close_block(
        text: str,
        path: Optional[Path],
        tokens: List[Token],
        stack: List[Tuple[Block, Optional[Scalar], Optional[str], int, int]],
        current: Block,
        index: int,
) -> Block:
    """Close the current block and attach it to its parent."""
    token = tokens[index]
    if not stack:
        raise _error(text, token.start, "unmatched closing brace", path)
    
    parent, key, operator, first, start = stack.pop()
    current.end = token.end
    parent.entries.append(
        Entry(key, operator, current, start, token.end, first, index)
    )
    return parent


def parse(text: str, path: Optional[Path] = None) -> ParsedFile:
    """Parse ``text`` completely or raise :class:`ParseError`.

    Parsing is iterative so nesting depth is limited by available memory rather
    than Python's recursion limit. The input is either parsed completely or an
    error is raised; no partial tree is returned.
    """
    if text.startswith("\ufeff"):
        text = text[1:]
    
    tokens = lex(text, path)
    root = Block([], 0, len(text))
    current = root
    
    # parent, key, operator, first-token index, opening offset
    stack: List[Tuple[Block, Optional[Scalar], Optional[str], int, int]] = []
    index = 0
    
    while index < len(tokens):
        token = tokens[index]
        
        if token.kind == "close":
            current = _close_block(text, path, tokens, stack, current, index)
            index += 1
            continue
        
        if token.kind == "open":
            stack.append((current, None, None, index, token.start))
            current = Block([], token.start, token.end)
            index += 1
            continue
        
        if token.kind not in _SCALARS:
            raise _error(text, token.start, f"unexpected {token.text!r}", path)
        
        key_token = token
        operator_index = index + 1
        has_operator = (
            operator_index < len(tokens)
            and tokens[operator_index].kind == "op"
        )
        
        if not has_operator:
            _append_entry(
                current,
                None,
                None,
                _scalar(key_token),
                index,
                index,
            )
            index += 1
            continue
        
        operator_token = tokens[operator_index]
        value_index = operator_index + 1
        
        if value_index >= len(tokens):
            raise _error(
                text,
                operator_token.start,
                "missing value after operator",
                path,
            )
        
        value_token = tokens[value_index]
        key = _scalar(key_token)
        
        if value_token.kind == "open":
            stack.append((
                    current,
                    key,
                    operator_token.text,
                    index,
                    key_token.start,
            ))
            current = Block([], value_token.start, value_token.end)
            index = value_index + 1
            continue
        
        if value_token.kind not in _SCALARS:
            raise _error(
                text,
                value_token.start,
                "expected a value after the operator",
                path,
            )
        
        _append_entry(
            current,
            key,
            operator_token.text,
            _scalar(value_token),
            index,
            value_index,
        )
        index = value_index + 1
    
    if stack:
        raise _error(text, stack[-1][4], "unclosed block", path)
    
    return ParsedFile(text, tokens, root, _line_starts(text))
