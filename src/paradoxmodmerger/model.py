"""Configuration, source provenance and build artifacts; no game policy lives here."""
from __future__ import annotations

from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Tuple


@dataclass(frozen=True, slots=True, kw_only=True)
class Config:
    mods: Tuple[Path, ...]
    output: Path
    name: str = "Unified EU4 Mods"
    supported_version: str = "1.37.*"
    force: bool = False
    dry_run: bool = False
    strict_parse: bool = False
    report: Optional[Path] = None
    mode: Literal["priority", "check"] = "priority"
    ignore_id_case: bool = False
    
    def __post_init__(self) -> None:
        object.__setattr__(self, "mods", tuple(Path(p).expanduser().resolve() for p in self.mods))
        object.__setattr__(self, "output", Path(self.output).expanduser().resolve())
        if self.report is not None:
            object.__setattr__(self, "report", Path(self.report).expanduser().resolve())
        if self.mode not in {"priority", "check"}:
            raise ValueError(f"Unknown merge mode: {self.mode}")
    
    def as_dict(self) -> Dict[str, Any]:
        def encode(value: Any) -> Any:
            match value:
                case Path():
                    return str(value)
                case tuple() | list():
                    return [encode(item) for item in value]
                case dict():
                    return {key: encode(item) for key, item in value.items()}
                case _:
                    return value
        
        return {item.name: encode(getattr(self, item.name)) for item in fields(self)}


@dataclass(frozen=True, slots=True)
class Mod:
    order: int
    name: str
    path: Path
    replace_paths: Tuple[str, ...] = ()
    dependencies: Tuple[str, ...] = ()
    tags: Tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SourceFile:
    relative: str
    path: Path
    mod: Mod
    size: int
    
    @property
    def key(self) -> str:
        return self.relative.casefold()
    
    def location(self, line: int = 0) -> str:
        return f"{self.mod.name}: {self.relative}" + (f":{line}" if line else "")


@dataclass(frozen=True, slots=True)
class Identity:
    kind: str
    name: str


@dataclass(frozen=True, slots=True)
class Issue:
    severity: str
    code: str
    message: str
    locations: Tuple[str, ...] = ()
    
    def as_dict(self) -> Dict[str, Any]:
        return {"severity" : self.severity, "code": self.code, "message": self.message,
                "locations": list(self.locations)}


@dataclass(frozen=True, slots=True)
class Decision:
    kind: str
    identity: str
    rule: str
    winner: str
    discarded: Tuple[str, ...] = ()
    
    def as_dict(self) -> Dict[str, Any]:
        return {"kind"  : self.kind, "identity": self.identity, "rule": self.rule,
                "winner": self.winner, "discarded": list(self.discarded)}


@dataclass(frozen=True, slots=True)
class Artifact:
    relative: str
    sources: Tuple[SourceFile, ...]
    digest: str
    data: Optional[bytes] = None  # None means copy the only source verbatim.


@dataclass(slots=True)
class Plan:
    config: Config
    mods: Tuple[Mod, ...]
    files: Dict[str, Artifact] = field(default_factory=dict)
    identical: Dict[str, Tuple[SourceFile, ...]] = field(default_factory=dict)
    issues: List[Issue] = field(default_factory=list)
    decisions: List[Decision] = field(default_factory=list)
    replace_paths: Tuple[str, ...] = ()
    resolved_definitions: List[Dict[str, Any]] = field(default_factory=list)
    indexed_definitions: int = 0
    
    @property
    def errors(self) -> List[Issue]:
        return [i for i in self.issues if i.severity == "error"]
    
    @property
    def ok(self) -> bool:
        return not self.errors
    
    def summary(self) -> Dict[str, Any]:
        return {"mods"                     : len(self.mods), "output_files": len(self.files),
                "generated_files"          : sum(a.data is not None for a in self.files.values()),
                "identical_duplicate_files": len(self.identical),
                "indexed_definitions"      : self.indexed_definitions,
                "resolutions"              : len(self.decisions), "errors": len(self.errors),
                "warnings"                 : len(self.issues) - len(self.errors)}
    
    def report(self) -> Dict[str, Any]:
        return {"format_version"      : 2, "mode": self.config.mode, "can_build": self.ok,
                "configuration"       : self.config.as_dict(), "summary": self.summary(),
                "mods"                : [{"order"        : m.order, "name": m.name, "path": str(m.path),
                                          "replace_paths": list(m.replace_paths)} for m in self.mods],
                "issues"              : [i.as_dict() for i in self.issues],
                "decisions"           : [d.as_dict() for d in self.decisions],
                "resolved_definitions": self.resolved_definitions,
                "identical_files"     : [{"path": key, "sources": [f.location() for f in sources]}
                                         for key, sources in sorted(self.identical.items())],
                "limitations"         : [
                        "Whole definitions are selected, not semantically blended.",
                        "Only registered EU4 profiles are definition-merged; unknown formats use file priority.",
                        "Vanilla, UI geometry, Lua execution and gameplay interactions are not validated.",
                        "Input order defines requested precedence, not an emulation of every EU4 loader rule.",
                        "Identifiers are case-sensitive unless --ignore-id-case is selected."]}
