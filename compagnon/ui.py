"""Interface : panneau d'overlay, bulle de gemme, fenêtre d'import."""
from __future__ import annotations

import html
import re
from typing import Callable, Optional

from PySide6.QtCore import QPoint, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QApplication, QButtonGroup, QLayout, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QPushButton, QScrollArea, QSizePolicy, QSlider, QVBoxLayout,
                               QWidget)

# Couleurs (thème sombre doré, proche du jeu)
GOLD = "#d9b56a"
TEXT = "#ece6d8"
MUTED = "#9a9284"
SUPPORT = "#86b8ea"
SPIRIT = "#6fd3c0"
WARN = "#f0a04b"
GOOD = "#7fd17f"
BAD = "#ef6b6b"
FONT = "Segoe UI"


def esc(s: str) -> str:
    return html.escape(s or "")


SCALE = [1.0]  # zoom du texte (A− / A+ en mode réglage)


def pt(size: float) -> int:
    return max(6, round(size * SCALE[0]))


def _label(text: str = "", size: int = 10, color: str = TEXT, bold: bool = False, wrap: bool = True) -> QLabel:
    lb = QLabel(text)
    lb.setTextFormat(Qt.RichText)
    lb.setWordWrap(wrap)
    lb.setProperty("base_pt", size)
    f = QFont(FONT)
    f.setPointSizeF(size * SCALE[0])
    f.setBold(bold)
    lb.setFont(f)
    lb.setStyleSheet(f"color:{color}; background:transparent;")
    lb.setAttribute(Qt.WA_TransparentForMouseEvents, False)
    return lb


def gem_link(name: str, color: str, bold: bool = True) -> str:
    """Nom de gemme survolable (fiche au passage du curseur)."""
    from urllib.parse import quote
    inner = f"<b>{esc(name)}</b>" if bold else esc(name)
    return (f"<a href='gem:{quote(name)}' style='text-decoration:none'>"
            f"<span style='color:{color}'>{inner}</span></a>")


class Card(QFrame):
    """Bloc arrondi avec un titre en petites capitales."""

    def __init__(self, icon: str, title: str, accent: str = GOLD):
        super().__init__()
        self.accent = accent
        self.setObjectName("card")
        self._style(accent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 7, 10, 8)
        lay.setSpacing(4)
        head = QHBoxLayout()
        head.setSpacing(6)
        self.title = _label("", 8, accent, True)
        self.set_title(icon, title)
        head.addWidget(self.title, 1)
        self.right = QHBoxLayout()
        self.right.setSpacing(2)
        head.addLayout(self.right)
        lay.addLayout(head)
        self.body = QVBoxLayout()
        self.body.setSpacing(3)
        lay.addLayout(self.body)

    def _style(self, accent: str) -> None:
        self.setStyleSheet(
            f"#card {{ background: rgba(255,255,255,10); border: 1px solid rgba(255,255,255,22);"
            f" border-left: 3px solid {accent}; border-radius: 8px; }}")

    def set_title(self, icon: str, title: str) -> None:
        self.title.setText(f"{icon}&nbsp; <span style='letter-spacing:1px'>{esc(title.upper())}</span>")

    def clear(self) -> None:
        _empty(self.body)

    def add(self, w: QWidget) -> QWidget:
        self.body.addWidget(w)
        return w


def _empty(layout) -> None:
    """Vide un layout tout de suite (cacher + détacher), sans attendre la suppression différée."""
    while layout.count():
        it = layout.takeAt(0)
        if w := it.widget():
            w.hide()
            w.setParent(None)
            w.deleteLater()


def _tiny_button(text: str, tip: str, cb: Callable[[], None]) -> QPushButton:
    b = QPushButton(text)
    b.setToolTip(tip)
    b.setCursor(Qt.PointingHandCursor)
    b.setFixedSize(26 if len(text) > 1 else 22, 20)
    b.setStyleSheet(f"QPushButton {{ color:{MUTED}; background:transparent; border:none; font: 11pt '{FONT}'; }}"
                    f"QPushButton:hover {{ color:{GOLD}; }}")
    b.clicked.connect(cb)
    return b


def _chip(text: str, color: str) -> str:
    return (f"<span style='color:{color}; background-color:rgba(255,255,255,14);'>&nbsp;{esc(text)}&nbsp;</span>")


CAT_ORDER = ["intro", "variant", "skills", "equipment", "passives", "ascendancy", ""]
CAT_TABS = {"intro": ("📖", "Build"), "variant": ("📋", "Étape"), "skills": ("💎", "Gemmes"),
            "equipment": ("🎒", "Équipement"), "passives": ("🌳", "Arbre"), "ascendancy": ("👑", "Ascendance"),
            "": ("•", "Autres")}
CAT_NAMES = {"variant": ("📋", "Conseils de l'étape"), "skills": ("💎", "Compétences"),
             "equipment": ("🎒", "Équipement"), "passives": ("🌳", "Arbre de passifs"),
             "ascendancy": ("👑", "Ascendance"), "intro": ("📖", "Présentation du build")}


class Overlay(QWidget):
    """Panneau principal, toujours au-dessus du jeu."""

    moved = Signal(QPoint)
    resized = Signal(int, int)  # largeur, hauteur max des astuces
    zoom_delta = Signal(float)
    tab_changed = Signal(str)
    step_delta = Signal(int)
    stage_delta = Signal(int)
    open_settings = Signal()
    quit_requested = Signal()
    toggle_compact = Signal()

    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setWindowTitle("PoE2 Compagnon")
        self.setFixedWidth(390)
        self.opacity_bg = 225
        self.edit_mode = False
        self.tips_max = 200
        self.tab_cat = "intro"
        self._drag: Optional[QPoint] = None
        self._resize: Optional[tuple] = None

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(7)

        # ---- en-tête
        head = QHBoxLayout()
        head.setSpacing(6)
        self.h_build = _label("", 9, GOLD, True, wrap=False)
        self.h_build.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        head.addWidget(self.h_build, 1)
        self.h_ping = _label("", 8, MUTED, False, wrap=False)
        self.h_ping.setVisible(False)
        head.addWidget(self.h_ping)
        self.h_level = _label("", 9, TEXT, True, wrap=False)
        head.addWidget(self.h_level)
        self.btns = QWidget()
        bl = QHBoxLayout(self.btns)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(0)
        bl.addWidget(_tiny_button("A−", "Texte plus petit", lambda: self.zoom_delta.emit(-0.1)))
        bl.addWidget(_tiny_button("A+", "Texte plus grand", lambda: self.zoom_delta.emit(0.1)))
        bl.addWidget(_tiny_button("⚙", "Builds et réglages", self.open_settings.emit))
        bl.addWidget(_tiny_button("▭", "Mode compact / complet", self.toggle_compact.emit))
        bl.addWidget(_tiny_button("✕", "Quitter", self.quit_requested.emit))
        head.addWidget(self.btns)
        root.addLayout(head)
        self.h_zone = _label("", 12, TEXT, True)
        root.addWidget(self.h_zone)
        self.h_alert = _label("", 9, TEXT)
        root.addWidget(self.h_alert)

        # ---- étape de route
        self.c_step = Card("➤", "À faire")
        self.c_step.right.addWidget(_tiny_button("‹", "Étape précédente", lambda: self.step_delta.emit(-1)))
        self.c_step.right.addWidget(_tiny_button("›", "Étape suivante", lambda: self.step_delta.emit(1)))
        root.addWidget(self.c_step)

        # ---- récompense
        self.c_reward = Card("🎁", "Récompense à prendre", GOOD)
        root.addWidget(self.c_reward)

        # ---- bonus permanents de l'acte
        self.c_act = Card("📋", "Bonus de l'acte", GOLD)
        root.addWidget(self.c_act)

        # ---- arbre de passifs
        self.c_tree = Card("🌳", "Arbre de passifs", GOOD)
        root.addWidget(self.c_tree)

        # ---- gemmes
        self.c_gems = Card("💎", "Gemmes", SUPPORT)
        self.c_gems.right.addWidget(_tiny_button("‹", "Étape du build précédente", lambda: self.stage_delta.emit(-1)))
        self.c_gems.right.addWidget(_tiny_button("›", "Étape du build suivante", lambda: self.stage_delta.emit(1)))
        root.addWidget(self.c_gems)

        # ---- astuces (défilantes)
        self.c_tips = Card("💡", "Astuces du guide", WARN)
        self.tips_box = QWidget()
        self.tips_box.setStyleSheet("background:transparent;")
        self.tips_lay = QVBoxLayout(self.tips_box)
        self.tips_lay.setContentsMargins(0, 0, 4, 0)
        self.tips_lay.setSpacing(5)
        self.tips_scroll = QScrollArea()
        self.tips_scroll.setWidget(self.tips_box)
        self.tips_scroll.setWidgetResizable(True)
        self.tips_scroll.setFrameShape(QFrame.NoFrame)
        self.tips_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tips_scroll.setStyleSheet(
            "QScrollArea{background:transparent;} QScrollBar:vertical{background:transparent;width:6px;}"
            f"QScrollBar::handle:vertical{{background:rgba(255,255,255,50);border-radius:3px;min-height:20px;}}"
            "QScrollBar::add-line,QScrollBar::sub-line{height:0;}")
        self.tab_row = QWidget()
        self.tab_row.setStyleSheet("background:transparent;")
        self.tab_row.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)  # pas de vide au-dessus des onglets
        self.tab_lay = QHBoxLayout(self.tab_row)
        self.tab_lay.setContentsMargins(0, 0, 0, 2)
        self.tab_lay.setSpacing(2)
        self.c_tips.add(self.tab_row)
        self.c_tips.add(self.tips_scroll)
        root.addWidget(self.c_tips)

        # ---- pied
        self.footer = _label("", 8, MUTED)
        root.addWidget(self.footer)
        self._hot = None
        self.hover_timer = QTimer(self)
        self.hover_timer.timeout.connect(self._hover_check)
        # Qt finit parfois de placer les textes après coup : on réajuste la hauteur si besoin
        self.size_timer = QTimer(self)
        self.size_timer.setInterval(300)
        self.size_timer.timeout.connect(self._watch_size)
        self.size_timer.start()
        self.hover_timer.start(40)
        self.terms: list[str] = []  # noms du jeu à mettre en gras dans les astuces (les plus longs d'abord)
        self.gem_card = GemCard()
        self.gem_card_fn = None  # (nom) → (titre, couleur, html) ; fourni par l'application
        self.quest_click_fn = None  # (quête) → cocher / décocher à la main
        self._act_links: list = []
        self.set_edit_mode(False)

    # ---------------------------------------------------------------- fiche de gemme au survol
    def _linkify(self, lb: QLabel) -> QLabel:
        if "<a " in lb.text():
            lb.setTextInteractionFlags(Qt.LinksAccessibleByMouse)
            lb.setOpenExternalLinks(False)
            lb.linkHovered.connect(self._link_hover)
        return lb

    def _link_hover(self, href: str) -> None:
        from urllib.parse import unquote
        if href.startswith("term:"):  # mot du jeu : petite explication
            from . import glossaire
            name = unquote(href[5:])
            d = glossaire.lexique_def(name)
            if d:
                self.gem_card.show_card(f"📘 {name}", SUPPORT, f"<span style='color:{TEXT}'>{esc(d)}</span>",
                                        self.frameGeometry(), QCursor.pos().y())
            else:
                self.gem_card.hide()
            return
        if not href.startswith("gem:") or not self.gem_card_fn:
            self.gem_card.hide()
            return
        res = self.gem_card_fn(unquote(href[4:]))
        if not res:
            self.gem_card.hide()
            return
        title, color, body = res
        self.gem_card.show_card(title, color, body, self.frameGeometry(), QCursor.pos().y())

    def rich(self, text: str) -> str:
        """Texte d'astuce : français corrigé, noms du jeu en gras, gemmes et mots du jeu survolables."""
        from urllib.parse import quote
        from . import gems, glossaire
        t = esc(glossaire.fix_fr(text))
        key = tuple(self.terms)
        if getattr(self, "_terms_key", None) != key:
            self._terms_key = key
            alts = "|".join([re.escape(esc(x)) for x in self.terms if len(x) >= 4] + [glossaire.lexique_pattern()])
            self._terms_rx = re.compile(rf"(?<![\w-])(?:{alts})(?![\w-])")
            self._terms_set = set(self.terms)

        def rep(m):
            raw = html.unescape(m.group(0))
            if gems.info(raw):
                kind = gems.info(raw).get("t")
                return gem_link(raw, SUPPORT if kind == "Support" else (SPIRIT if kind == "Buff" else TEXT))
            if raw in self._terms_set:
                return f"<b style='color:{TEXT}'>{m.group(0)}</b>"
            name = glossaire.lexique_name(raw)
            if name:  # mot du jeu : souligné, explication au survol
                return (f"<a href='term:{quote(name)}' style='color:#b9cfa0'>{m.group(0)}</a>")
            return m.group(0)
        return self._terms_rx.sub(rep, t)

    # ---------------------------------------------------------------- dessin
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(r, 12, 12)
        p.fillPath(path, QColor(16, 13, 10, self.opacity_bg))
        pen = QPen(QColor(217, 181, 106, 200 if self.edit_mode else 90))
        pen.setWidthF(1.6 if self.edit_mode else 1.0)
        p.setPen(pen)
        p.drawPath(path)
        if self.edit_mode:  # poignée de taille en bas à droite
            p.setPen(QPen(QColor(GOLD), 2))
            w, h = self.width(), self.height()
            for k in (6, 11, 16):
                p.drawLine(w - 5, h - 5 - k, w - 5 - k, h - 5)

    # ---------------------------------------------------------------- déplacer / redimensionner (mode réglage)
    def _on_grip(self, pos) -> bool:
        return pos.x() > self.width() - 26 and pos.y() > self.height() - 26

    def mousePressEvent(self, e):
        if not (self.edit_mode and e.button() == Qt.LeftButton):
            return
        g = e.globalPosition().toPoint()
        if self._on_grip(e.position().toPoint()):
            self._resize = (g, self.width(), self.tips_max)
        else:
            self._drag = g - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        g = e.globalPosition().toPoint()
        if self._resize:
            start, w0, t0 = self._resize
            self.setFixedWidth(max(300, min(900, w0 + g.x() - start.x())))
            self.tips_max = max(60, min(1200, t0 + g.y() - start.y()))
            self.resized.emit(self.width(), self.tips_max)
        elif self._drag is not None:
            self.move(g - self._drag)
        elif self.edit_mode:
            self.setCursor(Qt.SizeFDiagCursor if self._on_grip(e.position().toPoint()) else Qt.SizeAllCursor)

    def mouseReleaseEvent(self, e):
        if self._drag is not None:
            self._drag = None
            self.moved.emit(self.pos())
        if self._resize:
            self._resize = None
            self.resized.emit(-self.width(), self.tips_max)  # négatif = fin du redimensionnement : sauvegarder

    def wheelEvent(self, e):
        if self.edit_mode and e.modifiers() & Qt.ControlModifier:
            self.zoom_delta.emit(0.1 if e.angleDelta().y() > 0 else -0.1)

    def apply_scale(self) -> None:
        self._render_tips() if hasattr(self, "_groups") else None
        for lb in self.findChildren(QLabel):
            base = lb.property("base_pt")
            if base:
                f = lb.font()
                f.setPointSizeF(float(base) * SCALE[0])
                lb.setFont(f)

    def set_edit_mode(self, on: bool) -> None:
        self.edit_mode = on
        self.setMouseTracking(on)
        self.setCursor(Qt.SizeAllCursor if on else Qt.ArrowCursor)
        self.btns.setVisible(on)
        self.tips_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self._hot = None
        self.update()

    # ---------------------------------------------------------------- zones cliquables sans F9
    def _interactive(self) -> list:
        ws = [self.tab_row, self.tips_scroll, self.c_gems] + self._act_links
        for card in (self.c_step, self.c_gems):
            for i in range(card.right.count()):
                if w := card.right.itemAt(i).widget():
                    ws.append(w)
        return ws

    def _hover_check(self) -> None:
        """Hors mode réglage : seuls les onglets, les flèches et la zone d'astuces captent la souris.
        Ailleurs, les clics passent au jeu. La fenêtre ne prend jamais le focus du jeu."""
        if self.edit_mode or not self.isVisible():
            return
        pos = QCursor.pos()
        hot = any(w.isVisible() and QRect(w.mapToGlobal(QPoint(0, 0)), w.size()).contains(pos)
                  for w in self._interactive())
        if not hot and self.gem_card.isVisible():
            self.gem_card.hide()
        if hot != self._hot:
            self._hot = hot
            from . import winutil
            winutil.set_transparent(int(self.winId()), not hot)

    def set_footer(self, keys: dict) -> None:
        if self.edit_mode:
            txt = (f"<b style='color:{GOLD}'>MODE RÉGLAGE</b> — glisse pour déplacer · coin ◢ pour la taille · "
                   f"A−/A+ ou Ctrl+molette pour le texte · "
                   f"<b>{esc(keys['edit'])}</b> pour revenir au jeu")
        else:
            txt = (f"<b>{esc(keys['toggle'])}</b> cacher · <b>{esc(keys['edit'])}</b> régler/cliquer · "
                   f"<b>{esc(keys['prev'])}</b>/<b>{esc(keys['next'])}</b> étape · <b>{esc(keys['tab'])}</b> onglet"
                   + (f" · <b>{esc(keys['compact'])}</b> compact" if keys.get("compact") else ""))
        self.footer.setText(txt)

    # ---------------------------------------------------------------- contenu
    def show_header(self, build_name: str, char: str, level: int, act_txt: str, area: str, area_lvl: int,
                    hint: str = "", unspent: int = 0) -> None:
        self.h_build.setText(esc(build_name) if build_name else "<i>Aucun build — F9 puis ⚙</i>")
        who = f"{esc(char)} · " if char else ""
        self.h_level.setText(f"{who}<span style='color:{GOLD}'>Niv {level}</span>" if level else who.rstrip(" · "))
        lvl = f" <span style='color:{MUTED}; font-size:{pt(9)}pt'>(zone niv {area_lvl})</span>" if area_lvl else ""
        act = f"<span style='color:{GOLD}'>{esc(act_txt)}</span> · " if act_txt else ""
        self.h_zone.setText(f"{act}{esc(area) or 'En attente du jeu…'}{lvl}")
        alerts = []
        if unspent:
            alerts.append(f"<b style='color:{GOOD}'>📖 {unspent} point(s) de passif à placer</b>"
                          f" <span style='color:{MUTED}'>(touche P)</span>")
        if hint:
            alerts.append(f"<span style='color:{WARN}'>{esc(hint)}</span>")
        self.h_alert.setText("<br>".join(alerts))
        self.h_alert.setVisible(bool(alerts))

    def show_ping(self, avg: Optional[int], loss: int, connect_ms: int = 0, has_server: bool = True) -> None:
        """📶 ping du serveur de la zone (vert < 60 ms, doré < 120 ms, rouge au-delà ou si des paquets se perdent)."""
        if not has_server:
            self.h_ping.setVisible(False)
            return
        if avg is None:
            txt = f"<span style='color:{BAD}'>📶 pas de réponse</span>" if loss else ""
        else:
            col = GOOD if avg < 60 and not loss else (GOLD if avg < 120 and loss < 20 else BAD)
            txt = f"<span style='color:{col}'>📶 {avg} ms</span>"
            if loss:
                txt += f" <span style='color:{BAD}'>perte {loss}%</span>"
        if not txt and connect_ms:
            txt = f"<span style='color:{MUTED}'>📶 {connect_ms} ms</span>"
        self.h_ping.setText(txt)
        self.h_ping.setToolTip("Ping du serveur de la zone (mesuré toutes les 3 s)")
        self.h_ping.setVisible(bool(txt))

    def show_compact_tree(self, text: str) -> None:
        """Mode compact : le prochain point d'arbre sous l'étape."""
        if getattr(self, "compact", False) and text and self.c_step.isVisibleTo(self):
            self.c_step.add(_label(f"<span style='color:{GOOD}'>{esc(text)}</span>", 9))

    @staticmethod
    def _trial_html(trial: tuple) -> str:
        """trial = (titre, détail, urgent)."""
        title, detail, urgent = trial
        col = WARN if urgent else GOLD
        return (f"⚔ <b style='color:{col}'>{esc(title)}</b>"
                + (f"<br><span style='color:{MUTED}'>{esc(detail)}</span>" if detail else ""))

    def show_act(self, act: int, target: Optional[int], items: list, pace: str = "") -> None:
        """items = [(état, zone, quête, récompense, conseil, clé)] ; état = done / missed / here / todo.
        Clic sur une ligne (clé non vide) = cocher / décocher à la main."""
        from urllib.parse import quote
        c = self.c_act
        c.clear()
        self._act_links = []

        def add(html_: str, size: int, key: str) -> None:
            lb = _label(f"<a href='quest:{quote(key)}' style='text-decoration:none; color:{TEXT}'>{html_}</a>"
                        if key else html_, size)
            if key:
                lb.setTextInteractionFlags(Qt.LinksAccessibleByMouse)
                lb.setOpenExternalLinks(False)
                lb.linkActivated.connect(self._quest_click)
                lb.setToolTip("Clic : cocher / décocher")
                self._act_links.append(lb)
            c.add(lb)
        if not act or not items:
            c.setVisible(False)
            return
        n_done = sum(1 for it in items if it[0] == "done")
        c.set_title("📋", f"Bonus permanents — acte {act} : {n_done}/{len(items)}"
                    + (f" · viser niv {target} en fin d'acte" if target else ""))
        if pace:
            c.add(_label(pace, 8, MUTED))
        first_todo = next((i for i, it in enumerate(items) if it[0] in ("here", "todo")), -1)
        for i, (st, area, quest, rew, tip, key) in enumerate(items):
            if st == "done":
                add(f"<span style='color:{MUTED}'>✓ <s>{esc(quest)}</s> — {esc(rew)}</span>", 9, key)
            elif st == "missed":
                add(f"<span style='color:{WARN}'>⚠ {esc(quest)} ({esc(area)}) — {esc(rew)}"
                    f" : pas vu, oublié ? <i>(clic si fait)</i></span>", 9, key)
            elif st == "unknown":
                continue  # regroupés sur une ligne plus bas
            elif st == "here":
                add(f"<b style='color:{GOOD}'>➤ ICI : {esc(quest)}</b> — <b>{esc(rew)}</b>"
                    + (f"<br><span style='color:{MUTED}'>{esc(tip)}</span>" if tip else "")
                    + (f"<br><span style='color:{MUTED}'><i>Fait ? clic sur cette ligne pour cocher.</i></span>"
                       if key else ""), 10, key)
            else:
                bold = i == first_todo
                add(("<b>" if bold else "") + f"• {esc(quest)} <span style='color:{MUTED}'>({esc(area)})</span>"
                    f" — {esc(rew)}" + ("</b>" if bold else ""), 9, key)
        unk = [it[2] for it in items if it[0] == "unknown"]
        if unk:
            c.add(_label(f"<span style='color:{MUTED}'>? Avant le suivi de l'overlay : {esc(', '.join(unk))}</span>", 8))
        c.setVisible(True)

    def _quest_click(self, href: str) -> None:
        from urllib.parse import unquote
        if href.startswith("quest:") and self.quest_click_fn:
            self.quest_click_fn(unquote(href[6:]))

    def show_tree(self, done: int, total: int, nxt: list, off: int, asc_next: str, att_line: str = "",
                  step_no: int = 0, trial: tuple = ()) -> None:
        c = self.c_tree
        c.clear()
        if not total and trial:  # pas d'arbre dans le guide, mais un Trial à faire
            c.set_title("👑", "Ascendance")
            c.add(_label(self._trial_html(trial), 9))
            c.setVisible(True)
            return
        if not total:
            c.setVisible(False)
            return
        c.set_title("🌳", f"Arbre — {done}/{total} points du guide")
        if nxt:
            n0, s0, k0 = nxt[0]
            star = "★ " if k0 in ("notable", "keystone") else ""
            no = f" n°{step_no}" if step_no else ""  # = « Allocation Step #N » du planificateur du jeu
            c.add(_label(f"<span style='color:{MUTED}'>Prochain{no} :</span> <b style='color:{GOOD}'>{star}{esc(n0)}</b>"
                         + (f"<br><span style='color:{MUTED}'>{esc(s0)}</span>" if s0 else ""), 10))
            if len(nxt) > 1:
                rest = " · ".join(("★ " if k in ("notable", "keystone") else "") + esc(n) for n, _s, k in nxt[1:])
                c.add(_label(f"<span style='color:{MUTED}'>Puis : {rest}</span>", 9))
        else:
            c.add(_label(f"<b style='color:{GOOD}'>✔ Tous les points du guide sont pris pour cette étape.</b>", 10))
        if att_line:
            c.add(_label(f"<span style='color:{MUTED}'>Attributs du guide (total) : {esc(att_line)}</span>", 8))
        if asc_next:
            c.add(_label(f"👑 <span style='color:{MUTED}'>Ascendance (au Trial) :</span> {esc(asc_next)}", 9))
        if trial:
            c.add(_label(self._trial_html(trial), 9))
        if off:
            c.add(_label(f"<span style='color:{WARN}'>⚠ {off} point(s) hors guide</span>", 9))
        c.setVisible(True)

    def show_step(self, parts: list[tuple[str, bool]], nxts: list, tip: str, books: list[str], pos: str,
                  generic: list[dict], fixed: list = (), off_route: bool = False, status: str = "") -> None:
        c = self.c_step
        c.clear()
        c.set_title("➤", f"À faire — {pos}" if pos else "À faire")
        if status:
            c.add(_label(status, 10))
        if off_route:
            c.add(_label(f"<span style='color:{WARN}'>↪ Zone hors route (optionnelle). L'étape du guide reste :</span>", 9))
        if not parts:
            c.setVisible(False)
            return
        else:
            txt = "".join(f"<b style='color:{GOLD}'>{esc(t)}</b>" if hl else esc(t) for t, hl in parts)
            c.add(_label(txt.replace("→", f"<span style='color:{MUTED}'>→</span>"), 11))
        for b in books:
            c.add(_label(f"📖 <b style='color:{GOOD}'>+2 points de passif</b> — {esc(b)}", 9))
        for r in fixed:
            c.add(_label(f"🎁 <span style='color:{MUTED}'>Récompense :</span> <b style='color:{GOOD}'>{esc(r)}</b>"
                         f" <span style='color:{MUTED}'>— ne la saute pas</span>", 9))
        for g in generic:
            c.add(_label(f"🎁 <span style='color:{MUTED}'>Choix :</span> {esc(g.get('short', ''))}"
                         + (f"<br>&nbsp;&nbsp;&nbsp;&nbsp;<span style='color:{GOOD}'>Conseil : {esc(g['tip'])}</span>"
                            if g.get("tip") else ""), 9))
        if getattr(self, "compact", False):  # mode compact : l'essentiel seulement (+ arbre, ajouté ensuite)
            c.setVisible(True)
            return
        if tip:
            c.add(_label(f"🧭 <span style='color:{MUTED}'>{esc(tip)}</span>", 9))
        for i, nx in enumerate(nxts):
            c.add(_label(f"<span style='color:{MUTED}'>{'Ensuite' if i == 0 else 'Puis'} : {esc(nx)}</span>", 9))
        c.setVisible(True)

    def show_rewards(self, here: list, act_list: list, act: Optional[int]) -> None:
        c = self.c_reward
        c.clear()
        if here:
            c.set_title("🎁", "Récompense à prendre ICI")
            for q in here:
                fr = f"<br><span style='color:{MUTED}'>{esc(q.reward_fr)}</span>" if q.reward_fr else ""
                c.add(_label(f"<span style='color:{MUTED}'>{esc(q.quest)} :</span><br>"
                             f"<b style='color:{GOOD}'>{esc(q.reward_en)}</b>{fr}", 10))
            c.setVisible(True)
        elif act_list:
            c.set_title("🎁", f"Choix du build — acte {act}")
            rows = "<br>".join(f"<span style='color:{MUTED}'>{esc(q.area)} :</span> {esc(q.reward_en)}"
                               for q in act_list)
            c.add(_label(rows, 9))
            c.setVisible(True)
        else:
            c.setVisible(False)

    def show_gems(self, title: str, groups: list, spirit_names: set[str], is_auto: bool,
                  compact: Optional[bool] = None) -> None:
        if compact is None:  # même étape : on garde le mode compact choisi (sinon ça clignote)
            prev = getattr(self, "_gems_args", None)
            compact = bool(prev and prev[0] == title and getattr(self, "_gems_compact", False))
        self._gems_args = (title, groups, spirit_names, is_auto)
        self._gems_compact = compact
        c = self.c_gems
        c.clear()
        c.set_title("💎", f"Gemmes — {title}" + ("" if is_auto else "  (manuel)"))
        if not groups:
            c.add(_label(f"<span style='color:{MUTED}'>Aucune gemme pour cette étape.</span>", 9))
        for g in groups:
            color = SPIRIT if g.main in spirit_names else TEXT
            if compact:  # manque de place : une ligne par gemme
                sup = f" <span style='color:{MUTED}'>·</span> ".join(gem_link(s, SUPPORT, False) for s in g.supports)
                self._linkify(c.add(_label(gem_link(g.main, color)
                                           + (f" <span style='color:{MUTED}'>:</span> {sup}" if sup else ""), 9)))
                continue
            self._linkify(c.add(_label(gem_link(g.main, color), 10)))
            if g.supports:
                sup = f" <span style='color:{MUTED}'>·</span> ".join(gem_link(s, SUPPORT, False) for s in g.supports)
                lb = self._linkify(c.add(_label(sup, 9, SUPPORT)))
                lb.setContentsMargins(8, 0, 0, 2)
        c.setVisible(True)

    def show_tips(self, now: list, other: list) -> None:
        self._tips_now = now
        self._groups: dict[str, list] = {}
        self._tab_h_key = None
        for n in other:
            self._groups.setdefault(n.cat or "", []).append(n)
        self._render_tips()

    def tab_list(self) -> list[str]:
        return [c for c in CAT_ORDER if c in getattr(self, "_groups", {})]

    def next_tab(self) -> None:
        tabs = self.tab_list()
        if tabs:
            i = tabs.index(self.tab_cat) if self.tab_cat in tabs else -1
            self.set_tab(tabs[(i + 1) % len(tabs)])

    def set_tab(self, cat: str) -> None:
        self.tab_cat = cat
        self.tab_changed.emit(cat)
        self._render_tips()
        self.fit()

    def _render_tips(self) -> None:
        now = getattr(self, "_tips_now", [])
        tabs = self.tab_list()
        if tabs and self.tab_cat not in tabs:
            self.tab_cat = tabs[0]
        # barre d'onglets
        _empty(self.tab_lay)
        for cat in tabs:
            icon, short = CAT_TABS.get(cat, ("•", cat))
            active = cat == self.tab_cat
            narrow = self.width() < 470 and not active  # fenêtre étroite : icône seule (sauf l'onglet actif)
            b = QPushButton(icon if narrow else f"{icon} {short}")
            b.setToolTip(short)
            b.setCursor(Qt.PointingHandCursor)
            col = GOLD if active else MUTED
            border = GOLD if active else "transparent"
            b.setStyleSheet(f"QPushButton {{ color:{col}; background:transparent; border:none;"
                            f" border-bottom:2px solid {border}; padding:2px 4px; font: {pt(8.5)}pt '{FONT}';"
                            f" font-weight:{'bold' if active else 'normal'}; }}"
                            f"QPushButton:hover {{ color:{GOLD}; }}")
            b.clicked.connect(lambda _=False, c=cat: self.set_tab(c))
            self.tab_lay.addWidget(b)
        self.tab_lay.addStretch(1)
        self.tab_row.setVisible(len(tabs) > 1)
        # contenu : « important maintenant » toujours en haut, puis l'onglet choisi
        _empty(self.tips_lay)
        if now:
            self.tips_lay.addWidget(_label(f"<b style='color:{WARN}'>⚠ IMPORTANT MAINTENANT</b>", 8))
            for n in now:
                col = WARN if n.warn else GOOD
                icon = "⚠" if n.warn else "⏰"
                self.tips_lay.addWidget(self._linkify(_label(f"<b style='color:{col}'>{icon}</b> <span style='color:{TEXT}'>"
                                                             f"{self.rich(n.text)}</span>", 10)))
        for n in self._groups.get(self.tab_cat, []) if tabs else []:
            col = WARN if n.warn else MUTED
            if getattr(n, "html", False):
                self.tips_lay.addWidget(self._linkify(_label(n.text, 9, "#cfc7b6")))
            else:
                self.tips_lay.addWidget(self._linkify(_label(f"<span style='color:{col}'>•</span> {self.rich(n.text)}",
                                                             9, "#cfc7b6")))
        self.tips_lay.addStretch(1)
        width = self.width() - 70
        need = 0
        for i in range(self.tips_lay.count()):
            if w := self.tips_lay.itemAt(i).widget():
                need += w.heightForWidth(width) + self.tips_lay.spacing()
        # Hauteur stable : celle de l'onglet le plus long, pour que rien ne bouge en changeant d'onglet
        key = (width, SCALE[0], tuple(tabs))
        if getattr(self, "_tab_h_key", None) != key:
            self._tab_h_key = key
            self._tab_h = 0
            for cat in tabs:
                h = 0
                for n in self._groups.get(cat, []):
                    tmp = _label(n.text if getattr(n, 'html', False) else f"• {self.rich(n.text)}", 9)
                    h += tmp.heightForWidth(width) + self.tips_lay.spacing()
                    tmp.deleteLater()
                self._tab_h = max(self._tab_h, h)
        cur_tab_h = sum(self.tips_lay.itemAt(i).widget().heightForWidth(width) + self.tips_lay.spacing()
                        for i in range(self.tips_lay.count()) if self.tips_lay.itemAt(i).widget())
        stable = need - cur_tab_h + self._tab_h if tabs else need
        need = max(need, stable)
        self._tips_natural = max(30, min(need, self.tips_max))
        if not getattr(self, "_elastic", False):
            self.tips_scroll.setFixedHeight(self._tips_natural)
        self.tips_box.resize(width + 20, max(need, 30))  # taille du contenu tout de suite (sinon vide au 1er affichage)
        self.tips_scroll.verticalScrollBar().setValue(0)
        self.c_tips.setVisible(bool(now or tabs))

    def set_compact(self, compact: bool) -> None:
        """Mode compact (F11) : seulement l'étape, le prochain point d'arbre, les alertes et la récompense ici."""
        self.compact = compact
        self.c_tips.setVisible(not compact and (self.tips_lay.count() > 1 or bool(self.tab_list())))
        self.c_gems.setVisible(not compact)
        if compact:
            self.c_act.setVisible(False)
            self.c_tree.setVisible(False)
        self.fit()
        QTimer.singleShot(0, self.fit)  # 2e calcul une fois les nouvelles lignes mises en place

    def _avail(self) -> int:
        scr = self.screen() or QApplication.primaryScreen()
        return (scr.availableGeometry().height() - 16) if scr else 10_000

    def _need(self, fresh: bool = True) -> int:
        lay = self.layout()
        if fresh:
            for sub in self.findChildren(QLayout):
                sub.invalidate()
            lay.activate()
        return lay.totalHeightForWidth(self.width()) if lay.hasHeightForWidth() else lay.totalSizeHint().height()

    def _set_elastic(self, on: bool) -> None:
        """Place insuffisante : la zone des astuces prend tout l'espace restant (même hauteur pour tous les onglets)."""
        self._elastic = on
        ts = self.tips_scroll
        if on:
            ts.setMinimumHeight(90)
            ts.setMaximumHeight(16_777_215)
        else:
            ts.setFixedHeight(getattr(self, "_tips_natural", 120))

    def fit(self) -> None:
        """Hauteur exacte pour la largeur ; si l'écran est trop petit : 1) gemmes sur une ligne 2) astuces élastiques."""
        avail = self._avail()
        if getattr(self, "_elastic", False):
            if self.c_tips.isVisibleTo(self):
                self.setFixedHeight(avail)
                return
            self._set_elastic(False)  # mode compact : plus d'astuces, la hauteur suit le contenu
        h = self._need()
        if h > avail and not getattr(self, "_gems_compact", False) and getattr(self, "_gems_args", None):
            self.show_gems(*self._gems_args, compact=True)
            h = self._need()
        if h > avail and self.tips_scroll.isVisibleTo(self):
            self._set_elastic(True)
            self.setFixedHeight(avail)
        else:
            self.setFixedHeight(min(h, avail))

    def _watch_size(self) -> None:
        """Après le placement des textes par Qt (valeurs justes) : corrige la hauteur ou le mode élastique."""
        if not self.layout():
            return
        avail = self._avail()
        h = self._need(fresh=False)
        if getattr(self, "_elastic", False) and not self.c_tips.isVisibleTo(self):
            self._set_elastic(False)
        if getattr(self, "_elastic", False):
            natural = h - self.tips_scroll.sizeHint().height() + getattr(self, "_tips_natural", 120)
            if natural <= avail - 4:
                self._set_elastic(False)
                self.setFixedHeight(min(self._need(), avail))
            elif self.height() != avail:
                self.setFixedHeight(avail)
        elif h > 0 and min(h, avail) != self.height():
            self.fit()


class GemCard(QWidget):
    """Fiche de gemme affichée à côté de l'overlay quand le curseur passe sur son nom."""

    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                         | Qt.WindowTransparentForInput)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFixedWidth(400)
        self.color = GOLD
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 12)
        lay.setSpacing(5)
        self.title = _label("", 12, GOLD, True)
        self.body = _label("", 10, TEXT)
        lay.addWidget(self.title)
        lay.addWidget(self.body)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(r, 10, 10)
        p.fillPath(path, QColor(16, 13, 10, 245))
        pen = QPen(QColor(self.color))
        pen.setWidthF(2.0)
        p.setPen(pen)
        p.drawPath(path)

    def show_card(self, title: str, color: str, body: str, beside: QRect, y: int) -> None:
        """À gauche de l'overlay (ou à droite s'il n'y a pas la place), à la hauteur du curseur."""
        from . import winutil
        self.color = color
        self.title.setStyleSheet(f"color:{color}; background:transparent;")
        self.title.setText(esc(title))
        self.body.setText(body)
        for lb in (self.title, self.body):
            base = lb.property("base_pt")
            f = lb.font()
            f.setPointSizeF(float(base) * SCALE[0])
            lb.setFont(f)
        w = int(400 * SCALE[0])
        self.setFixedWidth(w)
        lay = self.layout()
        lay.invalidate()
        lay.activate()
        self.setFixedHeight(lay.totalHeightForWidth(w) if lay.hasHeightForWidth() else lay.totalSizeHint().height())
        scr = (QApplication.screenAt(beside.center()) or QApplication.primaryScreen()).availableGeometry()
        x = beside.left() - self.width() - 8
        if x < scr.left():
            x = beside.right() + 8
        y = max(scr.top() + 4, min(y - 30, scr.bottom() - self.height() - 4))
        self.move(x, y)
        if not self.isVisible():
            self.show()
            winutil.set_click_through(int(self.winId()), True)
        self.raise_()


class GemToast(QWidget):
    """Bulle affichée quelques secondes après un Ctrl+C sur une gemme."""

    COLORS = {"use": GOOD, "later": GOLD, "old": MUTED, "no": BAD, "uncut": SUPPORT}

    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                         | Qt.WindowTransparentForInput)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFixedWidth(360)
        self.color = GOOD
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 12)
        lay.setSpacing(4)
        self.title = _label("", 12, GOOD, True)
        self.body = _label("", 10, TEXT)
        lay.addWidget(self.title)
        lay.addWidget(self.body)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.hide)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(r, 10, 10)
        p.fillPath(path, QColor(16, 13, 10, 240))
        pen = QPen(QColor(self.color))
        pen.setWidthF(2.0)
        p.setPen(pen)
        p.drawPath(path)

    def show_verdict(self, v, anchor: QPoint, seconds: int = 8) -> None:
        from . import winutil
        self.color = self.COLORS.get(v.kind, GOLD)
        self.title.setStyleSheet(f"color:{self.color}; background:transparent;")
        self.title.setText(esc(v.title))
        self.body.setText("<br>".join(esc(x) for x in v.lines))
        self.adjustSize()
        self.move(anchor)
        self.show()
        self.raise_()
        winutil.set_click_through(int(self.winId()), True)
        self.timer.start(seconds * 1000)


class SettingsDialog(QDialog):
    """Fenêtre normale : importer un build, choisir le build actif, réglages simples."""

    import_requested = Signal(str)
    activate_requested = Signal(str)
    delete_requested = Signal(str)
    opacity_changed = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("PoE2 Compagnon — Builds")
        self.setAcceptDrops(True)
        self.resize(560, 470)
        self.setStyleSheet(
            f"QDialog{{background:#15120e;}} QLabel{{color:{TEXT};}}"
            f"QLineEdit{{background:#221d16;color:{TEXT};border:1px solid #4a3d28;border-radius:6px;padding:6px;}}"
            f"QPushButton{{background:#2c241a;color:{TEXT};border:1px solid #5a4a2e;border-radius:6px;padding:6px 12px;}}"
            f"QPushButton:hover{{border-color:{GOLD};color:{GOLD};}}"
            f"QListWidget{{background:#1b1712;color:{TEXT};border:1px solid #3a3022;border-radius:6px;}}"
            f"QListWidget::item{{padding:6px;}} QListWidget::item:selected{{background:#3a2f1e;color:{GOLD};}}")
        lay = QVBoxLayout(self)
        lay.setSpacing(8)
        lay.addWidget(_label(f"<b style='color:{GOLD}; font-size:13pt'>Importer un build</b>", 10))
        lay.addWidget(_label("Colle un lien <b>Maxroll</b> (guide, planner ou PoB) ou <b>Mobalytics</b>.<br>"
                             f"<span style='color:{MUTED}'>Mobalytics bloque les téléchargements : ouvre la page, "
                             "Ctrl+S, puis glisse le fichier ici.</span>", 9))
        row = QHBoxLayout()
        self.url = QLineEdit()
        self.url.setPlaceholderText("https://maxroll.gg/poe2/build-guides/…")
        self.url.returnPressed.connect(self._go)
        row.addWidget(self.url, 1)
        self.go = QPushButton("Importer")
        self.go.clicked.connect(self._go)
        row.addWidget(self.go)
        lay.addLayout(row)
        self.status = _label("", 9, MUTED)
        lay.addWidget(self.status)

        lay.addWidget(_label(f"<b style='color:{GOLD}; font-size:11pt'>Mes builds</b>", 10))
        self.list = QListWidget()
        self.list.itemDoubleClicked.connect(lambda it: self.activate_requested.emit(it.data(Qt.UserRole)))
        lay.addWidget(self.list, 1)
        brow = QHBoxLayout()
        b1 = QPushButton("Utiliser ce build")
        b1.clicked.connect(self._activate)
        b2 = QPushButton("Supprimer")
        b2.clicked.connect(self._delete)
        brow.addWidget(b1)
        brow.addWidget(b2)
        brow.addStretch(1)
        lay.addLayout(brow)

        orow = QHBoxLayout()
        orow.addWidget(_label("Opacité du fond", 9, MUTED, wrap=False))
        self.opacity = QSlider(Qt.Horizontal)
        self.opacity.setRange(120, 250)
        self.opacity.valueChanged.connect(self.opacity_changed.emit)
        orow.addWidget(self.opacity, 1)
        lay.addLayout(orow)
        self.keys = _label("", 9, MUTED)
        lay.addWidget(self.keys)

    def _go(self) -> None:
        if self.url.text().strip():
            self.go.setEnabled(False)
            self.import_requested.emit(self.url.text().strip())

    def _current(self) -> Optional[str]:
        it = self.list.currentItem()
        return it.data(Qt.UserRole) if it else None

    def _activate(self) -> None:
        if p := self._current():
            self.activate_requested.emit(p)

    def _delete(self) -> None:
        if p := self._current():
            self.delete_requested.emit(p)

    def set_status(self, text: str, done: bool = False, error: bool = False) -> None:
        col = BAD if error else (GOOD if done else MUTED)
        self.status.setText(f"<span style='color:{col}'>{esc(text)}</span>")
        if done or error:
            self.go.setEnabled(True)

    def set_builds(self, items: list[tuple[str, str, bool]]) -> None:
        self.list.clear()
        for path, label, active in items:
            it = QListWidgetItem(("★  " if active else "     ") + label)
            it.setData(Qt.UserRole, path)
            self.list.addItem(it)
            if active:
                self.list.setCurrentItem(it)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() or e.mimeData().hasText():
            e.acceptProposedAction()

    def dropEvent(self, e):
        md = e.mimeData()
        if md.hasUrls():
            u = md.urls()[0]
            target = u.toLocalFile() if u.isLocalFile() else u.toString()
        else:
            target = md.text().strip()
        if target:
            self.url.setText(target)
            self._go()
