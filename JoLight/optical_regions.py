# SPDX-License-Identifier: EUPL-1.2
"""Optional optical response candidates; no physical attribution or output."""
from dataclasses import dataclass
import numpy as np
from .vision import FixtureLocator, cv2

@dataclass(frozen=True)
class FixtureResponseRegion:
    """One unassigned optical-response region, NOT a recognized fixture.

    Multiple blobs may be beams, reflections, or exposure artifacts from one
    source; their presence never authenticates a DMX fixture or camera lock.
    """

    centroid_x: float
    centroid_y: float
    bbox: tuple[float, float, float, float]
    changed_fraction: float
    relative_merit: float


class OpticalRegionLocator(FixtureLocator):
    """Original multi-region diagnostic without changing the primary locator."""
    def _response_map(self, *, include_small_regions: bool = False) -> tuple[np.ndarray, np.ndarray, float] | None:
        """Reuse OFF/ON differencing; opt into compact proposals for diagnostics only.

        The existing single-fixture locator deliberately keeps its historic
        percentile and threshold. Increasing sensitivity is only permitted for
        the non-authoritative response_regions() diagnostic.
        """
        if (self._off_n<2 or self._on_n<2 or self._off_sum is None or self._on_sum is None
                or self._off_sum.shape != self._on_sum.shape
                or self._off_sum.ndim != 3 or self._off_sum.shape[2] != 3
                or self._off_sum.size == 0):
            return None
        off=self._off_sum/self._off_n; on=self._on_sum/self._on_n
        delta=on-off
        # Suppress image-wide exposure/WB changes; only local residuals count.
        global_shift=np.median(delta.reshape(-1,3),axis=0)
        local=delta-global_shift.reshape(1,1,3)
        pos=np.maximum(local,0.0)
        score=(0.55*np.max(np.abs(local),axis=2)+0.45*np.max(pos,axis=2))/255.0
        # The historic 99.8th percentile misses a strong aperture covering
        # less than 0.2% of the picture. The optional 99.95th percentile
        # retains compact clusters, but a single hot pixel remains below it.
        peak=float(np.percentile(score,99.95 if include_small_regions else 99.8))
        if not np.isfinite(peak) or peak < .025:
            return score,np.zeros(score.shape,dtype=np.uint8),peak
        thr=max(.025,min(.35,peak*.34))
        mask=(score>=thr).astype(np.uint8)
        if cv2 is not None:
            try:
                k=np.ones((3,3),np.uint8)
                mask=cv2.morphologyEx(mask,cv2.MORPH_OPEN,k)
                mask=cv2.dilate(mask,k,iterations=1)
            except Exception: pass
        return score,mask,peak

    def _noise_support_mask(self) -> np.ndarray | None:
        """Second, optional optical-evidence check; no hardware/identity claims.

        Smooth the *signed* OFF/ON difference first. Smoothing only the
        absolute RGB score biases random sensor noise into a false positive
        signal. The original diagnostic mask remains authoritative for region
        shape; this second mask can only reject its unsupported components.
        """
        if (cv2 is None or self._off_n < 2 or self._on_n < 2
                or self._off_sum is None or self._on_sum is None
                or self._off_sum.shape != self._on_sum.shape):
            return None
        try:
            delta = self._on_sum/self._on_n - self._off_sum/self._off_n
            signed = cv2.GaussianBlur(delta, (5,5), 1.2)
            signed -= np.median(signed.reshape(-1,3),axis=0).reshape(1,1,3)
            # Original optional row-common-mode rejection. This does not
            # alter the single-source locator; broad beams may lose evidence.
            signed -= np.median(signed,axis=1,keepdims=True)
            positive = np.maximum(signed, 0.0)
            score = (0.55*np.max(np.abs(signed),axis=2)
                     + 0.45*np.max(positive,axis=2)) / 255.0
            peak = float(np.percentile(score, 99.95))
            if not np.isfinite(peak) or peak < .025:
                return np.zeros(score.shape, dtype=np.uint8)
            median = float(np.median(score))
            mad = 1.4826*float(np.median(np.abs(score-median)))
            threshold = max(.025, min(.35, peak*.34), median + 5*mad)
            mask = (score >= threshold).astype(np.uint8)
            k = np.ones((3,3),np.uint8)
            mask = cv2.morphologyEx(mask,cv2.MORPH_OPEN,k)
            return cv2.dilate(mask,k,iterations=1)
        except (ValueError,TypeError,cv2.error):
            return None

    def response_regions(self, max_regions: int=4, *, verify_noise: bool=False) -> tuple[FixtureResponseRegion, ...]:
        """Expose unassigned optical components; optionally reject noise artifacts.

        verify_noise is OFF by default to preserve existing behavior. Even when
        enabled it can only *remove* candidate components from the original
        OFF/ON mask, never invent fixtures, issue output, or confirm knowledge.
        """
        if not isinstance(max_regions,int) or isinstance(max_regions,bool) or not 1<=max_regions<=8:
            raise ValueError("max_regions must be an integer between 1 and 8")
        if not isinstance(verify_noise,bool):
            raise ValueError("verify_noise must be a boolean")
        mapped=self._response_map(include_small_regions=True)
        if mapped is None or cv2 is None:
            return ()
        score,mask,peak=mapped
        if not np.isfinite(peak) or peak < .025 or not mask.any():
            return ()
        verification = self._noise_support_mask() if verify_noise else None
        if verify_noise and verification is None:
            return ()  # fail closed on missing/invalid second optical evidence
        h,w=mask.shape
        try:
            count,labels,stats,_=cv2.connectedComponentsWithStats(mask,8)
        except Exception:
            return ()
        proposals=[]
        for lab in range(1,count):
            x,y,bw,bh,area=[int(v) for v in stats[lab]]
            frac=area/max(1,h*w)
            if area<3 or frac>.55:
                continue
            component=labels==lab
            if verification is not None:
                # Retain the *original* full component when corroborated.
                # Pixel-wise intersection can split one region and create
                # extra false positives, so never intersect/expand its shape.
                corroborated=int(np.count_nonzero(verification[component]))
                if corroborated<max(3,int(area*.1)):
                    continue
            weights=np.where(component,score,0.0)
            strength=float(weights.sum())
            if not np.isfinite(strength) or strength<=0:
                continue
            merit=strength/max(1.0,area**.35)
            yy,xx=np.nonzero(component)
            weighted=weights[yy,xx]
            cx=float(np.dot(xx,weighted)/strength)
            cy=float(np.dot(yy,weighted)/strength)
            bbox=(x/max(1,w),y/max(1,h),(x+bw)/max(1,w),(y+bh)/max(1,h))
            proposals.append((merit,x,y,FixtureResponseRegion(
                round(cx/max(1,w-1),5),round(cy/max(1,h-1),5),
                tuple(round(v,5) for v in bbox),round(frac,6),0.0)))
        proposals.sort(key=lambda row:(-row[0],row[1],row[2]))
        if not proposals:
            return ()
        best=proposals[0][0]
        return tuple(FixtureResponseRegion(
            r.centroid_x,r.centroid_y,r.bbox,r.changed_fraction,
            round(min(1.0,merit/best),4))
            for merit,_,_,r in proposals[:max_regions])
