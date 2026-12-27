"""Immutable settings and the plain data structures shared by all phases."""
import argparse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


@dataclass(frozen=True, slots=True)
class Config:
    """Everything one run needs. Build once (CLI or code); treat as read-only."""
    
    mods: Tuple[Path, ...]  # ordered lowest -> highest priority
    output: Path
    name: str = "Unified EU4 Mods"
    supported_version: str = "1.37.*"
    force: bool = False
    dry_run: bool = False
    strict_parse: bool = False
    report: Optional[Path] = None
    
    def __post_init__(self) -> None:
        object.__setattr__(self, "mods", tuple(Path(p).expanduser().resolve() for p in self.mods))
        object.__setattr__(self, "output", Path(self.output).expanduser().resolve())
        if self.report is not None:
            object.__setattr__(self, "report", Path(self.report).expanduser().resolve())
    
    @classmethod
    def from_namespace(cls, args: argparse.Namespace) -> "Config":
        return cls(mods=tuple(args.mods), output=args.output, name=args.name, supported_version=args.supported_version,
            force=args.force, dry_run=args.dry_run, strict_parse=args.strict_parse, report=args.report)
    
    def as_dict(self) -> Dict[str, Any]:
        return {
                "mods"             : [p.as_posix() for p in self.mods],
                "output"           : self.output.as_posix(),
                "name"             : self.name,
                "supported_version": self.supported_version,
                "force"            : self.force,
                "dry_run"          : self.dry_run,
                "strict_parse"     : self.strict_parse,
                "report"           : self.report.as_posix() if self.report else None}


@dataclass(frozen=True, slots=True)
class Mod:
    order: int  # 0 = lowest priority
    name: str
    path: Path
    replace_paths: Tuple[str, ...] = ()
    dependencies: Tuple[str, ...] = ()
    tags: Tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SourceFile:
    relative: str  # posix path below the mod root, original spelling
    path: Path
    mod: Mod
    size: int
    
    @property
    def key(self) -> str:
        """Case-insensitive path identity (Windows and the launcher ignore case)."""
        return self.relative.casefold()


@dataclass(frozen=True, slots=True)
class Occurrence:
    """One definition (event, decision, localisation key, ...) found in one file."""
    
    kind: str
    name: str
    file: SourceFile
    line: int
    fingerprint: Optional[str]


@dataclass(frozen=True, slots=True)
class Issue:
    severity: str  # "error" blocks the build; "warning" does not
    code: str
    message: str
    locations: Tuple[str, ...] = ()
    
    def as_dict(self) -> dict[str, Any]:
        return {
                "severity" : self.severity,
                "code"     : self.code,
                "message"  : self.message,
                "locations": List(self.locations)}


@dataclass(slots=True)
class Plan:
    """Outcome of analysis: which file each output path comes from, plus all findings."""
    
    config: Config
    mods: Tuple[Mod, ...]
    files: Dict[str, SourceFile] = field(default_factory=dict)  # key -> file to copy
    identical: Dict[str, Tuple[SourceFile, ...]] = field(default_factory=dict)
    issues: List[Issue] = field(default_factory=list)
    replace_paths: Tuple[str, ...] = ()
    indexed_definitions: int = 0
    
    @property
    def errors(self) -> List[Issue]:
        return [i for i in self.issues if i.severity == "error"]
    
    @property
    def ok(self) -> bool:
        return not self.errors
    
    def summary(self) -> Dict[str, Any]:
        counts: Dict[str, int] = {mod.name: sum(f.mod is mod for f in self.files.values()) for mod in self.mods}
        return {
                "mods"                     : len(self.mods),
                "output_files"             : len(self.files),
                "identical_duplicate_files": len(self.identical),
                "indexed_definitions"      : self.indexed_definitions,
                "errors"                   : len(self.errors),
                "warnings"                 : len(self.issues) - len(self.errors),
                "files_taken_from"         : counts}
    
    def report(self) -> Dict[str, Any]:
        return {
                "format_version": 1,
                "mode"          : "non-conflicting-only",
                "can_build"     : self.ok,
                "configuration" : self.config.as_dict(),
                "summary"       : self.summary(),
                "mods"          : [{
                        "order"        : m.order,
                        "name"         : m.name,
                        "path"         : m.path.as_posix(),
                        "replace_paths": List(m.replace_paths)} for m in self.mods],
                "issues"        : [i.as_dict() for i in self.issues],
                "limitations"   : ["Conflict detection is conservative and name-based; it is not an EU4 validator.",
                                   "Only these identities are compared across mods: file paths, events, decisions, "
                                   "missions, top-level definitions below common/, sprites/GUI window names, "
                                   "localisation keys, history province/country files and replace_path.",
                                   "Gameplay interactions, UI geometry and engine behaviour are not analysed.",
                                   "Vanilla game files are not consulted in this first version.", ], }
