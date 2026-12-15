"""PoE2 Compagnon : overlay de campagne et d'endgame pour Path of Exile 2."""
from __future__ import annotations

import json
import sys
import time
import threading
import traceback
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, QPoint, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from . import advisor, gems, importers, winutil
from .build import ENDGAME, Build, Note
from .logwatch import Event, LogTail, find_client_txt
from . import glossaire, netping, passives, statprio
import re
from .route import Route, act_of, is_town, act_quests, act_target_level, bosses_in_step, zone_bosses, zone_level, short_reward, encounters, fixed_rewards, generic_rewards, passive_books, zone_tips
from .translate import Translator
from .ui import GOLD as GOLD_HTML, GemToast, Overlay, SettingsDialog, esc as _esc

ROOT = Path(__file__).resolve().parent.parent
if getattr(sys, "frozen", False):  # version .exe : réglages et builds dans %APPDATA%\PoE2-Compagnon
    import os as _os
    USER = Path(_os.environ.get("APPDATA") or Path.home()) / "PoE2-Compagnon"
else:
    USER = ROOT / "userdata"
BASE = USER.parent  # chemins des builds notés par rapport à ce dossier (.exe : %APPDATA%, sinon le dossier du programme)
BUILDS = USER / "builds"
SETTINGS = USER / "settings.json"

DEFAULTS = {
    "keys": {"toggle": "F8", "edit": "F9", "prev": "F6", "next": "F7", "tab": "F10", "compact": "F11"},
    "tip_tab": "intro",
    "pos": None,
    "opacity": 225,
    "width": 390,
    "scale": 1.0,
    "tips_max": 200,
    "compact": False,
    "auto_hide": True,  # cacher quand le jeu n'est pas au premier plan
    "active_build": "",
    "client_txt": "",
    "current_char": "",
    "chars": {},  # nom → {cursor, level, cls}
    "cursor": 0,
}


def load_settings() -> dict:
    s = json.loads(json.dumps(DEFAULTS))
    try:
        s.update(json.loads(SETTINGS.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    for k, v in DEFAULTS["keys"].items():
        s["keys"].setdefault(k, v)
    return s


class Bridge(QObject):
    """Signaux pour revenir dans le fil principal depuis l'import (qui tourne en arrière-plan)."""
    progress = Signal(str)
    done = Signal(str)
    failed = Signal(str)
    pace = Signal(object)  # temps de jeu passé recalculé depuis le journal
    updated = Signal(str)  # nouvelle version installée (active au prochain lancement)


class App(QObject):
    def __init__(self, qapp: QApplication):
        super().__init__()
        self.qapp = qapp
        self.s = load_settings()
        self.route = Route.default()
        self.pinger = netping.Pinger()  # ping du serveur de jeu (adresse lue dans le journal)
        self.translator = Translator(USER / "translations.json")
        self.build: Optional[Build] = None
        self.stage_override: Optional[int] = None
        self.zone = ""
        self.area_level = 0
        self.last_act: Optional[int] = None
        self.char = self.s.get("current_char", "")
        self.level = self.s["chars"].get(self.char, {}).get("level", 0)
        self.cursor = int(self.s.get("cursor", 0))
        self.alloc: list[str] = list(self.s["chars"].get(self.char, {}).get("alloc", []))
        self.fight: Optional[dict] = None  # combat de boss en cours {boss, zone, last}
        self.killed: list[str] = []  # boss vaincus dans la zone actuelle
        w = self.s.get("where") or {}
        self.zone, self.zone_raw, self.area_level = w.get("zone", ""), w.get("zone_raw", ""), w.get("lvl", 0)
        self.last_act = w.get("act")
        self.area_name = w.get("name", "")
        self.server_ip, self.connect_ms = w.get("server", ""), w.get("connect_ms", 0)
        if self.server_ip:
            self.pinger.set_target(self.server_ip)
        self.visible_wanted = True
        self.bridge = Bridge()
        self.bridge.progress.connect(lambda t: self.dialog.set_status(t))
        self.bridge.done.connect(self._import_done)
        self.bridge.pace.connect(self._pace_ready)
        self.bridge.updated.connect(self._updated)
        if self.s.get("auto_update", True):
            threading.Thread(target=self._check_update, daemon=True).start()
        self.bridge.failed.connect(lambda t: self.dialog.set_status(t, error=True))

        from . import ui
        ui.SCALE[0] = float(self.s.get("scale", 1.0))
        self.overlay = Overlay()
        self.overlay.opacity_bg = int(self.s["opacity"])
        self.overlay.setFixedWidth(int(self.s.get("width", 390)))
        self.overlay.tips_max = int(self.s.get("tips_max", 200))
        self.overlay.tab_cat = self.s.get("tip_tab", "intro")
        self.toast = GemToast()
        self.dialog = SettingsDialog()
        self._wire()
        self._load_active_build()

        # Journal du jeu
        path = Path(self.s["client_txt"]) if self.s.get("client_txt") else find_client_txt()
        self.tail: Optional[LogTail] = None
        if path and path.is_file():
            self.s["client_txt"] = str(path)
            self.tail = LogTail(path)
            saved = self.s.get("log_pos", -1)
            same_file = self.s.get("log_file") == str(path)
            self._replay(self.tail.history(start=saved if same_file else -1))
            if any(not v.get("pace_ok") for v in self.s["chars"].values()):
                threading.Thread(target=self._backfill_pace, args=(path,), daemon=True).start()
        self._skip_done_step()
        self.log_timer = QTimer(self)
        self.log_timer.timeout.connect(self._poll_log)
        self.log_timer.start(400)

        # Premier plan du jeu
        self.fg_timer = QTimer(self)
        self.fg_timer.timeout.connect(self._check_foreground)
        self.fg_timer.start(350)

        # Presse-papiers (Ctrl+C en jeu)
        QGuiApplication.clipboard().dataChanged.connect(self._clipboard)

        # Raccourcis globaux
        self.hotkeys = winutil.Hotkeys()
        qapp.installNativeEventFilter(self.hotkeys)
        k = self.s["keys"]
        self._hk_defs = [(k["toggle"], self.toggle_visible), (k["edit"], self.toggle_edit),
                         (k["prev"], lambda: self.move_step(-1)), (k["next"], lambda: self.move_step(1)),
                         (k["tab"], self.overlay.next_tab), (k["compact"], self.toggle_compact)]
        self._hk_on = False
        self._set_hotkeys(winutil.game_in_front())  # touches prises seulement quand PoE2 est devant

        self._place()
        self.overlay.show()
        winutil.set_click_through(int(self.overlay.winId()), True)
        self.refresh()
        QTimer.singleShot(150, self.refresh)
        self._ready = True  # à partir d'ici, les nouveautés s'annoncent par une bulle
        self._make_tray()
        if not self.build:
            QTimer.singleShot(400, self.show_settings)

    # ------------------------------------------------------------------ câblage
    def _wire(self) -> None:
        o = self.overlay
        o.moved.connect(self._save_pos)
        o.tab_changed.connect(self._tab_changed)
        o.resized.connect(self._resized)
        o.zoom_delta.connect(self._zoom)
        o.step_delta.connect(self.move_step)
        o.gem_card_fn = self.gem_card
        o.quest_click_fn = self.toggle_quest
        self.ping_timer = QTimer(self)
        self.ping_timer.timeout.connect(self._show_ping)
        self.ping_timer.start(3000)
        o.stage_delta.connect(self.move_stage)
        o.open_settings.connect(self.show_settings)
        o.quit_requested.connect(self.quit)
        o.toggle_compact.connect(self.toggle_compact)
        d = self.dialog
        d.import_requested.connect(self.start_import)
        d.activate_requested.connect(self.activate_build)
        d.delete_requested.connect(self.delete_build)
        d.opacity_changed.connect(self._set_opacity)

    def _place(self) -> None:
        if self.s.get("pos"):
            self.overlay.move(QPoint(*self.s["pos"]))
        else:
            geo = QGuiApplication.primaryScreen().availableGeometry()
            self.overlay.move(geo.right() - 410, geo.top() + 140)

    def save(self) -> None:
        USER.mkdir(parents=True, exist_ok=True)
        self.s["cursor"] = self.cursor
        if getattr(self, "tail", None):
            self.s["log_pos"], self.s["log_file"] = self.tail.pos, str(self.tail.path)
        self.s["where"] = {"zone": self.zone, "zone_raw": getattr(self, "zone_raw", ""), "lvl": self.area_level,
                           "act": self.last_act, "name": self.area_name,
                           "server": getattr(self, "server_ip", ""), "connect_ms": getattr(self, "connect_ms", 0)}
        self.s["current_char"] = self.char
        if self.char:
            self.s["chars"].setdefault(self.char, {}).update({"cursor": self.cursor, "level": self.level,
                                                             "alloc": self.alloc})
        SETTINGS.write_text(json.dumps(self.s, ensure_ascii=False, indent=1), encoding="utf-8")

    def _save_pos(self, p: QPoint) -> None:
        self.s["pos"] = [p.x(), p.y()]
        self.save()

    def _resized(self, w: int, tips: int) -> None:
        self.s["width"], self.s["tips_max"] = abs(w), tips
        self.refresh()
        if w < 0:
            self.save()

    def _tab_changed(self, cat: str) -> None:
        if self.s.get("tip_tab") != cat:
            self.s["tip_tab"] = cat
            self.save()

    def _zoom(self, d: float) -> None:
        from . import ui
        ui.SCALE[0] = round(max(0.7, min(2.0, ui.SCALE[0] + d)), 2)
        self.s["scale"] = ui.SCALE[0]
        self.overlay.apply_scale()
        self.save()
        self.refresh()

    def _set_opacity(self, v: int) -> None:
        self.s["opacity"] = v
        self.overlay.opacity_bg = v
        self.overlay.update()
        self.save()

    # ------------------------------------------------------------------ builds
    def _build_files(self) -> list[Path]:
        return sorted(BUILDS.glob("*.json")) if BUILDS.exists() else []

    def _load_active_build(self) -> None:
        p = Path(self.s["active_build"]) if self.s.get("active_build") else None
        if p and not p.is_absolute():
            p = BASE / p
        if not (p and p.is_file()):
            files = self._build_files()
            p = files[0] if files else None
        self.build = Build.load(p) if p else None
        if p:
            self.s["active_build"] = str(p.relative_to(BASE)) if p.is_relative_to(BASE) else str(p)
        self.stage_override = None

    def show_settings(self) -> None:
        items = []
        active = self.s.get("active_build", "")
        for f in self._build_files():
            try:
                b = Build.load(f)
                rel = str(f.relative_to(BASE))
                items.append((rel, f"{b.name}   [{b.source}, {len(b.stages)} étapes]", rel == active))
            except Exception:
                continue
        self.dialog.set_builds(items)
        self.dialog.opacity.setValue(int(self.s["opacity"]))
        k = self.s["keys"]
        self.dialog.keys.setText(f"Touches : {k['toggle']} cacher/afficher · {k['edit']} mode réglage (déplacer, "
                                 f"cliquer) · {k['prev']}/{k['next']} étape précédente/suivante · {k['tab']} onglet d'astuces suivant.<br>"
                                 f"Modifiables dans {SETTINGS}.")
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()

    def start_import(self, url: str) -> None:
        def work():
            try:
                b = importers.import_url(url, self.bridge.progress.emit)
                b.save(BUILDS)  # enregistré tout de suite : la traduction ne peut plus faire perdre l'import
                self.bridge.progress.emit(f"{len(b.stages)} étapes trouvées. Traduction des astuces en français…")
                importers.translate_build(b, self.translator, self.bridge.progress.emit)
                path = b.save(BUILDS)
                self.bridge.done.emit(str(path))
            except importers.ImportError_ as e:
                self.bridge.failed.emit(str(e))
            except Exception as e:  # réseau, format inattendu…
                traceback.print_exc()
                self.bridge.failed.emit(f"Échec de l'import : {e}")
        threading.Thread(target=work, daemon=True).start()

    def _import_done(self, path: str) -> None:
        self.activate_build(str(Path(path).relative_to(BASE)))
        b = self.build
        self.dialog.set_status(f"✔ « {b.name} » importé : {len(b.stages)} étapes, {len(b.quests)} choix de "
                               f"récompenses. Il est actif.", done=True)
        self.show_settings()

    def activate_build(self, rel: str) -> None:
        self.s["active_build"] = rel
        self._load_active_build()
        self.save()
        self.refresh()
        self.show_settings() if self.dialog.isVisible() else None

    def delete_build(self, rel: str) -> None:
        p = BASE / rel
        if p.is_file() and p.parent == BUILDS:
            p.unlink()
        if self.s.get("active_build") == rel:
            self.s["active_build"] = ""
        self._load_active_build()
        self.save()
        self.refresh()
        self.show_settings()

    # ------------------------------------------------------------------ journal
    def _replay(self, events: list[Event]) -> None:
        """Au lancement : retrouver personnage, niveau et zone dans la fin du journal."""
        for ev in events:
            self._apply(ev, live=False)
        self.save()

    def _poll_log(self) -> None:
        self._check_fight()
        if not self.tail:
            return
        evs = self.tail.poll()
        for ev in evs:
            self._apply(ev, live=True)
        if evs:
            self.save()
            self.refresh()

    def _check_update(self) -> None:
        from . import updater
        updater.cleanup_old()
        v = updater.check_and_install(trace)
        if v:
            self.bridge.updated.emit(v)

    def _updated(self, v: str) -> None:
        self._show_toast(advisor.Verdict("use", f"⬆ Mise à jour {v} installée",
                                         ["Elle sera active au prochain lancement de l'overlay."]))

    def _backfill_pace(self, path) -> None:
        """(fil séparé) Relit tout le journal pour retrouver le temps déjà joué de chaque personnage."""
        from .logwatch import parse as _parse
        res: dict = {}
        char, zone, cur = "", "", None
        try:
            with open(path, "rb") as f:
                for raw in f:
                    ev = _parse(raw.decode("utf-8", "replace"))
                    if not ev or not ev.ts:
                        continue
                    if ev.kind == "level":
                        char = ev.name
                    if char:
                        cur = res.setdefault(char, {"play": 0, "play_act": {}, "lvl_play": {}, "last_ts": 0})
                        gap = ev.ts - cur["last_ts"]
                        cur["last_ts"] = ev.ts
                        if 0 < gap < 300:
                            cur["play"] += gap
                            a = act_of(zone) if zone else None
                            if a:
                                cur["play_act"][str(a)] = cur["play_act"].get(str(a), 0) + gap
                        if ev.kind == "level" and ev.name == char:
                            if ev.level <= 1:
                                cur.update(play=0, play_act={}, lvl_play={})
                            cur["lvl_play"][str(ev.level)] = round(cur["play"])
                    if ev.kind == "zone":
                        zone = ev.zone
        except OSError:
            return
        self.bridge.pace.emit(res)

    def _pace_ready(self, res: dict) -> None:
        for name, v in res.items():
            cd = self.s["chars"].get(name)
            if cd is not None and not cd.get("pace_ok"):
                cd.update(v, pace_ok=True)
        self.save()
        self.refresh()

    def _track_pace(self, ev: Event) -> None:
        """Temps de jeu (pauses de plus de 5 min ignorées), par acte, et moment de chaque niveau."""
        if not ev.ts or not self.char:
            return
        cd = self.cdata()
        last = cd.get("last_ts", 0)
        gap = ev.ts - last
        cd["last_ts"] = ev.ts
        if 0 < gap < 300:
            cd["play"] = cd.get("play", 0) + gap
            act = act_of(self.zone) if self.zone else None
            if act:
                pa = cd.setdefault("play_act", {})
                pa[str(act)] = pa.get(str(act), 0) + gap
        if ev.kind == "level" and ev.name == self.char:
            cd.setdefault("lvl_play", {})[str(ev.level)] = round(cd.get("play", 0))

    def pace_line(self, act: int) -> str:
        """« ⏱ Acte 1 : 42 min de jeu · 7 niv/h · niv 15 conseillé (≈ 1 h 10 de plus) »."""
        if not self.char:
            return ""
        cd = self.cdata()
        t = cd.get("play_act", {}).get(str(act), 0)
        if t < 60:
            return ""
        parts = [f"⏱ Acte {act} : {_dur(t)} de jeu"]
        lp = {int(k): v for k, v in cd.get("lvl_play", {}).items()}
        if self.level in lp:
            ref = [lv for lv in lp if lv <= self.level - 3]
            if ref:
                lv0 = max(ref)
                dt = lp[self.level] - lp[lv0]
                if dt > 0:
                    rate = (self.level - lv0) * 3600 / dt
                    parts.append(f"{rate:.1f} niv/h".replace(".", ","))
                    target = act_target_level(act)
                    if target and self.level < target and rate > 0:
                        parts.append(f"niv {target} dans ≈ {_dur((target - self.level) / rate * 3600)}")
        return " · ".join(parts)

    def _apply(self, ev: Event, live: bool) -> None:
        self._track_pace(ev)
        if ev.kind == "zone" and live and self.char:
            old_act, new_act = act_of(self.zone) if self.zone else None, act_of(ev.zone)
            if old_act and new_act and new_act == old_act + 1:
                t = self.cdata().get("play_act", {}).get(str(old_act), 0)
                if t > 300:
                    QTimer.singleShot(2500, lambda a=old_act, t=t: self._show_toast(advisor.Verdict(
                        "use", f"🏁 Acte {a} terminé", [f"En {_dur(t)} de jeu, au niveau {self.level}."])))
        if ev.kind == "zone":
            if self.fight and self.fight["zone"] == self.zone:
                self._boss_killed(live)  # on quitte la zone vivant pendant / après le combat
            self.killed = []
            self.zone, self.area_level = ev.zone, ev.area_level
            if self.char:
                seen = self.cdata().setdefault("seen", [])
                if ev.zone not in seen:
                    seen.append(ev.zone)
            self.zone_raw = ev.name or ev.zone
            act = act_of(ev.zone)
            if act is not None:
                self.last_act = act
            if ev.zone == "g1_1" and ev.area_level <= 2 and self.cursor > 3:
                self.cursor = 0  # nouveau personnage : la route recommence
            if ev.zone == "g1_1" and ev.area_level <= 1:
                self.alloc = []  # nouveau personnage : arbre vide
                self.new_char = True  # son nom arrive au premier niveau gagné
            self.area_name = ""
            n = self.route.next_position(self.cursor, ev.zone, frozenset(self.cdata().get("done_zones", [])))
            if n is not None:
                if live:
                    trace(f"zone {ev.zone} (niv {ev.area_level}) : étape {self.cursor + 1} → {n + 1}")
                self.cursor = n
            elif live:
                trace(f"zone {ev.zone} (niv {ev.area_level}) : étape {self.cursor + 1} inchangée")
            if live:
                self.stage_override = None  # revenir au suivi automatique en changeant de zone
                if is_town(ev.zone) and self.s.get("town_tips", True):
                    QTimer.singleShot(1500, self._town_toast)
        elif ev.kind == "area":
            self.area_name = ev.name
        elif ev.kind == "server":
            self.server_ip = ev.name
            self.pinger.set_target(ev.name)
        elif ev.kind == "connect":
            self.connect_ms = ev.level
        elif ev.kind == "speech":
            enc = encounters().get(self.zone) or {}
            bosses = set(enc.get("bosses", [])) | set(zone_bosses(self.zone)) | {n for s in self.route.steps if s.zone == self.zone
                                                   for n in bosses_in_step(s)}
            boss = _match_boss(ev.name, bosses)
            if boss:
                ev = Event("speech", name=boss, cls=ev.cls)  # nom de la route (« Kabala », pas « Kabala, Constrictor Queen »)
            if boss and ev.name not in self.killed:
                if live and not self.fight:
                    trace(f"combat : {ev.name} ({self.zone})")
                self.fight = {"boss": ev.name, "zone": self.zone, "last": time.time()}
            for mk in enc.get("markers", []):
                if mk.get("kill") and mk.get("speaker") == ev.name and ev.cls.startswith(mk.get("text", "~")):
                    if not self.fight:
                        self.fight = {"boss": (enc.get("bosses") or [""])[0], "zone": self.zone, "last": 0}
                    self._boss_killed(live)
        elif ev.kind == "passive":
            key = "wpts" if ev.name == "weapon" else "qpts"
            self.cdata()[key] = self.cdata().get(key, 0) + ev.points
            if ev.name != "weapon":  # le livre donne 2 lignes (points + set d'armes) : on ne compte qu'une fois
                self._credit_passive_quest()
            if live:
                self._show_toast(advisor.Verdict("use", f"📖 +{ev.points} point(s) de passif"
                                                 + (" (set d'armes)" if ev.name == "weapon" else ""),
                                                 ["Ouvre l'arbre (P) pour les placer."]))
        elif ev.kind == "reward":
            if ev.name == self.char or not self.char:
                got = self.cdata().setdefault("rewards", [])
                got.append(ev.cls)
                if live:
                    trace(f"récompense ({self.zone}) : {ev.cls}")
                self._mark_done()
                if self.fight and self.fight["zone"] == self.zone:
                    self._boss_killed(live)  # récompense pendant le combat = boss vaincu
                if live:
                    self._show_toast(advisor.Verdict("use", f"🎁 Récompense obtenue", [ev.cls]))
        elif ev.kind == "death":
            if ev.name == self.char:
                if live and self.fight:
                    trace(f"mort pendant le combat contre {self.fight['boss']}")
                self.fight = None  # mort : le combat ne compte pas
        elif ev.kind == "alloc":
            if ev.name not in self.alloc:
                self.alloc.append(ev.name)
            if live:
                self._alloc_toast(ev.name, ev.cls)
        elif ev.kind == "level":
            if ev.name != self.char:
                if self.char:
                    self.s["chars"].setdefault(self.char, {}).update({"cursor": self.cursor, "level": self.level,
                                                                     "alloc": self.alloc})
                saved = self.s["chars"].get(ev.name)
                if getattr(self, "new_char", False) and ev.level <= 3:
                    saved = None  # perso tout neuf (même nom qu'un ancien : on repart de zéro)
                    self.s["chars"][ev.name] = {"full": True}
                    self.alloc = []
                self.new_char = False
                if saved:
                    self.cursor = saved.get("cursor", self.cursor)
                    self.alloc = list(saved.get("alloc", self.alloc))
                self.char = ev.name
            self.level = ev.level
            self.s["chars"].setdefault(ev.name, {})["cls"] = ev.cls

    def _mark_done(self, zone: str = "") -> None:
        """Zone où le perso a obtenu une récompense / tué le boss : ses quêtes comptent comme faites."""
        z = zone or self.zone
        done = self.cdata().setdefault("done_zones", [])
        if z and z not in done:
            done.append(z)

    def toggle_quest(self, quest: str) -> None:
        """Clic sur une ligne de la liste de l'acte : cocher / décocher à la main
        (certaines récompenses ne laissent aucune trace dans le journal du jeu, ex. objet de Candlemass)."""
        act = act_of(self.zone) if self.zone else self.last_act
        st = next((st for st, q in self.act_checklist(act or self.last_act or 0) if q["quest"] == quest), None)
        if st is None:
            return
        self.cdata().setdefault("quest_done", {})[quest] = st != "done"
        trace(f"quête {'cochée' if st != 'done' else 'décochée'} à la main : {quest}")
        self.save()
        self.refresh()

    def _credit_passive_quest(self) -> None:
        """Points passifs reçus : trouver la quête qui les donne. Le livre est souvent lu en ville
        (ex. The Lost Lute : luth trouvé dans Ogham Farmlands, livre utilisé à Clearfell Encampment)."""
        done = set(self.cdata().get("done_zones", []))
        act = act_of(self.zone) if self.zone else None
        quests = [q for q in act_quests(act or self.last_act or 0) if q.get("type") == "passive_points"]
        if any(q.get("zone") == self.zone for q in quests):
            self._mark_done()
            return
        seen = self.cdata().get("seen", [])
        # seulement une zone déjà visitée et pas encore cochée ; la plus ancienne sur la route
        cands = [q for q in quests if q.get("zone") in seen and q["zone"] not in done]
        if not cands:
            return
        order = {s.zone: i for i, s in reversed(list(enumerate(self.route.steps)))}
        cands.sort(key=lambda q: order.get(q["zone"], 999))
        self._mark_done(cands[0]["zone"])

    def asc_points(self) -> int:
        """Points d'Ascendance déjà placés (chaque Trial réussi en donne 2)."""
        n = 0
        for s in self.alloc:
            num = passives.num_of(s)
            if num and passives.is_ascendancy(num):
                n += 1
        return n

    def trial_hint(self, act: Optional[int]):
        """Prochain Trial d'Ascendance à faire : (titre, détail, urgent) ou None. Sources : guides 1.0 (outputlag, cfnboost)."""
        n, lvl, act = self.asc_points(), self.level, act or 0
        done = set(self.cdata().get("done_zones", []))
        bal = [i for i, s in enumerate(self.route.steps) if s.zone == "g2_2"]
        balbala = "g2_2" in done or (bool(bal) and self.cursor > bal[0])
        if n < 1:
            if act >= 3 or (act == 2 and balbala):
                return ("Trial of the Sekhemas : 2 points d'Ascendance",
                        "Depuis The Ardura Caravan : entrée du Trial, utilise le Barya de Balbala (zone niv 22). "
                        "1 étage, boss Rattlecage. Sinon : Trial of Chaos à l'Acte 3.", act >= 3)
            if act == 2:
                return ("À venir : Barya de Balbala (Traitor's Passage)",
                        "Il ouvre le Trial of the Sekhemas → 2 points d'Ascendance.", False)
            return None
        if n < 3 and act >= 3 and lvl >= 36:
            return ("Points 3-4 : Trial of Chaos",
                    "Quête « The Trials of Chaos » (Acte 3) → The Temple of Chaos, zone niv 38. Ou un Barya à 2 étages.", False)
        if n < 5 and lvl >= 60:
            return ("Points 5-6 : Barya à 3 étages (niv 60)", "Ou Inscribed Ultimatum à 10 épreuves (niv 75).", False)
        if n < 7 and lvl >= 75:
            return ("Points 7-8 : Barya à 4 étages", "Ou le Trialmaster du Trial of Chaos.", False)
        return None

    def act_checklist(self, act: int) -> list[tuple[str, dict]]:
        """Bonus permanents de l'acte avec leur état : done / missed / here / todo."""
        done = set(self.cdata().get("done_zones", []))
        manual = self.cdata().get("quest_done", {})  # coché / décoché à la main (clic sur la ligne)
        out = []
        for q in act_quests(act):
            z = q.get("zone")
            if manual.get(q["quest"]) is True or (z and z in done and manual.get(q["quest"]) is not False):
                st = "done"
            elif z and z == self.zone:
                st = "here"
            else:
                idx = [i for i, s in enumerate(self.route.steps) if s.zone == z]
                passed = bool(idx) and max(idx) < self.cursor
                seen = z in self.cdata().get("seen", [])
                st = ("missed" if seen else "unknown") if passed else "todo"
            out.append((st, q))
        return out

    GEM_TYPE_FR = {"Attack": "Attaque", "Spell": "Sort", "Support": "Gemme de soutien", "Buff": "Buff (réserve de Spirit)",
                   "Minion": "Serviteur / compagnon", "Warcry": "Cri de guerre", "Mark": "Marque", "Totem": "Totem",
                   "Banner": "Bannière", "Blocking": "Blocage", "Command": "Ordre", "Trigger": "Déclencheur"}

    def gem_card(self, name: str):
        """Fiche affichée au survol d'un nom de gemme : ce qu'elle fait + son rôle dans le build."""
        from .ui import GOLD, MUTED, SPIRIT, SUPPORT, TEXT, esc
        inf = gems.info(name)
        if not inf:
            return None
        kind = inf.get("t", "")
        color = SUPPORT if kind == "Support" else (SPIRIT if kind == "Buff" else GOLD)
        lines = []
        bits = [self.GEM_TYPE_FR.get(kind, kind)]
        if inf.get("tags"):
            bits.append(inf["tags"])
        lines.append(f"<span style='color:{MUTED}'>{esc(' · '.join(b_ for b_ in bits if b_))}</span>")
        req = " · ".join(f"{v} {k}" for k, v in zip(("Str", "Dex", "Int"), inf.get("r", [])) if v)
        extra = " · ".join(x for x in (f"Arme : {inf['w']}" if inf.get("w") else "", f"Attributs : {req}" if req else "") if x)
        if extra:
            lines.append(f"<span style='color:{MUTED}'>{esc(extra)}</span>")
        desc = inf.get("fr") or inf.get("d") or ""
        if desc:
            lines.append(f"<span style='color:{TEXT}'>{esc(glossaire.fix_fr(desc))}</span>")
        lex = glossaire.lexique_in(inf.get("d", ""), 4)
        if lex:
            lines.append(f"<b style='color:{SUPPORT}'>📘 Mots du jeu</b>")
            lines += [f"<span style='color:{MUTED}'><b>{esc(n_)}</b> : {esc(d_)}</span>" for n_, d_ in lex]
        b = self.build
        if b:
            idx = self._stage_idx()
            st = b.stages[idx] if idx is not None else None
            role = []
            if st:
                for g in st.groups:
                    if g.main == name:
                        role.append("Soutiens : " + (", ".join(g.supports) if g.supports else "aucun"))
                    elif name in g.supports:
                        role.append(f"À lier à : {g.main}")
            used = [i for i, s_ in enumerate(b.stages)
                    if any(g.main == name or name in g.supports for g in s_.groups)]
            if used and (idx is None or idx not in used):
                fut = [i for i in used if idx is None or i > idx]
                role.append(("Arrive à l'étape : " + b.stages[fut[0]].title) if fut
                            else "Plus utilisée par le build à cette étape")
            elif not used:
                role.append("Pas dans ce build")
            tips = [n for n in (st.notes if st else []) if name in n.en][:3]
            if role or tips:
                lines.append(f"<b style='color:{GOLD}'>Dans ton build</b>")
                lines += [f"<span style='color:{TEXT}'>• {esc(r_)}</span>" for r_ in role]
                lines += [f"<span style='color:#cfc7b6'>• {esc(glossaire.fix_fr(n.text))}</span>" for n in tips]
        return name, color, "<br>".join(lines)

    def _show_ping(self) -> None:
        avg, loss, ip = self.pinger.state()
        self.overlay.show_ping(avg, loss, getattr(self, "connect_ms", 0), bool(ip))

    def _intro_notes(self, b: Build, idx: int) -> list:
        """Onglet Build : plan du build (où on en est), points forts / faibles sur 2 lignes, phrases courtes."""
        out: list = []
        # 1) plan : étapes fusionnées quand les compétences principales ne changent pas
        rows: list[list] = []
        for i, st in enumerate(b.stages):
            mains = [g.main for g in st.groups if not (g.main_id and gems.is_spirit(g.main_id))][:2]
            key = tuple(mains)
            if rows and rows[-1][1] == key:
                rows[-1][0].append(i)
            else:
                rows.append([[i], key])
        if len(rows) > 1:
            lines = []
            for ids, key in rows:
                acts = sorted({a for i in ids for a in b.stages[i].acts})
                camp = [a for a in acts if a != ENDGAME]
                when = ("Acte " + str(camp[0]) if len(camp) == 1 else f"Actes {camp[0]}-{camp[-1]}") if camp else ""
                if ENDGAME in acts:
                    when = (when + " + maps") if when else f"Maps · {b.stages[ids[0]].name}"
                if not when:
                    when = b.stages[ids[0]].name
                cur = idx in ids
                past = idx is not None and ids[-1] < idx
                col = GOLD_HTML if cur else ("#7d766a" if past else "#cfc7b6")
                mark = "➤ " if cur else ("✓ " if past else "")
                skills = " + ".join(key) or b.stages[ids[0]].name
                lines.append(f"<span style='color:{col}'>{mark}<b>{when}</b> : {skills}</span>")
            out.append(Note("<b>Plan du build</b><br>" + "<br>".join(lines), cat="intro", html=True))
        # 2) points forts / faibles
        pros = [n for n in b.notes if n.kind == "pro"]
        cons = [n for n in b.notes if n.kind == "con"]
        rest = [n for n in b.notes if n.kind not in ("pro", "con")]
        if not pros and not cons:  # ancien import : les puces courtes de la fin sont les points forts/faibles
            short = [n for n in rest if len(n.en) < 70 and not n.en.rstrip().endswith(".")]
            rest = [n for n in rest if n not in short]
            pros = short

        def fr(n):
            return glossaire.phrase(n.en) or glossaire.fix_fr(n.text)
        if pros:
            label = "Points forts" if cons else "Points clés"
            out.append(Note(f"<b style='color:#7fd18b'>✅ {label} :</b> " + " · ".join(_esc(fr(n)) for n in pros),
                            cat="intro", html=True))
        if cons:
            out.append(Note("<b style='color:#e0904a'>❌ Points faibles :</b> " + " · ".join(_esc(fr(n)) for n in cons),
                            cat="intro", html=True))
        # 3) le texte du guide, une phrase par puce
        for n in rest:
            for s in glossaire.sentences(glossaire.fix_fr(n.text)):
                out.append(Note(n.en, s, n.warn, "intro"))
        return out

    def _skip_done_step(self) -> None:
        """Au lancement : si le boss de l'étape affichée est déjà noté vaincu, passer à l'étape suivante."""
        if not self.route.steps or not self.char:
            return
        st = self.route.steps[self.cursor]
        if (not st.is_town and bosses_in_step(st) and st.zone in self.cdata().get("done_zones", [])
                and self.cursor + 1 < len(self.route)):
            trace(f"lancement : boss de l'étape {self.cursor + 1} déjà vaincu → étape {self.cursor + 2}")
            self.cursor += 1

    def cdata(self) -> dict:
        """Données du personnage en cours (points de quête, récompenses…)."""
        return self.s["chars"].setdefault(self.char or "?", {})

    def unspent_points(self) -> int:
        """Points de passif gagnés mais pas placés (seulement si on suit le perso depuis sa création)."""
        d = self.cdata()
        if not d.get("full") or not self.level:
            return 0
        spent = sum(1 for s in self.alloc if not s.startswith("Ascendancy"))
        return max(0, (self.level - 1) + d.get("qpts", 0) + d.get("wpts", 0) - spent)

    def level_hint(self) -> str:
        """Conseil selon l'écart entre ton niveau et celui de la zone."""
        if not self.level or not self.area_level or self.area_level >= 65 or (self.zone or "").endswith("_town"):
            return ""
        safe = 3 + self.level // 16
        diff = self.level - self.area_level
        if diff < -2:
            return f"⚠ Zone niv {self.area_level}, tu es niv {self.level} : monstres plus forts, joue prudemment."
        if diff > safe:
            return f"⏩ Tu dépasses la zone de {diff} niveaux : l'XP baisse, avance dans la route."
        return ""

    # ------------------------------------------------------------------ boss
    def _boss_killed(self, live: bool) -> None:
        """Boss vaincu : si c'était le dernier boss de l'étape, on passe à l'étape suivante."""
        f, self.fight = self.fight, None
        if not f or f["boss"] in self.killed:
            return
        self.killed.append(f["boss"])
        self._mark_done(f["zone"])
        before = self.cursor
        step = self.route.steps[self.cursor] if self.route.steps else None
        if step and step.zone == f["zone"]:
            names = bosses_in_step(step)
            if not names or names[-1] == f["boss"] or f["boss"] not in names:
                if self.cursor + 1 < len(self.route):
                    self.cursor += 1
        if live:
            trace(f"boss vaincu : {f['boss']} ({f['zone']}) : étape {before + 1} → {self.cursor + 1}")
            self._show_toast(advisor.Verdict("use", f"✔ {f['boss']} vaincu", ["Étape suivante affichée.",
                                                                              "Erreur ? F6 pour revenir."]))

    def _check_fight(self) -> None:
        """Le boss ne parle plus depuis 20 s et tu es vivant : on le considère vaincu."""
        if self.fight and self.fight.get("last") and time.time() - self.fight["last"] > 20:
            self._boss_killed(True)
            self.save()
            self.refresh()

    # ------------------------------------------------------------------ arbre de passifs
    def _tree_state(self):
        """(étape du build, points du guide pris, prochains points, points hors guide, prochain d'ascendance)."""
        idx = self._stage_idx()
        if not self.build or idx is None:
            return None
        st = self.build.stages[idx]
        if not st.passives:
            return None
        taken = {passives.num_of(s) for s in self.alloc}
        guide = set(st.passives) | set(st.asc)
        done = [n for n in st.passives if n in taken]
        todo = [n for n in st.passives if n not in taken]
        off = [s for s in self.alloc if passives.num_of(s) not in guide]
        asc_todo = [n for n in st.asc if n not in taken]
        return st, done, todo, off, asc_todo

    ATTR_FR = {"Str": "Force", "Dex": "Dextérité", "Int": "Intelligence"}

    def _pinfo(self, st, num: str) -> tuple[str, str, str]:
        """(nom, effet, type) d'un point ; pour un point « Attribute », l'attribut choisi par le guide."""
        a = st.attrs.get(num)
        if a:
            return f"+5 {self.ATTR_FR[a]}", f"Point « Attribute » : choisis {self.ATTR_FR[a]}", "attr"
        return passives.name(num), passives.stats(num), passives.kind(num)

    def _stage_changed(self, idx: Optional[int]) -> None:
        """Nouvelle étape de gemmes (nouvel acte, niveau…) : bulle avec ce qui change."""
        prev = getattr(self, "_last_stage", None)
        key = (id(self.build), idx)
        self._last_stage = key
        if prev is None or prev == key or prev[0] != key[0] or idx is None or prev[1] is None:
            return  # 1er affichage ou changement de build : pas de bulle
        if self.stage_override is not None:
            return  # changement manuel (F6/F7 sur les gemmes)
        old, new = self.build.stages[prev[1]], self.build.stages[idx]
        old_main = {g.main for g in old.groups}
        old_sup = {s for g in old.groups for s in g.supports}
        lines = []
        for g in new.groups:
            if g.main not in old_main:
                lines.append(f"Nouvelle : {g.main}" + (f" ({', '.join(g.supports)})" if g.supports else ""))
            else:
                add = [s for s in g.supports if s not in old_sup]
                if add:
                    lines.append(f"{g.main} : + {', '.join(add)}")
        gone = [m for m in old_main if m not in {g.main for g in new.groups}]
        if gone:
            lines.append(f"Plus utilisée(s) : {', '.join(gone)}")
        if lines:
            self._show_toast(advisor.Verdict("later", f"💎 Gemmes : {new.title}", lines[:7]))

    def _alloc_toast(self, sid: str, label: str) -> None:
        ts = self._tree_state()
        if not ts:
            return
        st, done, todo, _off, asc_todo = ts
        num = passives.num_of(sid)
        nm = passives.name(num) if num else label
        if num in st.passives or num in st.asc:
            lines = [f"Point {len(done)}/{len(st.passives)} du guide."]
            if todo:
                lines.append(f"Prochain : {self._pinfo(st, todo[0])[0]}")
            if num in st.attrs:
                lines.insert(0, f"Attribut du guide : {self.ATTR_FR[st.attrs[num]]}.")
            v = advisor.Verdict("use", f"✔ Bon point : {nm}", lines)
        else:
            lines = ["Ce point n'est pas dans l'arbre du guide."]
            if todo:
                lines.append(f"Le guide prend : {self._pinfo(st, todo[0])[0]}")
            lines.append("Tu pourras le rembourser plus tard (respec).")
            v = advisor.Verdict("no", f"✘ Hors guide : {nm}", lines)
        self._show_toast(v)

    def _show_toast(self, v) -> None:
        g = self.overlay.geometry()
        screen = QGuiApplication.screenAt(g.center()) or QGuiApplication.primaryScreen()
        x = g.left() - 370 if g.left() - 370 > screen.geometry().left() else g.right() + 10
        self.toast.show_verdict(v, QPoint(x, g.top()))

    # ------------------------------------------------------------------ actions
    def move_step(self, d: int) -> None:
        new = max(0, min(len(self.route) - 1, self.cursor + d))
        trace(f"F6/F7 (manuel) : étape {self.cursor + 1} → {new + 1}")
        self.cursor = new
        self.save()
        self.refresh()

    def move_stage(self, d: int) -> None:
        if not self.build:
            return
        cur = self._stage_idx()
        if cur is None:
            cur = 0
        self.stage_override = max(0, min(len(self.build.stages) - 1, cur + d))
        if self._in_endgame():  # en endgame, on retient l'étape choisie (Thorns Swap, Red Maps…)
            self.s.setdefault("endgame_stage", {})[self.s.get("active_build", "")] = self.stage_override
            self.save()
        self.refresh()

    def _in_endgame(self) -> bool:
        return bool(self.zone) and act_of(self.zone) is None and self.area_level >= 65

    def toggle_visible(self) -> None:
        self.visible_wanted = not self.visible_wanted
        self._check_foreground()

    def toggle_edit(self) -> None:
        on = not self.overlay.edit_mode
        self.overlay.set_edit_mode(on)
        winutil.set_click_through(int(self.overlay.winId()), not on)
        if on:
            self.visible_wanted = True
            self.overlay.show()
            self.overlay.raise_()
            self.overlay.activateWindow()
        self.refresh()

    def toggle_compact(self) -> None:
        self.s["compact"] = not self.s.get("compact")
        self.save()
        self.refresh()

    def _set_hotkeys(self, on: bool) -> None:
        """F6…F11 sont réservées pour tout Windows : on ne les prend que quand PoE2 (ou l'overlay) est devant,
        sinon on les rend aux autres programmes (un F9 dans un autre jeu ne doit rien ouvrir)."""
        if on == self._hk_on:
            return
        self._hk_on = on
        if on:
            failed = [name for name, cb in self._hk_defs if not self.hotkeys.register(name, cb)]
            if failed:
                trace(f"raccourcis déjà pris par un autre programme : {failed}")
        else:
            self.hotkeys.unregister_all()

    def _check_foreground(self) -> None:
        in_game = winutil.game_in_front()
        if self.overlay.edit_mode and not in_game and not self.dialog.isVisible():
            self.toggle_edit()  # on est parti du jeu : on quitte le mode réglage
        self._set_hotkeys(in_game or self.overlay.edit_mode or self.dialog.isVisible())
        show = self.visible_wanted
        if show and self.s.get("auto_hide", True) and not self.overlay.edit_mode and not self.dialog.isVisible():
            show = winutil.game_in_front()
        if show and not self.overlay.isVisible():
            self.overlay.show()
            winutil.set_click_through(int(self.overlay.winId()), not self.overlay.edit_mode)
            self.overlay._hot = None
        elif not show and self.overlay.isVisible():
            self.overlay.hide()

    def _clipboard(self) -> None:
        text = QGuiApplication.clipboard().text()
        if not text or "Item Class:" not in text or not winutil.game_in_front():
            return  # copie faite hors de PoE2 : on ne fait rien
        now = time.time()
        last = getattr(self, "_last_clip", ("", 0.0))
        self._last_clip = (text, now)
        if text == last[0] and now - last[1] < 4 and self._mark_worn(text):
            return  # 2e Ctrl+C sur le même objet : noté comme porté
        v = advisor.check_gem(text, self.build, self._stage_idx(), self.level) or self._check_item(text)
        if not v:
            return
        self._show_toast(v)

    def _town_toast(self) -> None:
        tips = self.town_reminders()
        if tips:
            self._show_toast(advisor.Verdict("later", "🏘 En ville : pense à…", tips))

    def town_reminders(self) -> list[str]:
        """Ce qu'il faut penser à faire en ville (bulle à chaque entrée en ville)."""
        out: list[str] = []
        if (n := self.unspent_points()) > 0:
            out.append(f"📖 {n} point(s) de passif à placer (touche P)")
        worn = self.cdata().get("worn", {}) if self.char else {}
        boots = worn.get("Boots")
        if not boots or not boots.get("ms"):
            out.append("👢 Regarde les marchands : bottes avec vitesse de déplacement"
                       + ("" if boots else " (Ctrl+C ×2 sur tes bottes pour que je le sache)"))
        weak = [(v.get("ok", 0) / v["tot"], k) for k, v in worn.items() if v.get("tot")]
        if weak:
            r, k = min(weak)
            if r < 0.5:
                out.append(f"🛡 Point faible : {statprio.SLOT_FR.get(k, k)} ({worn[k].get('ok', 0)}/{worn[k]['tot']} stats voulues)")
        idx = self._stage_idx()
        if self.build and idx is not None:
            for nt in self.build.stages[idx].notes:
                if not re.search(r"respec", nt.en, re.I):
                    continue
                lvls = [int(x) for x in re.findall(r"level (\d+)", nt.en, re.I)]
                if not lvls or self.level >= max(lvls) or max(lvls) - self.level > 20:
                    continue
                gold = re.search(r"([\d,.]+)\s*Gold", nt.en)
                if gold:
                    out.append(f"💰 Respec au niveau {max(lvls)} : garde environ {gold.group(1)} Gold")
                else:
                    out.append("💰 " + glossaire.fix_fr(nt.text))
                break
        act = act_of(self.zone) if self.zone else None
        if act:
            missed = [q for st, q in self.act_checklist(act) if st == "missed"]
            if missed:
                out.append("? Bonus pas détecté (clic sur la ligne si fait) : " + " · ".join(f"{q['quest'].split(' (')[0]} ({q['area']})" for q in missed[:2]))
        trial = self.trial_hint(act)
        if trial:
            out.append("⚔ " + trial[0])
        return out[:6]

    def _mark_worn(self, text: str) -> bool:
        """Retient l'objet comme « porté » pour son emplacement (sert de point de comparaison)."""
        slots = statprio.item_slots(text)
        idx = self._stage_idx()
        if not slots or not self.char:
            return False
        prio = self.build.stages[idx].prio if self.build and idx is not None else {}
        res = statprio.check(text, prio)
        name = res[0] if res else text.splitlines()[2] if len(text.splitlines()) > 2 else "?"
        rows = res[2] if res else []
        vals = {lab: val for lab, has, _r, val in rows if has}
        cat = statprio.category(slots)
        self.cdata().setdefault("worn", {})[cat] = {"name": name, "vals": vals, "ms": _move_speed(text),
                                                    "ok": sum(1 for r in rows if r[1]), "tot": len(rows)}
        self.save()
        slot = statprio.SLOT_FR.get(slots[0], cat)
        self._show_toast(advisor.Verdict("use", f"📌 Noté comme porté : {slot}",
                                         [name, "Les prochains objets de cet emplacement seront comparés à lui."]))
        return True

    def _check_item(self, text: str):
        """Équipement copié : stats prioritaires du build pour cet emplacement, présentes ou non."""
        idx = self._stage_idx()
        if not self.build or idx is None:
            return None
        res = statprio.check(text, self.build.stages[idx].prio)
        if not res:
            return None
        name, slots, rows = res
        req_ok = all(has for _l, has, r, _v in rows if r)
        n_ok = sum(1 for _l, has, _r, _v in rows if has)
        worn = self.cdata().get("worn", {}).get(statprio.category(slots)) if self.char else None
        if worn and worn.get("name") == name:
            worn = None  # c'est l'objet porté lui-même
        better = worse = 0
        lines = []
        for lab, has, r, val in rows[:9]:
            line = ("✓ " if has else "✗ ") + lab + (f" : {val:g}" if has and val else "") + (" (indispensable)" if r else "")
            if worn:
                old = worn.get("vals", {}).get(lab, 0)
                new = val if has else 0
                if new > old:
                    better += 1 + r
                    line += f"  ▲ (porté {old:g})"
                elif new < old:
                    worse += 1 + r
                    line += f"  ▼ (porté {old:g})"
            lines.append(line)
        lines.append(f"{n_ok}/{len(rows)} stats voulues par le build ({self.build.stages[idx].title}).")
        if "Boots" in slots and not _move_speed(text):
            lines.append("⚠ Pas de vitesse de déplacement sur ces bottes.")
        kind = "use" if req_ok and n_ok * 2 >= len(rows) else ("later" if req_ok else "no")
        if worn:
            if better > worse:
                lines.append(f"➜ MIEUX que ton objet porté ({worn.get('name', '')})")
                kind = "use"
            elif worse > better:
                lines.append(f"➜ MOINS BIEN que ton objet porté ({worn.get('name', '')})")
                kind = "no"
            else:
                lines.append(f"➜ Équivalent à ton objet porté ({worn.get('name', '')})")
        else:
            lines.append("Astuce : Ctrl+C deux fois sur ton objet porté pour comparer.")
        slot = statprio.SLOT_FR.get(slots[0], slots[0])
        return advisor.Verdict(kind, f"🛡 {slot} : {name}"[:70], lines)

    def _make_tray(self) -> None:
        """Icône près de l'horloge : montre que l'overlay tourne (il est caché hors du jeu) + menu."""
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
        from PySide6.QtWidgets import QMenu, QSystemTrayIcon
        from .version import VERSION
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        pm = QPixmap(64, 64)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(QColor("#1c1a17"))
        p.setPen(QColor("#d4a94e"))
        p.drawEllipse(3, 3, 58, 58)
        f = QFont("Segoe UI", 22)
        f.setBold(True)
        p.setFont(f)
        p.drawText(pm.rect(), Qt.AlignCenter, "P2")
        p.end()
        self.tray = QSystemTrayIcon(QIcon(pm), self.qapp)
        self.tray.setToolTip(f"PoE2 Compagnon {VERSION} — s'affiche quand PoE2 est au premier plan")
        menu = QMenu()
        menu.addAction("Builds et réglages…", self.show_settings)
        menu.addSeparator()
        menu.addAction("Quitter l'overlay", self.quit)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda r: self.show_settings() if r == QSystemTrayIcon.Trigger else None)
        self.tray.show()
        if not winutil.game_in_front():
            self.tray.showMessage("PoE2 Compagnon est lancé",
                                  "Il apparaît quand PoE2 est au premier plan. "
                                  "Clic sur l'icône P2 (près de l'horloge) : builds et réglages.",
                                  QSystemTrayIcon.Information, 6000)

    def quit(self) -> None:
        if getattr(self, "tray", None):
            self.tray.hide()
        self.save()
        self.translator.save()
        self.hotkeys.unregister_all()
        self.qapp.quit()

    # ------------------------------------------------------------------ affichage
    def _stage_idx(self) -> Optional[int]:
        if not self.build:
            return None
        if self.stage_override is not None:
            return self.stage_override
        act = act_of(self.zone) if self.zone else None
        if act is None:
            if self.area_level >= 65 or (self.last_act is None and self.level >= 65):
                saved = self.s.get("endgame_stage", {}).get(self.s.get("active_build", ""))
                if isinstance(saved, int) and 0 <= saved < len(self.build.stages):
                    return saved
                return self.build.stage_for_act(ENDGAME)
            act = self.last_act or (self.route.steps[self.cursor].act if self.route.steps else 1)
        area_idx: dict[str, int] = {}
        for i, s in enumerate(self.route.steps):
            area_idx.setdefault(s.area, i)
        act_steps = [i for i, s in enumerate(self.route.steps) if s.act == act]
        progress = ((self.cursor - act_steps[0]) / len(act_steps)) if act_steps and act_steps[0] <= self.cursor else 0.0
        return self.build.stage_for(act, self.level, self.cursor, area_idx, max(0.0, min(progress, 0.999)))

    def refresh(self) -> None:
        o = self.overlay
        b = self.build
        step = self.route.steps[self.cursor] if self.route.steps else None
        act = act_of(self.zone) if self.zone else None
        in_campaign = act is not None or (not self.zone and step is not None)
        shown_act = act if act is not None else (self.last_act if self.area_level < 65 else None)
        area = (self.route.area_name(self.zone) or self.area_name
                or pretty_zone(getattr(self, "zone_raw", self.zone)))
        off_route = (bool(self.zone) and act is not None and self.route.first_index(self.zone) is None
                     and not (step and self.zone in SUBZONES.get(step.zone, ())))
        act_txt = (f"Acte {shown_act}" if shown_act else "Endgame") if self.zone else ""
        o.compact = bool(self.s.get("compact"))
        o.show_header(b.name if b else "", self.char, self.level, act_txt, area, self.area_level,
                      self.level_hint(), self.unspent_points())

        if in_campaign and step:
            nxts = [f"{s.area}" + (f" (niv {zone_level(s.zone)})" if zone_level(s.zone) else "")
                    + f" — {''.join(t for t, _ in s.parts(fr=True))}"
                    for s in self.route.steps[self.cursor + 1:self.cursor + 3]]
            tip = zone_tips().get(step.zone, "") if step.zone == self.zone or not self.zone else ""
            act_steps = [s for s in self.route.steps if s.act == step.act]
            pos = f"acte {step.act} : {act_steps.index(step) + 1}/{len(act_steps)}" if step in act_steps else ""
            o.show_step(step.parts(fr=True), nxts, tip, passive_books(step), pos,
                        generic_rewards(step) if not (b and b.quests) else [], fixed_rewards(step), off_route)
        else:
            o.show_step([], [], "", [], "", [])

        if in_campaign and (shown_act or (step and step.act)):
            a_ = shown_act or step.act
            items = [(st, q["area"], q["quest"].split(" (")[0], short_reward(q), q.get("tip_fr", ""), q["quest"])
                     for st, q in self.act_checklist(a_)]
            if a_ == 2:
                items.append(("done" if self.asc_points() >= 1 else ("here" if self.zone == "g2_town" else "todo"),
                              "The Ardura Caravan", "Trial of the Sekhemas", "+2 points d'Ascendance",
                              "Barya de Balbala ; 1 étage, boss Rattlecage", ""))
            o.show_act(a_, act_target_level(a_), items, self.pace_line(a_))
        else:
            o.show_act(0, None, [])

        here = advisor.build_rewards_here(b, self.route, step if in_campaign else None, self.zone)
        o.show_rewards(here, advisor.act_rewards(b, shown_act) if shown_act else [], shown_act)

        passives.set_class(self.s["chars"].get(self.char, {}).get("cls", "") or (b.cls if b else ""))
        trial = self.trial_hint(shown_act if in_campaign else None) or ()
        if trial and self.char and self.cdata().get("trial_toast") != trial[0]:  # bulle une seule fois par palier
            self.cdata()["trial_toast"] = trial[0]
            if getattr(self, "_ready", False):
                self._show_toast(advisor.Verdict("later", "⚔ " + trial[0], [trial[1]]))
        ts = self._tree_state()
        if ts:
            st_, done, todo, off, asc_todo = ts
            att: dict[str, int] = {}
            for n in st_.passives:
                if n in st_.attrs:
                    att[st_.attrs[n]] = att.get(st_.attrs[n], 0) + 5
            att_line = " · ".join(f"+{v} {k}" for k, v in sorted(att.items(), key=lambda kv: -kv[1]))
            if todo:
                o.show_compact_tree(f"🌳 Prochain n°{st_.passives.index(todo[0]) + 1} : {self._pinfo(st_, todo[0])[0]}")
            o.show_tree(len(done), len(st_.passives), [self._pinfo(st_, n) for n in todo[:4]],
                        len(off), passives.name(asc_todo[0]) if asc_todo else "", att_line,
                        st_.passives.index(todo[0]) + 1 if todo else 0, trial)
        else:
            o.show_tree(0, 0, [], 0, "", trial=trial)
        idx = self._stage_idx()
        self._stage_changed(idx)
        if b and idx is not None:
            st = b.stages[idx]
            spirit = {g.main for g in st.groups if g.main_id and gems.is_spirit(g.main_id)}
            o.show_gems(f"{st.title}  ({idx + 1}/{len(b.stages)})", st.groups, spirit, self.stage_override is None)
            now, other = advisor.notes_now(st, self.level)
            mains = [g.main for g in st.groups]
            act_now = shown_act or 7  # hors campagne : toutes les astuces d'acte sont passées

            def rank(n):  # astuces de l'acte en cours d'abord, celles des actes futurs à la fin
                acts = [int(x) for x in re.findall(r"\bActs? (\d)", n.en)]
                a = 0 if act_now in acts else (2 if acts and min(acts) > act_now else 1)
                g = 0 if n.cat == "skills" and any(m in n.en for m in mains) else 1
                return (a, g)
            other.sort(key=rank)
            o.terms = sorted({x for s_ in b.stages for g_ in s_.groups for x in [g_.main, *g_.supports]}
                             | set(b.terms), key=len, reverse=True)
            prio_notes = []
            for slot in statprio.SLOT_ORDER:
                if slot in st.prio and (txt := statprio.summary(st.prio, slot)):
                    prio_notes.append(Note(f"{statprio.SLOT_FR[slot]} : {txt}", cat="equipment", html=True))
            o.show_tips(now, self._intro_notes(b, idx) + prio_notes + other)
        else:
            o.show_gems("aucun build", [], set(), True)
            o.show_tips([], [])
        o.set_footer(self.s["keys"])
        o.set_compact(bool(self.s.get("compact")))


def pretty_zone(code: str) -> str:
    """'mapicecave' → 'Ice Cave' ; 'hideoutdreadnought' → 'Hideout Dreadnought'."""
    import re
    raw = code
    for prefix, label in (("map", ""), ("hideout", "Hideout ")):
        if raw.lower().startswith(prefix):
            rest = raw[len(prefix):]
            return (label + re.sub(r"(?<=[a-z])(?=[A-Z])", " ", rest).replace("_", " ")).strip().title()
    return raw.replace("_", " ").title()


def _dur(sec: float) -> str:
    """3720 → « 1 h 02 » ; 540 → « 9 min »."""
    m = int(sec // 60)
    return f"{m // 60} h {m % 60:02d}" if m >= 60 else f"{m} min"


def _move_speed(text: str) -> float:
    """% de vitesse de déplacement de l'objet (0 si aucune)."""
    m = re.search(r"(\d+)% increased Movement Speed", text)
    return float(m.group(1)) if m else 0.0


# Zones annexes qui font partie d'une étape (pas « hors route ») : tombeaux du cimetière (Consort, Praetor)
SUBZONES = {"g1_7": ("g1_8", "g1_9")}

# Nom du boss en combat quand il diffère du nom de la route (même personnage, autre forme)
BOSS_ALIASES = {"Lachlann of Endless Lament": "Lachlann"}


def _match_boss(speaker: str, bosses: set) -> str:
    """Le dialogue vient-il d'un boss de la zone ?
    Nom exact, nom suivi d'une virgule (« Kabala, Constrictor Queen » pour « Kabala ») ou alias connu.
    Pas de « Lachlann the Lost » : c'est le PNJ qui donne la quête, pas le boss."""
    if speaker in bosses:
        return speaker
    alias = BOSS_ALIASES.get(speaker)
    if alias in bosses:
        return alias
    for b in bosses:
        if b and len(b) >= 4 and speaker.startswith(b + ","):
            return b
    return ""


def _log_file(name: str, text: str, limit: int = 500_000) -> None:
    """Ajoute une ligne horodatée dans userdata/<name> (fichier remis à zéro au-delà de `limit` octets)."""
    try:
        p = USER / name
        if p.is_file() and p.stat().st_size > limit:
            p.replace(p.with_suffix(".old.log"))
        with open(p, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text.rstrip() + "\n")
    except OSError:
        pass


def trace(text: str) -> None:
    """Journal de suivi (pourquoi l'étape a bougé…) : userdata/suivi.log — sert à diagnostiquer."""
    _log_file("suivi.log", text)


def _excepthook(kind, value, tb) -> None:
    """Erreur inattendue : on la note dans userdata/erreurs.log au lieu de la perdre (pythonw n'a pas de console)."""
    _log_file("erreurs.log", "".join(traceback.format_exception(kind, value, tb)))


_MUTEX = None


def _single_instance() -> bool:
    """Un seul overlay à la fois (verrou Windows nommé, libéré à la fermeture)."""
    global _MUTEX
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        k32.CreateMutexW.restype = ctypes.c_void_p
        _MUTEX = k32.CreateMutexW(None, False, "Local\\PoE2CompagnonOverlay" + __import__("os").environ.get("POE2C_TEST", ""))
        return k32.GetLastError() != 183  # 183 = ERROR_ALREADY_EXISTS
    except (AttributeError, OSError):
        return True


def main() -> int:
    USER.mkdir(parents=True, exist_ok=True)
    sys.excepthook = _excepthook
    if "--import" in sys.argv:  # import en ligne de commande : python -m compagnon --import <lien>
        url = sys.argv[sys.argv.index("--import") + 1]
        b = importers.import_url(url, print)
        importers.translate_build(b, Translator(USER / "translations.json"), print)
        print("Enregistré :", b.save(BUILDS))
        return 0
    if not _single_instance():  # un overlay tourne déjà (démarrage Windows + Lancer.bat, par exemple)
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(
                None, "PoE2 Compagnon est déjà lancé.\n\nIl apparaît quand PoE2 est au premier plan.\n"
                "Son icône « P2 » est près de l'horloge (flèche ^ si elle est cachée) : "
                "clic pour les builds, clic droit pour quitter.", "PoE2 Compagnon", 0x40 | 0x10000)
        except (AttributeError, OSError):
            pass
        return 0
    QApplication.setQuitOnLastWindowClosed(False)
    qapp = QApplication(sys.argv)
    app = App(qapp)  # noqa: F841 (garde la référence)
    return qapp.exec()
