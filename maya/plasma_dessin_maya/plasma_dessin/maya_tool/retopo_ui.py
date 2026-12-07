"""WZX Retopo : palette simplifiée de PLASMA (v0.40.0).

Romain, 7 déc 2026 8 h 48 : « le script a trop d'outils, c'est un peu trop
complexe ; crée-moi un nouveau script, que une UI, on repart de zéro ». Même
moteur que PLASMA (contrôleur, aperçu, nœuds), une autre fenêtre :

  barre de titre : logo vert pomme, WZX_Retopo_<version>, On / Off
  support        : Ground / Scan / Flat plane
  liseré
  modes          : DRAW (vert pomme) / PATCH (bleu), chacun change la page dessous
  DRAW           : Pen, Circle, Rectangle ; Segments (6 par défaut)
  PATCH          : Fill, Update et leurs réglages actuels
  bande du bas   : le dernier message de l'outil

Rien d'autre : pas de grille, pas de côté, pas d'offset, pas d'autres outils.
"""
from maya import cmds
from maya.app.general.mayaMixin import MayaQWidgetDockableMixin

from .. import RETOPO_VERSION as VERSION
from ..core.session import CIRCLE, CURVE, RECT, VALIDATE
from . import controller as ctl
from . import icones
from .palette import DoubleSpin, Spin, ValueRow, _label, _set_prop
from .qt import QtCore, QtGui, QtWidgets

TITLE = "WZX_Retopo_%s" % VERSION
DEFAULT_SEGMENTS = 6          # Romain: « une segmentation par défaut qui est 6 »
SEG_SLIDER_MAX = 64
TOOLS = ((CURVE, "Pen", "curve"), (CIRCLE, "Circle", "circle"), (RECT, "Rectangle", "rect"))
_JOBS = [None, None]          # scriptJobs SelectionChanged, DragRelease
_PALETTE = [None]

# Colours: Maya greys; apple green = DRAW (and the brand), blue = PATCH (the
# quad meshes are blue in PLASMA), light blue = the flat plane, as in the view.
PANEL, STRIP, CTRL, FIELD = "#2b2b2b", "#232323", "#363636", "#1f1f1f"
LINE, LINE_SOFT, TEXT, LABEL, MUTED, DIM = "#555555", "#3a3a3a", "#e4e4e4", "#b4b4b4", "#9a9a9a", "#6e6e6e"
APPLE, APPLE_HI, APPLE_BG, APPLE_DARK = icones.APPLE, "#dfe15a", "#33341a", icones.APPLE_DARK
BLUE, BLUE_HI, BLUE_BG, BLUE_DARK = icones.PATCH, "#4cc6f5", "#0f2c3a", "#022130"
PLANE, PLANE_BG = "#8fdcff", "#20394a"
ORANGE = "#ffb27a"
LABEL_W = 58

STYLE = """
QWidget#retopoRoot { background: %(PANEL)s; }
QWidget { font-size: 11px; }
QLabel, QCheckBox, QToolButton, QPushButton, QAbstractSpinBox { color: %(TEXT)s; }
QFrame#titleBar { background: %(STRIP)s; border-bottom: 1px solid %(LINE_SOFT)s; }
QFrame#rule { background: %(LINE_SOFT)s; min-height: 1px; max-height: 1px; border: none; }
QFrame#msgStrip { background: %(STRIP)s; border-top: 1px solid %(LINE_SOFT)s; }
QLabel[role="brand"] { font-weight: 800; letter-spacing: 1.5px; color: %(TEXT)s; }
QLabel[role="muted"] { color: %(MUTED)s; }
QLabel[role="label"] { color: %(LABEL)s; }
QLabel[role="caps"] { color: %(DIM)s; font-size: 10px; font-weight: 700; letter-spacing: 1.2px; }
QLabel[role="message"] { color: %(ORANGE)s; }

QPushButton { background: %(CTRL)s; border: 1px solid %(LINE)s; border-radius: 3px;
              min-height: 22px; max-height: 22px; padding: 0 8px; }
QPushButton:hover { border-color: #7a7a7a; }
QPushButton:disabled { background: #2f2f2f; border-color: %(LINE_SOFT)s; color: #7c7c7c; }

QPushButton[role="pill"] { min-height: 16px; max-height: 16px; padding: 0 8px; border-radius: 9px;
                           color: #c8c8c8; }
QPushButton[role="pill"]:checked { background: %(APPLE_BG)s; border-color: %(APPLE)s; color: %(APPLE)s;
                                   font-weight: 700; }

QPushButton[role="seg"] { min-height: 20px; max-height: 20px; padding: 0 4px; border-radius: 0; }
QPushButton[role="seg"][side="left"] { border-top-left-radius: 3px; border-bottom-left-radius: 3px; }
QPushButton[role="seg"][side="right"] { border-top-right-radius: 3px; border-bottom-right-radius: 3px; }
QPushButton[role="seg"][side="mid"], QPushButton[role="seg"][side="right"] { border-left: none; }
QPushButton[role="seg"]:checked { background: %(APPLE_BG)s; border: 1px solid %(APPLE)s; color: %(APPLE)s;
                                  font-weight: 700; }
QPushButton[role="seg"][tone="plane"]:checked { background: %(PLANE_BG)s; border: 1px solid %(PLANE)s;
                                                color: %(PLANE)s; }

QPushButton[role="mode"] { min-height: 30px; max-height: 30px; border-radius: 4px; font-size: 12px;
                           font-weight: 800; letter-spacing: 2px; color: %(MUTED)s; background: %(CTRL)s;
                           border: 1px solid #474747; }
QPushButton[role="mode"][tone="draw"]:hover { color: %(APPLE)s; border-color: %(APPLE)s; }
QPushButton[role="mode"][tone="patch"]:hover { color: %(BLUE)s; border-color: %(BLUE)s; }
QPushButton[role="mode"][tone="draw"]:checked { background: %(APPLE)s; border-color: %(APPLE)s;
                                                color: %(APPLE_DARK)s; }
QPushButton[role="mode"][tone="patch"]:checked { background: %(BLUE)s; border-color: %(BLUE)s;
                                                 color: %(BLUE_DARK)s; }

QToolButton[role="tool"] { background: %(CTRL)s; border: 1px solid #474747; border-radius: 4px;
                           min-height: 46px; max-height: 46px; padding: 3px 0 2px 0; color: %(LABEL)s; }
QToolButton[role="tool"]:hover { border-color: #7a7a7a; color: #ffffff; }
QToolButton[role="tool"]:checked { background: %(APPLE_BG)s; border-color: %(APPLE)s; color: %(APPLE)s;
                                   font-weight: 700; }

QPushButton[role="primary"] { background: %(BLUE)s; border-color: %(BLUE)s; color: %(BLUE_DARK)s;
                              font-weight: 800; letter-spacing: 0.5px; }
QPushButton[role="primary"]:hover { background: %(BLUE_HI)s; border-color: %(BLUE_HI)s; }
QPushButton[role="primary"]:disabled { background: #1d3440; border-color: #1d3440; color: #557584; }
QPushButton[role="secondary"] { color: %(BLUE)s; border-color: #1f6687; font-weight: 700; }
QPushButton[role="secondary"]:hover { border-color: %(BLUE)s; }
QPushButton[role="secondary"][stale="true"] { background: #3a2c1e; border-color: %(ORANGE)s;
                                              color: %(ORANGE)s; }

QAbstractSpinBox { background: %(FIELD)s; border: 1px solid #4d4d4d; border-radius: 2px; padding: 0 3px;
                   min-height: 18px; max-height: 18px; }
QAbstractSpinBox:focus { border-color: %(APPLE)s; }
QWidget#patchPage QAbstractSpinBox:focus { border-color: %(BLUE)s; }
QSlider { min-height: 16px; max-height: 16px; background: transparent; }
QSlider::groove:horizontal { height: 4px; background: %(FIELD)s; border-radius: 2px; }
QSlider::sub-page:horizontal { background: %(APPLE)s; border-radius: 2px; }
QWidget#patchPage QSlider::sub-page:horizontal { background: %(BLUE)s; }
QSlider::add-page:horizontal { background: %(FIELD)s; border-radius: 2px; }
QSlider::handle:horizontal { background: %(TEXT)s; width: 12px; height: 12px; margin: -4px 0;
                             border-radius: 6px; }
QSlider::handle:horizontal:hover { background: #ffffff; }
""" % dict(PANEL=PANEL, STRIP=STRIP, CTRL=CTRL, FIELD=FIELD, LINE=LINE, LINE_SOFT=LINE_SOFT, TEXT=TEXT,
           LABEL=LABEL, MUTED=MUTED, DIM=DIM, APPLE=APPLE, APPLE_BG=APPLE_BG, APPLE_DARK=APPLE_DARK,
           BLUE=BLUE, BLUE_HI=BLUE_HI, BLUE_DARK=BLUE_DARK, PLANE=PLANE, PLANE_BG=PLANE_BG, ORANGE=ORANGE)

SHORTCUTS = ("W / Enter: apply   Esc: cancel   Ctrl+Z: undo a point\n"
             "Pen: click = corner, click-drag = smooth point, click the first point = close\n"
             "Shift + drag a point: round it   Ctrl + drag: segments\n"
             "Orange handle of a rounded point: drag = radius, Ctrl + drag = its segments\n"
             "Click a point: arrows, drag one = move along that axis (Ground: up too)\n"
             "Shape done, W, or its tool clicked again: edit mode (no tool lit)\n"
             "Middle drag: move a point   Click a line: edit it")


class Check(QtWidgets.QCheckBox):
    """12 px box in the colour of its page (blue on PATCH), the whole label clicks."""
    BOX = 12

    def __init__(self, text="", accent=BLUE, dark=BLUE_DARK):
        super().__init__(text)
        self.accent, self.dark = accent, dark
        self.setAttribute(QtCore.Qt.WA_Hover, True)
        self.setCursor(QtCore.Qt.PointingHandCursor)

    def sizeHint(self):  # noqa: N802 - Qt
        fm = self.fontMetrics()
        return QtCore.QSize(self.BOX + 6 + fm.horizontalAdvance(self.text()), max(self.BOX + 2, fm.height()))

    def minimumSizeHint(self):  # noqa: N802 - Qt
        return self.sizeHint()

    def hitButton(self, pos):  # noqa: N802 - Qt
        return self.rect().contains(pos)

    def paintEvent(self, _event):  # noqa: N802 - Qt
        g = QtGui.QPainter(self)
        g.setRenderHint(QtGui.QPainter.Antialiasing)
        on, en = self.isChecked(), self.isEnabled()
        hover = en and self.underMouse()
        b = float(self.BOX)
        box = QtCore.QRectF(0.5, (self.height() - b) / 2.0 + 0.5, b - 1, b - 1)
        if on:
            fill = border = self.accent if en else "#3d5560"
        else:
            fill, border = FIELD, ("#7a7a7a" if hover else (LINE if en else LINE_SOFT))
        g.setPen(QtGui.QPen(QtGui.QColor(border), 1))
        g.setBrush(QtGui.QColor(fill))
        g.drawRoundedRect(box, 2, 2)
        if on:
            tick = QtGui.QPen(QtGui.QColor(self.dark), 1.6)
            tick.setCapStyle(QtCore.Qt.RoundCap)
            tick.setJoinStyle(QtCore.Qt.RoundJoin)
            g.setPen(tick)
            x, y = box.left(), box.top()
            g.drawPolyline(QtGui.QPolygonF([QtCore.QPointF(x + 2.6, y + 5.8), QtCore.QPointF(x + 4.8, y + 8.0),
                                            QtCore.QPointF(x + 8.6, y + 3.4)]))
        g.setPen(QtGui.QColor((("#ffffff" if hover else TEXT) if en else DIM)))
        g.drawText(QtCore.QRectF(b + 5, 0, self.width() - b - 5, self.height()),
                   QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, self.text())
        g.end()


def _segmented(items, parent, height=None):
    w = QtWidgets.QWidget()
    lay = QtWidgets.QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(0)
    group = QtWidgets.QButtonGroup(parent)
    group.setExclusive(True)
    buttons = []
    for i, (text, tone, tip) in enumerate(items):
        b = QtWidgets.QPushButton(text)
        b.setProperty("role", "seg")
        b.setProperty("side", "left" if i == 0 else "right" if i == len(items) - 1 else "mid")
        b.setProperty("tone", tone)
        b.setCheckable(True)
        b.setCursor(QtCore.Qt.PointingHandCursor)
        b.setToolTip(tip)
        b.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        group.addButton(b)
        lay.addWidget(b, 1)
        buttons.append(b)
    w._group = group
    return w, buttons


def _rule():
    f = QtWidgets.QFrame()
    f.setObjectName("rule")
    f.setFrameShape(QtWidgets.QFrame.NoFrame)
    return f


def _row(label, *widgets):
    w = QtWidgets.QWidget()
    w.setFixedHeight(20)
    lay = QtWidgets.QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(6)
    lab = _label(label, "label")
    lab.setFixedWidth(LABEL_W)
    lab.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
    lay.addWidget(lab)
    for x in widgets:
        lay.addWidget(x)
    lay.addStretch(1)
    return w


class RetopoPalette(MayaQWidgetDockableMixin, QtWidgets.QWidget):
    OBJECT_NAME = "wzxRetopoPalette"

    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self.setObjectName(self.OBJECT_NAME)
        self.setWindowTitle(TITLE)
        self.setWindowIcon(icones.app_icon("logo_retopo"))
        self.ctrl = ctl.get()
        self.session = self.ctrl.session
        self._sel = self.ctrl.selection_info()
        self._states = {}
        self._sel_meshes = []
        self._mode = 0
        self._was_busy = False
        self._seg_default = DEFAULT_SEGMENTS
        unit = cmds.currentUnit(q=True, linear=True)

        root = QtWidgets.QWidget()
        root.setObjectName("retopoRoot")
        root.setStyleSheet(STYLE)
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(root)
        frame = QtWidgets.QVBoxLayout(root)
        frame.setContentsMargins(0, 0, 0, 0)
        frame.setSpacing(0)

        # ---------------------------------------------------------- title bar
        bar = QtWidgets.QFrame()
        bar.setObjectName("titleBar")
        bar.setFixedHeight(30)
        bl = QtWidgets.QHBoxLayout(bar)
        bl.setContentsMargins(8, 0, 8, 0)
        bl.setSpacing(6)
        logo = QtWidgets.QLabel()
        logo.setPixmap(icones.app_icon("logo_retopo").pixmap(16, 16))
        bl.addWidget(logo)
        bl.addWidget(_label("WZX RETOPO", "brand"))
        self.version = _label(VERSION, "muted")
        bl.addWidget(self.version)
        bl.addStretch(1)
        help_ = _label("?", "muted")
        help_.setToolTip(SHORTCUTS)
        help_.setCursor(QtCore.Qt.WhatsThisCursor)
        bl.addWidget(help_)
        self.power = QtWidgets.QPushButton("Off")
        self.power.setProperty("role", "pill")
        self.power.setCheckable(True)
        self.power.setCursor(QtCore.Qt.PointingHandCursor)
        self.power.setToolTip("Turns drawing on or off in the 3D views.\n"
                              "Picking a tool turns it on; another Maya tool (Q, E, R...) turns it off.")
        self.power.clicked.connect(self._toggle_power)
        bl.addWidget(self.power)
        frame.addWidget(bar)

        body = QtWidgets.QWidget()
        bo = QtWidgets.QVBoxLayout(body)
        bo.setContentsMargins(8, 8, 8, 8)
        bo.setSpacing(6)
        frame.addWidget(body)

        # ---------------------------------------------------------- support
        bo.addWidget(_label("SUPPORT", "caps"))
        sup, (self.sup_ground, self.sup_scan, self.sup_plane) = _segmented((
            ("Ground", "green", "Draw on the ground Y = 0 (drops the scan)"),
            ("Scan", "green", "Lines follow the scan. Select the scan mesh first (it is never modified)."),
            ("Flat plane", "plane", "Lines lie on a flat plane fitted on a flat face of the scan.\n"
                                    "The first time: click a flat face. Click again: pick another one."),
        ), self)
        self.sup_ground.clicked.connect(self._support_ground)
        self.sup_scan.clicked.connect(self._support_scan)
        self.sup_plane.clicked.connect(self._support_plane)
        bo.addWidget(sup)
        self.source = _label("", "muted")
        self.source.setWordWrap(True)
        bo.addWidget(self.source)
        # v0.40.6 (Romain, 7 déc 10 h 58: « ajouter un slider offset global [...]
        # par défaut moins collé au mesh »): the lines' distance from the scan
        self.offset = DoubleSpin()
        self.offset.setRange(0.0, 1000.0)
        self.offset.setDecimals(2)
        self.offset.setSingleStep(0.05)
        self.offset.setValue(float(self.ctrl.scene.lifter.offset))
        self.offset.setToolTip("Distance of the lines from the scan. With a point or a line selected,\n"
                               "it sets the offset of that point or line.")
        self.offset.valueChanged.connect(self._offset_changed)
        self.offset_row = ValueRow("Offset", self.offset, slider_max=2, field_w=46, scale=50.0)
        self.offset_row.setToolTip(self.offset.toolTip())
        bo.addWidget(self.offset_row)
        bo.addSpacing(2)
        bo.addWidget(_rule())
        bo.addSpacing(2)

        # ---------------------------------------------------------- DRAW / PATCH
        modes = QtWidgets.QHBoxLayout()
        modes.setContentsMargins(0, 0, 0, 0)
        modes.setSpacing(6)
        self.mode_group = QtWidgets.QButtonGroup(self)
        self.mode_group.setExclusive(True)
        self.mode_buttons = []
        for i, (text, tone, tip) in enumerate((
                ("DRAW", "draw", "Draw the lines: Pen, Circle, Rectangle"),
                ("PATCH", "patch", "Fill the lines with quads, Update the meshes"))):
            b = QtWidgets.QPushButton(text)
            b.setProperty("role", "mode")
            b.setProperty("tone", tone)
            b.setCheckable(True)
            b.setCursor(QtCore.Qt.PointingHandCursor)
            b.setToolTip(tip)
            b.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            b.clicked.connect(lambda _=False, k=i: self._mode_clicked(k))
            self.mode_group.addButton(b, i)
            self.mode_buttons.append(b)
            modes.addWidget(b, 1)
        self.mode_buttons[0].setChecked(True)
        bo.addLayout(modes)
        bo.addSpacing(4)

        self.pages = QtWidgets.QStackedWidget()
        bo.addWidget(self.pages)

        # ---------------------------------------------------------- DRAW page
        draw = QtWidgets.QWidget()
        draw.setObjectName("drawPage")
        dl = QtWidgets.QVBoxLayout(draw)
        dl.setContentsMargins(0, 0, 0, 0)
        dl.setSpacing(6)
        tools = QtWidgets.QHBoxLayout()
        tools.setContentsMargins(0, 0, 0, 0)
        tools.setSpacing(6)
        self.tool_group = QtWidgets.QButtonGroup(self)
        self.tool_group.setExclusive(True)
        self.tool_buttons = {}
        tips = {CURVE: "Pen: click = a corner, click-drag = a smooth point and its handles.\n"
                       "Click the first point: closed. Shift + drag a point: round it.",
                CIRCLE: "Circle: click the start, drag the size.",
                RECT: "Rectangle: two opposite corners."}
        for kind, text, icon in TOOLS:
            b = QtWidgets.QToolButton()
            b.setProperty("role", "tool")
            b.setText(text)
            b.setIcon(icones.tool_icon(icon, 26, 19, on=APPLE))
            b.setIconSize(QtCore.QSize(26, 19))
            b.setToolButtonStyle(QtCore.Qt.ToolButtonTextUnderIcon)
            b.setCheckable(True)
            b.setCursor(QtCore.Qt.PointingHandCursor)
            b.setToolTip(tips[kind])
            b.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            b.clicked.connect(lambda _=False, k=kind: self._pick(k))
            self.tool_group.addButton(b)
            tools.addWidget(b, 1)
            self.tool_buttons[kind] = b
        dl.addLayout(tools)
        self.segments = Spin()
        self.segments.setRange(1, SEG_SLIDER_MAX)
        self.segments.setValue(DEFAULT_SEGMENTS)
        self.segments.setToolTip("Segments of the line: set before drawing, the next Pen, Circle or\n"
                                 "Rectangle starts with it. With a line active, changes that line.\n"
                                 "Pen: per curved span. Circle: around. Rectangle: each rounded corner.")
        self.seg_row = ValueRow("Segments", self.segments, slider_max=SEG_SLIDER_MAX, field_w=40)
        self.seg_row.setToolTip(self.segments.toolTip())
        self.segments.valueChanged.connect(self._segments_changed)
        dl.addWidget(self.seg_row)
        self.draw_hint = _label("", "muted")
        self.draw_hint.setWordWrap(True)
        dl.addWidget(self.draw_hint)
        dl.addStretch(1)
        self.pages.addWidget(draw)

        # ---------------------------------------------------------- PATCH page
        patch = QtWidgets.QWidget()
        patch.setObjectName("patchPage")
        pl = QtWidgets.QVBoxLayout(patch)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(6)
        acts = QtWidgets.QHBoxLayout()
        acts.setContentsMargins(0, 0, 0, 0)
        acts.setSpacing(6)
        self.fill_btn = QtWidgets.QPushButton("Fill")
        self.fill_btn.setProperty("role", "primary")
        self.fill_btn.setCursor(QtCore.Qt.PointingHandCursor)
        self.fill_btn.clicked.connect(
            lambda: self._act(self.ctrl.fill_selected, self.rings.value(), self.respect.isChecked()))
        self.update_btn = QtWidgets.QPushButton("Update")
        self.update_btn.setProperty("role", "secondary")
        self.update_btn.setCursor(QtCore.Qt.PointingHandCursor)
        self.update_btn.clicked.connect(lambda: self._act(self.ctrl.update_meshes))
        for b in (self.fill_btn, self.update_btn):
            b.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            acts.addWidget(b, 1)
        pl.addLayout(acts)
        self.mesh_state = _label("", "muted")
        self.mesh_state.setWordWrap(True)
        pl.addWidget(self.mesh_state)
        self.rings = Spin()
        self.rings.setRange(0, 64)
        self.rings.setSpecialValueText("Auto")
        self.rings.setToolTip("Rings of quads between two shapes, or around each hole.\n"
                              "Auto: the squarest quads. Used by Fill; Update keeps each mesh's own.")
        self.rings_row = ValueRow("Rings", self.rings, slider_max=16, field_w=40)
        self.rings_row.setToolTip(self.rings.toolTip())
        pl.addWidget(self.rings_row)
        self.support = DoubleSpin()
        self.support.setRange(0.0, 100000.0)
        self.support.setDecimals(2)
        self.support.setSingleStep(0.1)
        self.support.setSpecialValueText("Off")
        self.support.setValue(self.ctrl.fill_support)
        self.support.setToolTip("Holding loops: one more edge loop at this distance (%s) on each side of\n"
                                "the lines drawn inside a shape. Off: none." % unit)
        self.support.valueChanged.connect(self.ctrl.set_fill_support)
        self.support_row = ValueRow("Support", self.support, slider_max=2, field_w=46, scale=20.0)
        self.support_row.setToolTip(self.support.toolTip())
        pl.addWidget(self.support_row)
        self.quad_size = DoubleSpin()
        self.quad_size.setRange(0.0, 100000.0)
        self.quad_size.setDecimals(2)
        self.quad_size.setSingleStep(0.5)
        self.quad_size.setSpecialValueText("Auto")
        self.quad_size.setValue(self.ctrl.fill_size)
        self.quad_size.setToolTip("Wanted length of a quad's side (%s). Auto: about a tenth of the shape."
                                  % unit)
        self.quad_size.valueChanged.connect(self.ctrl.set_fill_size)
        self.size_row = ValueRow("Size", self.quad_size, slider_max=10, field_w=46, scale=10.0)
        self.size_row.setToolTip(self.quad_size.toolTip())
        pl.addWidget(self.size_row)
        self.respect = Check("Keep curve segments")
        self.respect.setChecked(True)
        self.respect.setToolTip("On: circles and curves keep exactly their points.\n"
                                "Off: the algorithm moves them for better matches.")
        pl.addWidget(_row("", self.respect))
        self.relax = Check("Relax")
        self.relax.setChecked(False)
        self.ctrl.set_fill_relax(False)    # v0.41.12 (Romain, 7 déc 16 h 46: « désactive le relax par défaut »)
        self.relax.setToolTip("On: after the Fill, the quads inside are spread out evenly\n"
                              "(same edges; the outline and the lines drawn inside stay put).")
        self.relax.toggled.connect(self.ctrl.set_fill_relax)
        pl.addWidget(_row("", self.relax))
        self.auto_update = Check("Auto update")
        self.auto_update.setChecked(self.ctrl.auto_update)
        self.auto_update.setToolTip("On: when a line is saved, the meshes made with it are rebuilt.\n"
                                    "Off: they wait, marked out of date, for Update.")
        self.auto_update.toggled.connect(self.ctrl.set_auto_update)
        pl.addWidget(_row("", self.auto_update))
        pl.addStretch(1)
        self.pages.addWidget(patch)
        bo.addStretch(1)

        # ---------------------------------------------------------- message strip
        strip = QtWidgets.QFrame()
        strip.setObjectName("msgStrip")
        ml = QtWidgets.QVBoxLayout(strip)
        ml.setContentsMargins(8, 4, 8, 5)
        self.message = _label("", "message")
        self.message.setWordWrap(True)
        ml.addWidget(self.message)
        frame.addWidget(strip)
        self.strip = strip

        self._setup_engine()
        self.ctrl.add_listener(self.refresh)
        self.ctrl.start_passive()
        self._watch_selection()
        self._read_states()
        self.refresh()

    # ------------------------------------------------------------ engine
    def _setup_engine(self):
        """What the simple palette leaves out is set once: no grid snapping,
        no side on the scan (kept from the view, never shown), Segments 6."""
        s = self.session.settings
        s.grid_snap = False
        s.curve_auto = False
        s.edit_after_draw = True     # v0.40.3: a drawing done -> edit mode, click a tool to draw again
        if self.session.pending is None:
            self.session.drawing = False
        self.ctrl.auto_side = True
        self.ctrl.side_free = True     # v0.40.9: no side (Auto, -X...) shown nor limiting
        s.own_plane = True             # v0.41.0: a Pen saved in its own plane (3D drawing)
        self.ctrl.scene.lifter.follow_scan = True   # v0.41.3: the line on the scan, like the Fill
        if self.session.pending is None:
            self.session.set_draw_segments(self._seg_default)
            self.session._seg_flash = 0.0
        # v0.41.6 (Romain, 7 déc 15 h 33): no sky-blue offset arrow for now; the
        # segmentation points only while Segments change; the Offset slider moves
        # the selection live
        s.offset_arrow = False
        s.seg_dots_on_change = True
        try:
            from . import dessin_vue
            dessin_vue.SHOW_DOTS = False
        except Exception:  # noqa: BLE001
            pass
        self.session.message = ""      # the hint line under the tools says what to do

    # ------------------------------------------------------------ actions
    def _support_ground(self):
        lf = self.ctrl.scene.lifter
        if lf.scan is not None:
            self.ctrl.clear_source()
        if getattr(lf, "air", None):
            self.ctrl.set_air_plane("+Y", 0.0)
        self.refresh()

    def _support_scan(self):
        lifter = self.ctrl.scene.lifter
        scans = self._sel.get("scans") or []
        current = (lifter.name or "").split("|")[-1] if lifter.scan is not None else None
        fresh = [n for n in scans if n.split("|")[-1] != current]
        if fresh or lifter.scan is None:
            self.ctrl.set_source()
        else:
            self.ctrl.set_plane_mode(False)
        self.refresh_selection()

    def _support_plane(self):
        lf = self.ctrl.scene.lifter
        if self.ctrl.plane_mode and lf.plane is not None:
            self.ctrl.start_plane_pick()     # already on it: pick another flat face
        else:
            self.ctrl.set_plane_mode(True)
        self.refresh()

    def _toggle_power(self, checked):
        if checked:
            self.ctrl.activate()
        else:
            self.ctrl.deactivate()
        self.refresh()

    def _pick(self, kind):
        """v0.40.3 (Romain, 7 déc 9 h 43): the lit tool clicked again = the
        drawing is done, edit mode (no tool lit); another one = a new drawing."""
        s = self.session
        s.settings.grid_snap = False
        s.settings.edit_after_draw = True
        if self.ctrl.active and s.tool == kind and s.drawing:
            s.draw_off()
            self.refresh()
            return
        if self.ctrl.active:
            s.draw_with(kind)
        else:
            self.ctrl.select_tool(kind)
            s.drawing = True
        if s.pending is None:
            s.set_draw_segments(self._seg_default)
        if kind == CURVE and self.ctrl.active:
            s.settings.curve_auto = False
            s.set_curve_mode("pen")
        if s.pending is None:
            s.message = ""             # the hint line under the tools says it
        self.refresh()

    def _offset_changed(self, v):
        # v0.41.6: a selection (a point, or the drawing in progress / in edit) is
        # offset live; nothing selected: the offset of the next drawings
        if self.session.set_selection_offset(float(v)):
            self.ctrl._on_change()
            return
        self.ctrl.set_offset(float(v))
        try:
            self.ctrl.scene.invalidate()
        except Exception:  # noqa: BLE001
            pass
        self.session._changed()

    def _segments_changed(self, n):
        self._seg_default = int(n)
        self.session.set_draw_segments(n)
        # v0.41.6: the segmentation points go away by themselves after the change
        try:
            from .qt import QtCore
            QtCore.QTimer.singleShot(int(self.session.SEG_FLASH * 1000) + 100, self._seg_flash_done)
        except Exception:  # noqa: BLE001
            pass

    def _seg_flash_done(self):
        try:
            self.ctrl._on_change()
        except Exception:  # noqa: BLE001
            pass

    def _mode_clicked(self, k):
        """PATCH turns drawing off; a drawing in progress is applied first (W).
        If it cannot be, the page stays on DRAW with the reason."""
        if k != 0 and self.ctrl.active:
            s = self.session
            if s.pending is not None or s.editing is not None:
                if not s.on_key(VALIDATE):
                    self.show_mode(0)
                    return
            self.ctrl.deactivate()
        self.show_mode(k)
        if k == 1:
            self._read_states()
            self.refresh()

    def show_mode(self, k):
        self._mode = k
        if self.pages.currentIndex() != k:
            self.pages.setCurrentIndex(k)
        b = self.mode_buttons[k]
        if not b.isChecked():
            b.setChecked(True)
        self.refresh()

    def _act(self, fn, *args):
        try:
            fn(*args)
        finally:
            self.refresh_selection()

    # ------------------------------------------------------------ Maya selection
    def _watch_selection(self):
        _kill_jobs()
        try:
            _JOBS[0] = cmds.scriptJob(event=["SelectionChanged", _on_selection_changed])
        except Exception:  # noqa: BLE001
            _JOBS[0] = None
        try:
            _JOBS[1] = cmds.scriptJob(event=["DragRelease", _on_drag_release])
        except Exception:  # noqa: BLE001
            _JOBS[1] = None

    def refresh_selection(self):
        self._sel = self.ctrl.selection_info()
        if self._edit_on_select():
            return
        self._read_states()
        self.refresh()

    def _edit_on_select(self):
        """One drawing selected alone, on DRAW, with the tool on or Maya's
        Select tool: it becomes the active line (its handles, its Segments)."""
        sel = self._sel
        if len(sel.get("drawings") or ()) != 1 or any(sel.get(k) for k in ("meshes", "containers", "curves",
                                                                            "scans")) \
                or sel.get("other") or self._mode != 0:
            return False
        try:
            ctx = cmds.currentCtx()
        except Exception:  # noqa: BLE001
            return False
        if not (self.ctrl.active or ctx == "selectSuperContext"):
            return False
        ses = self.session
        if ses.pending is not None and ses.editing is None:
            return False
        if ses.editing is not None:
            if ses.editing == sel["drawings"][0]:
                return False
            ses.on_key(VALIDATE)
            if ses.editing is not None:
                return False
        return bool(self.ctrl.edit_selected())

    def _read_states(self):
        self._states = self.ctrl.mesh_states()
        try:
            self._sel_meshes = self.ctrl.meshes_of_selection(self._sel)
        except Exception:  # noqa: BLE001
            self._sel_meshes = []

    def _busy(self):
        return self.ctrl.active or self.session.editing is not None

    # ------------------------------------------------------------ state
    def refresh(self):
        s = self.session
        p = s.pending
        sel = self._sel
        active = self.ctrl.active
        self.power.blockSignals(True)
        self.power.setChecked(active)
        self.power.setText("● On" if active else "Off")
        self.power.blockSignals(False)

        busy = self._busy()
        if busy and self._mode != 0:
            self._mode = 0
            self.pages.setCurrentIndex(0)
            self.mode_buttons[0].setChecked(True)
        if self._was_busy and not busy:
            self._read_states()
        self._was_busy = busy

        # Support
        lifter = self.ctrl.scene.lifter
        plane_on = self.ctrl.plane_mode
        scan_name = lifter.name.split("|")[-1] if lifter.active and lifter.name else ""
        if lifter.scan is None:
            src = "Ground Y = 0" + ("   ·   select a mesh, then Scan" if sel.get("scans") else "")
        elif self.ctrl.picking_plane:
            src = "Flat plane: click a flat face of the scan..."
        elif lifter.plane is not None:
            src = "Flat plane on %s (click Flat plane again: another face)" % scan_name
        else:
            src = "Scan: %s" % scan_name
        if self.source.text() != src:
            self.source.setText(src)
        which = self.sup_plane if plane_on else (self.sup_scan if lifter.scan is not None else self.sup_ground)
        if not which.isChecked():
            which.setChecked(True)
        self.sup_plane.setEnabled(lifter.scan is not None)
        off = float(lifter.offset)
        # v0.41.9: its own name (0.41.6 reused `sel`, the selection read for PATCH
        # below: the palette did not open)
        sel_off = self.session.selection_offset()
        if sel_off is not None:
            off = sel_off
        if abs(self.offset.value() - off) > 1e-9 and not self.offset.hasFocus() and not self.offset_row.slider.isSliderDown():
            self.offset.blockSignals(True)
            self.offset.setValue(off)
            self.offset.blockSignals(False)
            self.offset_row._from_spin(off)
        self.offset_row.setEnabled(lifter.scan is not None)

        # DRAW
        self.tool_group.setExclusive(False)
        for kind, b in self.tool_buttons.items():
            b.setChecked(active and s.tool == kind and s.drawing)
        self.tool_group.setExclusive(True)
        n = s.draw_segments() if (p is not None and p.kind in s.DRAW_KINDS) else self._seg_default
        if self.segments.value() != n:
            self.segments.blockSignals(True)
            self.segments.setValue(n)
            self.segments.blockSignals(False)
            self.seg_row._from_spin(n)
        line = p is not None and p.kind in s.DRAW_KINDS
        up = ("  Ground: the up arrow raises it." if s.heights_on()
              else "  Offset: moves the selected point, or the whole line." if s.offset_on() else "")
        if line and s.editing is not None:
            hint = ("Edit mode: drag a point, or click it for its arrows.%s\n"
                    "W applies. Pen, Circle or Rectangle: a new one." % up)
        elif line:
            hint = ("Active line: Segments changes it. W applies, Esc cancels."
                    if len(p.points) >= 2 else "Next point...  W applies, Esc cancels.")
        elif active and not s.drawing:
            hint = "Edit mode: click a line to edit it. Pen, Circle or Rectangle: draw a new one."
        elif active and s.tool in self.tool_buttons:
            hint = {CURVE: "Pen: click = corner, click-drag = smooth point. Shift + click the line: add a point.\n"
                           "Shift + drag a point: round it; its handle: drag = radius, Shift + drag = segments.\n"
                           "Click a point of another line: the new one starts there.",
                    CIRCLE: "Circle: click the start, drag the size.",
                    RECT: "Rectangle: click two opposite corners."}[s.tool]
        else:
            hint = "Pick a tool. Segments: set now, the next line starts with it."
        if self.draw_hint.text() != hint:
            self.draw_hint.setText(hint)

        # PATCH
        conts = sel.get("containers") or []
        mine = self._sel_meshes or []
        states = self._states
        n_stale = sum(1 for st in states.values() if st == "stale")
        word = {"ok": "up to date", "stale": "OUT OF DATE", "unknown": "linked to its lines",
                "orphan": "its lines are gone"}
        if mine:
            lines = ["%s: %s" % (m.split("|")[-1], word.get(states.get(m), "not linked")) for m in mine[:3]]
            if len(mine) > 3:
                lines.append("... %d more" % (len(mine) - 3))
            state_txt = "\n".join(lines)
        elif conts:
            state_txt = "%s: no mesh yet" % self.ctrl.scene.container_name(conts[0])
        elif sel.get("drawings"):
            k = len(sel["drawings"])
            state_txt = "%d line%s selected, no mesh yet" % (k, "s" * (k > 1))
        elif states:
            state_txt = "Scene: %d mesh%s, %s" % (len(states), "es" * (len(states) > 1),
                                                   ("%d out of date" % n_stale) if n_stale else "all up to date")
        else:
            state_txt = "Select lines (or nothing: every free line), then Fill"
        if self.mesh_state.text() != state_txt:
            self.mesh_state.setText(state_txt)
        self.fill_btn.setEnabled(p is None and len(conts) <= 1)
        linked = [m for m in mine if states.get(m) in ("ok", "stale", "unknown")]
        self.update_btn.setEnabled(p is None and (bool(linked) or (not mine and not conts
                                                                   and not sel.get("drawings")
                                                                   and n_stale > 0)))
        self.update_btn.setText("Update · %d" % n_stale if n_stale else "Update")
        _set_prop(self.update_btn, "stale", "true" if n_stale else "false")
        if self.auto_update.isChecked() != self.ctrl.auto_update:
            self.auto_update.blockSignals(True)
            self.auto_update.setChecked(self.ctrl.auto_update)
            self.auto_update.blockSignals(False)

        if self.message.text() != s.message:
            self.message.setText(s.message)
        self.strip.setVisible(bool(s.message))

    def dockCloseEventTriggered(self):
        _kill_jobs()
        _PALETTE[0] = None
        self.ctrl.remove_listener(self.refresh)
        self.ctrl.deactivate()
        self.ctrl.stop_passive()


def _on_selection_changed(*_):
    pal = _PALETTE[0]
    if pal is None:
        return
    try:
        pal.refresh_selection()
    except RuntimeError:
        _PALETTE[0] = None


def _on_drag_release(*_):
    try:
        cmds.evalDeferred("import %s as _wzr; _wzr._moves_after_drag()" % __name__)
    except Exception:  # noqa: BLE001
        pass


def _moves_after_drag():
    try:
        done = ctl.get().apply_moves(after_drag=True)
    except Exception:  # noqa: BLE001
        from .controller import log
        import traceback
        log(traceback.format_exc())
        return
    pal = _PALETTE[0]
    if done and pal is not None:
        try:
            pal.refresh_selection()
        except RuntimeError:
            _PALETTE[0] = None


def _kill_jobs():
    for i, job in enumerate(_JOBS):
        _JOBS[i] = None
        if job is None:
            continue
        try:
            if cmds.scriptJob(exists=job):
                cmds.scriptJob(kill=job, force=True)
        except Exception:  # noqa: BLE001
            pass


def release_at_exit():
    """Maya is quitting: the palette is deleted while Qt and Python are both
    there (same reason as palette.release_at_exit)."""
    _kill_jobs()
    pal = _PALETTE[0]
    _PALETTE[0] = None
    if pal is None:
        return False
    try:
        pal.ctrl.remove_listener(pal.refresh)
    except Exception:  # noqa: BLE001
        pass
    try:
        from .qt import qt_delete, shiboken
        if shiboken.isValid(pal):
            qt_delete(pal)
        return True
    except Exception:  # noqa: BLE001
        return False


def show():
    control = RetopoPalette.OBJECT_NAME + "WorkspaceControl"
    _kill_jobs()
    if cmds.workspaceControl(control, exists=True):
        cmds.workspaceControl(control, e=True, close=True)
        cmds.deleteUI(control, control=True)
    c = ctl.get()
    c.listeners = [f for f in c.listeners if not isinstance(getattr(f, "__self__", None), RetopoPalette)]
    try:
        c.scene.decorate()
    except Exception:  # noqa: BLE001
        pass
    pal = RetopoPalette()
    _PALETTE[0] = pal
    pal.show(dockable=True, floating=True, width=260, height=420)
    try:
        cmds.workspaceControl(control, e=True, label=TITLE)
    except Exception:  # noqa: BLE001
        pass
    icon = icones.app_icon("logo_retopo")
    for w in (pal, pal.window(), pal.parentWidget()):
        try:
            if w is not None:
                w.setWindowIcon(icon)
        except Exception:  # noqa: BLE001
            pass
    try:
        QtCore.QTimer.singleShot(0, lambda: pal.window().setWindowIcon(icon))
    except Exception:  # noqa: BLE001
        pass
    return pal
