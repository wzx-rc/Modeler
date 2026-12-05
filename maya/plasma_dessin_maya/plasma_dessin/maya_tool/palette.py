"""Palette ancrable PLASMA · Lignes de force (PySide6).

Organisée comme le workflow, de haut en bas :
  1 Support    : où le dessin se pose (sol, scan, plan net)
  2 Dessiner   : outils, bord / guide, segments, accroche, éditer un dessin
  3 Construire : chemin, remplissage en quads, raccord d'épaisseur
  4 Finir      : redressement hard surface
En haut, la carte « à faire » dit toujours la prochaine action, puis le gros
interrupteur Dessin libre / Plan net. Chaque bouton a une infobulle, et ceux
qui attendent une sélection disent laquelle.
"""
from maya import cmds
from maya.app.general.mayaMixin import MayaQWidgetDockableMixin

from .. import __version__ as VERSION
from ..core.surface import AXES
from ..core.session import (ARC, BEVEL, CANCEL, CIRCLE, FILLET, FREEHAND, LABELS, RECT, SEGMENT, TRACE,
                            VALIDATE)
from . import controller as ctl
from . import icones
from .qt import QtCore, QtGui, QtWidgets

STEPS = (0.5, 1.0, 2.0, 5.0)
GREEN = "#63e2b0"
_SEL_JOB = [None]   # scriptJob « sélection changée » de la palette ouverte
_PALETTE = [None]

STYLE = """
QWidget#plasmaRoot { background: #1b2027; color: #e6e9ec; }
QLabel { color: #e6e9ec; }
QLabel[role="title"] { font-size: 17px; font-weight: 700; letter-spacing: 3px; }
QLabel[role="subtitle"] { color: #8b96a3; font-size: 10px; }
QLabel[role="muted"] { color: #8b96a3; font-size: 10px; }
QLabel[role="summary"] { color: #8b96a3; font-size: 10px; }
QLabel[role="todo"] { font-weight: 600; font-size: 12px; }
QLabel[role="step"] { color: #10241d; background: #63e2b0; border-radius: 9px; font-weight: 700;
                      min-width: 18px; max-width: 18px; min-height: 18px; max-height: 18px; }
QLabel[role="message"] { color: #ffa060; }
QFrame#todoCard { background: #222a33; border: 1px solid #63e2b0; border-radius: 7px; }
QFrame[role="section"] { background: #20262e; border: 1px solid #2c343e; border-radius: 7px; }
QFrame[role="section"][current="true"] { border-color: #63e2b0; }
QToolButton[role="header"] { background: transparent; border: none; color: #e6e9ec;
                             font-weight: 700; font-size: 11px; letter-spacing: 1px; padding: 2px 0; }
QToolButton[role="tool"] {
    background: #222831; border: 1px solid #333c47; border-radius: 6px;
    padding: 6px 2px; font-size: 11px; color: #e6e9ec; min-width: 62px;
}
QToolButton[role="tool"]:hover { border-color: #4b5a68; }
QToolButton[role="tool"]:checked { background: #1f3a33; border-color: #63e2b0; color: #63e2b0; }
QPushButton { background: #2a313b; border: 1px solid #39434f; border-radius: 5px; padding: 5px 10px; }
QPushButton:hover { border-color: #5b6b7a; }
QPushButton:disabled { color: #5b6672; background: #232930; border-color: #2c343e; }
QPushButton[role="primary"] { background: #63e2b0; color: #10241d; border: none; font-weight: 700; }
QPushButton[role="primary"]:disabled { background: #2c3a36; color: #5b6672; }
QPushButton[role="action"] { padding: 6px 12px; font-weight: 600; }
QPushButton[next="true"] { background: #63e2b0; color: #10241d; border: none; font-weight: 700; }
QPushButton[role="big"] { background: #63e2b0; color: #10241d; border: none; border-radius: 7px;
                          font-weight: 800; font-size: 14px; letter-spacing: 2px; }
QPushButton[role="big"]:hover { background: #7df0c2; }
QPushButton[role="big"]:disabled { background: #2c3a36; color: #5b6672; }
QPushButton[role="seg"] { border-radius: 0; padding: 4px 10px; }
QPushButton[role="seg"][side="left"] { border-top-left-radius: 5px; border-bottom-left-radius: 5px; }
QPushButton[role="seg"][side="right"] { border-top-right-radius: 5px; border-bottom-right-radius: 5px; }
QPushButton[role="seg"]:checked { background: #1f3a33; border-color: #63e2b0; color: #63e2b0; }
QPushButton[role="seg"][kind="guide"]:checked { background: #2a2440; border-color: #ab8cff; color: #ab8cff; }
QPushButton[role="pill"] { border-radius: 10px; padding: 2px 10px; font-size: 10px; color: #8b96a3; }
QPushButton[role="pill"]:checked { background: #1f3a33; border-color: #63e2b0; color: #63e2b0; }
QSpinBox, QDoubleSpinBox, QComboBox { background: #222831; border: 1px solid #333c47; border-radius: 4px;
                                      padding: 2px 6px; }
QCheckBox { color: #c9d0d6; }
"""


def _label(text, role):
    lab = QtWidgets.QLabel(text)
    lab.setProperty("role", role)
    return lab


def _restyle(w):
    w.style().unpolish(w)
    w.style().polish(w)


def _tool_icon(kind, color=GREEN):
    """Petite icône dessinée : ce que fait l'outil, en un coup d'œil."""
    return icones.icon(kind, color)


class ModeSwitch(QtWidgets.QAbstractButton):
    """Gros interrupteur ON / OFF : dessin libre (suit le scan) ou plan net.

    OFF : carte sombre, texte vert, comme les lignes posées sur le scan.
    ON  : carte blanche, comme le plan blanc affiché dans la vue."""

    def __init__(self):
        super().__init__()
        self.setCheckable(True)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        self.subtitle = ""
        self.waiting = False

    def sizeHint(self):
        return QtCore.QSize(260, 58)

    def minimumSizeHint(self):
        return QtCore.QSize(200, 58)

    def set_state(self, on, waiting, subtitle):
        changed = (self.isChecked() != on) or (self.waiting != waiting) or (self.subtitle != subtitle)
        if self.isChecked() != on:
            self.blockSignals(True)
            self.setChecked(on)
            self.blockSignals(False)
        self.waiting, self.subtitle = waiting, subtitle
        if changed:
            self.update()

    def title(self):
        return "FLAT PLANE" if self.isChecked() else "FREE DRAW"

    def paintEvent(self, _event):
        g = QtGui.QPainter(self)
        g.setRenderHint(QtGui.QPainter.Antialiasing)
        on, enabled = self.isChecked(), self.isEnabled()
        r = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        if not enabled:
            bg, border, fg, sub = "#20262e", "#2c343e", "#5b6672", "#5b6672"
        elif on:
            bg, border, fg, sub = "#f4f6f8", "#ffffff", "#10161c", "#44505c"
        else:
            bg, border, fg, sub = "#1f2a2a", GREEN, GREEN, "#8b96a3"
        g.setPen(QtGui.QPen(QtGui.QColor(border), 1.6))
        g.setBrush(QtGui.QColor(bg))
        g.drawRoundedRect(r, 9, 9)
        # Interrupteur à droite : piste + bouton rond + ON / OFF.
        tw, th = 64.0, 28.0
        track = QtCore.QRectF(r.right() - tw - 12, r.center().y() - th / 2, tw, th)
        g.setPen(QtCore.Qt.NoPen)
        g.setBrush(QtGui.QColor("#10161c" if on and enabled else "#39434f"))
        g.drawRoundedRect(track, th / 2, th / 2)
        knob_x = track.right() - th / 2 if on else track.left() + th / 2
        g.setBrush(QtGui.QColor("#ffffff" if on and enabled else "#8b96a3" if enabled else "#4a5560"))
        g.drawEllipse(QtCore.QPointF(knob_x, track.center().y()), th / 2 - 3, th / 2 - 3)
        f = self.font()
        f.setBold(True)
        f.setPixelSize(10)
        g.setFont(f)
        g.setPen(QtGui.QColor("#ffffff" if on and enabled else "#c9d0d6" if enabled else "#5b6672"))
        label = QtCore.QRectF(track.left() + (6 if on else th - 2), track.top(), tw - th - 4, th)
        g.drawText(label, QtCore.Qt.AlignCenter, "ON" if on else "OFF")
        # Titre et sous-titre à gauche.
        text = QtCore.QRectF(r.left() + 14, r.top() + 8, track.left() - r.left() - 22, r.height() - 16)
        f.setPixelSize(15)
        f.setLetterSpacing(QtGui.QFont.AbsoluteSpacing, 1.5)
        g.setFont(f)
        g.setPen(QtGui.QColor(fg))
        g.drawText(text, QtCore.Qt.AlignLeft | QtCore.Qt.AlignTop, self.title())
        f.setBold(False)
        f.setPixelSize(10)
        f.setLetterSpacing(QtGui.QFont.AbsoluteSpacing, 0.0)
        g.setFont(f)
        g.setPen(QtGui.QColor(sub))
        fm = QtGui.QFontMetrics(f)
        g.drawText(text, QtCore.Qt.AlignLeft | QtCore.Qt.AlignBottom,
                   fm.elidedText(self.subtitle, QtCore.Qt.ElideRight, int(text.width())))
        g.end()


class Section(QtWidgets.QFrame):
    """Étape du workflow : en-tête cliquable (numéro, titre, résumé), contenu repliable."""

    def __init__(self, number, title, open_=True):
        super().__init__()
        self.setProperty("role", "section")
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(10, 6, 10, 8)
        lay.setSpacing(6)
        head = QtWidgets.QHBoxLayout()
        head.setSpacing(6)
        self.header = QtWidgets.QToolButton()
        self.header.setProperty("role", "header")
        self.header.setText("%s   %s" % (number, title))
        self.header.setCheckable(True)
        self.header.setChecked(open_)
        self.header.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        self.header.setArrowType(QtCore.Qt.DownArrow if open_ else QtCore.Qt.RightArrow)
        self.header.toggled.connect(self._toggle)
        self.header.setToolTip("Click: fold or unfold this step")
        head.addWidget(self.header)
        self.summary = _label("", "summary")
        self.summary.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        # Le résumé ne doit jamais élargir la palette : coupé s'il manque de place.
        self.summary.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        head.addWidget(self.summary, 1)
        lay.addLayout(head)
        self.body = QtWidgets.QWidget()
        self.content = QtWidgets.QVBoxLayout(self.body)
        self.content.setContentsMargins(0, 0, 0, 0)
        self.content.setSpacing(6)
        lay.addWidget(self.body)
        self.body.setVisible(open_)

    def _toggle(self, on):
        self.body.setVisible(on)
        self.header.setArrowType(QtCore.Qt.DownArrow if on else QtCore.Qt.RightArrow)

    def set_open(self, on):
        if self.header.isChecked() != on:
            self.header.setChecked(on)

    def set_current(self, on):
        value = "true" if on else "false"
        if self.property("current") != value:
            self.setProperty("current", value)
            _restyle(self)

    def set_summary(self, text):
        if self.summary.text() != text:
            self.summary.setText(text)


def _row(*widgets, stretch=True):
    row = QtWidgets.QHBoxLayout()
    row.setSpacing(6)
    for w in widgets:
        if isinstance(w, str):
            w = QtWidgets.QLabel(w)
        row.addWidget(w)
    if stretch:
        row.addStretch(1)
    return row


class Palette(MayaQWidgetDockableMixin, QtWidgets.QWidget):
    OBJECT_NAME = "plasmaDessinPalette"

    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self.setObjectName(self.OBJECT_NAME)
        self.setWindowTitle("PLASMA · Force Lines   v%s" % VERSION)
        self.setWindowIcon(icones.app_icon())
        self.ctrl = ctl.get()
        self.session = self.ctrl.session
        self._sel = self.ctrl.selection_info()
        self._last_step = None

        root = QtWidgets.QWidget()
        root.setObjectName("plasmaRoot")
        root.setStyleSheet(STYLE)
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        scroll.setWidget(root)
        outer.addWidget(scroll)
        lay = QtWidgets.QVBoxLayout(root)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(8)

        # ---------------------------------------------------------- en-tête
        head = QtWidgets.QHBoxLayout()
        titles = QtWidgets.QVBoxLayout()
        titles.setSpacing(0)
        titles.addWidget(_label("PLASMA", "title"))
        titles.addWidget(_label("Retopo with force lines", "subtitle"))
        head.addLayout(titles)
        head.addStretch(1)
        self.power = QtWidgets.QPushButton("Tool off")
        self.power.setProperty("role", "pill")
        self.power.setCheckable(True)
        self.power.setToolTip("Turns the tool on or off in the 3D views.\n"
                              "Picking a drawing tool turns it on; another Maya tool (Q, E, R...) turns it off.")
        self.power.clicked.connect(self._toggle_power)
        head.addWidget(self.power, 0, QtCore.Qt.AlignTop)
        lay.addLayout(head)

        # ---------------------------------------------------------- à faire
        card = QtWidgets.QFrame()
        card.setObjectName("todoCard")
        cl = QtWidgets.QHBoxLayout(card)
        cl.setContentsMargins(10, 8, 10, 8)
        cl.setSpacing(8)
        self.step_badge = _label("2", "step")
        self.step_badge.setAlignment(QtCore.Qt.AlignCenter)
        cl.addWidget(self.step_badge, 0, QtCore.Qt.AlignTop)
        texts = QtWidgets.QVBoxLayout()
        texts.setSpacing(3)
        self.hint = _label("", "todo")
        self.hint.setWordWrap(True)
        texts.addWidget(self.hint)
        self.message = _label("", "message")
        self.message.setWordWrap(True)
        texts.addWidget(self.message)
        cl.addLayout(texts, 1)
        card.setToolTip("The next possible action, from the tool and the selection.\n"
                        "In orange: the last result, or why an action was refused.")
        lay.addWidget(card)

        # ---------------------------------------------------------- libre / plan net
        self.mode = ModeSwitch()
        self.mode.clicked.connect(self._toggle_plane)
        self.replane = QtWidgets.QPushButton("Re-pick")
        self.replane.setToolTip("Pick another flat plane: the next click on a flat face of the scan\n"
                                "fits a new plane there (bumps and noise ignored). Esc cancels.")
        self.replane.clicked.connect(self.ctrl.start_plane_pick)
        self.replane.setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Expanding)
        mrow = QtWidgets.QHBoxLayout()
        mrow.setSpacing(6)
        mrow.addWidget(self.mode, 1)
        mrow.addWidget(self.replane)
        lay.addLayout(mrow)

        # ---------------------------------------------------------- 1 support
        self.sec_support = Section("1", "SUPPORT", open_=False)
        c = self.sec_support.content
        intro = _label("Where drawings lie: the ground Y = 0, a scan, or a flat plane fitted on the scan.",
                       "muted")
        intro.setWordWrap(True)
        c.addWidget(intro)
        self.source_btn = QtWidgets.QPushButton("Scan: use the selection")
        self.source_btn.setToolTip("Select the scan mesh in the scene, then click.\n"
                                   "Drawings lie on it, offset along its normal.\n"
                                   "The scan is never modified.")
        self.source_btn.clicked.connect(lambda: self.ctrl.set_source())
        self.source_clear = QtWidgets.QPushButton("Ground")
        self.source_clear.setToolTip("Drops the scan: back to the ground Y = 0")
        self.source_clear.clicked.connect(self.ctrl.clear_source)
        c.addLayout(_row(self.source_btn, self.source_clear, stretch=False))
        self.source = _label("", "muted")
        self.source.setWordWrap(True)
        c.addWidget(self.source)
        self.projection = QtWidgets.QComboBox()
        for key in ("+Y", "+Z", "-Z", "+X", "-X", "-Y"):
            self.projection.addItem(AXES[key][2], key)
        self.projection.setToolTip("Side of the scan you draw on. Draw in the Maya view that looks\n"
                                   "along this axis (top view for Top, front view for Front...).")
        self.projection.currentIndexChanged.connect(self._projection_changed)
        self.offset = QtWidgets.QDoubleSpinBox()
        self.offset.setRange(0.0, 100.0)
        self.offset.setDecimals(3)
        self.offset.setSingleStep(0.05)
        self.offset.setValue(self.ctrl.scene.lifter.offset)
        self.offset.setSuffix(" " + cmds.currentUnit(q=True, linear=True))
        self.offset.setToolTip("Distance between the scan and the lines / quads, along its normal.\n"
                               "Applies to the next validations and the next fill.")
        self.offset.valueChanged.connect(self.ctrl.set_offset)
        c.addLayout(_row("Side", self.projection))
        c.addLayout(_row("Offset", self.offset))
        self.plane_btn = QtWidgets.QPushButton("Flat plane: place with a click")
        self.plane_btn.setToolTip("Then click a flat face of the scan: a flat plane is fitted there\n"
                                  "(bumps and noise ignored), a white rectangle shows it in the view, and\n"
                                  "drawings lie on this plane instead of following the scan (hard-surface retopo).\n"
                                  "Same as the FLAT PLANE switch at the top.")
        self.plane_btn.clicked.connect(self.ctrl.start_plane_pick)
        c.addWidget(self.plane_btn)
        self.plane_zone = QtWidgets.QDoubleSpinBox()
        self.plane_zone.setRange(0.0, 1000.0)
        self.plane_zone.setDecimals(2)
        self.plane_zone.setSingleStep(0.1)
        self.plane_zone.setSpecialValueText("Auto")
        self.plane_zone.setSuffix(" " + cmds.currentUnit(q=True, linear=True))
        self.plane_zone.setToolTip("Radius measured around the click to fit the plane.\n"
                                   "Auto: 4 % of the scan size. Stay on the flat face.")
        self.plane_zone.valueChanged.connect(lambda v: setattr(self.ctrl, "plane_zone", float(v)))
        c.addLayout(_row("Click area", self.plane_zone))
        self.plane_label = _label("", "muted")
        self.plane_label.setWordWrap(True)
        c.addWidget(self.plane_label)
        lay.addWidget(self.sec_support)

        # ---------------------------------------------------------- 2 dessiner
        self.sec_draw = Section("2", "DRAW")
        c = self.sec_draw.content
        grid = QtWidgets.QGridLayout()
        grid.setSpacing(5)
        self.tool_group = QtWidgets.QButtonGroup(self)
        self.tool_buttons = {}
        tips = {
            SEGMENT: "Segment: two clicks, or click-drag. Then pull the line to bend it",
            FREEHAND: "Freehand: draw like a pencil, the stroke becomes a clean, editable curve",
            TRACE: "Polyline: one click per point. Click the first point to close",
            RECT: "Rectangle: two opposite corners. Sand handle of the corner: rounding (bevel)",
            CIRCLE: "Circle: with a scan, one click on a round shape fits it (Fit to scan).\n"
                    "By hand: center then radius. Shift + middle drag: segments",
            ARC: "Arc: with a scan, one click on a curved side fits it (Fit to scan).\n"
                 "By hand: start, end, then a point it goes through.\n"
                 "The three points stay movable. Shift + middle drag: segments",
            BEVEL: "Bevel: a rounded corner. With a scan, click its two flat sides (Fit to scan).\n"
                   "By hand: start, corner, end; the sand handle sets the radius.\n"
                   "Shift + middle drag: segments (1 = chamfer)",
            FILLET: "Bevel point (vertex fillet, like in 3ds Max): press on a corner of a polyline,\n"
                    "path, bevel or rectangle already validated, and drag for the radius.\n"
                    "Each corner gets its own radius. Releasing saves; the linked mesh is rebuilt.\n"
                    "Dragging the same corner again changes its radius (back onto the corner: sharp).",
        }
        for n, kind in enumerate((SEGMENT, FREEHAND, TRACE, RECT, CIRCLE, ARC, BEVEL, FILLET)):
            b = QtWidgets.QToolButton()
            b.setText(LABELS[kind])
            b.setIcon(_tool_icon(kind, icones.SAND if kind == FILLET else GREEN))
            b.setIconSize(QtCore.QSize(30, 22))
            b.setToolButtonStyle(QtCore.Qt.ToolButtonTextUnderIcon)
            b.setProperty("role", "tool")
            b.setCheckable(True)
            b.setToolTip(tips[kind])
            b.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            b.setMinimumHeight(52)      # never squashed when a long message grows above
            b.clicked.connect(lambda _=False, k=kind: self._pick(k))
            self.tool_group.addButton(b)
            self.tool_buttons[kind] = b
            grid.addWidget(b, n // 3, n % 3)
        c.addLayout(grid)
        # Type de ligne : bord ou guide (bouton segmenté).
        self.border = QtWidgets.QPushButton("Edge")
        self.border.setProperty("role", "seg")
        self.border.setProperty("side", "left")
        self.border.setCheckable(True)
        self.border.setToolTip("Edge line (green): outline of an area to fill")
        self.guide = QtWidgets.QPushButton("Guide   G")
        self.guide.setProperty("role", "seg")
        self.guide.setProperty("side", "right")
        self.guide.setProperty("kind", "guide")
        self.guide.setCheckable(True)
        self.guide.setToolTip("Guide line (purple): not an edge, it steers the fill.\n"
                              "Closed around the inner shape: an edge loop.\n"
                              "Open, from the outline to the inner shape: a row of edges.")
        self.guide.toggled.connect(self.session.set_guide)
        self.border.clicked.connect(lambda: self.session.set_guide(False))
        seg = QtWidgets.QHBoxLayout()
        seg.setSpacing(0)
        seg.addWidget(self.border)
        seg.addWidget(self.guide)
        self.segments = QtWidgets.QSpinBox()
        self.segments.setRange(1, self.session.settings.circle_max)
        self.segments.setToolTip("Segments of the current drawing (curve, circle, bevel), else of the next circle.\n"
                                 "In the view: Shift + drag with the middle button.")
        self.segments.valueChanged.connect(self.session.set_segments)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel("Line"))
        row.addLayout(seg)
        row.addStretch(1)
        row.addWidget(QtWidgets.QLabel("Segments"))
        row.addWidget(self.segments)
        c.addLayout(row)
        self.grid = QtWidgets.QCheckBox("Grid")
        self.grid.setToolTip("Snaps points to the grid (hold Ctrl: no snapping)")
        self.grid.toggled.connect(self._grid_changed)
        self.step = QtWidgets.QComboBox()
        self.step.setToolTip("Snapping grid step, in scene units")
        unit = cmds.currentUnit(q=True, linear=True)
        for v in STEPS:
            self.step.addItem(("%g %s" % (v, unit)).replace(".", ","), v)
        self.step.currentIndexChanged.connect(self._grid_changed)
        self.points = QtWidgets.QCheckBox("Points")
        self.points.setToolTip("Snaps to the points of validated drawings (hold Ctrl: no snapping)")
        self.points.toggled.connect(self._points_changed)
        c.addLayout(_row("Snap", self.grid, self.step, self.points))
        self.fit = QtWidgets.QCheckBox("Fit to scan  (Circle, Arc, Bevel)")
        self.fit.setToolTip("On, with a scan: one click takes the shape from the scan, like plasma_retopo.\n"
                            "Circle: click the flat top or the side of a round shape (boss, hole).\n"
                            "Arc: click a curved side (rounded corner, partial cylinder).\n"
                            "Bevel: click the two flat sides of a rounded corner.\n"
                            "The result stays editable (handles, Shift + middle drag) until W.\n"
                            "Off, or without a scan: these shapes are drawn by hand.")
        self.fit.toggled.connect(self._fit_changed)
        c.addWidget(self.fit)
        self.edit_btn = QtWidgets.QPushButton("Edit the selected drawing")
        self.edit_btn.clicked.connect(self._edit)
        c.addWidget(self.edit_btn)
        self.cancel = QtWidgets.QPushButton("Cancel   Esc")
        self.cancel.setToolTip("Drops the current drawing (or the edit: the drawing stays as it was)")
        self.cancel.clicked.connect(lambda: self.session.on_key(CANCEL))
        self.validate = QtWidgets.QPushButton("Validate   W")
        self.validate.setToolTip("Creates the current drawing in the scene (Ctrl+Z undoes). The tool stays on.\n"
                                 "While editing: saves on the same node and rebuilds the linked mesh.")
        self.validate.setProperty("role", "primary")
        self.validate.clicked.connect(lambda: self.session.on_key(VALIDATE))
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.cancel)
        row.addWidget(self.validate)
        c.addLayout(row)
        lay.addWidget(self.sec_draw)

        # ---------------------------------------------------------- 3 construire
        self.sec_build = Section("3", "BUILD")
        c = self.sec_build.content
        self.path_btn = QtWidgets.QPushButton("Make path")
        self.path_btn.setProperty("role", "action")
        self.path_btn.clicked.connect(lambda: self._act(self.ctrl.make_path_selected, self.close_path.isChecked()))
        self.close_path = QtWidgets.QCheckBox("Close")
        self.close_path.setToolTip("Closes the path with a straight segment if its two ends do not touch")
        c.addLayout(_row(self.path_btn, self.close_path, stretch=False))
        self.fill_btn = QtWidgets.QPushButton("Fill with quads")
        self.fill_btn.setProperty("role", "action")
        self.fill_btn.setToolTip("Between a closed outline and a closed shape inside it (e.g. rectangle + circle).\n"
                                 "Selected drawings: only them. Otherwise: all those of the current side.\n"
                                 "Nested shapes: several welded parts. Guides steer the edges.\n"
                                 "The mesh stays linked to its drawings: when you change one (Edit, Bevel point),\n"
                                 "it is rebuilt by itself.")
        self.fill_btn.clicked.connect(
            lambda: self._act(self.ctrl.fill_quads, self.rings.value(), self.respect.isChecked()))
        self.rings = QtWidgets.QSpinBox()
        self.rings.setRange(0, 64)
        self.rings.setSpecialValueText("Auto")
        self.rings.setToolTip("Rings of quads between the two shapes (and quads across the thickness).\n"
                              "Auto: the squarest quads.")
        c.addWidget(self.fill_btn)
        c.addLayout(_row("Rings", self.rings))
        self.respect = QtWidgets.QCheckBox("Keep segments of circles and curves")
        self.respect.setChecked(True)
        self.respect.setToolTip("On: circles and curves keep exactly their points.\n"
                                "Off: the algorithm moves them for better matches.\n"
                                "Corners and points of polylines and paths are always kept.")
        c.addWidget(self.respect)
        self.connect_btn = QtWidgets.QPushButton("Thickness")
        self.connect_btn.setProperty("role", "action")
        self.connect_btn.clicked.connect(lambda: self._act(self.ctrl.connect_selected, self.rings.value()))
        c.addWidget(self.connect_btn)
        lay.addWidget(self.sec_build)

        # ---------------------------------------------------------- 4 finir
        self.sec_finish = Section("4", "FINISH")
        c = self.sec_finish.content
        self.straighten_btn = QtWidgets.QPushButton("  STRAIGHTEN")
        self.straighten_btn.setProperty("role", "big")
        self.straighten_btn.setIcon(_tool_icon("straighten", "#10241d"))
        self.straighten_btn.setIconSize(QtCore.QSize(36, 26))
        self.straighten_btn.setMinimumHeight(44)
        self.straighten_btn.clicked.connect(
            lambda: self._act(self.ctrl.straighten_selected, self.tolerance.value()))
        c.addWidget(self.straighten_btn)
        self.tolerance = QtWidgets.QDoubleSpinBox()
        self.tolerance.setRange(0.5, 30.0)
        self.tolerance.setDecimals(1)
        self.tolerance.setSingleStep(0.5)
        self.tolerance.setValue(5.0)
        self.tolerance.setSuffix(" %")
        self.tolerance.setToolTip("Almost flat faces (within the tolerance): flattened on their mean plane.\n"
                                  "Almost aligned edges: straightened. Two planes: sharp edge; three: corner.\n"
                                  "Higher: more faces join the same plane.")
        c.addLayout(_row("Tolerance", self.tolerance))
        note = _label("Almost flat faces: flattened. Almost straight edges: straightened. "
                      "Sharp edges stay sharp.", "muted")
        note.setWordWrap(True)
        c.addWidget(note)
        lay.addWidget(self.sec_finish)

        # ---------------------------------------------------------- raccourcis
        self.sec_keys = Section("?", "SHORTCUTS", open_=False)
        self.sec_keys.content.addWidget(_label(
            "W or Enter: validate (the tool stays on)     Esc: cancel\n"
            "Backspace: previous step\n"
            "Drag a point, a handle or the line: edit\n"
            "Shift + middle drag: segments\n"
            "G: guide line / edge line\n"
            "Bevel point: press a corner and drag\n"
            "Hold Ctrl: no snapping\n"
            "Alt + mouse: Maya camera", "muted"))
        lay.addWidget(self.sec_keys)

        lay.addStretch(1)
        row = QtWidgets.QHBoxLayout()
        self.version = _label("v%s" % VERSION, "muted")
        row.addWidget(self.version)
        row.addStretch(1)
        self.diag = QtWidgets.QPushButton("Diagnostic")
        self.diag.setToolTip("Checks plug-ins, tool and 3D views, and copies the report to the clipboard")
        self.diag.clicked.connect(self._diagnostic)
        row.addWidget(self.diag)
        lay.addLayout(row)

        self._sync_settings()
        self.ctrl.add_listener(self.refresh)
        self._watch_selection()
        self.refresh()

    # ------------------------------------------------------------ actions
    def _toggle_plane(self, checked):
        self.ctrl.set_plane_mode(checked)
        self.refresh()

    def _toggle_power(self, checked):
        if checked:
            self.ctrl.activate()
        else:
            self.ctrl.deactivate()
        self.refresh()

    def _diagnostic(self):
        from . import diagnostic
        diagnostic.run()

    def _pick(self, kind):
        self.ctrl.select_tool(kind)
        self.refresh()

    def _edit(self):
        self.ctrl.edit_selected()
        self.refresh_selection()

    def _act(self, fn, *args):
        try:
            fn(*args)
        finally:
            self.refresh_selection()

    def _projection_changed(self, *_):
        if not self.ctrl.set_projection(self.projection.currentData()):
            self.refresh()

    def _grid_changed(self, *_):
        s = self.session.settings
        s.grid_snap = self.grid.isChecked()
        s.grid_step = self.step.currentData()
        self.step.setEnabled(s.grid_snap)
        self.session._changed()

    def _points_changed(self, checked):
        self.session.settings.point_snap = checked
        self.session._changed()

    def _fit_changed(self, checked):
        self.session.set_scan_fit(checked)

    def _sync_settings(self):
        s = self.session.settings
        self.fit.blockSignals(True)
        self.fit.setChecked(s.scan_fit)
        self.fit.blockSignals(False)
        for w in (self.grid, self.step, self.points):
            w.blockSignals(True)
        self.grid.setChecked(s.grid_snap)
        idx = self.step.findData(s.grid_step)
        self.step.setCurrentIndex(idx if idx >= 0 else 1)
        self.step.setEnabled(s.grid_snap)
        self.points.setChecked(s.point_snap)
        for w in (self.grid, self.step, self.points):
            w.blockSignals(False)

    # ------------------------------------------------------------ sélection Maya
    def _watch_selection(self):
        _kill_selection_job()
        try:
            _SEL_JOB[0] = cmds.scriptJob(event=["SelectionChanged", _on_selection_changed])
        except Exception:  # noqa: BLE001 - sans ce suivi, les boutons restent utilisables
            _SEL_JOB[0] = None

    def refresh_selection(self):
        self._sel = self.ctrl.selection_info()
        self.refresh()

    # ------------------------------------------------------------ état
    def next_step(self):
        """(numéro d'étape, phrase, bouton conseillé) : ce que l'artiste peut faire maintenant."""
        s, c, sel = self.session, self.ctrl, self._sel
        lifter = c.scene.lifter
        if c.picking_plane:
            return "1", "Click a flat face of the scan to place the flat plane (Esc: cancel)", None
        if c.active or s.editing is not None:
            return "2", s.hint(), None
        meshes, drawings = len(sel["meshes"]), len(sel["drawings"])
        if sel.get("scans") and not meshes and not drawings and not lifter.active:
            return "1", "Use the selected mesh as the scan (Support), then draw on it", "source"
        loose = sel["open"] + len(sel["curves"])
        if meshes >= 2:
            return ("3", "Thickness between the %d selected meshes, or straighten them" % meshes,
                    "connect")
        if meshes == 1:
            return "4", "Straighten the selected mesh (flat faces, straight edges)", "straighten"
        if loose and not sel["closed"]:
            return "3", ("Make a path with %s" %
                         ("the selected curve" if loose == 1 else "the %d selected curves" % loose)), "path"
        if sel["closed"] >= 2:
            return "3", "Fill with quads between the %d selected closed shapes" % sel["closed"], "fill"
        if drawings == 1:
            return "2", "Edit the selected drawing, or pick a tool to draw", "edit"
        if not lifter.active:
            return "2", "Pick a tool to draw on the ground (or Support: use a scan)", None
        return "2", "Pick a tool to draw on the scan", None

    def refresh(self):
        s = self.session
        p = s.pending
        sel = self._sel
        active = self.ctrl.active
        self.power.blockSignals(True)
        self.power.setChecked(active)
        self.power.setText("● Tool on" if active else "Tool off")
        self.power.blockSignals(False)
        # Groupe exclusif : sans ceci, Qt refuse de décocher le dernier bouton et un
        # outil semble choisi alors que l'activation a échoué.
        self.tool_group.setExclusive(False)
        # Pendant un geste de Bevel point, le dessin est en édition : l'outil reste Bevel point.
        shown = FILLET if (s.editing is not None and s._before_edit and s._before_edit[0] == FILLET) else s.tool
        for kind, b in self.tool_buttons.items():
            b.setChecked(kind == shown and active)
        self.tool_group.setExclusive(True)
        has_scan = s.fitter is not None and s.fitter.available()
        self.fit.setEnabled(has_scan)
        self.fit.blockSignals(True)
        self.fit.setChecked(s.settings.scan_fit)
        self.fit.blockSignals(False)
        self.fit.setText("Fit to scan  (Circle, Arc, Bevel)" if has_scan
                         else "Fit to scan  (needs a scan)")

        step, todo, advised = self.next_step()
        if self.step_badge.text() != step:
            self.step_badge.setText(step)
        if self.hint.text() != todo:
            self.hint.setText(todo)
        if self.message.text() != s.message:
            self.message.setText(s.message)
        for sec, n in ((self.sec_support, "1"), (self.sec_draw, "2"), (self.sec_build, "3"),
                       (self.sec_finish, "4")):
            sec.set_current(n == step)
        if step == "1" and self._last_step != "1":
            self.sec_support.set_open(True)
        self._last_step = step

        # 1 support
        lifter = self.ctrl.scene.lifter
        if lifter.active:
            src = "Scan \"%s\", side %s, offset %g" % (lifter.name.split("|")[-1], lifter.frame.label,
                                                         lifter.offset)
            summary = "Flat plane" if lifter.plane is not None else "Scan · %s" % lifter.frame.label
        else:
            src = "Ground Y = 0 (no scan)"
            summary = "Ground Y = 0"
        if self.source.text() != src:
            self.source.setText(src)
        self.sec_support.set_summary(summary)
        self.source_clear.setEnabled(lifter.active)
        if lifter.plane is not None:
            plane_txt = "Flat plane placed: drawings lie on it, exactly flat"
        elif self.ctrl.picking_plane:
            plane_txt = "Click a flat face of the scan..."
        else:
            plane_txt = "No flat plane: drawings follow the scan" if lifter.scan is not None else \
                "Flat plane: pick a scan first"
        if self.plane_label.text() != plane_txt:
            self.plane_label.setText(plane_txt)
        self.plane_btn.setEnabled(lifter.scan is not None)
        # Gros interrupteur : libre (suit le scan) ou plan net.
        plane_on = self.ctrl.plane_mode
        if self.ctrl.picking_plane:
            sub = "waiting: click a flat face of the scan"
        elif lifter.plane is not None:
            sub = "drawings lie on the white plane, exactly flat"
        elif lifter.scan is not None:
            sub = "drawings follow the relief of the scan"
        else:
            sub = "on the ground Y = 0 (use a scan for the flat plane)"
        self.mode.setEnabled(lifter.scan is not None)
        self.mode.set_state(plane_on, self.ctrl.picking_plane, sub)
        tip = ("ON: drawings lie on a flat plane fitted on the scan (white rectangle in the view).\n"
               "OFF: free draw, lines follow the relief of the scan.\n"
               "The first switch to ON waits for a click on a flat face; then the plane is kept:\n"
               "OFF then ON brings it back. \"Re-pick\" chooses another one.")
        if lifter.scan is None:
            tip += "\n\nPick a scan first (Support). On the ground Y = 0, drawings are already flat."
        if self.mode.toolTip() != tip:
            self.mode.setToolTip(tip)
        self.replane.setEnabled(lifter.scan is not None)
        self.projection.setEnabled(lifter.active)
        self.offset.setEnabled(lifter.active)
        self.plane_zone.setEnabled(lifter.scan is not None)
        idx = self.projection.findData(lifter.frame.name)
        if idx >= 0 and idx != self.projection.currentIndex():
            self.projection.blockSignals(True)
            self.projection.setCurrentIndex(idx)
            self.projection.blockSignals(False)

        # 2 dessiner
        if self.guide.isChecked() != s.guide:
            self.guide.blockSignals(True)
            self.guide.setChecked(s.guide)
            self.guide.blockSignals(False)
        self.border.setChecked(not s.guide)
        n = s.current_segments()
        seg_tip = ("Segments of the bevel made by the Bevel point tool (1 = chamfer)." if s.tool == FILLET else
                   "Segments of the current drawing (curve, circle, arc, bevel), else of the next circle or arc.\n"
                   "In the view: Shift + drag with the middle button.")
        if self.segments.toolTip() != seg_tip:
            self.segments.setToolTip(seg_tip)
        if self.segments.value() != n:
            self.segments.blockSignals(True)
            self.segments.setValue(n)
            self.segments.blockSignals(False)
        what = ("Editing · " if s.editing is not None else "") + LABELS.get(s.tool, "")
        self.sec_draw.set_summary((what + (" · guide" if s.guide else "")) if active else "")
        self.cancel.setEnabled(p is not None)
        self.validate.setEnabled(p is not None and p.check(s.settings.min_length)[0])
        self.validate.setText("Save   W" if s.editing is not None else "Validate   W")
        self._enable(self.edit_btn, len(sel["drawings"]) == 1 and p is None,
                     "Its points, curve and segments become editable again.\n"
                     "W saves, Esc leaves it as it was.",
                     "Select a single PLASMA drawing (green or purple) in the view or the Outliner.")

        # 3 construire
        loose = sel["open"] + len(sel["curves"])
        parts = []
        if sel["drawings"]:
            parts.append("%d drawing%s" % (len(sel["drawings"]), "s" * (len(sel["drawings"]) > 1)))
        if sel["curves"]:
            parts.append("%d Maya curve%s" % (len(sel["curves"]), "s" * (len(sel["curves"]) > 1)))
        if sel["meshes"]:
            parts.append("%d mesh%s" % (len(sel["meshes"]), "es" * (len(sel["meshes"]) > 1)))
        self.sec_build.set_summary(", ".join(parts) if parts else "nothing selected")
        self._enable(self.path_btn, loose >= 1 and p is None,
                     "Joins the selected curves end to end (drawings or Maya curves).\n"
                     "Closed, the path becomes an outline to fill. Ctrl+Z undoes.",
                     "Select one or more open curves (PLASMA drawings or Maya curves).")
        self.fill_btn.setEnabled(p is None)
        self.fill_btn.setText("Fill the selection with quads" if sel["drawings"] else "Fill with quads (all)")
        self._enable(self.connect_btn, len(sel["meshes"]) >= 2,
                     "Gives the part its thickness: links two fills facing each other\n"
                     "(e.g. top and bottom) with bands of quads on the sides and in the holes.\n"
                     "One closed mesh comes out. \"Rings\": number of quads across the height.\n"
                     "Ctrl+Z undoes.",
                     "Select at least two fills facing each other (e.g. top and bottom).")

        # 4 finir
        self._enable(self.straighten_btn, len(sel["meshes"]) >= 1,
                     "Flattens the almost flat faces and straightens the almost straight edges\n"
                     "of the selected mesh. Ctrl+Z undoes.",
                     "Select a PLASMA fill or assembly.")

        # Le bouton conseillé par la carte « à faire » est mis en avant.
        for key, b in (("path", self.path_btn), ("fill", self.fill_btn), ("connect", self.connect_btn),
                       ("edit", self.edit_btn), ("source", self.source_btn)):
            value = "true" if key == advised and b.isEnabled() else "false"
            if b.property("next") != value:
                b.setProperty("next", value)
                _restyle(b)

    @staticmethod
    def _enable(button, on, what, need):
        button.setEnabled(on)
        tip = what if on else what + "\n\n" + need
        if button.toolTip() != tip:
            button.setToolTip(tip)

    def dockCloseEventTriggered(self):
        _kill_selection_job()
        _PALETTE[0] = None
        self.ctrl.remove_listener(self.refresh)
        self.ctrl.deactivate()


def _on_selection_changed(*_):
    pal = _PALETTE[0]
    if pal is None:
        return
    try:
        pal.refresh_selection()
    except RuntimeError:  # palette détruite par Qt
        _PALETTE[0] = None


def _kill_selection_job():
    job = _SEL_JOB[0]
    _SEL_JOB[0] = None
    if job is None:
        return
    try:
        if cmds.scriptJob(exists=job):
            cmds.scriptJob(kill=job, force=True)
    except Exception:  # noqa: BLE001
        pass


def show():
    control = Palette.OBJECT_NAME + "WorkspaceControl"
    _kill_selection_job()
    if cmds.workspaceControl(control, exists=True):
        cmds.workspaceControl(control, e=True, close=True)
        cmds.deleteUI(control, control=True)
    c = ctl.get()
    c.listeners = [f for f in c.listeners if not isinstance(getattr(f, "__self__", None), Palette)]
    try:
        c.scene.decorate()   # icônes des dessins et du groupe dans l'Outliner
    except Exception:  # noqa: BLE001
        pass
    try:   # Attribute Editor header (also when the nodes plug-in was loaded by an older version)
        from . import ae
        ae.register()
    except Exception:  # noqa: BLE001
        pass
    pal = Palette()
    _PALETTE[0] = pal
    pal.show(dockable=True, floating=True, width=340, height=860)
    _brand_window(pal, control)
    return pal


def _brand_window(pal, control):
    """Title (with the version) and PLASMA icon on the floating window: Maya
    otherwise shows its own "M" icon there."""
    title = pal.windowTitle()
    try:
        cmds.workspaceControl(control, e=True, label=title)
    except Exception:  # noqa: BLE001
        pass
    icon = icones.app_icon()
    for w in (pal, pal.window(), pal.parentWidget()):
        try:
            if w is not None:
                w.setWindowIcon(icon)
        except Exception:  # noqa: BLE001
            pass
    try:   # the workspace control's own top-level window, once Qt has made it
        QtCore.QTimer.singleShot(0, lambda: pal.window().setWindowIcon(icon))
    except Exception:  # noqa: BLE001
        pass
