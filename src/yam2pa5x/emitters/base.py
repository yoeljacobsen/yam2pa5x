"""Abstract TargetEmitter base class for clean extensibility."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from yam2pa5x.models.ir import ArrangerStyleIR


@dataclass
class EmissionResult:
    """Artifacts produced by a TargetEmitter."""

    primary_file: Path | None = None
    files: list[Path] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


class TargetEmitter(ABC):
    """Abstract base class for style output emitters."""

    name: str = "base"

    @abstractmethod
    def emit(self, ir: ArrangerStyleIR, out_dir: Path, **options: Any) -> EmissionResult:
        """Emit target output files from a transformed ArrangerStyleIR."""
