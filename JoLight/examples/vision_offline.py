"""Run the original visual learning kernel against generated BGR sample frames."""
from __future__ import annotations

import json
import numpy as np
from JoLight.vision import (FixtureLearner, FixtureLocator, ReferenceFrameAnalyzer,
                            ShowObserver, plan_beam_target_candidates, assess_beam_target)


def sample() -> dict:
    dark = np.full((120, 160, 3), 12, dtype=np.uint8)
    analyzer = ReferenceFrameAnalyzer()
    reference = analyzer.median_reference([dark.copy() for _ in range(3)])
    noise = analyzer.background_noise([dark], reference)
    learner = FixtureLearner("Virtual wash", "synthetic-rgb", 0, (0,0,1,1),
                             camera_locked=True)
    learner.set_environment(analyzer.background_stability([dark], reference))
    locator = FixtureLocator()
    observer = ShowObserver()
    rows = (("blackout", (12,12,12)),("white20",(50,50,50)),
            ("white50",(100,100,100)),("white80",(180,180,180)),
            ("red",(25,25,200)),("green",(25,200,25)),("blue",(200,25,25)))
    clock=1.
    last=[]
    for label,bgr in rows:
        last=[]
        for _ in range(4):
            frame=dark.copy()
            frame[35:85,60:100]=bgr
            result=analyzer.analyze(frame, reference, timestamp=clock,
                                    noise_floor=noise, compensate_global_shift=False)
            learner.add(label,result)
            observer.add(result,scene="synthetic")
            if label=="blackout":
                locator.add_off(frame)
            elif label=="white80":
                locator.add_on(frame)
            last.append(result)
            clock+=.1
    measured=learner.result()
    location=locator.result()
    target=assess_beam_target(plan_beam_target_candidates()[0],last)
    return {
        "mode":"synthetic_only",
        "accepted_for_learning":measured.accepted_for_learning,
        "quality_checks":measured.quality_checks,
        "locator_confidence":location.confidence,
        "centroid":[location.centroid_x,location.centroid_y],
        "target_visible":target.accepted,
        "show_frames":observer.summary()["frames"],
    }


if __name__=="__main__":
    print(json.dumps(sample(),sort_keys=True,indent=2))
