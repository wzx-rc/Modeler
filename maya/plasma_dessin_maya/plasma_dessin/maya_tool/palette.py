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
        return "PLAN NET" if self.isChecked() else "DESSIN LIBRE"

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
        self.header.setToolTip("Clic : replier ou déplier cette étape")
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
        self.setWindowTitle("PLASMA · Lignes de force")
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
        titles.addWidget(_label("Retopo par lignes de force", "subtitle"))
        head.addLayout(titles)
        head.addStretch(1)
        self.power = QtWidgets.QPushButton("Outil inactif")
        self.power.setProperty("role", "pill")
        self.power.setCheckable(True)
        self.power.setToolTip("Active ou coupe l'outil dans les vues 3D.\n"
                              "Choisir un outil de dessin l'active ; un autre outil Maya (Q, W...) le coupe.")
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
        card.setToolTip("La prochaine action possible, selon l'outil et la sélection.\n"
                        "En orange : le dernier résultat, ou pourquoi une action a été refusée.")
        lay.addWidget(card)

        # ---------------------------------------------------------- libre / plan net
        self.mode = ModeSwitch()
        self.mode.clicked.connect(self._toggle_plane)
        self.replane = QtWidgets.QPushButton("Reposer")
        self.replane.setToolTip("Choisir un autre plan net : le prochain clic sur une face plate du scan\n"
                                "y ajuste un nouveau plan (bosses et bruit écartés). Échap annule.")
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
        intro = _label("Où le dessin se pose : le sol Y = 0, un scan, ou un plan net ajusté sur le scan.",
                       "muted")
        intro.setWordWrap(True)
        c.addWidget(intro)
        self.source_btn = QtWidgets.QPushButton("Scan : prendre la sélection")
        self.source_btn.setToolTip("Sélectionne le mesh scan dans la scène, puis clique.\n"
                                   "Le dessin se pose dessus, décalé le long de sa normale.\n"
                                   "Le scan n'est ni modifié ni analysé : seulement des lancers de rayon.")
        self.source_btn.clicked.connect(lambda: self.ctrl.set_source())
        self.source_clear = QtWidgets.QPushButton("Sol")
        self.source_clear.setToolTip("Retire le scan : retour au sol Y = 0")
        self.source_clear.clicked.connect(self.ctrl.clear_source)
        c.addLayout(_row(self.source_btn, self.source_clear, stretch=False))
        self.source = _label("", "muted")
        self.source.setWordWrap(True)
        c.addWidget(self.source)
        self.projection = QtWidgets.QComboBox()
        for key in ("+Y", "+Z", "-Z", "+X", "-X", "-Y"):
            self.projection.addItem(AXES[key][2], key)
        self.projection.setToolTip("Côté du scan sur lequel on dessine. Dessine dans la vue Maya qui regarde\n"
                                   "dans cet axe (vue de dessus pour Dessus, de face pour Face...).")
        self.projection.currentIndexChanged.connect(self._projection_changed)
        self.offset = QtWidgets.QDoubleSpinBox()
        self.offset.setRange(0.0, 100.0)
        self.offset.setDecimals(3)
        self.offset.setSingleStep(0.05)
        self.offset.setValue(self.ctrl.scene.lifter.offset)
        self.offset.setSuffix(" " + cmds.currentUnit(q=True, linear=True))
        self.offset.setToolTip("Distance entre le scan et les lignes / quads, le long de sa normale.\n"
                               "S'applique aux prochaines validations et au prochain remplissage.")
        self.offset.valueChanged.connect(self.ctrl.set_offset)
        c.addLayout(_row("Côté", self.projection))
        c.addLayout(_row("Décalage", self.offset))
        self.plane_btn = QtWidgets.QPushButton("Plan net : poser d'un clic")
        self.plane_btn.setToolTip("Puis clique sur une face plate du scan : un plan net y est ajusté\n"
                                  "(bosses et bruit écartés), un rectangle blanc le montre dans la vue, et le\n"
                                  "dessin se pose sur ce plan au lieu de suivre le scan (retopo hard surface).\n"
                                  "Même chose que l'interrupteur PLAN NET du haut.")
        self.plane_btn.clicked.connect(self.ctrl.start_plane_pick)
        c.addWidget(self.plane_btn)
        self.plane_zone = QtWidgets.QDoubleSpinBox()
        self.plane_zone.setRange(0.0, 1000.0)
        self.plane_zone.setDecimals(2)
        self.plane_zone.setSingleStep(0.1)
        self.plane_zone.setSpecialValueText("Auto")
        self.plane_zone.setSuffix(" " + cmds.currentUnit(q=True, linear=True))
        self.plane_zone.setToolTip("Rayon mesuré autour du clic pour ajuster le plan.\n"
                                   "Auto : 4 % de la taille du scan. Reste sur la face plate.")
        self.plane_zone.valueChanged.connect(lambda v: setattr(self.ctrl, "plane_zone", float(v)))
        c.addLayout(_row("Zone du clic", self.plane_zone))
        self.plane_label = _label("", "muted")
        self.plane_label.setWordWrap(True)
        c.addWidget(self.plane_label)
        lay.addWidget(self.sec_support)

        # ---------------------------------------------------------- 2 dessiner
        self.sec_draw = Section("2", "DESSINER")
        c = self.sec_draw.content
        grid = QtWidgets.QGridLayout()
        grid.setSpacing(5)
        self.tool_group = QtWidgets.QButtonGroup(self)
        self.tool_buttons = {}
        tips = {
            SEGMENT: "Segment : deux clics, ou cliquer-glisser. Puis tirer la ligne pour la cintrer",
            FREEHAND: "Main levée : dessine au crayon, le trait devient une courbe propre et éditable",
            TRACE: "Tracé : un clic par point. Clic sur le premier point pour fermer",
            RECT: "Rectangle : deux coins opposés. Poignée sable du coin : arrondi (bevel)",
            CIRCLE: "Cercle : centre puis rayon. Maj + bouton milieu : segments",
            ARC: "Arc de cercle : départ, arrivée, puis un point de passage qui le courbe.\n"
                 "Les trois points restent déplaçables. Maj + bouton milieu : segments",
            BEVEL: "Bevel : un angle arrondi. Départ, coin, arrivée ; la poignée sable règle le rayon.\n"
                   "Maj + bouton milieu : segments (1 = chanfrein)",
            FILLET: "Bevel point (fillet de sommet, comme dans 3ds Max) : presse sur un coin d'un tracé,\n"
                    "d'un chemin, d'un bevel ou d'un rectangle déjà validé, et glisse pour le rayon.\n"
                    "Relâcher enregistre ; le maillage lié est refait. Segments : champ « Segments ».\n"
                    "Glisser à nouveau sur le même coin change son rayon (retour sur le coin : coin vif).",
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
            b.clicked.connect(lambda _=False, k=kind: self._pick(k))
            self.tool_group.addButton(b)
            self.tool_buttons[kind] = b
            grid.addWidget(b, n // 3, n % 3)
        c.addLayout(grid)
        # Type de ligne : bord ou guide (bouton segmenté).
        self.border = QtWidgets.QPushButton("Bord")
        self.border.setProperty("role", "seg")
        self.border.setProperty("side", "left")
        self.border.setCheckable(True)
        self.border.setToolTip("Ligne de bord (verte) : contour d'une zone à remplir")
        self.guide = QtWidgets.QPushButton("Guide   G")
        self.guide.setProperty("role", "seg")
        self.guide.setProperty("side", "right")
        self.guide.setProperty("kind", "guide")
        self.guide.setCheckable(True)
        self.guide.setToolTip("Ligne guide (violette) : pas un bord, elle oriente le remplissage.\n"
                              "Fermée autour de la forme intérieure : une boucle d'arêtes.\n"
                              "Ouverte, du contour à la forme intérieure : un rayon d'arêtes.")
        self.guide.toggled.connect(self.session.set_guide)
        self.border.clicked.connect(lambda: self.session.set_guide(False))
        seg = QtWidgets.QHBoxLayout()
        seg.setSpacing(0)
        seg.addWidget(self.border)
        seg.addWidget(self.guide)
        self.segments = QtWidgets.QSpinBox()
        self.segments.setRange(1, self.session.settings.circle_max)
        self.segments.setToolTip("Segments du dessin en cours (courbe, cercle, bevel), sinon du prochain cercle.\n"
                                 "Dans la vue : Maj + glisser avec le bouton du milieu.")
        self.segments.valueChanged.connect(self.session.set_segments)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel("Ligne"))
        row.addLayout(seg)
        row.addStretch(1)
        row.addWidget(QtWidgets.QLabel("Segments"))
        row.addWidget(self.segments)
        c.addLayout(row)
        self.grid = QtWidgets.QCheckBox("Grille")
        self.grid.setToolTip("Accroche les points à la grille (Ctrl maintenu : sans accroche)")
        self.grid.toggled.connect(self._grid_changed)
        self.step = QtWidgets.QComboBox()
        self.step.setToolTip("Pas de la grille d'accroche, en unités de la scène")
        unit = cmds.currentUnit(q=True, linear=True)
        for v in STEPS:
            self.step.addItem(("%g %s" % (v, unit)).replace(".", ","), v)
        self.step.currentIndexChanged.connect(self._grid_changed)
        self.points = QtWidgets.QCheckBox("Points")
        self.points.setToolTip("Accroche aux points des dessins déjà validés (Ctrl maintenu : sans accroche)")
        self.points.toggled.connect(self._points_changed)
        c.addLayout(_row("Accroche", self.grid, self.step, self.points))
        self.edit_btn = QtWidgets.QPushButton("Éditer le dessin sélectionné")
        self.edit_btn.clicked.connect(self._edit)
        c.addWidget(self.edit_btn)
        self.cancel = QtWidgets.QPushButton("Annuler   Échap")
        self.cancel.setToolTip("Abandonne le dessin en cours (ou l'édition : le dessin reste tel quel)")
        self.cancel.clicked.connect(lambda: self.session.on_key(CANCEL))
        self.validate = QtWidgets.QPushButton("Valider   W")
        self.validate.setToolTip("Crée le dessin en cours dans la scène (Ctrl+Z annule).\n"
                                 "Pendant une édition : enregistre sur le même nœud, et refait le maillage lié.")
        self.validate.setProperty("role", "primary")
        self.validate.clicked.connect(lambda: self.session.on_key(VALIDATE))
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.cancel)
        row.addWidget(self.validate)
        c.addLayout(row)
        lay.addWidget(self.sec_draw)

        # ---------------------------------------------------------- 3 construire
        self.sec_build = Section("3", "CONSTRUIRE")
        c = self.sec_build.content
        self.path_btn = QtWidgets.QPushButton("Créer un chemin")
        self.path_btn.setProperty("role", "action")
        self.path_btn.clicked.connect(lambda: self._act(self.ctrl.make_path_selected, self.close_path.isChecked()))
        self.close_path = QtWidgets.QCheckBox("Fermer")
        self.close_path.setToolTip("Ferme le chemin par un segment droit si ses deux bouts ne se touchent pas")
        c.addLayout(_row(self.path_btn, self.close_path, stretch=False))
        self.fill_btn = QtWidgets.QPushButton("Remplir en quads")
        self.fill_btn.setProperty("role", "action")
        self.fill_btn.setToolTip("Entre un contour fermé et une forme fermée à l'intérieur (ex. rectangle + cercle).\n"
                                 "Dessins sélectionnés : seulement eux. Sinon : tous ceux du côté courant.\n"
                                 "Formes emboîtées : plusieurs parties soudées. Les guides orientent les arêtes.\n"
                                 "Le maillage reste lié à ses dessins : si tu en modifies un (Éditer, Bevel point),\n"
                                 "il est refait tout seul.")
        self.fill_btn.clicked.connect(
            lambda: self._act(self.ctrl.fill_quads, self.rings.value(), self.respect.isChecked()))
        self.rings = QtWidgets.QSpinBox()
        self.rings.setRange(0, 64)
        self.rings.setSpecialValueText("Auto")
        self.rings.setToolTip("Anneaux de quads entre les deux formes (et quads dans l'épaisseur pour Raccorder).\n"
                              "Auto : quads les plus carrés.")
        c.addWidget(self.fill_btn)
        c.addLayout(_row("Anneaux", self.rings))
        self.respect = QtWidgets.QCheckBox("Respecter les segments des cercles et courbes")
        self.respect.setChecked(True)
        self.respect.setToolTip("Oui : cercles et courbes gardent exactement leurs points.\n"
                                "Non : l'algorithme les replace pour de meilleures correspondances.\n"
                                "Les coins et les points des tracés et chemins sont toujours gardés.")
        c.addWidget(self.respect)
        self.connect_btn = QtWidgets.QPushButton("Raccorder l'épaisseur")
        self.connect_btn.setProperty("role", "action")
        self.connect_btn.clicked.connect(lambda: self._act(self.ctrl.connect_selected, self.rings.value()))
        c.addWidget(self.connect_btn)
        lay.addWidget(self.sec_build)

        # ---------------------------------------------------------- 4 finir
        self.sec_finish = Section("4", "FINIR")
        c = self.sec_finish.content
        self.straighten_btn = QtWidgets.QPushButton("  REDRESSER")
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
        self.tolerance.setToolTip("Faces presque plates (à la tolérance près) : aplaties sur leur plan moyen.\n"
                                  "Arêtes presque alignées : redressées. Deux plans : arête vive ; trois : coin.\n"
                                  "Plus grand : plus de faces rejoignent un même plan.")
        c.addLayout(_row("Tolérance", self.tolerance))
        note = _label("Faces presque plates : mises à plat. Arêtes presque droites : redressées. "
                      "Les arêtes vives restent vives.", "muted")
        note.setWordWrap(True)
        c.addWidget(note)
        lay.addWidget(self.sec_finish)

        # ---------------------------------------------------------- raccourcis
        self.sec_keys = Section("?", "RACCOURCIS", open_=False)
        self.sec_keys.content.addWidget(_label(
            "W ou Entrée : valider     Échap : annuler\n"
            "Retour arrière : étape précédente\n"
            "Glisser un point, une poignée ou la ligne : éditer\n"
            "Maj + bouton milieu (glisser) : segments\n"
            "G : ligne guide / ligne de bord\n"
            "Bevel point : presser un coin et glisser\n"
            "Ctrl maintenu : sans accroche\n"
            "Alt + souris : caméra Maya", "muted"))
        lay.addWidget(self.sec_keys)

        lay.addStretch(1)
        row = QtWidgets.QHBoxLayout()
        self.version = _label("v%s" % VERSION, "muted")
        row.addWidget(self.version)
        row.addStretch(1)
        self.diag = QtWidgets.QPushButton("Diagnostic")
        self.diag.setToolTip("Vérifie plug-ins, outil et vues 3D, et copie le rapport dans le presse-papiers")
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

    def _sync_settings(self):
        s = self.session.settings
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
            return "1", "Clique sur une face plate du scan pour poser le plan net (Échap : annuler)", None
        if c.active or s.editing is not None:
            return "2", s.hint(), None
        meshes, drawings = len(sel["meshes"]), len(sel["drawings"])
        if sel.get("scans") and not meshes and not drawings and not lifter.active:
            return "1", "Prendre le maillage sélectionné comme scan (1 Support), puis dessiner dessus", "source"
        loose = sel["open"] + len(sel["curves"])
        if meshes >= 2:
            return ("3", "Raccorder l'épaisseur entre les %d maillages sélectionnés, ou les redresser" % meshes,
                    "connect")
        if meshes == 1:
            return "4", "Redresser le maillage sélectionné (faces planes, arêtes droites)", "straighten"
        if loose and not sel["closed"]:
            return "3", ("Créer un chemin avec %s" %
                         ("la courbe sélectionnée" if loose == 1 else "les %d courbes sélectionnées" % loose)), "path"
        if sel["closed"] >= 2:
            return "3", "Remplir en quads entre les %d formes fermées sélectionnées" % sel["closed"], "fill"
        if drawings == 1:
            return "2", "Éditer le dessin sélectionné, ou choisir un outil pour dessiner", "edit"
        if not lifter.active:
            return "2", "Choisis un outil pour dessiner sur le sol (ou 1 Support : prendre un scan)", None
        return "2", "Choisis un outil pour dessiner sur le scan", None

    def refresh(self):
        s = self.session
        p = s.pending
        sel = self._sel
        active = self.ctrl.active
        self.power.blockSignals(True)
        self.power.setChecked(active)
        self.power.setText("● Outil actif" if active else "Outil inactif")
        self.power.blockSignals(False)
        # Groupe exclusif : sans ceci, Qt refuse de décocher le dernier bouton et un
        # outil semble choisi alors que l'activation a échoué.
        self.tool_group.setExclusive(False)
        # Pendant un geste de Bevel point, le dessin est en édition : l'outil reste Bevel point.
        shown = FILLET if (s.editing is not None and s._before_edit and s._before_edit[0] == FILLET) else s.tool
        for kind, b in self.tool_buttons.items():
            b.setChecked(kind == shown and active)
        self.tool_group.setExclusive(True)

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
            src = "Scan « %s », côté %s, décalage %g" % (lifter.name.split("|")[-1], lifter.frame.label,
                                                         lifter.offset)
            summary = "Plan net" if lifter.plane is not None else "Scan · %s" % lifter.frame.label
        else:
            src = "Sol Y = 0 (pas de scan)"
            summary = "Sol Y = 0"
        if self.source.text() != src:
            self.source.setText(src)
        self.sec_support.set_summary(summary)
        self.source_clear.setEnabled(lifter.active)
        if lifter.plane is not None:
            plane_txt = "Plan net posé : le dessin se pose dessus, exactement plat"
        elif self.ctrl.picking_plane:
            plane_txt = "Clique sur une face plate du scan…"
        else:
            plane_txt = "Pas de plan net : le dessin suit le scan" if lifter.scan is not None else \
                "Plan net : prends d'abord un scan"
        if self.plane_label.text() != plane_txt:
            self.plane_label.setText(plane_txt)
        self.plane_btn.setEnabled(lifter.scan is not None)
        # Gros interrupteur : libre (suit le scan) ou plan net.
        plane_on = self.ctrl.plane_mode
        if self.ctrl.picking_plane:
            sub = "en attente : clique une face plate du scan"
        elif lifter.plane is not None:
            sub = "le dessin se pose sur le plan blanc, exactement plat"
        elif lifter.scan is not None:
            sub = "le dessin suit le relief du scan"
        else:
            sub = "sur le sol Y = 0 (prends un scan pour le plan net)"
        self.mode.setEnabled(lifter.scan is not None)
        self.mode.set_state(plane_on, self.ctrl.picking_plane, sub)
        tip = ("ON : le dessin se pose sur un plan net ajusté sur le scan (rectangle blanc dans la vue).\n"
               "OFF : dessin libre, les lignes suivent le relief du scan.\n"
               "Le premier passage sur ON attend un clic sur une face plate ; ensuite le plan est gardé :\n"
               "OFF puis ON le remet. « Reposer » en choisit un autre.")
        if lifter.scan is None:
            tip += "\n\nPrends d'abord un scan (1 Support). Sur le sol Y = 0, le dessin est déjà plat."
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
        seg_tip = ("Segments du bevel fait par l'outil Bevel point (1 = chanfrein)." if s.tool == FILLET else
                   "Segments du dessin en cours (courbe, cercle, arc, bevel), sinon du prochain cercle ou arc.\n"
                   "Dans la vue : Maj + glisser avec le bouton du milieu.")
        if self.segments.toolTip() != seg_tip:
            self.segments.setToolTip(seg_tip)
        if self.segments.value() != n:
            self.segments.blockSignals(True)
            self.segments.setValue(n)
            self.segments.blockSignals(False)
        what = ("Édition · " if s.editing is not None else "") + LABELS.get(s.tool, "")
        self.sec_draw.set_summary((what + (" · guide" if s.guide else "")) if active else "")
        self.cancel.setEnabled(p is not None)
        self.validate.setEnabled(p is not None and p.check(s.settings.min_length)[0])
        self.validate.setText("Enregistrer   W" if s.editing is not None else "Valider   W")
        self._enable(self.edit_btn, len(sel["drawings"]) == 1 and p is None,
                     "Ses points, sa courbe et ses segments redeviennent éditables.\n"
                     "W enregistre, Échap le laisse tel quel.",
                     "Sélectionne un seul dessin PLASMA (vert ou violet) dans la vue ou l'Outliner.")

        # 3 construire
        loose = sel["open"] + len(sel["curves"])
        parts = []
        if sel["drawings"]:
            parts.append("%d dessin%s" % (len(sel["drawings"]), "s" * (len(sel["drawings"]) > 1)))
        if sel["curves"]:
            parts.append("%d courbe%s Maya" % (len(sel["curves"]), "s" * (len(sel["curves"]) > 1)))
        if sel["meshes"]:
            parts.append("%d maillage%s" % (len(sel["meshes"]), "s" * (len(sel["meshes"]) > 1)))
        self.sec_build.set_summary(", ".join(parts) if parts else "rien de sélectionné")
        self._enable(self.path_btn, loose >= 1 and p is None,
                     "Joint bout à bout les courbes sélectionnées (dessins ou courbes Maya).\n"
                     "Fermé, le chemin devient un contour à remplir. Ctrl+Z annule.",
                     "Sélectionne une ou plusieurs courbes ouvertes (dessins PLASMA ou courbes Maya).")
        self.fill_btn.setEnabled(p is None)
        self.fill_btn.setText("Remplir la sélection en quads" if sel["drawings"] else "Remplir en quads (tout)")
        self._enable(self.connect_btn, len(sel["meshes"]) >= 2,
                     "Donne son épaisseur à la pièce : relie deux remplissages qui se font face\n"
                     "(ex. le dessus et le dessous) par des bandes de quads sur les flancs et dans les trous.\n"
                     "Un seul maillage fermé en sort. « Anneaux » : nombre de quads dans la hauteur.\n"
                     "Ctrl+Z annule.",
                     "Sélectionne au moins deux remplissages qui se font face (ex. dessus et dessous).")

        # 4 finir
        self._enable(self.straighten_btn, len(sel["meshes"]) >= 1,
                     "Aplatit les faces presque plates et redresse les arêtes presque droites\n"
                     "du maillage sélectionné. Ctrl+Z annule.",
                     "Sélectionne un remplissage ou un assemblage PLASMA.")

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
    pal = Palette()
    _PALETTE[0] = pal
    pal.show(dockable=True, floating=True, width=340, height=860)
    return pal
