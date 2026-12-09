"""adapters — 图纸读取适配器（DXF 离线 / COM 在线，Phase 5）。"""

from .base import DrawingAdapter, load_drawing
from .dxf_adapter import DxfFileAdapter

__all__ = ["DrawingAdapter", "load_drawing", "DxfFileAdapter"]
