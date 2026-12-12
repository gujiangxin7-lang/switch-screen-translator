"""High-speed Windows screen/window capture and lightweight frame-change detector."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple

import cv2
import mss
import numpy as np


@dataclass
class CapturedFrame:
    image_bgr: np.ndarray
    origin_x: int  # Physical screen X of top-left corner
    origin_y: int  # Physical screen Y of top-left corner
    width: int
    height: int


class ScreenCapturer:
    """Thread-local mss capturer with fast downscaled change detection."""

    def __init__(self) -> None:
        self._sct: Optional[mss.mss] = None
        self._prev_thumb: Optional[np.ndarray] = None
        self._prev_rect: Optional[Tuple[int, int, int, int]] = None

    def _get_sct(self) -> mss.mss:
        if self._sct is None:
            ctor = getattr(mss, "MSS", mss.mss)
            self._sct = ctor()
        return self._sct

    def close(self) -> None:
        if self._sct is not None:
            try:
                self._sct.close()
            except Exception:
                pass
            self._sct = None

    def reset_diff(self) -> None:
        self._prev_thumb = None
        self._prev_rect = None

    def list_monitors(self) -> list:
        sct = self._get_sct()
        # sct.monitors[0] is virtual all-monitors, [1:] are individual displays
        return [
            {
                "index": i,
                "left": m["left"],
                "top": m["top"],
                "width": m["width"],
                "height": m["height"],
            }
            for i, m in enumerate(sct.monitors)
        ]

    def grab_rect(self, rect: Tuple[int, int, int, int]) -> Optional[CapturedFrame]:
        x, y, w, h = rect
        if w < 16 or h < 16:
            return None
        sct = self._get_sct()
        raw = sct.grab({"left": int(x), "top": int(y), "width": int(w), "height": int(h)})
        # mss returns BGRA
        arr = np.asarray(raw)
        bgr = np.ascontiguousarray(arr[:, :, :3])
        return CapturedFrame(image_bgr=bgr, origin_x=int(x), origin_y=int(y), width=int(w), height=int(h))

    def grab_monitor(self, monitor_index: int = 1) -> Optional[CapturedFrame]:
        sct = self._get_sct()
        idx = monitor_index if 0 <= monitor_index < len(sct.monitors) else 1
        m = sct.monitors[idx]
        return self.grab_rect((m["left"], m["top"], m["width"], m["height"]))

    def _make_thumb(self, frame: CapturedFrame) -> np.ndarray:
        gray = cv2.cvtColor(frame.image_bgr, cv2.COLOR_BGR2GRAY)
        return cv2.resize(gray, (160, 90), interpolation=cv2.INTER_AREA)

    def compute_frame_diff(self, frame: CapturedFrame) -> float:
        """Compute mean absolute difference on a small grayscale thumbnail (0.0 - 255.0)."""
        rect = (frame.origin_x, frame.origin_y, frame.width, frame.height)
        thumb = self._make_thumb(frame)

        if self._prev_thumb is None or self._prev_rect != rect:
            self._prev_thumb = thumb
            self._prev_rect = rect
            return 255.0

        diff = float(np.mean(cv2.absdiff(thumb, self._prev_thumb)))
        self._prev_thumb = thumb
        return diff

    def compare_with_last(self, frame: CapturedFrame) -> float:
        """Compare a newly grabbed frame against the last captured thumbnail without mutating state."""
        rect = (frame.origin_x, frame.origin_y, frame.width, frame.height)
        if self._prev_thumb is None or self._prev_rect != rect:
            return 255.0
        thumb = self._make_thumb(frame)
        return float(np.mean(cv2.absdiff(thumb, self._prev_thumb)))
