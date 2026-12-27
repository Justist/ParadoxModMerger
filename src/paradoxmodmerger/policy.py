"""Policy seam for a future semantic resolver; rendering never chooses a winner."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Optional, Protocol, runtime_checkable, Sequence, Tuple

from .model import Config, Identity
from .profiles import Definition, Document


@dataclass(frozen=True, slots=True)
class Selection:
    winner: Definition
    contributors: Tuple[Definition, ...]
    rule: str = "highest-mod-priority"
    text: Optional[str] = None  # future semantic policies can return a replacement body


class DefinitionPolicy(Protocol):
    def resolve(self, identity: Identity, candidates: Sequence[Definition]) -> Selection: ...


class PriorityPolicy:
    def resolve(self, identity: Identity, candidates: Sequence[Definition]) -> Selection:
        winner = max(candidates, key=lambda definition: definition.rank)
        return Selection(winner, (winner,))


@dataclass(frozen=True, slots=True)
class ResolutionContext:
    config: Config
    definitions: Mapping[Identity, Tuple[Definition, ...]]
    documents: Tuple[Document, ...]


@runtime_checkable
class BatchPolicy(Protocol):
    """Optional hook for one playset-wide CWTools/reference analysis before selection."""
    
    def prepare(self, context: ResolutionContext) -> None: ...
