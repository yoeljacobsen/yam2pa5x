"""Clean-room stub for proprietary Korg Pa5X .STG / .KST binary format."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from yam2pa5x.emitters.base import EmissionResult, TargetEmitter
from yam2pa5x.models.ir import ArrangerStyleIR


class Pa5xStgEmitterStub(TargetEmitter):
    """Explicit clean-room stub for Korg Pa5X native .STG/.KST binary output.

    Korg Pa5X's native `.STG` / `.KST` binary style format has no public
    open-source specification and changed internally in Pa5X OS v1.4.
    This stub exists to keep the `TargetEmitter` plugin architecture ready
    without fabricating or guessing proprietary binary headers.
    """

    name = "pa5x_stg_stub"

    def emit(self, ir: ArrangerStyleIR, out_dir: Path, **options: Any) -> EmissionResult:
        raise NotImplementedError(
            "Direct Korg Pa5X .STG/.KST binary emission is intentionally unimplemented because "
            "the proprietary binary format has no public specification (and changed in OS v1.4). "
            "Use Pa5xSmfEmitter ('yam2pa5x convert') to generate Pa5X OS v1.5+ Import SMF outputs."
        )
