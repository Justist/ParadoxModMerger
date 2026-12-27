"""Layer sources, extract definitions, resolve identities, then ask the renderer to emit.

This orchestrator does not decide how two definition bodies should be combined.
The profile registry determines identity; DefinitionPolicy determines precedence.
"""
from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from types import MappingProxyType
from typing import Dict, List, Optional, Sequence, Tuple

from .cwparse import ParseError
from .model import Artifact, Config, Decision, Identity, Issue, Mod, Plan, SourceFile
from .policy import BatchPolicy, DefinitionPolicy, PriorityPolicy, ResolutionContext, Selection
from .profiles import category, Definition, Document, mission_children, parse_document, Unsupported
from .render import Edit, emit_documents
from .sources import BuildError, decode, file_digest, scan

HISTORY = re.compile(r'^history/(provinces|countries)/(\d+|[A-Za-z]{3})(?:[^A-Za-z0-9/].*|\.txt)$')


def analyze(config: Config, mods: Sequence[Mod], policy: Optional[DefinitionPolicy] = None) -> Plan:
    plan = Plan(config, tuple(mods))
    candidates = _collect(plan)
    documents: Dict[str, List[Document]] = {}
    opaque: Dict[str, List[SourceFile]] = {}
    digests_by_source: Dict[str, str] = {}
    for key, files in sorted(candidates.items()):
        docs: List[Document] = []
        digests = set()
        if len(files) > 1:
            for source_file in files:
                value = file_digest(source_file.path)
                digests_by_source[str(source_file.path)] = value
                digests.add(value)
        effective = [files[-1]] if len(digests) == 1 else files
        if len(files) > 1 and len(digests) == 1:
            plan.identical[key] = tuple(files)
        if category(key):
            for source_effect in effective:
                try:
                    raw = source_effect.path.read_bytes()
                    text, encoding = decode(raw)
                    doc = parse_document(source_effect, text, encoding)
                    doc.digest = hashlib.sha256(raw).hexdigest()
                    docs.append(doc)
                except (ParseError, Unsupported) as exc:
                    if config.strict_parse:
                        raise BuildError(f"{source_effect.location()}: {exc}") from exc
                    plan.issues.append(Issue("warning", "file-fallback",
                        f"Cannot safely definition-merge {files[-1].relative}: {exc}; use whole-file priority.",
                        tuple(f.location() for f in files)))
                    docs = []
        if docs:
            documents[key] = docs
        else:
            opaque[key] = files
        if len(files) > 1 and (len(digests) > 1 and config.mode == "check"):
            plan.issues.append(Issue("error", "file-conflict", f"Different versions of {files[-1].relative}",
                tuple(f.location() for f in files)))
    groups: Dict[Identity, List[Definition]] = defaultdict(list)
    for docs in documents.values():
        for doc in docs:
            for definition in doc.definitions:
                identity = _identity(plan, definition.identity)
                groups[identity].append(definition)
                plan.indexed_definitions += 1
    resolver = policy or PriorityPolicy()
    if isinstance(resolver, BatchPolicy):
        resolver.prepare(ResolutionContext(config,
            MappingProxyType({identity: tuple(options) for identity, options in groups.items()}),
            tuple(doc for docs in documents.values() for doc in docs)))
    selections: Dict[Definition, Selection] = {}
    for identity, options in groups.items():
        selected = resolver.resolve(identity, options)
        if selected.winner not in options:
            raise BuildError(f"Policy returned an unrelated definition for {identity}")
        selections[selected.winner] = selected
        _audit(plan, identity, selected)
        if len(options) > 1:
            _record(plan, identity, selected, options)
    nested = _missions(plan, selections, resolver)
    emit_documents(plan, documents, selections, nested, set(candidates))
    _opaque(plan, opaque, digests_by_source)
    for artifact in plan.files.values():
        if artifact.data is None or category(artifact.relative.casefold()) is None:
            continue
        text, encoding = decode(artifact.data)
        origin = artifact.sources[-1]
        virtual = SourceFile(artifact.relative, origin.path, origin.mod, len(artifact.data))
        try:
            parse_document(virtual, text, encoding)
        except (ParseError, Unsupported) as exc:
            raise BuildError(f"Invalid generated structure in {artifact.relative}: {exc}") from exc
    plan.issues.sort(key=lambda i: (i.severity != "error", i.code, i.message))
    return plan


def _identity(plan: Plan, identity: Identity) -> Identity:
    return Identity(identity.kind, identity.name.casefold() if plan.config.ignore_id_case else identity.name)


def _audit(plan: Plan, identity: Identity, selection: Selection) -> None:
    winner = selection.winner
    plan.resolved_definitions.append({
            "kind"        : identity.kind,
            "id"          : identity.name,
            "mod"         : winner.source.mod.name,
            "mod_order"   : winner.source.mod.order,
            "source_path" : str(winner.source.path),
            "file"        : winner.source.relative,
            "line"        : winner.line,
            "rule"        : selection.rule,
            "fingerprint" : winner.fingerprint,
            "contributors": [definition.location for definition in selection.contributors]})


def _record(plan: Plan, identity: Identity, selected: Selection, options: Sequence[Definition]) -> None:
    winner = selected.winner
    discarded = tuple(d.location for d in options if d is not winner)
    plan.decisions.append(Decision(identity.kind, identity.name, selected.rule, winner.location, discarded))
    if len({d.source.mod.order for d in options}) < len(options):
        plan.issues.append(Issue("warning", "duplicate-within-mod",
            f"Repeated {identity.kind} {identity.name!r}; same-mod ties use filename then source order.",
            tuple(d.location for d in options)))
    if plan.config.mode == "check" and len({d.fingerprint for d in options}) > 1:
        plan.issues.append(Issue("error", "definition-conflict",
            f"{identity.kind} {identity.name!r} has conflicting definitions", tuple(d.location for d in options)))


def _collect(plan: Plan) -> Dict[str, List[SourceFile]]:
    candidates: Dict[str, List[SourceFile]] = defaultdict(list)
    masks: Dict[str, str] = {}
    names = {m.name: m for m in plan.mods}
    for mod in plan.mods:
        for dependency in mod.dependencies:
            if dependency not in names or names[dependency].order >= mod.order:
                plan.issues.append(Issue("warning", "dependency-order",
                    f"{mod.name}: dependency {dependency!r} is missing or not lower priority; input order is "
                    f"retained."))
        for mask in mod.replace_paths:
            normalized = mask.casefold()
            masks[normalized] = mask
            for key in list(candidates):
                if key == normalized or key.startswith(f"{normalized}/"):
                    removed = candidates.pop(key)
                    plan.decisions.append(Decision("replace_path", key, "suppress-earlier-layer",
                        mod.name, tuple(f.location() for f in removed)))
                    if plan.config.mode == "check":
                        plan.issues.append(Issue("error", "replace-path", f"{mod.name} suppresses {key}"))
        files, ignored = scan(mod)
        if ignored:
            plan.issues.append(Issue("warning", "ignored-root-files", f"{mod.name}: ignored {', '.join(ignored)}"))
        seen: Dict[str, SourceFile] = {}
        for source in files:
            if source.key in seen:
                raise BuildError(f"Case-only path collision inside {mod.name}: {source.relative}")
            seen[source.key] = source
            candidates[source.key].append(source)
    # Preserve vanilla suppression, even when the suppressing mod contributed no files.
    plan.replace_paths = tuple(
        value
        for key, value in sorted(masks.items())
        if not any(
            key.startswith(f"{parent}/") for parent in masks if parent != key
        )
    )
    return dict(candidates)


def _missions(plan: Plan, selections: Dict[Definition, Selection],
        resolver: DefinitionPolicy) -> Dict[Definition, List[Edit]]:
    children: Dict[Identity, List[Tuple[Definition, Definition]]] = defaultdict(list)
    for parent in selections:
        for entry in mission_children(parent):
            assert entry.key is not None and parent.document.parsed is not None
            child = Definition(parent.document, Identity("mission", entry.key.text), "",
                entry.start, entry.end, parent.document.parsed.line_of(entry.start),
                parent.document.parsed.fingerprint(entry), entry)
            children[_identity(plan, child.identity)].append((parent, child))
            plan.indexed_definitions += 1
    edits: Dict[Definition, List[Edit]] = defaultdict(list)
    for identity, members in children.items():
        options = [child for _, child in members]
        selection = resolver.resolve(identity, options)
        if selection.winner not in options:
            raise BuildError(f"Policy returned an unrelated mission for {identity}")
        _audit(plan, identity, selection)
        if len(options) > 1:
            _record(plan, identity, selection, options)
        for parent, child in members:
            if child is not selection.winner:
                edits[parent].append((child.start, child.end, ""))
    return dict(edits)


def _opaque(plan: Plan, groups: Dict[str, List[SourceFile]], digests: Dict[str, str]) -> None:
    # History files identify an entity through their filenames: never concatenate their date/effect sequences.
    history: Dict[Tuple[str, str], List[SourceFile]] = defaultdict(list)
    others: Dict[str, List[SourceFile]] = {}
    for key, files in groups.items():
        if match := HISTORY.match(key):
            history[(match[1], match[2].lstrip("0") or "0")].extend(files)
        else:
            others[key] = files
    for identity, files in history.items():
        winner = max(files, key=lambda f: (f.mod.order, f.key))
        others[winner.key] = files
        if len({f.key for f in files}) > 1:
            if plan.config.mode == "check":
                plan.issues.append(Issue("error", "identity-conflict", f"Multiple history paths for {identity}"))
            plan.issues.append(Issue("warning", "history-alias",
                f"History entity {identity} uses different filenames; selected {winner.relative}. Vanilla aliases are "
                f"not inspected."))
    for key, files in sorted(others.items()):
        winner = max(files, key=lambda f: (f.mod.order, f.key))
        plan.files[key] = Artifact(winner.relative, (winner,),
            digests.get(str(winner.path)) or file_digest(winner.path))
        if len(files) > 1:
            plan.decisions.append(Decision("file", winner.relative, "whole-file-priority",
                winner.location(), tuple(f.location() for f in files if f is not winner)))
        if category(key) is None and winner.path.suffix.casefold() in {".txt", ".gui", ".gfx", ".lua"}:
            plan.issues.append(Issue("warning", "unregistered-format",
                f"{winner.relative}: whole-file handling; no field or definition merging."))
    defines = [a for key, a in plan.files.items() if key.startswith("common/defines/")]
    if len({a.sources[0].mod.order for a in defines}) > 1:
        plan.issues.append(Issue("error" if plan.config.mode == "check" else "warning", "lua-file-order",
            "Defines in different files retain their filenames; Lua execution order is not rewritten or semantically "
            "resolved."))
