"""EU4 definition identities and source contexts, independent of resolution policy.

Add a profile here to extend coverage; do not teach the priority resolver about syntax.
Unregistered categories remain whole-file artifacts rather than guessed dictionaries.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Tuple

from .cwparse import Block, Entry, parse, ParsedFile, Scalar
from .model import Identity, SourceFile


class Unsupported(ValueError):
    pass


ROOT_CATEGORIES = frozenset({
        "ideas", "scripted_effects", "scripted_triggers", "event_modifiers", "opinion_modifiers",
        "triggered_modifiers", "province_triggered_modifiers", "government_reforms", "governments",
        "policies", "religions", "cultures", "buildings", "subject_types", "estates",
        "estate_privileges", "ages", "institutions", "tradegoods", "trade_goods", "personalities", "static_modifiers",
        "ruler_personalities", "advisor_types", "country_tags", "custom_gui",
        "on_actions", "trade_companies", "colonial_regions", "trade_nodes", "bookmarks",
        "cb_types", "wargoal_types", "casus_belli", "mercenary_companies", "great_projects",
        "diplomatic_actions", "scripted_localisation", "scripted_guis",
})
NAMED = {("custom_gui", "custom_button")          : "name",
         ("custom_gui", "custom_icon")            : "name",
         ("scripted_localisation", "defined_text"): "name"}
EVENTS = frozenset({"country_event", "province_event"})
LOC_HEADER = re.compile(r'^\s*(l_[A-Za-z_]+)\s*:\s*(?:#.*)?$')
LOC_LINE = re.compile(r'^\s*([^\s:#"]+)\s*:\d*\s+"(?:\\.|[^"\\])*"\s*(?:#.*)?$')


@dataclass(frozen=True, slots=True)
class Header:
    container: str
    key: str
    value: str
    text: str


@dataclass(slots=True, eq=False)
class Document:
    source: SourceFile
    text: str
    encoding: str
    profile: str
    digest: str = ""
    parsed: Optional[ParsedFile] = None
    definitions: List[Definition] = field(default_factory=list)
    headers: List[Header] = field(default_factory=list)
    containers: List[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True, eq=False)
class Definition:
    document: Document
    identity: Identity
    container: str
    start: int
    end: int
    line: int
    fingerprint: str
    entry: Optional[Entry] = None
    
    @property
    def source(self) -> SourceFile:
        return self.document.source
    
    @property
    def rank(self) -> Tuple[int, str, int]:
        return self.source.mod.order, self.source.key, self.start
    
    @property
    def text(self) -> str:
        return self.document.text[self.start:self.end]
    
    @property
    def location(self) -> str:
        return self.source.location(self.line)


def category(path: str) -> Optional[str]:
    if path.startswith("localisation/") and path.endswith(".yml"):
        return "localisation"
    if path.startswith("events/") and path.endswith(".txt"):
        return "events"
    if path.startswith("decisions/") and path.endswith(".txt"):
        return "decisions"
    if path.startswith("missions/") and path.endswith(".txt"):
        return "missions"
    if path.startswith("interface/") and path.endswith((".gui", ".gfx")):
        return "interface"
    parts = path.split("/")
    if len(parts) >= 3 and parts[0] == "common" and parts[1] in ROOT_CATEGORIES and path.endswith(".txt"):
        return f"common/{parts[1]}"
    return None


def parse_document(source: SourceFile, text: str, encoding: str) -> Document:
    profile = category(source.key)
    if profile is None:
        raise Unsupported("no registered definition profile")
    doc = Document(source, text, encoding, profile)
    if profile == "localisation":
        return _localisation(doc)
    parsed = doc.parsed = parse(text, source.path)
    doc.text = parsed.text  # offsets refer to the BOM-free buffer
    seen: Dict[str, int] = {}
    for entry in parsed.root.entries:
        if entry.key is None or entry.op != "=":
            raise Unsupported("root contains non-definition syntax")
        key = entry.key.text
        if key.startswith("@") or (profile == "events" and key.casefold() == "namespace"):
            _header(doc, "", entry)
        elif profile == "decisions":
            if key.casefold() not in {"country_decisions", "province_decisions"} or not isinstance(entry.value, Block):
                raise Unsupported(f"unknown decisions wrapper {key!r}")
            _wrapper(doc, key, entry.value, "decision")
        elif profile == "interface":
            if key.casefold() not in {"guitypes", "spritetypes"} or not isinstance(entry.value, Block):
                raise Unsupported(f"unknown interface wrapper {key!r}")
            _wrapper(doc, key, entry.value, "gui_window" if source.key.endswith(".gui") else "sprite")
        elif profile == "events":
            if key.casefold() not in EVENTS or not isinstance(entry.value, Block):
                raise Unsupported(f"unknown event statement {key!r}")
            name = entry.value.scalar("id")
            if not name or name.startswith(("@", "$")):
                raise Unsupported("event ID is absent or not a literal")
            prefix, separator, number = name.rpartition(".")
            if number.isdecimal():
                name = (prefix + separator if separator else "") + (number.lstrip("0") or "0")
            _add(doc, Identity("event", name), "", entry)
        else:
            kind = "mission_series" if profile == "missions" else profile
            name = key
            if inner_key := NAMED.get(
                (profile.removeprefix("common/"), key.casefold())
            ):
                if not isinstance(entry.value, Block) or not (inner := entry.value.scalar(inner_key)):
                    raise Unsupported(f"{key} needs a literal {inner_key}")
                name = f"{key.casefold()}:{inner}"
            elif key in seen:
                # Scripted effects are unique by key; their collisions are intentionally resolved.
                if profile not in {"common/scripted_effects", "common/scripted_triggers", "missions"}:
                    raise Unsupported(f"repeated unclassified declaration {key!r}")
            seen[key] = 1
            _add(doc, Identity(kind, name), "", entry)
    return doc


def _add(doc: Document, identity: Identity, container: str, entry: Entry) -> None:
    assert doc.parsed is not None
    doc.definitions.append(Definition(doc, identity, container, entry.start, entry.end,
        doc.parsed.line_of(entry.start), doc.parsed.fingerprint(entry), entry))


def _header(doc: Document, container: str, entry: Entry) -> None:
    assert entry.key is not None
    if not isinstance(entry.value, Scalar):
        raise Unsupported("block-valued file constants are not supported")
    doc.headers.append(Header(container, entry.key.text, doc.text[entry.value.start:entry.value.end],
        doc.text[entry.start:entry.end]))


def _wrapper(doc: Document, key: str, block: Block, kind: str) -> None:
    key = {"guitypes": "guiTypes", "spritetypes": "spriteTypes"}.get(key.casefold(), key.casefold())
    if key not in doc.containers:
        doc.containers.append(key)
    for entry in block.entries:
        if entry.key is None or entry.op != "=":
            raise Unsupported(f"unclassified content in {key}")
        if entry.key.text.startswith("@"):
            _header(doc, key, entry)
            continue
        if not isinstance(entry.value, Block):
            raise Unsupported(f"non-block definition in {key}")
        name = entry.key.text if kind == "decision" else entry.value.scalar("name")
        if not name:
            raise Unsupported(f"unnamed {kind}")
        # Decisions in country/province wrappers share a global decision identity.
        _add(doc, Identity(kind, name), key, entry)


def _localisation(doc: Document) -> Document:
    language: Optional[str] = None
    offset = 0
    for number, line in enumerate(doc.text.splitlines(keepends=True), 1):
        clean = line.lstrip("\ufeff") if offset == 0 else line
        if header := LOC_HEADER.match(clean.rstrip("\r\n")):
            if language is not None:
                raise Unsupported("multiple language headers in one localisation file")
            language = header[1]
            if language is not None:
                doc.headers.append(Header("", "language", language, f"{language}:"))
        elif not clean.strip() or clean.lstrip().startswith("#"):
            pass
        elif language and (match := LOC_LINE.match(clean.rstrip("\r\n"))):
            digest = hashlib.sha256(clean.strip().encode("utf-8")).hexdigest()
            doc.definitions.append(
                Definition(
                    doc,
                    Identity(f"localisation:{language}", match[1]),
                    "",
                    offset,
                    offset + len(line),
                    number,
                    digest,
                )
            )
        else:
            raise Unsupported(f"unrecognised localisation line {number}")
        offset += len(line)
    if language is None:
        raise Unsupported("no language header")
    return doc


def mission_children(definition: Definition) -> Iterable[Entry]:
    entry = definition.entry
    if definition.identity.kind != "mission_series" or entry is None or not isinstance(entry.value, Block):
        return
    for child in entry.value.entries:
        if child.key and isinstance(child.value, Block) and child.value.find("position") is not None:
            yield child
