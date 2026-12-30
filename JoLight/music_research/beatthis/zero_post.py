# SPDX-License-Identifier: EUPL-1.2
from .streaming_audio import ShiftedLocalMax
class ZeroPost(ShiftedLocalMax):
    """Official shift=3, sclm_lookahead_size=1; emit at current frame +2."""
    def step(self,idx,beat,down):
        event=super().step(idx,beat,down)
        return None if event is None else ((idx+2)/50.,event[1])
