"""Source-preserving emission. Files without edits are copied byte-for-byte."""
from __future__ import annotations

import hashlib
from pathlib import PurePosixPath
from typing import Dict, Iterable, List, Mapping, Sequence, Set, Tuple

from .model import Artifact, Decision, Plan, SourceFile
from .policy import Selection
from .profiles import Definition, Document, Header

Edit = Tuple[int, int, str]


def apply_edits(text: str, edits: Iterable[Edit]) -> str:
    boundary = len(text)
    for start, end, replacement in sorted(edits, reverse=True):
        if start < 0 or end < start or end > boundary:
            raise ValueError("Invalid or overlapping source edits")
        text = text[:start] + replacement + text[end:]
        boundary = start
    return text


def generated(relative: str, sources: Sequence[SourceFile], data: bytes) -> Artifact:
    return Artifact(relative, tuple(sources), hashlib.sha256(data).hexdigest(), data)


def definition_text(definition: Definition, selections: Mapping[Definition, Selection],
        nested: Mapping[Definition, List[Edit]]) -> str:
    selection = selections[definition]
    if selection.text is not None:
        return selection.text
    edits = [(start - definition.start, end - definition.start, text)
             for start, end, text in nested.get(definition, [])]
    return apply_edits(definition.text, edits)


def compatible_contexts(documents: Sequence[Document]) -> bool:
    values: Dict[Tuple[str, str], str] = {}
    for doc in documents:
        for header in doc.headers:
            if header.key.casefold() == "namespace":
                continue
            key = header.container.casefold(), header.key
            if key in values and values[key] != header.value:
                return False
            values[key] = header.value
    return True


def _encode(doc: Document, text: str, merged: bool = False) -> bytes:
    if doc.profile == "localisation":
        return text.lstrip("\ufeff").encode("utf-8-sig")
    try:
        return text.encode(doc.encoding)
    except UnicodeEncodeError:
        # A lower-priority source may add characters absent from the target codepage.
        return text.encode("utf-8-sig")


def emit_documents(plan: Plan, groups: Mapping[str, Sequence[Document]],
        selections: Mapping[Definition, Selection],
        nested: Mapping[Definition, List[Edit]],
        occupied: Set[str]) -> None:
    for key, docs in sorted(groups.items()):
        if len(docs) == 1:
            _single(plan, docs[0].source.relative, docs[0], selections, nested)
        elif compatible_contexts(docs):
            target = docs[-1].source.relative
            text = _combine(docs, selections, nested)
            plan.files[key] = generated(target, [d.source for d in docs], _encode(docs[-1], text, True))
        else:
            # Keep each file-local macro/constant context intact. Do not rename variables
            # inside quoted templates or move code into an incompatible constant scope.
            _single(plan, docs[-1].source.relative, docs[-1], selections, nested)
            for index, doc in enumerate(docs[:-1]):
                if not any(d in selections for d in doc.definitions):
                    continue
                path = PurePosixPath(doc.source.relative)
                number = index
                while True:
                    extra = str(path.with_name(f"_pmm_{doc.source.mod.order:04d}_{number:04d}_{path.name}"))
                    if extra.casefold() not in occupied:
                        break
                    number += 1
                occupied.add(extra.casefold())
                _single(plan, extra, doc, selections, nested)
                plan.decisions.append(Decision("context-partition", doc.source.relative,
                    "preserve-file-local-constants", extra))


def _single(plan: Plan, relative: str, doc: Document,
        selections: Mapping[Definition, Selection], nested: Mapping[Definition, List[Edit]]) -> None:
    edits: List[Edit] = []
    for definition in doc.definitions:
        if definition not in selections:
            edits.append((definition.start, definition.end, ""))
        else:
            body = definition_text(definition, selections, nested)
            if body != definition.text:
                edits.append((definition.start, definition.end, body))
    if not edits and relative == doc.source.relative:
        plan.files[relative.casefold()] = Artifact(relative, (doc.source,), doc.digest)
    else:
        text = apply_edits(doc.text, edits)
        # Even an emptied script remains at its original path to shadow the vanilla file.
        plan.files[relative.casefold()] = generated(relative, (doc.source,), _encode(doc, text))


def _combine(docs: Sequence[Document], selections: Mapping[Definition, Selection],
        nested: Mapping[Definition, List[Edit]]) -> str:
    headers: Dict[Tuple[str, str, str], Header] = {}
    containers: List[str] = []
    for doc in docs:
        containers.extend(c for c in doc.containers if c not in containers)
        for header in doc.headers:
            slot = header.value if header.key.casefold() == "namespace" else ""
            headers[(header.container, header.key, slot)] = header
    lines = ["# Generated by ParadoxModMerger; definition-level priority."]
    lines.extend(h.text for h in headers.values() if not h.container)
    if docs[0].profile == "localisation":
        lines.extend(definition_text(d, selections, nested).rstrip("\r\n")
                     for doc in docs for d in doc.definitions if d in selections)
        return "\n".join(lines) + "\n"
    lines.extend(definition_text(d, selections, nested)
                 for doc in docs for d in doc.definitions if d in selections and not d.container)
    for container in containers:
        lines.append(container + " = {")
        lines.extend(h.text for h in headers.values() if h.container == container)
        lines.extend(definition_text(d, selections, nested)
                     for doc in docs for d in doc.definitions
                     if d in selections and d.container == container)
        lines.append("}")
    return "\n\n".join(lines) + "\n"
