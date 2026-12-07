"""Palette ancrable PLASMA · Force Lines (PySide6), compacte, façon Maya.

De haut en bas :
  barre de titre : logo, version, On / Off, menu (raccourcis, diagnostic)
  étapes (v0.21.0) : 1 DRAW LINES · 2 QUAD MESH · 3 BAKE, une page chacune
  bande « à faire » : la prochaine action, et le dernier résultat en orange
  DRAW LINES : Support (Ground / Scan / Flat plane), Tools (outils et options), Lines (Path, Container)
  QUAD MESH  : état des maillages (à jour / périmé), Fill, Update, Rings, Auto update
  BAKE       : Thickness, Straighten, Bake (un maillage Maya final, sans lien aux traits)
  barre du bas : Cancel / Apply pendant un dessin, Edit quand un dessin est sélectionné

Chaque contrôle est dessiné ici (case 12 px, curseur fin, champ sombre, liste à
chevron, boutons segmentés) : la palette ne dépend pas du thème de Maya.
"""
from maya import cmds
from maya.app.general.mayaMixin import MayaQWidgetDockableMixin

from .. import __version__ as VERSION
from ..core.surface import AXES
from ..core.session import (ARC, BEVEL, BEVEL_PATH, CANCEL, CIRCLE, CLASSIC, FILLET, FREEHAND, LABELS, RECT,
                            SEGMENT, TRACE, VALIDATE, CURVE, TUBE_PATH)
from ..core import classic as classic_core
from . import controller as ctl
from . import icones
from .qt import QtCore, QtGui, QtWidgets

STEPS = (0.5, 1.0, 2.0, 5.0)
_SEL_JOB = [None]   # scriptJob « sélection changée » de la palette ouverte
_DRAG_JOB = [None]  # scriptJob « DragRelease » : traits déplacés à l'outil Move (v0.21.1)
_PALETTE = [None]

# Colours (mockup v2): Maya greys, one accent per kind of line.
PANEL, STRIP, CTRL, FIELD = "#2b2b2b", "#232323", "#3a3a3a", "#1f1f1f"
LINE, LINE_SOFT, TEXT, LABEL, MUTED, DIM = "#555555", "#3d3d3d", "#e4e4e4", "#b4b4b4", "#a8a8a8", "#7a7a7a"
GREEN, VIOLET, SAND, ORANGE, DARK = "#ff5560", "#b79cff", "#e2c078", "#ffb27a", "#2a0d10"
BLUE = "#8fdcff"   # flat plane: same light blue as the plane drawn in the view
LABEL_W = 58        # label column, right aligned
ROW_H = 20

STYLE = """
QWidget#plasmaRoot, QWidget#plasmaBody { background: %(PANEL)s; }
QWidget { font-size: 11px; }
QLabel, QCheckBox, QToolButton, QPushButton, QAbstractSpinBox, QComboBox { color: %(TEXT)s; }
QScrollArea { background: %(PANEL)s; border: none; }
QFrame#titleBar { background: %(PANEL)s; border-bottom: 1px solid %(LINE_SOFT)s; }
QFrame#hintStrip { background: %(STRIP)s; border-bottom: 1px solid %(LINE_SOFT)s; }
QFrame#bottomBar { background: %(STRIP)s; border-top: 1px solid %(LINE_SOFT)s; }
QLabel[role="brand"] { font-weight: 700; letter-spacing: 1.5px; }
QLabel[role="muted"] { color: %(MUTED)s; }
QLabel[role="label"] { color: %(LABEL)s; }
QLabel[role="label"]:disabled { color: %(DIM)s; }
QLabel[role="todo"] { font-weight: 600; }
QLabel[role="message"] { color: %(ORANGE)s; }
QLabel[role="summary"] { color: %(MUTED)s; }
QToolButton[role="header"] { background: transparent; border: none; font-weight: 600; padding: 0; }
QToolButton[role="header"][current="true"] { color: %(GREEN)s; }

QToolButton[role="tool"] { background: #333333; border: 1px solid #4a4a4a; border-radius: 2px;
                           min-height: 24px; max-height: 24px; padding: 0; }
QToolButton[role="tool"]:hover { background: #3d3d3d; border-color: #7a7a7a; }
QToolButton[role="tool"]:checked { background: #3d2a2c; border-color: %(GREEN)s; }
QToolButton[role="tool"][kind="fillet"]:checked { border-color: %(SAND)s; }
QToolButton[role="menu"] { background: %(CTRL)s; border: 1px solid %(LINE)s; border-radius: 2px;
                           min-width: 18px; max-width: 18px; min-height: 16px; max-height: 16px; padding: 0; }
QToolButton[role="menu"]::menu-indicator { image: none; width: 0; }
QToolButton[role="menu"]:hover { border-color: #7a7a7a; }

QPushButton { background: %(CTRL)s; border: 1px solid %(LINE)s; border-radius: 2px;
              min-height: 20px; max-height: 20px; padding: 0 8px; }
QPushButton:hover { border-color: #7a7a7a; }
QPushButton:disabled { background: #2f2f2f; border-color: %(LINE_SOFT)s; color: #8c8c8c; }
QPushButton[next="true"], QPushButton[role="primary"] { background: %(GREEN)s; border: 1px solid %(GREEN)s;
                                                        color: %(DARK)s; font-weight: 700; }
QPushButton[next="true"]:hover, QPushButton[role="primary"]:hover { background: #ff8a92; }
QPushButton[role="primary"]:disabled { background: #3d2c2e; border-color: #3d2c2e; color: #7d6a6c; }
QPushButton[role="pill"] { min-height: 16px; max-height: 16px; padding: 0 7px; border-radius: 9px;
                           color: #c8c8c8; }
QPushButton[role="pill"]:checked { background: #3d2a2c; border-color: %(GREEN)s; color: %(GREEN)s; }

QPushButton[role="seg"] { min-height: 18px; max-height: 18px; padding: 0 4px; border-radius: 0; }
QPushButton[role="seg"][side="left"] { border-top-left-radius: 2px; border-bottom-left-radius: 2px; }
QPushButton[role="seg"][side="right"] { border-top-right-radius: 2px; border-bottom-right-radius: 2px; }
QPushButton[role="seg"][side="mid"], QPushButton[role="seg"][side="right"] { border-left: none; }
QPushButton[role="seg"]:checked { background: #3d2a2c; border: 1px solid %(GREEN)s; color: %(GREEN)s;
                                  font-weight: 700; }
QPushButton[role="seg"][tone="violet"]:checked { background: #2f2a3a; border-color: %(VIOLET)s;
                                                 color: %(VIOLET)s; }
QPushButton[role="seg"][tone="white"]:checked { background: #f0f2f4; border-color: #ffffff; color: #1b1f24; }
QPushButton[role="seg"][tone="blue"]:checked { background: #27445f; border: 1px solid %(BLUE)s; color: %(BLUE)s; }
QPushButton[role="seg"][next="true"] { background: %(CTRL)s; border: 1px solid %(GREEN)s; color: %(GREEN)s;
                                       font-weight: 700; }
QPushButton[role="seg"]:disabled { background: #2f2f2f; border-color: %(LINE_SOFT)s; color: #6e6e6e; }

QAbstractSpinBox { background: %(FIELD)s; border: 1px solid #4d4d4d; border-radius: 2px; padding: 0 3px;
                   min-height: 16px; max-height: 16px; selection-background-color: #3d2a2c;
                   selection-color: %(GREEN)s; }
QAbstractSpinBox:focus { border-color: %(GREEN)s; }
QAbstractSpinBox:disabled { color: %(DIM)s; border-color: %(LINE_SOFT)s; }
QComboBox { background: %(CTRL)s; border: 1px solid %(LINE)s; border-radius: 2px; padding: 0 14px 0 4px;
            min-height: 16px; max-height: 16px; }
QComboBox:hover { border-color: #7a7a7a; }
QComboBox:disabled { color: %(DIM)s; background: #2f2f2f; border-color: %(LINE_SOFT)s; }
QComboBox::drop-down { border: none; width: 14px; }
QComboBox::down-arrow { image: none; width: 0; height: 0; }
QComboBox QAbstractItemView { background: %(PANEL)s; border: 1px solid %(LINE)s; outline: 0;
                              selection-background-color: #3d2a2c; selection-color: %(GREEN)s; }
QSlider { min-height: 14px; max-height: 14px; background: transparent; }
QSlider::groove:horizontal { height: 3px; background: %(FIELD)s; border-radius: 1px; }
QSlider::sub-page:horizontal { background: %(GREEN)s; border-radius: 1px; }
QSlider::add-page:horizontal { background: %(FIELD)s; border-radius: 1px; }
QSlider::handle:horizontal { background: %(TEXT)s; width: 10px; height: 10px; margin: -4px 0;
                             border-radius: 5px; }
QSlider::handle:horizontal:hover { background: #ffffff; }
QSlider::sub-page:horizontal:disabled { background: #4a4a4a; }
QSlider::handle:horizontal:disabled { background: #5a5a5a; }
QScrollBar:vertical { background: %(PANEL)s; width: 8px; margin: 0; }
QScrollBar::handle:vertical { background: #4a4a4a; border-radius: 3px; min-height: 24px; margin: 1px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QFrame#stepBar { background: %(STRIP)s; border-bottom: 1px solid %(LINE_SOFT)s; }
QPushButton[role="step"] { background: transparent; border: none; border-bottom: 2px solid transparent;
                           border-radius: 0; min-height: 26px; max-height: 26px; padding: 0 2px;
                           color: %(MUTED)s; font-weight: 700; letter-spacing: 0.5px; }
QPushButton[role="step"]:hover { color: #ffffff; }
QPushButton[role="step"][next="true"] { background: transparent; color: %(TEXT)s;
                                        border: none; border-bottom: 2px solid #8a3a40; }
QPushButton[role="step"][stale="true"] { color: %(ORANGE)s; }
QPushButton[role="step"]:checked { background: %(PANEL)s; color: %(GREEN)s; border: none;
                                   border-bottom: 2px solid %(GREEN)s; }
QMenu { background: %(PANEL)s; border: 1px solid %(LINE)s; padding: 3px 0; font-size: 11px; }
QMenu::item { padding: 3px 16px; color: %(TEXT)s; }
QMenu::item:disabled { color: %(LABEL)s; }
QMenu::item:selected { background: #3d2a2c; color: %(GREEN)s; }
QMenu::separator { height: 1px; background: %(LINE_SOFT)s; margin: 3px 6px; }
""" % dict(PANEL=PANEL, STRIP=STRIP, CTRL=CTRL, FIELD=FIELD, LINE=LINE, LINE_SOFT=LINE_SOFT, TEXT=TEXT,
           LABEL=LABEL, MUTED=MUTED, DIM=DIM, GREEN=GREEN, VIOLET=VIOLET, SAND=SAND, ORANGE=ORANGE, DARK=DARK,
           BLUE=BLUE)

SHORTCUTS = (
    ("W  /  Enter", "apply (the tool stays on)"),
    ("Esc", "cancel"),
    ("Backspace", "previous step"),
    ("G", "guide line / border line"),
    ("Shift + middle drag", "segments"),
    ("Drag a point, a handle, the line", "edit"),
    ("Bevel point", "press a corner, drag"),
    ("Hold Ctrl", "no snapping"),
    ("Alt + mouse", "Maya camera"),
)


def _page_of(step, advised):
    """Page of the palette (0 DRAW LINES, 1 QUAD MESH, 2 BAKE) for a step of next_step."""
    if advised in ("path", "edit", "source"):
        return 0
    return {"1": 0, "2": 0, "3": 1, "4": 2}.get(step, 0)


def _label(text, role):
    lab = QtWidgets.QLabel(text)
    lab.setProperty("role", role)
    return lab


def _restyle(w):
    w.style().unpolish(w)
    w.style().polish(w)


def _set_prop(w, name, value):
    if w.property(name) != value:
        w.setProperty(name, value)
        _restyle(w)


class _NoWheelUnlessFocused:
    """The palette scrolls with the wheel: a field, a list or a slider only
    takes the wheel once clicked (focused), never while the mouse passes over."""

    def wheelEvent(self, event):  # noqa: N802 - Qt
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()


class Slider(_NoWheelUnlessFocused, QtWidgets.QSlider):
    def __init__(self):
        super().__init__(QtCore.Qt.Horizontal)
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.setCursor(QtCore.Qt.PointingHandCursor)


class Spin(_NoWheelUnlessFocused, QtWidgets.QSpinBox):
    def __init__(self):
        super().__init__()
        self.setButtonSymbols(QtWidgets.QAbstractSpinBox.NoButtons)
        self.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        self.setFocusPolicy(QtCore.Qt.StrongFocus)


class DoubleSpin(_NoWheelUnlessFocused, QtWidgets.QDoubleSpinBox):
    def __init__(self):
        super().__init__()
        self.setButtonSymbols(QtWidgets.QAbstractSpinBox.NoButtons)
        self.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        self.setFocusPolicy(QtCore.Qt.StrongFocus)


class Combo(_NoWheelUnlessFocused, QtWidgets.QComboBox):
    """Dropdown 18 px high, with its own small chevron."""

    def __init__(self):
        super().__init__()
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.setCursor(QtCore.Qt.PointingHandCursor)

    def paintEvent(self, event):  # noqa: N802 - Qt
        super().paintEvent(event)
        g = QtGui.QPainter(self)
        g.setRenderHint(QtGui.QPainter.Antialiasing)
        pen = QtGui.QPen(QtGui.QColor(LABEL if self.isEnabled() else DIM), 1.3)
        pen.setCapStyle(QtCore.Qt.RoundCap)
        g.setPen(pen)
        cx, cy = self.width() - 8.0, self.height() / 2.0
        g.drawPolyline(QtGui.QPolygonF([QtCore.QPointF(cx - 3, cy - 1.5), QtCore.QPointF(cx, cy + 1.5),
                                        QtCore.QPointF(cx + 3, cy - 1.5)]))
        g.end()


class Check(QtWidgets.QCheckBox):
    """12 px box, green with a dark tick when checked; the whole label clicks."""
    BOX = 12

    def __init__(self, text=""):
        super().__init__(text)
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
            fill = border = GREEN if en else "#5e4a4c"
        else:
            fill, border = FIELD, ("#7a7a7a" if hover else (LINE if en else LINE_SOFT))
        g.setPen(QtGui.QPen(QtGui.QColor(border), 1))
        g.setBrush(QtGui.QColor(fill))
        g.drawRoundedRect(box, 2, 2)
        if on:
            tick = QtGui.QPen(QtGui.QColor(DARK if en else "#2b2b2b"), 1.6)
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


CURVE_MODE_KEYS = ("points", "rounded", "arcs", "lazy")   # v0.39.2: Pen out of the palette
LAZY_PX_PER_PERCENT = 0.6                                 # Lazy intensity 100 % = a 60 px rope


def _segmented(items, group_parent):
    """Either/or buttons side by side, 20 px high. items: (text, tone, tooltip).
    Returns (widget, [buttons]); the buttons are exclusive."""
    w = QtWidgets.QWidget()
    lay = QtWidgets.QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(0)
    group = QtWidgets.QButtonGroup(group_parent)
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
    w._group = group   # kept alive with the widget
    return w, buttons


def _row(label, *items, stretch=False):
    """One 20 px row: grey label (58 px, right aligned), then the controls."""
    w = QtWidgets.QWidget()
    w.setFixedHeight(ROW_H)
    lay = QtWidgets.QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(6)
    lab = _label(label, "label")
    lab.setFixedWidth(LABEL_W)
    lab.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
    lay.addWidget(lab)
    for item in items:
        if isinstance(item, tuple):          # (widget, stretch factor)
            lay.addWidget(item[0], item[1])
        elif isinstance(item, int):
            lay.addSpacing(item)
        else:
            lay.addWidget(item)
    if stretch:
        lay.addStretch(1)
    w.label = lab
    return w


class ValueRow(QtWidgets.QWidget):
    """Label, typed field and slider for one value. The field takes any value in
    its range; the slider covers the usual range (slider_max) and follows the field."""

    def __init__(self, label, spin, slider_max, field_w=40, scale=1.0, slider_min=None):
        super().__init__()
        self.spin, self.scale = spin, float(scale)
        self.slider = Slider()
        lo = spin.minimum() if slider_min is None else slider_min
        self.slider.setRange(int(round(lo * self.scale)), int(round(slider_max * self.scale)))
        spin.setFixedWidth(field_w)
        self.setFixedHeight(ROW_H)
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.label = _label(label, "label")
        self.label.setFixedWidth(LABEL_W)
        self.label.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        lay.addWidget(self.label)
        lay.addWidget(spin)
        lay.addWidget(self.slider, 1)
        spin.valueChanged.connect(self._from_spin)
        self.slider.valueChanged.connect(self._from_slider)
        self._from_spin(spin.value())
        if spin.toolTip():
            self.setToolTip(spin.toolTip())

    def setToolTip(self, text):
        """The row's tooltip goes on its label and its slider too."""
        super().setToolTip(text)
        self.label.setToolTip(text)
        self.slider.setToolTip(text)

    def _from_spin(self, v):
        self.slider.blockSignals(True)
        self.slider.setValue(int(round(float(v) * self.scale)))
        self.slider.blockSignals(False)

    def _from_slider(self, v):
        value = v / self.scale
        if isinstance(self.spin, QtWidgets.QSpinBox):
            value = int(round(value))
        if self.spin.value() != value:
            self.spin.setValue(value)


class Section(QtWidgets.QWidget):
    """A block of the palette: title (click: fold / unfold) and a grey summary
    on the same line, then its rows."""

    def __init__(self, title, open_=True):
        super().__init__()
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(3)
        head = QtWidgets.QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(6)
        self.header = QtWidgets.QToolButton()
        self.header.setProperty("role", "header")
        self.header.setText(title)
        self.header.setCheckable(True)
        self.header.setChecked(open_)
        self.header.setCursor(QtCore.Qt.PointingHandCursor)
        self.header.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        self.header.setIconSize(QtCore.QSize(7, 7))
        self.header.setArrowType(QtCore.Qt.DownArrow if open_ else QtCore.Qt.RightArrow)
        self.header.toggled.connect(self._toggle)
        self.header.setToolTip("Click: fold or unfold")
        head.addWidget(self.header)
        self.summary = _label("", "summary")
        # Never widens the palette: cut when space runs out.
        self.summary.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        head.addWidget(self.summary, 1)
        lay.addLayout(head)
        self.body = QtWidgets.QWidget()
        self.content = QtWidgets.QVBoxLayout(self.body)
        self.content.setContentsMargins(0, 0, 0, 0)
        self.content.setSpacing(3)
        lay.addWidget(self.body)
        self.body.setVisible(open_)

    def _toggle(self, on):
        self.body.setVisible(on)
        self.header.setArrowType(QtCore.Qt.DownArrow if on else QtCore.Qt.RightArrow)

    def set_open(self, on):
        if self.header.isChecked() != on:
            self.header.setChecked(on)

    def set_current(self, on):
        _set_prop(self.header, "current", "true" if on else "false")

    def set_summary(self, text):
        if self.summary.text() != text:
            self.summary.setText(text)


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
        unit = cmds.currentUnit(q=True, linear=True)

        root = QtWidgets.QWidget()
        root.setObjectName("plasmaRoot")
        root.setStyleSheet(STYLE)
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(root)
        frame = QtWidgets.QVBoxLayout(root)
        frame.setContentsMargins(0, 0, 0, 0)
        frame.setSpacing(0)

        # ---------------------------------------------------------- barre de titre
        bar = QtWidgets.QFrame()
        bar.setObjectName("titleBar")
        bar.setFixedHeight(26)
        bl = QtWidgets.QHBoxLayout(bar)
        bl.setContentsMargins(8, 0, 6, 0)
        bl.setSpacing(6)
        logo = QtWidgets.QLabel()
        logo.setPixmap(icones.app_icon().pixmap(14, 14))
        bl.addWidget(logo)
        bl.addWidget(_label("PLASMA", "brand"))
        self.version = _label("v%s" % VERSION, "muted")
        bl.addWidget(self.version)
        bl.addStretch(1)
        self.power = QtWidgets.QPushButton("Off")
        self.power.setProperty("role", "pill")
        self.power.setCheckable(True)
        self.power.setCursor(QtCore.Qt.PointingHandCursor)
        self.power.setToolTip("Turns the tool on or off in the 3D views.\n"
                              "Picking a drawing tool turns it on; another Maya tool (Q, E, R...) turns it off.")
        self.power.clicked.connect(self._toggle_power)
        bl.addWidget(self.power)
        self.menu_btn = QtWidgets.QToolButton()
        self.menu_btn.setProperty("role", "menu")
        self.menu_btn.setText("...")
        self.menu_btn.setToolTip("Shortcuts, diagnostic")
        self.menu_btn.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        menu = QtWidgets.QMenu(self.menu_btn)
        menu.setStyleSheet(STYLE)
        menu.addSection("Shortcuts")
        for keys, what in SHORTCUTS:
            a = menu.addAction("%s     %s" % (keys, what))
            a.setEnabled(False)
        menu.addSeparator()
        self.diag_action = menu.addAction("Diagnostic (report copied to the clipboard)")
        self.diag_action.triggered.connect(self._diagnostic)
        self.menu_btn.setMenu(menu)
        bl.addWidget(self.menu_btn)
        frame.addWidget(bar)

        # ---------------------------------------------------------- les 3 étapes (v0.21.0)
        # Romain: « revoir toute l'UI, que les étapes soient mieux séparées et
        # distinctes entre DRAW LINES, QUAD MESH (and Update It), BAKE ».
        stepbar = QtWidgets.QFrame()
        stepbar.setObjectName("stepBar")
        sb = QtWidgets.QHBoxLayout(stepbar)
        sb.setContentsMargins(0, 0, 0, 0)
        sb.setSpacing(0)
        self.step_group = QtWidgets.QButtonGroup(self)
        self.step_group.setExclusive(True)
        self.step_buttons = []
        for i, (num, title, tip) in enumerate((
                ("1", "DRAW LINES", "Step 1: support (ground, scan, plane), drawing tools, lines,\n"
                                    "paths and Path Containers"),
                ("2", "QUAD MESH", "Step 2: Fill the lines with quads, and Update the meshes\n"
                                   "when a line changes"),
                ("3", "BAKE", "Step 3: Thickness, Straighten, then Bake: one final Maya mesh,\n"
                              "no longer linked to the lines"))):
            b = QtWidgets.QPushButton("%s  %s" % (num, title))
            b.setProperty("role", "step")
            b.setCheckable(True)
            b.setCursor(QtCore.Qt.PointingHandCursor)
            b.setToolTip(tip)
            b.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            b.setMinimumWidth(10)
            b.clicked.connect(lambda _=False, k=i: self._step_clicked(k))
            self.step_group.addButton(b, i)
            self.step_buttons.append(b)
            sb.addWidget(b, (11, 12, 7)[i])   # by the length of their titles: none is cut at 270 px
        self.step_buttons[0].setChecked(True)
        frame.addWidget(stepbar)

        # ---------------------------------------------------------- bande « à faire »
        strip = QtWidgets.QFrame()
        strip.setObjectName("hintStrip")
        sl = QtWidgets.QVBoxLayout(strip)
        sl.setContentsMargins(8, 4, 8, 4)
        sl.setSpacing(1)
        self.hint = _label("", "todo")
        self.hint.setWordWrap(True)
        sl.addWidget(self.hint)
        self.message = _label("", "message")
        self.message.setWordWrap(True)
        sl.addWidget(self.message)
        strip.setToolTip("The next possible action, from the tool and the selection.\n"
                         "In orange: the last result, or why an action was refused.")
        frame.addWidget(strip)

        # ---------------------------------------------------------- corps : une page par étape
        self.pages = QtWidgets.QStackedWidget()
        frame.addWidget(self.pages, 1)
        page_layouts = []
        for _ in range(3):
            body = QtWidgets.QWidget()
            body.setObjectName("plasmaBody")
            scroll = QtWidgets.QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
            scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
            scroll.setWidget(body)
            self.pages.addWidget(scroll)
            pl = QtWidgets.QVBoxLayout(body)
            pl.setContentsMargins(8, 8, 8, 8)
            pl.setSpacing(8)
            page_layouts.append(pl)
        self._step = 0
        self._advised_page = None
        self._states = {}
        self._sel_meshes = []
        self._was_busy = False
        lay = page_layouts[0]

        # ---------------------------------------------------------- Support
        self.sec_support = Section("Support")
        c = self.sec_support.content
        sup, (self.sup_ground, self.sup_scan, self.sup_plane) = _segmented((
            ("Ground", "green", "Draw on the ground plane Y = 0 (drops the scan)"),
            ("Scan", "green", "Lines follow the relief of the scan.\n"
                              "Select the scan mesh first: it is never modified.\n"
                              "With another mesh selected: it becomes the scan."),
            ("Flat plane", "blue", "Lines lie on a flat plane fitted on a flat face of the scan\n"
                                    "(blue plane with a grid in the view). The first time: click a flat face.\n"
                                    "The plane is kept: Scan then Flat plane brings it back."),
        ), self)
        self.sup_ground.clicked.connect(self._support_ground)
        self.sup_scan.clicked.connect(self._support_scan)
        self.sup_plane.clicked.connect(self._support_plane)
        # Names kept from earlier versions (tests, scripts).
        self.source_clear, self.source_btn, self.plane_btn = self.sup_ground, self.sup_scan, self.sup_plane
        c.addWidget(sup)
        self.source = _label("", "muted")
        self.source.setWordWrap(True)
        self.plane_label = self.source
        c.addWidget(self.source)
        # v0.38.0 (Romain, 21 h 47: « Enlève import scan test : à la place mets un
        # slot où on doit pick le mesh input »).
        slot = QtWidgets.QHBoxLayout()
        slot.setContentsMargins(0, 0, 0, 0)
        slot.setSpacing(4)
        self.input_mesh = QtWidgets.QLineEdit()
        self.input_mesh.setReadOnly(True)
        self.input_mesh.setPlaceholderText("no input mesh")
        self.input_mesh.setToolTip("The input mesh (scan) the lines are drawn on. It is never modified.")
        self.input_pick = QtWidgets.QPushButton("Pick")
        self.input_pick.setToolTip("Takes the mesh selected in the view or the Outliner as the input mesh.")
        self.input_pick.clicked.connect(self._pick_input)
        slot.addWidget(_label("Input mesh", "muted"))
        slot.addWidget(self.input_mesh, 1)
        slot.addWidget(self.input_pick)
        c.addLayout(slot)
        # v0.36.0 (Romain, 6 déc 2026 : crédit API de l'abonnement Max, carte « Bouton Assist »).
        assist_row = QtWidgets.QHBoxLayout()
        assist_row.setContentsMargins(0, 0, 0, 0)
        assist_row.setSpacing(4)
        self.assist_words = QtWidgets.QLineEdit()
        self.assist_words.setPlaceholderText("Ask Claude (optional)")
        self.assist_words.setToolTip("What Assist should look at, in your words (optional),\n"
                                     "for example: the handle, the rounded edges of the front face.")
        self.assist_words.returnPressed.connect(self._assist)
        self.assist_btn = QtWidgets.QPushButton("Assist")
        self.assist_btn.setToolTip("Claude looks at the active 3D view and the scan, and proposes\n"
                                   "Tube Paths, Bevel Paths and lines (purple).\n"
                                   "W keeps them, Esc drops them. One request = API credit\n"
                                   "(key: ANTHROPIC_API_KEY, see LISEZMOI).")
        self.assist_btn.clicked.connect(self._assist)
        assist_row.addWidget(self.assist_words, 1)
        assist_row.addWidget(self.assist_btn)
        c.addLayout(assist_row)
        # v0.23.0: planes in the air, without a scan (Romain, 6 déc : « Traits dans l'air, sans scan »).
        self._air_sync = False
        self.air_axis = Combo()
        for key, word, letter in self.ctrl.AIR_AXES:
            self.air_axis.addItem("%s (%s)" % (word, letter), key)
        self.air_axis.setToolTip("Plane the lines are drawn on, without a scan:\n"
                                 "Top (Y, the ground at 0), Front (Z) or Side (X).\n"
                                 "Lines on several planes (an outline and profiles), then Fill:\n"
                                 "a 3D surface goes through all of them.")
        self.air_at = DoubleSpin()
        self.air_at.setRange(-100000.0, 100000.0)
        self.air_at.setDecimals(3)
        self.air_at.setSingleStep(0.1)
        self.air_at.setFixedWidth(58)
        self.air_at.setToolTip("Position of the plane along its axis (%s): Y for Top, Z for Front, X for Side"
                               % unit)
        self.air_mid = QtWidgets.QPushButton("Mid")
        self.air_mid.setToolTip("Puts the plane through the middle of the selected lines\n"
                                "(of every line when none is selected)")
        self.air_axis.currentIndexChanged.connect(self._air_changed)
        self.air_at.valueChanged.connect(self._air_changed)
        self.air_mid.clicked.connect(self._air_middle)
        self.air_row = _row("Plane", (self.air_axis, 1), self.air_at, self.air_mid)
        c.addWidget(self.air_row)
        self.projection = Combo()
        for key in ("+Y", "+Z", "-Z", "+X", "-X", "-Y"):
            self.projection.addItem(AXES[key][2], key)
        self.projection.setToolTip("Side of the scan you draw on: a line is laid on the scan along this axis.\n"
                                   "With Auto on, each new drawing takes the side of the surface under the\n"
                                   "cursor (the front face: Front, the top: Top...).")
        self.projection.currentIndexChanged.connect(self._projection_changed)
        self.auto_side = Check("Auto")
        self.auto_side.setChecked(self.ctrl.auto_side)
        self.auto_side.setToolTip("On: a new drawing on the scan takes the side of the surface under the cursor,\n"
                                  "so it lands where you draw it, from any view, like on the ground.\n"
                                  "Off: always the side chosen in the list.")
        self.auto_side.toggled.connect(self.ctrl.set_auto_side)
        self.side_row = _row("Side", (self.projection, 1), self.auto_side)
        c.addWidget(self.side_row)
        self.offset = DoubleSpin()
        self.offset.setRange(0.0, 100.0)
        self.offset.setDecimals(3)
        self.offset.setSingleStep(0.05)
        self.offset.setValue(self.ctrl.scene.lifter.offset)
        self.offset.setToolTip("Distance between the scan and the lines / quads, along its normal (%s).\n"
                               "Applies to the next validations and the next fill." % unit)
        self.offset.valueChanged.connect(self.ctrl.set_offset)
        self.offset_row = ValueRow("Offset", self.offset, slider_max=1.0, field_w=46, scale=100)
        self.offset_row.setToolTip(self.offset.toolTip())
        c.addWidget(self.offset_row)
        self.plane_zone = DoubleSpin()
        self.plane_zone.setRange(0.0, 1000.0)
        self.plane_zone.setDecimals(2)
        self.plane_zone.setSingleStep(0.1)
        self.plane_zone.setSpecialValueText("Auto")
        self.plane_zone.setToolTip("Radius measured around the click to fit the plane (%s).\n"
                                   "Auto: 4 %% of the scan size. Stay on the flat face." % unit)
        self.plane_zone.valueChanged.connect(lambda v: setattr(self.ctrl, "plane_zone", float(v)))
        self.plane_zone.setFixedWidth(46)
        self.replane = QtWidgets.QPushButton("Re-pick")
        self.replane.setToolTip("Pick another flat plane: the next click on a flat face of the scan\n"
                                "fits a new plane there (bumps and noise ignored). Esc cancels.")
        self.replane.clicked.connect(self.ctrl.start_plane_pick)
        self.plane_row = _row("Pick radius", self.plane_zone, stretch=True)
        self.plane_row.layout().addWidget(self.replane)
        c.addWidget(self.plane_row)
        self.plane_grid = Check("Grid")
        self.plane_grid.setChecked(self.ctrl.plane_cells_on)
        self.plane_grid.setToolTip("Shows the grid of the flat plane in the view (display only: drawing\n"
                                   "does not snap to it; Snap > Grid does).")
        self.plane_grid.toggled.connect(lambda on: self.ctrl.set_plane_grid(on=on))
        self.plane_cells = Spin()
        self.plane_cells.setRange(1, 40)
        self.plane_cells.setValue(self.ctrl.plane_cells)
        self.plane_cells.setFixedWidth(34)
        self.plane_cells.setToolTip("Cells of the flat plane's grid along each side")
        self.plane_cells.valueChanged.connect(lambda n: self.ctrl.set_plane_grid(cells=n))
        self.plane_grid_row = _row("Plane", self.plane_grid, 6, _label("Cells", "label"), self.plane_cells,
                                   stretch=True)
        c.addWidget(self.plane_grid_row)
        lay.addWidget(self.sec_support)

        # ---------------------------------------------------------- Draw
        self.sec_draw = Section("Tools")
        c = self.sec_draw.content
        tools = QtWidgets.QHBoxLayout()
        tools.setSpacing(2)
        self.tool_group = QtWidgets.QButtonGroup(self)
        self.tool_buttons = {}
        tips = {
            CLASSIC: "Classic (like SplitIt V2): a click puts a point exactly under the cursor,\n"
                     "the curve goes through the points and stays on the scan. No detection.\n"
                     "Drag a point: move it  ·  Ctrl+click: insert  ·  Shift+click: sharp corner\n"
                     "Click the first point or Enter: close  ·  Delete: remove a point\n"
                     "Ctrl+Z: undo point by point  ·  W: validate",
            FREEHAND: "Freehand: draw like a pencil. The stroke stays as drawn, a point every few pixels\n"
                      "(Auto Path on: it becomes a clean curve with few points).\n"
                      "Drag a point: move it  ·  Ctrl+click a point: remove it\n"
                      "Shift + drag from a point (or anywhere: the nearer end): continue the stroke",
            CURVE: "Draw Curve: click the points, the line goes through them in a smooth curve.\n"
                   "Click-drag: pull the handles of the point (shape of the curve)  ·  Shift+click: straight\n"
                   "Sand handles: correct the curve  ·  Ctrl+click a point: remove it, a handle: automatic again\n"
                   "Click the first point: close  ·  Shift + middle drag: segments per curve  ·  W: validate",
            TRACE: "Polyline: one click per point. Click the first point to close",
            RECT: "Rectangle: two opposite corners. Sand handle of the corner: rounding (bevel)",
            CIRCLE: "Circle: from its center (center, then radius) or from its edge\n"
                    "(a point of the edge, then the opposite one). With a scan and Fit on:\n"
                    "one click on a round shape. Shift + middle drag: segments",
            ARC: "Arc: with a scan, one click on a curved side fits it (Fit on).\n"
                 "By hand: start, end, then a point it goes through.\n"
                 "The three points stay movable. Shift + middle drag: segments",
            BEVEL: "Bevel: a rounded corner. With a scan, click its two flat sides (Fit on).\n"
                   "By hand: start, corner, end; the sand handle sets the radius.\n"
                   "Shift + middle drag: segments (1 = chamfer)",
            FILLET: "Bevel point (vertex fillet, like in 3ds Max): press on a corner of a polyline,\n"
                    "path, bevel or rectangle already validated, and drag for the radius.\n"
                    "Each corner gets its own radius. Releasing saves; the linked mesh is rebuilt.\n"
                    "Dragging the same corner again changes its radius (back onto the corner: sharp).",
            BEVEL_PATH: "Bevel Path (scan): click a rounding of the scan. Its two edges, where the\n"
                        "curvature starts and ends, are read all along it, round the corners, then made\n"
                        "clean: straight runs (red) and turns (yellow), not the waves of the scan.\n"
                        "Its few force points (corners) edit it: middle drag one, Bevel point for a\n"
                        "corner's radius. Drag along the rounding: only that stretch.\n"
                        "QUAD MESH > Fill with the Bevel Path selected: the quads of the rounding\n"
                        "(Rounding of the BAKE page: segments for 90 degrees).",
            TUBE_PATH: "Tube Path (scan): click a tube of the scan (handle, hose, bar). It is followed\n"
                       "both ways, one cut across at each step, until it stops being a tube (it meets the\n"
                       "body, widens, or is no longer round). Drag along it: only that stretch.\n"
                       "Edit: drag its start / end cuts along the tube, the sand handle for its radius.\n"
                       "QUAD MESH > Fill with the Tube Path selected: a tube of quads\n"
                       "(around: 4 x the Rounding of the BAKE page).",
        }
        for kind in (CLASSIC, FREEHAND, TRACE, CURVE, RECT, CIRCLE, ARC, BEVEL, FILLET, BEVEL_PATH, TUBE_PATH):
            b = QtWidgets.QToolButton()
            b.setProperty("role", "tool")
            b.setProperty("kind", kind)
            b.setIcon(icones.tool_icon(kind, on=SAND if kind == FILLET else GREEN))
            b.setIconSize(QtCore.QSize(20, 15))
            b.setToolButtonStyle(QtCore.Qt.ToolButtonIconOnly)
            b.setAccessibleName(LABELS[kind])
            b.setCheckable(True)
            b.setCursor(QtCore.Qt.PointingHandCursor)
            b.setToolTip(tips[kind])
            b.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            b.setMinimumWidth(20)   # v0.32.0: 11 tools in the row (the palette stays 270 px)
            b.clicked.connect(lambda _=False, k=kind: self._pick(k))
            self.tool_group.addButton(b)
            self.tool_buttons[kind] = b
            tools.addWidget(b, 1)
        c.addLayout(tools)
        line, (self.border, self.guide) = _segmented((
            ("Border", "green", "Border line (green): outline of an area to fill"),
            ("Guide  G", "violet", "Guide line (purple): not an edge, it steers the fill.\n"
                                   "Closed around the inner shape: an edge loop.\n"
                                   "Open, from the outline to the inner shape: a row of edges."),
        ), self)
        self.guide.toggled.connect(self.session.set_guide)
        self.border.clicked.connect(lambda: self.session.set_guide(False))
        c.addWidget(_row("Line", (line, 1)))
        frm, (self.circle_center, self.circle_edge, self.circle_corner) = _segmented((
            ("Center", "green", "Circle from its center: click the center, then the radius (or click-drag)"),
            ("Edge", "green", "Circle from its edge: click a point of the edge, then the opposite one\n"
                              "(the diameter), or click-drag across"),
            ("Start", "green", "Circle from its start point, like the rectangle: click a corner of its square,\n"
                               "then the opposite corner (or click-drag)"),
        ), self)
        self.circle_center.clicked.connect(lambda: self.session.set_circle_from("center"))
        self.circle_edge.clicked.connect(lambda: self.session.set_circle_from("edge"))
        self.circle_corner.clicked.connect(lambda: self.session.set_circle_from("corner"))
        self.from_row = _row("From", (frm, 1))
        c.addWidget(self.from_row)
        # v0.39.0 (Romain, 7 déc 5 h 31): four more ways to draw a Draw Curve
        cm, self.curve_modes = _segmented((
            ("Points", "green", "Draw Curve through each click (click-drag: pull its handles)"),
            ("Round", "green", "Rounded Polyline: click the corners like a Polyline, each corner is rounded.\n"
                               "Handle on the curve: move the corner. Sand handle (the corner): its radius,\n"
                               "Shift: every corner. Middle drag in the view: every corner"),
            ("Arcs", "green", "Tangent Arcs, like in CAD: each click adds an arc tangent to the piece before.\n"
                              "Shift + click: a straight piece, tangent. Click-drag the 1st point: its direction"),
            ("Lazy", "green", "Lazy Stroke: drag, the pen follows the mouse on a 20 px rope, the shakes stay\n"
                              "on the rope; at the release, a clean curve with few points"),
        ), self)
        for b, m in zip(self.curve_modes, CURVE_MODE_KEYS):
            b.clicked.connect(lambda _=False, m=m: self.session.set_curve_mode(m))
        self.curve_mode_row = _row("Mode", (cm, 1))
        c.addWidget(self.curve_mode_row)
        # v0.39.2 (Romain, 6 h 03: « Lazy bien : ajouter un slider d'intensité »)
        self.lazy_spin = Spin()
        self.lazy_spin.setRange(0, 100)
        self.lazy_spin.setSuffix(" %")
        self.lazy_spin.setValue(int(round(self.session.settings.lazy_rope_px / LAZY_PX_PER_PERCENT)))
        self.lazy_spin.setToolTip("Lazy Stroke intensity: the length of the rope between the mouse and the pen\n"
                                  "(100 %% = %d px). More: steadier, smoother curve; 0: the pen is the mouse"
                                  % int(100 * LAZY_PX_PER_PERCENT))
        self.lazy_spin.valueChanged.connect(
            lambda v: self.session.set_lazy_rope(v * LAZY_PX_PER_PERCENT))
        self.lazy_row = ValueRow("Intensity", self.lazy_spin, slider_max=100, field_w=46)
        c.addWidget(self.lazy_row)
        self.auto_path = Check("Auto Path")
        self.auto_path.setToolTip("Freehand, Auto Path: the stroke is guessed as a clean curve with few points.\n"
                                  "Off: the stroke stays as drawn, a point every few pixels, each one movable.\n"
                                  "Draw Curve, Auto Path: drag a stroke, it becomes a Draw Curve with few points\n"
                                  "(a click still places a point).")
        self.auto_path.setChecked(self.session.settings.freehand_auto)
        self.auto_path.toggled.connect(self._auto_path_toggled)
        self.stroke_row = _row("Stroke", self.auto_path, stretch=True)
        c.addWidget(self.stroke_row)
        cmode, (self.classic_curve, self.classic_linear) = _segmented((
            ("Curve", "green", "Classic: a smooth curve through the points (Catmull-Rom, like SplitIt's Curve).\n"
                               "Shift+click on a point makes it a sharp corner."),
            ("Linear", "green", "Classic: straight lines between the points, laid on the scan"),
        ), self)
        self.classic_curve.clicked.connect(lambda: self.session.set_classic_mode(classic_core.SMOOTH))
        self.classic_linear.clicked.connect(lambda: self.session.set_classic_mode(classic_core.LINEAR))
        self.classic_row = _row("Mode", (cmode, 1))
        c.addWidget(self.classic_row)
        self.fit = Check("Fit Circle, Arc, Bevel on the scan")
        self.fit.setToolTip("On, with a scan: one click takes the shape from the scan, like plasma_retopo.\n"
                            "Circle: click the flat top or the side of a round shape (boss, hole).\n"
                            "Arc: click a curved side (rounded corner, partial cylinder).\n"
                            "Bevel: click the two flat sides of a rounded corner.\n"
                            "The result stays editable (handles, Shift + middle drag) until W.\n"
                            "Off, or without a scan: these shapes are drawn by hand.")
        self.fit.toggled.connect(self._fit_changed)
        self.fit_row = _row("Scan", self.fit, stretch=True)
        c.addWidget(self.fit_row)
        # plasma_retopo's own parameters: region angle, fit tolerance, phase.
        # Changing one rebuilds the current fit, like the script's preview.
        st = self.session.settings
        self.fit_angle = DoubleSpin()
        self.fit_angle.setRange(1.0, 80.0)
        self.fit_angle.setDecimals(0)
        self.fit_angle.setSingleStep(1.0)
        self.fit_angle.setSuffix("\u00b0")
        self.fit_angle.setValue(st.fit_angle)
        self.fit_angle.setToolTip("Region angle (plasma_retopo, 18\u00b0): a face joins the region when its normal\n"
                                  "turns less than this from its neighbour (round side) or from the clicked\n"
                                  "face (flat top, bevel side). Noisy scan: raise it. The region is drawn in sand.")
        self.fit_angle_row = ValueRow("Angle", self.fit_angle, slider_max=80.0, field_w=40)
        self.fit_angle_row.setToolTip(self.fit_angle.toolTip())
        c.addWidget(self.fit_angle_row)
        self.fit_tol = DoubleSpin()
        self.fit_tol.setRange(0.0, 10.0)
        self.fit_tol.setDecimals(3)
        self.fit_tol.setSingleStep(0.01)
        self.fit_tol.setSpecialValueText("Auto")
        self.fit_tol.setValue(st.fit_tolerance)
        self.fit_tol.setToolTip("Fit tolerance (%s), like plasma_retopo: how far a point of the scan may be from\n"
                                "the fitted plane, circle or cylinder and still count. Auto (0): from the\n"
                                "size of the scan and of the region." % unit)
        self.fit_tol_row = ValueRow("Tolerance", self.fit_tol, slider_max=0.5, field_w=46, scale=200)
        self.fit_tol_row.setToolTip(self.fit_tol.toolTip())
        c.addWidget(self.fit_tol_row)
        self.fit_phase = DoubleSpin()
        self.fit_phase.setRange(-180.0, 180.0)
        self.fit_phase.setDecimals(1)
        self.fit_phase.setSingleStep(5.0)
        self.fit_phase.setSuffix("\u00b0")
        self.fit_phase.setValue(st.fit_phase)
        self.fit_phase.setToolTip("Angular phase (plasma_retopo): turns the fitted circle (its rim handle, where\n"
                                  "its segments start) or the fitted arc.")
        self.fit_phase_row = ValueRow("Phase", self.fit_phase, slider_max=180.0, field_w=40)
        self.fit_phase_row.setToolTip(self.fit_phase.toolTip())
        c.addWidget(self.fit_phase_row)
        self._fit_waiting = {}
        self._fit_timer = QtCore.QTimer(self)
        self._fit_timer.setSingleShot(True)
        self._fit_timer.setInterval(240)          # plasma_retopo's preview delay
        self._fit_timer.timeout.connect(self._fit_apply)
        self.fit_angle.valueChanged.connect(lambda v: self._fit_later("angle", v))
        self.fit_tol.valueChanged.connect(lambda v: self._fit_later("tolerance", v))
        self.fit_phase.valueChanged.connect(lambda v: self.session.set_fit_option("phase", v))
        self.segments = Spin()
        self.segments.setRange(1, max(self.session.settings.circle_max, 4 * self.session.settings.curve_max))
        self.segments.valueChanged.connect(self.session.set_segments)
        self.seg_row = ValueRow("Segments", self.segments, slider_max=self.session.settings.circle_max,
                                field_w=34)
        c.addWidget(self.seg_row)
        self.grid = Check("Grid")
        self.grid.setToolTip("Snap to grid: each point you place jumps to the nearest node of a grid\n"
                             "of the step on the right (hold Ctrl: no snapping)")
        self.grid.toggled.connect(self._grid_changed)
        self.step = Combo()
        self.step.setToolTip("Snapping grid step, in scene units")
        for v in STEPS:
            self.step.addItem("%g %s" % (v, unit), v)
        self.step.currentIndexChanged.connect(self._grid_changed)
        self.points = Check("Lines")
        self.points.setToolTip("Snap to lines: a point placed near an end or a corner of a line\n"
                               "already validated lands exactly on it, so the lines connect\n"
                               "(hold Ctrl: no snapping)")
        self.points.toggled.connect(self._points_changed)
        self.snap_row = _row("Snap to", self.grid, self.step, 4, self.points, stretch=True)
        c.addWidget(self.snap_row)
        lay.addWidget(self.sec_draw)

        # ---------------------------------------------------------- Lines (page 1)
        self.sec_lines = Section("Lines")
        c = self.sec_lines.content
        acts = QtWidgets.QHBoxLayout()
        acts.setSpacing(2)
        self.path_btn = QtWidgets.QPushButton("Path")
        self.path_btn.clicked.connect(lambda: self._act(self.ctrl.make_path_selected, self.close_path.isChecked()))
        self.group_btn = QtWidgets.QPushButton("Container")
        self.group_btn.clicked.connect(lambda: self._act(self.ctrl.group_selected))
        for b in (self.path_btn, self.group_btn):
            b.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            b.setMinimumWidth(10)
            b.setStyleSheet("padding: 0 2px;")
            acts.addWidget(b, 1)
        c.addLayout(acts)
        self.close_path = Check("Close with a straight segment")
        self.close_path.setToolTip("Closes the path with a straight segment if its two ends do not touch")
        self.close_row = _row("Path", self.close_path, stretch=True)
        c.addWidget(self.close_row)
        self.move_note = _label("Move lines: Maya's Move tool on lines or a container (tool Off).\n"
                                "At release they are laid again and their mesh follows.", "muted")
        self.move_note.setWordWrap(True)
        self.move_note.setToolTip("v0.21.1: select one or more lines, or a Path Container, turn PLASMA Off\n"
                                  "(or pick Maya's Move tool) and drag. One Ctrl+Z undoes the move.")
        c.addWidget(self.move_note)
        lay.addWidget(self.sec_lines)
        lay.addStretch(1)

        # ---------------------------------------------------------- Quad mesh (page 2)
        lay = page_layouts[1]
        self.sec_build = Section("Quad mesh")
        c = self.sec_build.content
        self.mesh_state = _label("", "muted")
        self.mesh_state.setWordWrap(True)
        c.addWidget(self.mesh_state)
        acts = QtWidgets.QHBoxLayout()
        acts.setSpacing(2)
        self.fill_btn = QtWidgets.QPushButton("Fill")
        self.fill_btn.clicked.connect(
            lambda: self._act(self.ctrl.fill_selected, self.rings.value(), self.respect.isChecked()))
        self.update_btn = QtWidgets.QPushButton("Update")
        self.update_btn.clicked.connect(lambda: self._act(self.ctrl.update_meshes))
        for b in (self.fill_btn, self.update_btn):
            b.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            b.setMinimumWidth(10)
            b.setStyleSheet("padding: 0 2px;")
            acts.addWidget(b, 1)
        c.addLayout(acts)
        self.rings = Spin()
        self.rings.setRange(0, 64)
        self.rings.setSpecialValueText("Auto")
        self.rings.setToolTip("Rings of quads between the two shapes, or around each hole of a grid.\n"
                              "Auto: the squarest quads. Used by Fill; Update keeps each mesh's own.")
        self.rings_row = ValueRow("Rings", self.rings, slider_max=16, field_w=40)
        self.rings_row.setToolTip(self.rings.toolTip())
        c.addWidget(self.rings_row)
        # v0.24.0: lines drawn inside a shape are edges of the mesh; these two hold and size it.
        self.support = DoubleSpin()
        self.support.setRange(0.0, 100000.0)
        self.support.setDecimals(2)
        self.support.setSingleStep(0.1)
        self.support.setSpecialValueText("Off")
        self.support.setValue(self.ctrl.fill_support)
        self.support.setToolTip("Holding loops: one more edge loop at this distance (%s) on each side of the\n"
                                "lines drawn inside a shape. For a groove or a rib: its half width, the line on\n"
                                "its middle. Off: none. Used by Fill; Update keeps each mesh's own." % unit)
        self.support.valueChanged.connect(self.ctrl.set_fill_support)
        self.support_row = ValueRow("Support", self.support, slider_max=2, field_w=46, scale=20.0)
        c.addWidget(self.support_row)
        self.quad_size = DoubleSpin()
        self.quad_size.setRange(0.0, 100000.0)
        self.quad_size.setDecimals(2)
        self.quad_size.setSingleStep(0.5)
        self.quad_size.setSpecialValueText("Auto")
        self.quad_size.setValue(self.ctrl.fill_size)
        self.quad_size.setToolTip("Wanted length of a quad's side (%s). Auto: about a tenth of the shape.\n"
                                  "Smaller: more quads, closer to the relief of the scan.\n"
                                  "Used by Fill; Update keeps each mesh's own." % unit)
        self.quad_size.valueChanged.connect(self.ctrl.set_fill_size)
        self.size_row = ValueRow("Size", self.quad_size, slider_max=10, field_w=46, scale=10.0)
        c.addWidget(self.size_row)
        self.respect = Check("Keep curve segments")
        self.respect.setChecked(True)
        self.respect.setToolTip("On: circles and curves keep exactly their points.\n"
                                "Off: the algorithm moves them for better matches.\n"
                                "Corners and points of polylines and paths are always kept.")
        self.respect_row = _row("", self.respect, stretch=True)
        c.addWidget(self.respect_row)
        self.auto_update = Check("Auto update")
        self.auto_update.setChecked(self.ctrl.auto_update)
        self.auto_update.setToolTip("On: when a line is saved (Edit then W, Bevel point), the meshes made\n"
                                    "with it are rebuilt by themselves.\n"
                                    "Off: they wait, marked out of date, for Update.")
        self.auto_update.toggled.connect(self.ctrl.set_auto_update)
        self.auto_row = _row("Lines", self.auto_update, stretch=True)
        c.addWidget(self.auto_row)
        lay.addWidget(self.sec_build)
        lay.addStretch(1)

        # ---------------------------------------------------------- Bake (page 3)
        lay = page_layouts[2]
        self.sec_bake = Section("Bake")
        c = self.sec_bake.content
        self.bake_state = _label("", "muted")
        self.bake_state.setWordWrap(True)
        c.addWidget(self.bake_state)
        acts2 = QtWidgets.QHBoxLayout()
        acts2.setSpacing(2)
        self.connect_btn = QtWidgets.QPushButton("Thickness")
        self.connect_btn.clicked.connect(lambda: self._act(self.ctrl.connect_selected, self.height_spin.value()))
        self.straighten_btn = QtWidgets.QPushButton("Straighten")
        self.straighten_btn.clicked.connect(
            lambda: self._act(self.ctrl.straighten_selected, self.tolerance.value()))
        for b in (self.connect_btn, self.straighten_btn):
            b.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            b.setMinimumWidth(10)
            b.setStyleSheet("padding: 0 2px;")
            acts2.addWidget(b, 1)
        c.addLayout(acts2)
        self.height_spin = Spin()
        self.height_spin.setRange(0, 64)
        self.height_spin.setSpecialValueText("Auto")
        self.height_spin.setToolTip("Thickness: quads across the height of the sides. Auto: the squarest quads.")
        self.height_row = ValueRow("Height", self.height_spin, slider_max=16, field_w=40)
        self.height_row.setToolTip(self.height_spin.toolTip())
        c.addWidget(self.height_row)
        # v0.25.0 (Romain, 6 déc : « comment on retopo le gros bevel ? ») : sur un scan, les
        # rangées de la bande suivent sa coupe ; ce réglage donne les segments d'un arrondi.
        self.rounding = Spin()
        self.rounding.setRange(0, 16)
        self.rounding.setValue(self.ctrl.join_rounding)
        self.rounding.setSpecialValueText("Off")
        self.rounding.setToolTip("Thickness on a scan: the rows of the join follow the shape of the scan\n"
                                 "(a row where every rounding starts and ends, on every sharp edge).\n"
                                 "This is the number of segments of a 90 degree rounding.\n"
                                 "Off: rows at equal distance.")
        self.rounding.valueChanged.connect(self.ctrl.set_join_rounding)
        self.rounding_row = ValueRow("Rounding", self.rounding, slider_max=8, field_w=40)
        self.rounding_row.setToolTip(self.rounding.toolTip())
        c.addWidget(self.rounding_row)
        self.tolerance = DoubleSpin()
        self.tolerance.setRange(0.5, 30.0)
        self.tolerance.setDecimals(1)
        self.tolerance.setSingleStep(0.5)
        self.tolerance.setValue(5.0)
        self.tolerance.setSuffix(" %")
        self.tolerance.setToolTip("Straighten: almost flat faces (within the tolerance) are flattened on their\n"
                                  "mean plane, almost aligned edges straightened. Two planes: sharp edge;\n"
                                  "three: corner. Higher: more faces join the same plane.")
        self.tol_row = ValueRow("Tolerance", self.tolerance, slider_max=30.0, field_w=46, scale=2)
        self.tol_row.setToolTip(self.tolerance.toolTip())
        c.addWidget(self.tol_row)
        self.bake_btn = QtWidgets.QPushButton("Bake")
        self.bake_btn.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        self.bake_btn.clicked.connect(lambda: self._act(self.ctrl.bake_selected, self.hide_live.isChecked()))
        c.addWidget(self.bake_btn)
        self.hide_live = Check("Hide the live meshes")
        self.hide_live.setChecked(True)
        self.hide_live.setToolTip("After Bake, the meshes still linked to the lines are hidden\n"
                                  "(not deleted: show them again to go on editing).")
        self.hide_row = _row("", self.hide_live, stretch=True)
        c.addWidget(self.hide_row)
        lay.addWidget(self.sec_bake)
        lay.addStretch(1)

        # ---------------------------------------------------------- barre du bas
        bottom = QtWidgets.QFrame()
        bottom.setObjectName("bottomBar")
        bottom.setFixedHeight(34)
        bb = QtWidgets.QHBoxLayout(bottom)
        bb.setContentsMargins(8, 6, 8, 6)
        bb.setSpacing(4)
        self.cancel = QtWidgets.QPushButton("Cancel (Esc)")
        self.cancel.setToolTip("Drops the current drawing (or the edit: the drawing stays as it was)")
        self.cancel.clicked.connect(lambda: self.session.on_key(CANCEL))
        self.validate = QtWidgets.QPushButton("Apply (W)")
        self.validate.setToolTip("Creates the current drawing in the scene (Ctrl+Z undoes). The tool stays on.\n"
                                 "While editing: saves on the same node and rebuilds the linked mesh.")
        self.validate.setProperty("role", "primary")
        self.validate.clicked.connect(lambda: self.session.on_key(VALIDATE))
        self.edit_btn = QtWidgets.QPushButton("Edit selected drawing")
        self.edit_btn.setProperty("role", "primary")
        self.edit_btn.clicked.connect(self._edit)
        for b in (self.cancel, self.validate, self.edit_btn):
            b.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            bb.addWidget(b, 1)
        frame.addWidget(bottom)
        self.bottom = bottom

        self._sync_settings()
        self.ctrl.add_listener(self.refresh)
        self.ctrl.start_passive()   # v0.29.0: middle drag on line points, tool off too
        self._watch_selection()
        self._read_states()
        self.refresh()

    # ------------------------------------------------------------ actions
    def _support_ground(self):
        if self.ctrl.scene.lifter.scan is not None:
            self.ctrl.clear_source()
        self.refresh()

    def _air_changed(self, *_):
        if self._air_sync:
            return
        self.ctrl.set_air_plane(self.air_axis.currentData(), self.air_at.value())
        self.refresh()

    def _air_middle(self):
        at = self.ctrl.air_through_selection(self.air_axis.currentData())
        if at is None:
            self.session._warn("No line yet to put the plane through")
            self.refresh()
            return
        self._air_sync = True
        self.air_at.setValue(at)
        self._air_sync = False
        self._air_changed()

    def _assist(self):
        self.ctrl.assist(self.assist_words.text())
        self.refresh()

    def _auto_path_toggled(self, on):
        # v0.37.0: one box, the option of the tool shown (Freehand or Draw Curve)
        if self.session.tool == CURVE:
            self.session.set_curve_auto(on)
        else:
            self.session.set_freehand_auto(on)

    def _import_scan_test(self):
        self.ctrl.import_scan_test()

    def _pick_input(self):
        """v0.38.0: the selected mesh becomes the input mesh (the scan)."""
        self.ctrl.set_source()
        self.refresh_selection()
        self.refresh_selection()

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
        self.ctrl.set_plane_mode(True)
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
        # A side picked by hand wins over Auto (v0.27.0). Read first: unchecking
        # refreshes the palette, which shows the current side again.
        side = self.projection.currentData()
        if self.auto_side.isChecked():
            self.auto_side.blockSignals(True)
            self.auto_side.setChecked(False)
            self.auto_side.blockSignals(False)
            self.ctrl.auto_side = False
        if not self.ctrl.set_projection(side):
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

    def _fit_later(self, key, value):
        """Angle / tolerance: the fit is rebuilt 240 ms after the last change
        (a slider drag does not refit the scan at every step)."""
        self._fit_waiting[key] = value
        self._fit_timer.start()

    def _fit_apply(self):
        waiting, self._fit_waiting = self._fit_waiting, {}
        for key, value in waiting.items():
            self.session.set_fit_option(key, value)

    def _sync_settings(self):
        s = self.session.settings
        for w in (self.fit, self.grid, self.step, self.points):
            w.blockSignals(True)
        self.fit.setChecked(s.scan_fit)
        self.grid.setChecked(s.grid_snap)
        idx = self.step.findData(s.grid_step)
        self.step.setCurrentIndex(idx if idx >= 0 else 1)
        self.step.setEnabled(s.grid_snap)
        self.points.setChecked(s.point_snap)
        for w in (self.fit, self.grid, self.step, self.points):
            w.blockSignals(False)

    # ------------------------------------------------------------ sélection Maya
    def _watch_selection(self):
        _kill_selection_job()
        try:
            _SEL_JOB[0] = cmds.scriptJob(event=["SelectionChanged", _on_selection_changed])
        except Exception:  # noqa: BLE001 - sans ce suivi, les boutons restent utilisables
            _SEL_JOB[0] = None
        try:
            # End of a manipulator drag (Move tool): moved lines written when Maya is idle.
            _DRAG_JOB[0] = cmds.scriptJob(event=["DragRelease", _on_drag_release])
        except Exception:  # noqa: BLE001 - moves are then written at the next action
            _DRAG_JOB[0] = None

    def refresh_selection(self):
        self._sel = self.ctrl.selection_info()
        if self._edit_on_select():
            return
        self._read_states()
        self.refresh()
        # The page follows the selection when it holds something to act on
        # (v0.21.0); with nothing selected the artist's page stays.
        sel = self._sel
        if any(sel.get(k) for k in ("drawings", "meshes", "containers", "curves", "scans")):
            page = _page_of(*self.next_step()[::2])
            if page != self._advised_page and not self._busy():
                self.show_step(page)
            self._advised_page = page
        else:
            self._advised_page = None

    def _edit_on_select(self):
        """v0.37.0 (Romain, 21 h 32, img1: a Bevel Path selected in the Outliner
        showed no handles): one PLASMA drawing selected alone, on the DRAW LINES
        page, with the PLASMA tool or Maya's Select tool, goes into edit, its
        handles shown (Maya's Move tool still moves it as before)."""
        sel = self._sel
        if len(sel.get("drawings") or ()) != 1 or any(sel.get(k) for k in ("meshes", "containers", "curves", "scans")) \
                or sel.get("other") or self._step != 0:
            return False
        try:
            ctx = cmds.currentCtx()
        except Exception:  # noqa: BLE001
            return False
        if not (self.ctrl.active or ctx == "selectSuperContext"):
            return False
        ses = self.session
        if ses.pending is not None and ses.editing is None:
            return False          # a drawing in progress: W or Esc first
        if ses.editing is not None:
            if ses.editing == sel["drawings"][0]:
                return False
            ses.on_key(VALIDATE)  # the one being edited: saved first
            if ses.editing is not None:
                return False
        return bool(self.ctrl.edit_selected())

    def _read_states(self):
        """Out of date meshes (v0.21.0): read on a selection change or after an
        action, never at each mouse move."""
        self._states = self.ctrl.mesh_states()
        try:
            self._sel_meshes = self.ctrl.meshes_of_selection(self._sel)
        except Exception:  # noqa: BLE001
            self._sel_meshes = []

    def _busy(self):
        return self.ctrl.active or self.session.editing is not None

    def _step_clicked(self, k):
        """v0.27.0 (Romain, 13 h 48: « Quand je passe sur TAB QuadMesh ça OFF
        automatiquement le mode Draw »): leaving DRAW LINES turns the draw tool
        off. A drawing in progress is validated first (W); if it cannot be, the
        page stays on DRAW LINES with the reason."""
        if k != 0 and self.ctrl.active:
            s = self.session
            if s.pending is not None or s.editing is not None or s.classic_busy():
                if not s.on_key(VALIDATE):
                    self.show_step(0)
                    return
            self.ctrl.deactivate()
        self.show_step(k)

    def show_step(self, k):
        """Shows the page of step k (0 DRAW LINES, 1 QUAD MESH, 2 BAKE)."""
        self._step = k
        if self.pages.currentIndex() != k:
            self.pages.setCurrentIndex(k)
        b = self.step_buttons[k]
        if not b.isChecked():
            b.setChecked(True)
        self.refresh()

    # ------------------------------------------------------------ état
    def next_step(self):
        """(étape, phrase, bouton conseillé) : ce que l'artiste peut faire maintenant.
        Étapes : 1 support, 2 dessin (DRAW LINES), 3 QUAD MESH, 4 BAKE."""
        s, c, sel = self.session, self.ctrl, self._sel
        lifter = c.scene.lifter
        if c.picking_plane:
            return "1", "Click a flat face of the scan to place the flat plane (Esc: cancel)", None
        if c.active or s.editing is not None:
            return "2", s.hint(), None
        meshes, drawings = len(sel["meshes"]), len(sel["drawings"])
        if sel.get("scans") and not meshes and not drawings and lifter.scan is None:
            return "1", "Use the selected mesh as the scan (Support: Scan), then draw on it", "source"
        mine = getattr(self, "_sel_meshes", []) or []
        stale = [n for n in mine if self._states.get(n) == "stale"]
        if stale:
            what = stale[0].split("|")[-1] if len(stale) == 1 else "the %d meshes" % len(stale)
            return "3", "Update %s: a line changed since the fill" % what, "update"
        loose = sel["open"] + len(sel["curves"])
        if meshes >= 2:
            return ("4", "Thickness between the %d selected meshes, Straighten or Bake them" % meshes,
                    "connect")
        if meshes == 1:
            return "4", "Bake the selected mesh into a final Maya mesh (Straighten it first if needed)", "bake"
        if sel["curves"] and not sel["closed"]:
            # Maya curves are not PLASMA lines: they go through a path first.
            return "2", ("Make a path with %s" %
                         ("the selected curve" if loose == 1 else "the %d selected curves" % loose)), "path"
        conts = sel.get("containers") or []
        if len(conts) == 1:
            if mine:
                return "3", "Its mesh follows its lines: Fill again to change Rings, or go to BAKE", None
            return "3", "Fill the selected Path Container", "fill"
        if sel["closed"] >= 2:
            return "3", "Fill with quads between the %d selected closed shapes" % sel["closed"], "fill"
        if sel["closed"] == 1 and drawings == 1:
            # v0.20.5: a closed shape alone fills too (a core of quads in the middle).
            return "3", "Fill the selected closed shape with quads, or Edit it", "fill"
        if drawings >= 2 and sel["open"]:
            # v0.22.0: open lines fill too, the fill closes them where needed.
            return "3", ("Fill between the %d selected lines (the fill closes the open ones)" % drawings), "fill"
        if drawings == 1 and sel["open"]:
            return "2", "Edit the selected line, Fill it (its two ends get joined), or make a path", "edit"
        if drawings == 1:
            return "2", "Edit the selected drawing, or pick a tool to draw", "edit"
        if lifter.air:
            return "2", "Pick a tool to draw on the %s (Fill lines on several planes: a 3D surface)" % (
                c.air_label()), None
        if not lifter.active:
            return "2", "Pick a tool to draw on the ground (or Support: Scan, or a Plane in the air)", None
        return "2", "Pick a tool to draw on the scan", None

    def refresh(self):
        s = self.session
        p = s.pending
        sel = self._sel
        active = self.ctrl.active
        self.power.blockSignals(True)
        self.power.setChecked(active)
        self.power.setText("● On" if active else "Off")
        self.power.blockSignals(False)
        # Exclusive group off while setting: otherwise Qt refuses to uncheck the last
        # button, and a tool looks picked although the activation failed.
        self.tool_group.setExclusive(False)
        # During a Bevel point gesture the drawing is being edited: the tool stays Bevel point.
        shown = FILLET if (s.editing is not None and s._before_edit and s._before_edit[0] == FILLET) else s.tool
        for kind, b in self.tool_buttons.items():
            b.setChecked(kind == shown and active)
        self.tool_group.setExclusive(True)

        step, todo, advised = self.next_step()
        if self.hint.text() != todo:
            self.hint.setText(todo)
        if self.message.text() != s.message:
            self.message.setText(s.message)
        self.message.setVisible(bool(s.message))
        current = {"1": self.sec_support, "2": self.sec_draw, "3": self.sec_build, "4": self.sec_bake}[step]
        if advised == "path":
            current = self.sec_lines
        for sec in (self.sec_support, self.sec_draw, self.sec_lines, self.sec_build, self.sec_bake):
            sec.set_current(sec is current)
        if step == "1" and self._last_step != "1":
            self.sec_support.set_open(True)
        self._last_step = step
        # Steps (v0.21.0): drawing or editing shows DRAW LINES; when it ends, the
        # mesh states are read again (a save may have rebuilt or outdated meshes).
        busy = self._busy()
        if busy and self._step != 0:
            self._step = 0
            self.pages.setCurrentIndex(0)
            self.step_buttons[0].setChecked(True)
        if self._was_busy and not busy:
            self._read_states()
        self._was_busy = busy
        n_stale = sum(1 for st in self._states.values() if st == "stale")
        titles = ("1  DRAW LINES", "2  QUAD MESH" + (" \u00b7 %d" % n_stale if n_stale else ""), "3  BAKE")
        page = _page_of(step, advised)
        for i, b in enumerate(self.step_buttons):
            if b.text() != titles[i]:
                b.setText(titles[i])
            _set_prop(b, "next", "true" if (i == page and i != self._step and advised) else "false")
            _set_prop(b, "stale", "true" if (i == 1 and n_stale) else "false")
        self.step_buttons[1].setToolTip(
            "Step 2: Fill the lines with quads, and Update the meshes when a line changes"
            + ("\n\n%d mesh%s out of date: a line changed since the fill" % (n_stale, "es" * (n_stale > 1))
               if n_stale else ""))

        # Support
        lifter = self.ctrl.scene.lifter
        plane_on = self.ctrl.plane_mode
        scan_name = lifter.name.split("|")[-1] if lifter.active else ""
        if self.input_mesh.text() != scan_name:
            self.input_mesh.setText(scan_name)
        if not lifter.active:
            src, summary = ("Ground Y = 0 (no scan). Plane: draw on a plane in the air (Front, Side...): "
                            "Fill then makes a 3D surface through lines on several planes"), "Ground Y = 0"
        elif lifter.air:
            label = self.ctrl.air_label()
            src = ("%s (no scan): lines are drawn on it. Lines on several planes + Fill: "
                   "a 3D surface through all of them" % label)
            summary = label
        elif lifter.plane is not None:
            src = "Flat plane on \"%s\", side %s: drawings lie on it, exactly flat" % (scan_name, lifter.frame.label)
            summary = "Flat plane · %s" % lifter.frame.label
        elif self.ctrl.picking_plane:
            src = "Flat plane: click a flat face of the scan..."
            summary = "Flat plane · waiting"
        else:
            src = "Scan \"%s\", side %s, offset %g: drawings follow it" % (scan_name, lifter.frame.label,
                                                                           lifter.offset)
            summary = "Scan · %s" % lifter.frame.label
        if self.source.text() != src:
            self.source.setText(src)
        self.sec_support.set_summary(summary)
        which = self.sup_plane if plane_on else (self.sup_scan if lifter.scan is not None else self.sup_ground)
        if not which.isChecked():
            which.setChecked(True)
        self.sup_plane.setEnabled(lifter.scan is not None)
        self.sup_plane.setToolTip(
            "Lines lie on a flat plane fitted on a flat face of the scan\n"
            "(blue plane with a grid in the view). The first time: click a flat face.\n"
            "The plane is kept: Scan then Flat plane brings it back."
            + ("" if lifter.scan is not None else
               "\n\nPick a scan first. On the ground Y = 0, drawings are already flat."))
        self.side_row.setVisible(lifter.scan is not None)
        self.offset_row.setVisible(lifter.scan is not None)
        self.air_row.setVisible(lifter.scan is None)
        if lifter.scan is None:
            self._air_sync = True
            key = lifter.frame.name if lifter.air else "+Y"
            at = lifter.plane.d if lifter.air else 0.0
            i = self.air_axis.findData(key)
            if i >= 0 and i != self.air_axis.currentIndex():
                self.air_axis.setCurrentIndex(i)
            if not self.air_at.hasFocus() and abs(self.air_at.value() - at) > 1e-9:
                self.air_at.setValue(at)
            self._air_sync = False
            busy_air = self.session.pending is not None or self.session.editing is not None
            self.air_axis.setEnabled(not busy_air)
            self.air_at.setEnabled(not busy_air)
            self.air_mid.setEnabled(not busy_air)
        self.plane_row.setVisible(lifter.scan is not None and plane_on)
        self.plane_grid_row.setVisible(lifter.scan is not None and plane_on)
        self.plane_cells.setEnabled(self.plane_grid.isChecked())
        self.projection.setEnabled(lifter.active)
        self.offset.setEnabled(lifter.active)
        self.offset_row.setEnabled(lifter.active)
        self.plane_zone.setEnabled(lifter.scan is not None)
        self.replane.setEnabled(lifter.scan is not None)
        idx = self.projection.findData(lifter.frame.name)
        if idx >= 0 and idx != self.projection.currentIndex():
            self.projection.blockSignals(True)
            self.projection.setCurrentIndex(idx)
            self.projection.blockSignals(False)

        # Draw
        if self.guide.isChecked() != s.guide:
            self.guide.blockSignals(True)
            self.guide.setChecked(s.guide)
            self.guide.blockSignals(False)
        if self.border.isChecked() == s.guide:
            self.border.setChecked(not s.guide)
        has_scan = s.fitter is not None and s.fitter.available()
        tool = shown if active else s.tool
        fit_on = has_scan and s.settings.scan_fit
        self.fit.setEnabled(has_scan)
        if self.fit.isChecked() != s.settings.scan_fit:
            self.fit.blockSignals(True)
            self.fit.setChecked(s.settings.scan_fit)
            self.fit.blockSignals(False)
        fit_text = "Fit Circle, Arc, Bevel on the scan" if has_scan else "Fit on the scan (needs a scan)"
        if self.fit.text() != fit_text:
            self.fit.setText(fit_text)
            self.fit.updateGeometry()
        self.fit_row.setVisible(tool in (CIRCLE, ARC, BEVEL))
        fit_rows = fit_on and tool in (CIRCLE, ARC, BEVEL)
        self.fit_angle_row.setVisible(fit_rows)
        self.fit_tol_row.setVisible(fit_rows)
        self.fit_phase_row.setVisible(fit_rows and tool in (CIRCLE, ARC))
        for key, spin, row, value in (("angle", self.fit_angle, self.fit_angle_row, s.settings.fit_angle),
                                      ("tolerance", self.fit_tol, self.fit_tol_row, s.settings.fit_tolerance),
                                      ("phase", self.fit_phase, self.fit_phase_row, s.settings.fit_phase)):
            # A value waiting for its refit (240 ms) is newer than the settings.
            if abs(spin.value() - value) > 1e-9 and key not in self._fit_waiting:
                spin.blockSignals(True)
                spin.setValue(value)
                spin.blockSignals(False)
                row._from_spin(value)
        self.from_row.setVisible(tool == CIRCLE)
        self.curve_mode_row.setVisible(tool == CURVE)
        cmode = s.settings.curve_mode
        self.lazy_row.setVisible(tool == CURVE and cmode == "lazy")
        for b, m in zip(self.curve_modes, CURVE_MODE_KEYS):
            if m == cmode and not b.isChecked():
                b.setChecked(True)
        self.stroke_row.setVisible(tool == FREEHAND or (tool == CURVE and cmode == "points"))
        auto = s.settings.curve_auto if tool == CURVE else s.settings.freehand_auto
        if self.auto_path.isChecked() != auto:
            self.auto_path.blockSignals(True)
            self.auto_path.setChecked(auto)
            self.auto_path.blockSignals(False)
        classic = tool == CLASSIC
        self.classic_row.setVisible(classic)
        mode = s.classic.c.mode if (classic and not s.classic.empty()) else s.settings.classic_mode
        (self.classic_linear if mode == classic_core.LINEAR else self.classic_curve).setChecked(True)
        bevel_path = tool in (BEVEL_PATH, TUBE_PATH)
        self.seg_row.setVisible(not classic and not bevel_path)
        self.snap_row.setVisible(not classic and not bevel_path)
        self.from_row.setEnabled(not (p is not None and p.kind == CIRCLE and len(p.points) == 2))
        {"edge": self.circle_edge, "corner": self.circle_corner}.get(
            s.settings.circle_from, self.circle_center).setChecked(True)
        n = s.current_segments()
        seg_tip = ("Segments of the bevel made by the Bevel point tool (1 = chamfer)." if s.tool == FILLET else
                   "Segments of the current drawing (curve, circle, arc, bevel), else of the next circle or arc.\n"
                   "In the view: Shift + drag with the middle button.")
        if self.segments.toolTip() != seg_tip:
            self.segments.setToolTip(seg_tip)
            self.seg_row.setToolTip(seg_tip)
        if self.segments.value() != n:
            self.segments.blockSignals(True)
            self.segments.setValue(n)
            self.segments.blockSignals(False)
            self.seg_row._from_spin(n)
        what = ("Editing · " if s.editing is not None else "") + LABELS.get(shown, "")
        if shown == CIRCLE and not fit_on and s.editing is None:
            what += {"edge": " · from its edge", "corner": " · from its start point"}.get(
                s.settings.circle_from, " · from its center")
        if shown == CLASSIC:
            what += " · Linear" if mode == classic_core.LINEAR else " · Curve"
        self.sec_draw.set_summary((what + (" · guide" if s.guide else "")) if active else "")

        # Bottom bar: Cancel / Apply while drawing, Edit when one drawing is selected.
        busy = s.classic_busy()
        one = len(sel["drawings"]) == 1 and p is None and not busy
        self.edit_btn.setVisible(one)
        self.cancel.setVisible(not one)
        self.validate.setVisible(not one)
        self.cancel.setEnabled(p is not None or busy)
        self.validate.setEnabled((p is not None and p.check(s.settings.min_length)[0])
                                 or (busy and s.classic.c.valid()))
        self.validate.setText("Save (W)" if s.editing is not None else "Apply (W)")
        # Cancel / Apply belong to DRAW LINES; the other steps show the bar only for Edit.
        self.bottom.setVisible(self._step == 0 or one)
        self._enable(self.edit_btn, one,
                     "Its points, curve and segments become editable again.\n"
                     "W saves, Esc leaves it as it was.",
                     "Select a single PLASMA drawing (red or purple) in the view or the Outliner.")

        # Lines (page 1)
        loose = sel["open"] + len(sel["curves"])
        parts = []
        if sel["drawings"]:
            parts.append("%d drawing%s" % (len(sel["drawings"]), "s" * (len(sel["drawings"]) > 1)))
        if sel["curves"]:
            parts.append("%d Maya curve%s" % (len(sel["curves"]), "s" * (len(sel["curves"]) > 1)))
        if sel.get("containers"):
            n_c = len(sel["containers"])
            parts.append("%d container%s" % (n_c, "s" * (n_c > 1)))
        self.sec_lines.set_summary(", ".join(parts) if parts else "nothing selected")
        self._enable(self.path_btn, loose >= 1 and p is None,
                     "Path: joins the selected curves end to end (drawings or Maya curves).\n"
                     "Closed, the path becomes an outline to fill. Ctrl+Z undoes.",
                     "Select one or more open curves (PLASMA drawings or Maya curves).")
        self._enable(self.group_btn, bool(sel["drawings"]) and p is None,
                     "Path Container: groups the selected drawings. Select the container and Fill:\n"
                     "the fill takes exactly its drawings.\n"
                     "Drag drawings in or out of it in the Outliner. Ctrl+Z undoes.",
                     "Select the drawings to group (in the view or the Outliner).")
        self.close_row.setVisible(self.path_btn.isEnabled())

        # Quad mesh (page 2)
        conts = sel.get("containers") or []
        mine = getattr(self, "_sel_meshes", []) or []
        states = self._states
        n_stale = sum(1 for st in states.values() if st == "stale")
        word = {"ok": "follows its lines", "stale": "OUT OF DATE (a line changed)",
                "unknown": "linked to its lines", "orphan": "its lines are gone"}
        if mine:
            lines = ["%s: %s" % (n.split("|")[-1], word.get(states.get(n), "not linked (Thickness or Bake)"))
                     for n in mine[:3]]
            if len(mine) > 3:
                lines.append("... %d more" % (len(mine) - 3))
            state_txt = "\n".join(lines)
        elif conts:
            state_txt = "%s: no mesh yet" % self.ctrl.scene.container_name(conts[0])
        elif sel["drawings"]:
            state_txt = "%d line%s selected, no mesh yet" % (len(sel["drawings"]), "s" * (len(sel["drawings"]) > 1))
        elif states:
            state_txt = "Scene: %d mesh%s, %s" % (len(states), "es" * (len(states) > 1),
                                                   ("%d out of date" % n_stale) if n_stale else "all up to date")
        else:
            state_txt = "No quad mesh yet: select lines or a Path Container, then Fill"
        if self.mesh_state.text() != state_txt:
            self.mesh_state.setText(state_txt)
        summary = []
        if conts:
            summary.append("%d container%s" % (len(conts), "s" * (len(conts) > 1)))
        if mine:
            summary.append("%d mesh%s" % (len(mine), "es" * (len(mine) > 1)))
        self.sec_build.set_summary(", ".join(summary) if summary else "")
        self.fill_btn.setEnabled(p is None and len(conts) <= 1)
        if conts:
            fill_what = "Fill the selected Path Container (remakes its mesh with these settings)"
        elif sel["drawings"]:
            fill_what = "Group the selected drawings in a Path Container and fill it"
        else:
            fill_what = "Group the drawings that are in no container yet, and fill them"
        self.fill_btn.setToolTip(
            fill_what + ".\nQuads inside a closed shape alone, or between a closed outline and a closed\n"
            "shape inside it (e.g. rectangle + circle). Nested shapes: several welded parts.\n"
            "Right-angle outline (rectangle, L, U...): a grid of blocks, one block per hole\n"
            "(several holes allowed).\n"
            "Open lines need not touch: the fill closes them where needed (crossings,\n"
            "overshoots cut, gaps bridged). If the result is wrong, add lines or guides.\n"
            "Guides steer the edges.")
        linked = [n for n in mine if states.get(n) in ("ok", "stale", "unknown")]
        can_update = p is None and (bool(linked) or (not mine and not conts and not sel["drawings"]
                                                     and n_stale > 0))
        self._enable(self.update_btn, can_update,
                     "Update: rebuilds the meshes from their lines, each with its own settings\n"
                     "(Rings, Keep curve segments), same name. With nothing selected: every\n"
                     "out of date mesh of the scene. Ctrl+Z undoes.",
                     "Select a mesh, a Path Container or a line that has a mesh, or select\n"
                     "nothing to update every out of date mesh.")
        self.rings_row.setVisible(True)
        self.respect_row.setVisible(True)
        if self.auto_update.isChecked() != self.ctrl.auto_update:
            self.auto_update.blockSignals(True)
            self.auto_update.setChecked(self.ctrl.auto_update)
            self.auto_update.blockSignals(False)

        # Bake (page 3)
        meshes = sel["meshes"]
        self.sec_bake.set_summary("%d mesh%s" % (len(meshes), "es" * (len(meshes) > 1)) if meshes else "")
        self._enable(self.connect_btn, len(meshes) >= 2,
                     "Thickness: links two fills facing each other (e.g. top and bottom)\n"
                     "with bands of quads on the sides and in the holes.\n"
                     "One closed mesh comes out. \"Height\": number of quads across the height.\n"
                     "Ctrl+Z undoes.",
                     "Select at least two fills facing each other (e.g. top and bottom).")
        self._enable(self.straighten_btn, len(meshes) >= 1,
                     "Straighten: flattens the almost flat faces and straightens the almost straight\n"
                     "edges of the selected mesh. Sharp edges stay sharp. Ctrl+Z undoes.",
                     "Select a PLASMA fill or assembly.")
        nothing = not any(sel.get(k) for k in ("drawings", "meshes", "containers", "curves"))
        to_bake = len(mine) if mine else (len(states) if nothing else 0)
        if mine or meshes:
            bake_txt = "Bake: %d selected mesh%s into one final Maya mesh" % (
                max(len(mine), len(meshes)), "es" * (max(len(mine), len(meshes)) > 1))
        elif nothing and states:
            bake_txt = "Nothing selected: Bake takes every shown PLASMA mesh"
        else:
            bake_txt = "Select the quad meshes to bake (or nothing: all of them)"
        if self.bake_state.text() != bake_txt:
            self.bake_state.setText(bake_txt)
        self._enable(self.bake_btn, p is None and (bool(mine) or bool(meshes) or (nothing and to_bake > 0)),
                     "Bake: the selected quad meshes (nothing selected: every shown PLASMA mesh)\n"
                     "copied into ONE final Maya mesh, welded where two fills touch, no longer\n"
                     "linked to the lines (plasma_bake_NN). The lines and the live meshes stay.\n"
                     "Ctrl+Z undoes.",
                     "Make a quad mesh first (QUAD MESH > Fill), then select it.")
        self.height_row.setVisible(self.connect_btn.isEnabled())
        self.tol_row.setVisible(self.straighten_btn.isEnabled())

        # The button advised by the strip at the top stands out (one at a time).
        for key, b in (("path", self.path_btn), ("fill", self.fill_btn), ("update", self.update_btn),
                       ("connect", self.connect_btn), ("straighten", self.straighten_btn),
                       ("bake", self.bake_btn), ("source", self.sup_scan)):
            _set_prop(b, "next", "true" if key == advised and b.isEnabled() else "false")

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
        self.ctrl.stop_passive()


def _on_selection_changed(*_):
    pal = _PALETTE[0]
    if pal is None:
        return
    try:
        pal.refresh_selection()
    except RuntimeError:  # palette détruite par Qt
        _PALETTE[0] = None


def release_at_exit():
    """Maya is quitting (v0.19.4): the palette, a widget made by Python inside
    Maya's workspace control, is deleted now, while Qt and Python are both
    there. Left alive, its wrapper (and its parent's) went on to shiboken's
    own clean-up at the very end of the process, which crashed reading a null
    pointer (test Maya, 0.18.4-0.18.5 and 0.19.2-0.19.3)."""
    _kill_selection_job()
    pal = _PALETTE[0]
    _PALETTE[0] = None
    if pal is None:
        return False
    try:
        pal.ctrl.remove_listener(pal.refresh)
    except Exception:  # noqa: BLE001
        pass
    try:
        t = getattr(pal, "_fit_timer", None)
        if t is not None:
            t.stop()
    except Exception:  # noqa: BLE001
        pass
    try:
        from .qt import qt_delete, shiboken
        if shiboken.isValid(pal):
            qt_delete(pal)
        return True
    except Exception:  # noqa: BLE001
        return False


def _kill_selection_job():
    for holder in (_SEL_JOB, _DRAG_JOB):
        job = holder[0]
        holder[0] = None
        if job is None:
            continue
        try:
            if cmds.scriptJob(exists=job):
                cmds.scriptJob(kill=job, force=True)
        except Exception:  # noqa: BLE001
            pass


def _on_drag_release(*_):
    """A manipulator drag ended: written when Maya is idle (after its own undo
    step for the move), through a command string like the other deferred calls."""
    try:
        cmds.evalDeferred("import %s as _pdp; _pdp._moves_after_drag()" % __name__)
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
    pal.show(dockable=True, floating=True, width=270, height=640)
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
