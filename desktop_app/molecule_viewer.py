# -*- coding: utf-8 -*-
"""Interactive 3D molecule viewer (3Dmol.js inside QWebEngineView).

Gives the user real mouse-drag 360-degree rotation of the docked complex.
On "save figure", the current 3Dmol camera is read back and converted to a
PyMOL ``set_view`` so the final Tachyon high-definition figure uses the exact
same viewpoint the user chose interactively.

The four styles map to the app's existing VIEW_KEYS:
  overview_wire / overview_cartoon / interaction / interaction_clean
The last two share one camera (switching between them never resets the view).
"""
from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QUrl, Signal
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QWidget, QVBoxLayout

_WEB_DIR = Path(__file__).resolve().parent / "web"


class MoleculeViewer(QWidget):
    """Embeddable 3Dmol viewer with a Python-facing API.

    Python -> JS uses runJavaScript only (no QWebChannel needed); render-readiness
    is checked by polling a JS flag.
    """

    loaded = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._view = QWebEngineView()
        self._view.setUrl(QUrl.fromLocalFile(str(_WEB_DIR / "viewer.html")))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._view)
        self._pending_view = None
        self._view.loadFinished.connect(self._on_page_loaded)

    # -- lifecycle ------------------------------------------------------------
    def _on_page_loaded(self, ok: bool):
        if ok and self._pending_view:
            self._apply_pending()

    def _apply_pending(self):
        p = self._pending_view
        self._pending_view = None
        if not p:
            return
        js = ("loadStructures({rec}, {lig}, {contacts}, {view}, {pal}, {box});"
              .format(
                  rec=json.dumps(p["receptor"]),
                  lig=json.dumps(p["ligand"]),
                  contacts=json.dumps(p["contacts"]),
                  view=json.dumps(p["view"]),
                  pal=json.dumps(p["palette"]),
                  box=json.dumps(p["box"]),
              ))
        self._view.page().runJavaScript(js)
        self.loaded.emit()

    # -- public API -----------------------------------------------------------
    def load(self, receptor_pdb: str, ligand_pdbqt: str,
             contacts: list[dict], view: str, palette: dict, box: dict):
        """Load receptor + ligand structures and render a view."""
        self._pending_view = {
            "receptor": receptor_pdb, "ligand": ligand_pdbqt,
            "contacts": contacts, "view": view,
            "palette": palette, "box": box,
        }
        self._view.page().runJavaScript("typeof viewer !== 'undefined'",
                                        self._maybe_apply)

    def _maybe_apply(self, js_ready):
        if js_ready and self._pending_view:
            self._apply_pending()

    def apply_view(self, view: str):
        """Switch view style without resetting the camera."""
        self._view.page().runJavaScript(
            "applyView({v});".format(v=json.dumps(view)))

    def reset_view(self):
        self._view.page().runJavaScript("resetView();")

    def zoom_in(self):
        self._view.page().runJavaScript("zoomIn();")

    def zoom_out(self):
        self._view.page().runJavaScript("zoomOut();")

    def get_camera(self, callback):
        """Return the 8-element 3Dmol view via callback(list)."""
        def _cb(result):
            if isinstance(result, list) and len(result) == 8:
                callback([float(x) for x in result])
            else:
                callback(None)
        self._view.page().runJavaScript("getCamera();", _cb)

    def set_camera(self, mat: list[float]):
        if not mat or len(mat) != 8:
            return
        self._view.page().runJavaScript(
            "setCamera({m});".format(m=json.dumps(mat)))

    def get_all_cameras(self, callback):
        """Return the three saved cameras via callback(dict|None).

        Each camera is ``{"view": [8 floats], "aspect": width/height, "fov": 20}``
        as produced by viewer.html. The raw 8-float 3Dmol view is kept; aspect
        and fov are needed to map the exact framing to PyMOL's HD camera.
        """
        def _pack(cam):
            if isinstance(cam, dict):
                v = cam.get("view")
                if isinstance(v, list) and len(v) == 8:
                    return {
                        "view": [float(x) for x in v],
                        "aspect": float(cam.get("aspect", 4.0 / 3.0) or 4.0 / 3.0),
                        "fov": float(cam.get("fov", 20.0) or 20.0),
                    }
                return None
            if isinstance(cam, list) and len(cam) == 8:
                return {"view": [float(x) for x in cam],
                        "aspect": 4.0 / 3.0, "fov": 20.0}
            return None

        def _cb(result):
            # PySide's runJavaScript does not reliably convert nested JS
            # objects to Python dicts (it can arrive as None); pass a JSON
            # string across the bridge instead.
            if isinstance(result, str):
                try:
                    result = json.loads(result)
                except ValueError:
                    result = None
            if isinstance(result, dict):
                callback({k: _pack(v) for k, v in result.items()})
            else:
                callback(None)
        self._view.page().runJavaScript(
            "JSON.stringify(getAllCameras());", _cb)

    def snapshot(self, callback):
        """Return a PNG data URL (str) via callback."""
        self._view.page().runJavaScript("snapshot();",
                                        lambda r: callback(r if isinstance(r, str) else None))

    def widget(self) -> QWebEngineView:
        return self._view


# ---------------------------------------------------------------------------
# Camera conversion: 3Dmol getView() -> PyMOL set_view()
# ---------------------------------------------------------------------------
def _quat_to_matrix(x, y, z, w):
    """Quaternion (x,y,z,w) -> row-major 3x3 rotation matrix."""
    xx, yy, zz = x*x, y*y, z*z
    xy, xz, yz = x*y, x*z, y*z
    wx, wy, wz = w*x, w*y, w*z
    return [
        1-2*(yy+zz), 2*(xy-wz),   2*(xz+wy),
        2*(xy+wz),   1-2*(xx+zz), 2*(yz-wx),
        2*(xz-wy),   2*(yz+wx),   1-2*(xx+yy),
    ]


def pymol_vertical_fov(aspect: float = 4.0 / 3.0, fov: float = 20.0) -> float:
    """Convert 3Dmol's fov to PyMOL's vertical field of view (degrees).

    3Dmol uses ``right = d * tan(fov)`` and ``top = right / aspect``, so the
    half-horizontal angle equals ``fov`` and the half-vertical angle is
    ``atan(tan(fov) / aspect)``. PyMOL ``field_of_view`` is the full vertical
    angle. Keeping the vertical scale identical to the interactive canvas
    gives the same framing in the 1600x1200 HD output.
    """
    import math

    a = max(0.2, float(aspect))
    f = max(1.0, float(fov))
    return math.degrees(2.0 * math.atan(math.tan(math.radians(f)) / a))


def threedmol_to_pymol_view(view8: list[float], center=None,
                            clip=(2.0, 1000.0),
                            aspect: float = 4.0 / 3.0,
                            fov: float = 20.0,
                            scene_radius: float | None = None) -> list[float]:
    """Map a 3Dmol 8-element view to PyMOL's 18-float ``set_view`` tuple.

    3Dmol hierarchy is rotationGroup(q, z) -> modelGroup(pos). With camera at
    +z, a model point x maps to ``R(q) * (x + pos)``; therefore:
      * target centre in model space: ``c = -pos``
      * camera distance: ``d = 150 - z`` (3Dmol CAMERA_Z = 150)
      * view rotation: ``R(q) * (x - c)``
    PyMOL applies ``R_p^T * (x - origin) + T``; matching gives
    ``R_p = R(q)^T`` (inverse quaternion), ``origin = c``, ``T = (0, 0, -d)``.

    ``center`` is accepted for backwards compatibility only; the actual
    target comes from the 3Dmol model translation so the HD camera matches the
    interactive frame even after panning/zooming.
    """
    import math

    vals = [float(v) for v in view8]
    if len(vals) != 8:
        raise ValueError("3Dmol view must contain 8 floats")
    px, py, pz, rot_z, qx, qy, qz, qw = vals
    dist = max(1.0, 150.0 - rot_z)
    # inverse rotation -> PyMOL camera basis
    rot = _quat_to_matrix(-qx, -qy, -qz, qw)
    target = [-px, -py, -pz] if (px or py or pz) else [
        float(center[0]) if center else 0.0,
        float(center[1]) if center else 0.0,
        float(center[2]) if center else 0.0,
    ]
    if scene_radius is not None:
        r = max(50.0, float(scene_radius))
        near = max(0.1, dist - r)
        far = dist + r
    else:
        near, far = float(clip[0]), float(clip[1])
        if far <= near:
            far = near + 1000.0
    return rot + [0.0, 0.0, -dist] + target + [near, far, -20.0]


def threedmol_to_pymol_camera(camera, center=None,
                              scene_radius: float | None = None) -> dict | None:
    """Convert a JS camera descriptor to PyMOL camera + vertical fov.

    Returns ``{"view": [18 floats], "fov": degrees}`` or ``None``.
    Accepts the structured dict from ``getAllCameras()`` or a raw 8-float list.
    """
    if camera is None:
        return None
    if isinstance(camera, dict):
        view8 = camera.get("view")
        aspect = float(camera.get("aspect", 4.0 / 3.0) or 4.0 / 3.0)
        fov = float(camera.get("fov", 20.0) or 20.0)
    else:
        view8 = camera
        aspect, fov = 4.0 / 3.0, 20.0
    if not isinstance(view8, (list, tuple)) or len(view8) != 8:
        return None
    return {
        "view": threedmol_to_pymol_view(
            list(view8), center=center, aspect=aspect, fov=fov,
            scene_radius=scene_radius),
        "fov": pymol_vertical_fov(aspect, fov),
    }
