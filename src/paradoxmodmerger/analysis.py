"""Decide whether a set of mods can be unified without any ordering decisions.

A set is *non-conflicting* when no two mods contribute different content to the same
identity.  The identities compared are deliberately conservative (see ``Plan.report``).
Anything that would require choosing a winner is reported as an error, never resolved.
"""
import filecmp
import hashlib
import re
from collections import defaultdict
from typing import Callable, Dict, Iterator, List, Optional, Sequence, Tuple

from .cwparse import Block, Entry, parse, ParsedFile, ParseError, Scalar
from .model import Config, Issue, Mod, Occurrence, Plan, SourceFile
from .sources import BuildError, decode, scan

SCRIPT_FOLDERS = ("events/", "decisions/", "missions/", "common/")
# Files here are merged by the engine in load order, so two mods always interact.
ORDER_SENSITIVE = ("common/defines/",)
DECISION_WRAPPERS = frozenset({"country_decisions", "province_decisions"})
REPEATED_KEY_NAMES = ("name", "id")

_HISTORY_PROVINCE = re.compile(r"^history/provinces/(\d+)[^/]*$")
_HISTORY_COUNTRY = re.compile(r"^history/countries/([^/]{3})[^/]*$")
_LOC_HEADER = re.compile(r"^\s*(l_[a-z_]+)\s*:", re.IGNORECASE)
_LOC_ENTRY = re.compile(r'^\s*([^\s:#"]+):\d*\s+"(.*)"\s*(?:#.*)?$')

Found = Iterator[Tuple[str, str, Entry]]
BlockEntry = Tuple[Scalar, Block, Entry]


def _blocks(block: Block) -> Iterator[BlockEntry]:
    for entry in block.entries:
        if entry.key is not None and isinstance(entry.value, Block):
            yield entry.key, entry.value, entry


def _events(parsed: ParsedFile) -> Found:
    for key, block, entry in _blocks(parsed.root):
        if key.text.casefold() != "namespace":
            identifier = block.scalar("id")
            if identifier is not None:
                yield "event", identifier, entry


def _decisions(parsed: ParsedFile) -> Found:
    for wrapper_key, wrapper_block, _ in _blocks(parsed.root):
        if wrapper_key.text.casefold() in DECISION_WRAPPERS:
            for entry_key, _, entry in _blocks(wrapper_block):
                yield "decision", entry_key.text, entry


def _missions(parsed: ParsedFile) -> Found:
    for series_key, series_block, series in _blocks(parsed.root):
        yield "mission_series", series_key.text, series
        for entry_key, entry_block, entry in _blocks(series_block):
            if entry_block.find("position") is not None:
                yield "mission", entry_key.text, entry


def _common(key: str, parsed: ParsedFile) -> Found:
    parts = key.split("/")
    if len(parts) < 3:  # e.g. common/technology.txt: path identity only
        return
    entries = [e for e in parsed.root.entries
               if e.key is not None and not e.key.text.startswith("@")]
    repeated = {k for k, n in _count(e.key.text.casefold() for e in entries).items() if n > 1}
    for entry in entries:
        name = entry.key.text
        if name.casefold() in repeated:
            # A key reused for many objects (name/id inside) is identified by that inner value.
            inner = (entry.value.scalar(*REPEATED_KEY_NAMES)
                     if isinstance(entry.value, Block) else None)
            if inner is None:
                continue
            name = f"{name}:{inner}"
        yield f"common/{parts[1]}", name, entry


def _interface(key: str, parsed: ParsedFile) -> Found:
    kind = "sprite" if key.endswith(".gfx") else "gui_window"
    for _, wrapper_block, _ in _blocks(parsed.root):
        for _, entry_block, entry in _blocks(wrapper_block):
            if name := entry_block.scalar("name"):
                yield kind, name, entry


def _count(items) -> dict:
    counts: dict = defaultdict(int)
    for item in items:
        counts[item] += 1
    return counts


def _script_handler(key: str) -> Optional[Callable[[ParsedFile], Found]]:
    if key.startswith("events/"):
        return _events
    if key.startswith("decisions/"):
        return _decisions
    if key.startswith("missions/"):
        return _missions
    if key.startswith("common/"):
        return lambda parsed: _common(key, parsed)
    return None


def _path_identity(key: str) -> Optional[tuple[str, str]]:
    """Files whose *name* selects what they define, so different names can still collide."""
    if match := _HISTORY_PROVINCE.match(key):
        return "history_province", match[1]
    if match := _HISTORY_COUNTRY.match(key):
        return "history_country", match[1]
    return None


def _localisation(file: SourceFile, text: str) -> list[Occurrence]:
    found, language = [], None
    for number, line in enumerate(text.splitlines(), 1):
        if header := _LOC_HEADER.match(line):
            language = header[1].casefold()
        elif language and (entry := _LOC_ENTRY.match(line)):
            digest = hashlib.blake2b(entry[2].encode("utf-8", "surrogatepass"), digest_size=10)
            found.append(Occurrence(f"localisation:{language}", entry[1], file, number,
                digest.hexdigest()))
    return found


def _where(file: SourceFile, line: int = 0) -> str:
    return f"{file.mod.name}: {file.relative}" + (f":{line}" if line else "")


def occurrences(file: SourceFile, strict: bool, issues: List[Issue]) -> List[Occurrence]:
    key = file.key
    found: List[Occurrence] = []
    if identity := _path_identity(key):
        found.append(Occurrence(identity[0], identity[1], file, 0, None))
    is_loc = key.startswith("localisation/") and key.endswith(".yml")
    is_script = key.endswith(".txt") and key.startswith(SCRIPT_FOLDERS)
    is_ui = key.startswith("interface/") and key.endswith((".gfx", ".gui"))
    if not (is_loc or is_script or is_ui):
        return found
    text = decode(file.path.read_bytes())[0]
    try:
        if is_loc:
            return found + _localisation(file, text)
        parsed = parse(text, file.path)
        handler = (lambda p: _interface(key, p)) if is_ui else _script_handler(key)
        if handler is None:
            return found
        found.extend(
            Occurrence(
                kind,
                name,
                file,
                parsed.line_of(entry.start),
                parsed.fingerprint(entry),
            )
            for kind, name, entry in handler(parsed)
        )
    except ParseError as exc:
        if strict:
            raise BuildError(str(exc)) from exc
        issues.append(Issue("warning", "parse-skipped",
            f"{file.relative} will be copied but its definitions were not "
            f"checked: {exc.message} (line {exc.line})", (_where(file),)))
        return [o for o in found if o.line == 0]
    return found


def _collect_candidates(
        mods: Sequence[Mod],
        plan: Plan,
) -> Dict[str, List[SourceFile]]:
    candidates: Dict[str, List[SourceFile]] = defaultdict(list)
    
    for mod in mods:
        files, ignored = scan(mod)
        if ignored:
            plan.issues.append(Issue(
                "warning",
                "ignored-root-files",
                f"{mod.name}: ignored {len(ignored)} root-level file(s): "
                + ", ".join(ignored[:5]),
            ))
        
        seen: set[str] = set()
        for file in files:
            if file.key in seen:
                plan.issues.append(Issue(
                    "warning",
                    "case-duplicate",
                    f"{mod.name}: ignored {file.relative}; "
                    "another file differs only by letter case",
                    (_where(file),),
                ))
                continue
            
            seen.add(file.key)
            candidates[file.key].append(file)
    
    return dict(candidates)


def _classify_files(
        candidates: Dict[str, List[SourceFile]],
        plan: Plan,
) -> Dict[str, List[SourceFile]]:
    contested: Dict[str, List[SourceFile]] = {}
    
    for key, files in candidates.items():
        plan.files[key] = files[-1]
        first = files[0]
        
        if len(files) == 1:
            continue
        
        identical = all(
            file.size == first.size
            and filecmp.cmp(first.path, file.path, shallow=False)
            for file in files[1:]
        )
        if identical:
            plan.identical[key] = tuple(files)
        else:
            contested[key] = files
    
    return contested


def _index_definitions(
        candidates: Dict[str, List[SourceFile]],
        contested: Dict[str, List[SourceFile]],
        plan: Plan,
) -> Dict[Tuple[str, str], List[Occurrence]]:
    groups: Dict[Tuple[str, str], List[Occurrence]] = defaultdict(list)
    
    for key in sorted(candidates):
        files = contested.get(key) or [plan.files[key]]
        for file in files:
            found = occurrences(file, plan.config.strict_parse, plan.issues)
            for occurrence in found:
                identity = occurrence.kind, occurrence.name.casefold()
                groups[identity].append(occurrence)
            
            plan.indexed_definitions += len(found)
    
    return groups


def _report_definition_conflicts(
        groups: Dict[Tuple[str, str], List[Occurrence]],
        plan: Plan,
) -> Dict[str, List[str]]:
    shared: Dict[str, List[str]] = defaultdict(list)
    
    for (kind, _), found in sorted(groups.items()):
        mod_orders = {occurrence.file.mod.order for occurrence in found}
        if len(mod_orders) < 2:
            continue
        
        label = f"{kind} '{found[0].name}'"
        paths = {occurrence.file.key for occurrence in found}
        
        if len(paths) == 1:
            shared[next(iter(paths))].append(label)
            continue
        
        locations = tuple(
            _where(occurrence.file, occurrence.line)
            for occurrence in found
        )
        fingerprints = {occurrence.fingerprint for occurrence in found}
        
        if None not in fingerprints and len(fingerprints) == 1:
            plan.issues.append(Issue(
                "warning",
                "duplicate-definition",
                f"identical {label} appears in several files",
                locations,
            ))
            continue
        
        if kind.startswith("localisation"):
            code = "localisation-conflict"
        elif kind.startswith("history"):
            code = "identity-conflict"
        else:
            code = "definition-conflict"
        
        plan.issues.append(Issue(
            "error",
            code,
            f"{label} is provided by {len(mod_orders)} mods in different files",
            locations,
        ))
    
    return dict(shared)


def _report_file_conflicts(
        contested: Dict[str, List[SourceFile]],
        shared: Dict[str, List[str]],
        plan: Plan,
) -> None:
    for key, files in sorted(contested.items()):
        case_suffix = (
                " (paths differ only by letter case)"
                if len({file.relative for file in files}) > 1
                else ""
        )
        shared_suffix = ""
        if key in shared:
            shared_suffix = (
                    f"; {len(shared[key])} definition(s) occur in more than one version, "
                    f"e.g. {', '.join(shared[key][:4])}"
            )
        
        plan.issues.append(Issue(
            "error",
            "file-conflict",
            f"{files[-1].relative} has different content in {len(files)} mods"
            f"{case_suffix}{shared_suffix}",
            tuple(_where(file) for file in files),
        ))


def _report_replace_path_conflicts(
        candidates: Dict[str, List[SourceFile]],
        mods: Sequence[Mod],
        plan: Plan,
) -> None:
    replace_paths: Dict[str, str] = {}
    
    for mod in mods:
        for path in mod.replace_paths:
            normalized = path.casefold()
            replace_paths.setdefault(normalized, path)
            
            hits = [
                    file
                    for key, files in candidates.items()
                    if key == normalized or key.startswith(f"{normalized}/")
                    for file in files
                    if file.mod is not mod
            ]
            if not hits:
                continue
            
            other_mods = {file.mod.order for file in hits}
            plan.issues.append(Issue(
                "error",
                "replace-path",
                f"{mod.name} replaces '{path}', but {len(other_mods)} other "
                "mod(s) also provide files there",
                tuple(_where(file) for file in hits[:8]),
            ))
    
    plan.replace_paths = tuple(replace_paths.values())


def _report_order_sensitive_conflicts(
        candidates: Dict[str, List[SourceFile]],
        plan: Plan,
) -> None:
    for prefix in ORDER_SENSITIVE:
        providers = {
                file.mod.order: file
                for key, files in candidates.items()
                if key.startswith(prefix)
                for file in files
        }
        if len(providers) <= 1:
            continue
        
        plan.issues.append(Issue(
            "error",
            "order-sensitive",
            f"{len(providers)} mods provide files below {prefix}; "
            "the engine combines them in load order",
            tuple(_where(file) for file in providers.values()),
        ))


def analyze(config: Config, mods: Sequence[Mod]) -> Plan:
    plan = Plan(config, tuple(mods))
    candidates = _collect_candidates(mods, plan)
    contested = _classify_files(candidates, plan)
    groups = _index_definitions(candidates, contested, plan)
    
    shared = _report_definition_conflicts(groups, plan)
    _report_file_conflicts(contested, shared, plan)
    _report_replace_path_conflicts(candidates, mods, plan)
    _report_order_sensitive_conflicts(candidates, plan)
    
    plan.issues.sort(key=lambda issue: (
            issue.severity != "error",
            issue.code,
            issue.message,
    ))
    return plan
