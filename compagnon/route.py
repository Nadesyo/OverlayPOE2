"""Route de campagne : étapes dans l'ordre, pour ne jamais revenir deux fois au même endroit.

Données et logique d'avancement reprises de POE2 Saegida (MIT) : data/default_en.csv, zone_tips_en.json,
quest_passives_en.json, rewards_en.json.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Optional

from .gems import norm
from .gems import DATA

_ACT = re.compile(r"^([gp])(\d+)_")
_VER = re.compile(r"^\[(1\.0|0\.x)\]\s*")
INTERLUDE_START = "Mount Kriar"


def is_town(zone: str) -> bool:
    return zone.lower().endswith("_town")


def act_of(zone: str) -> Optional[int]:
    """Numéro d'acte d'un code de zone ('g3_town' → 3). None hors campagne (cartes, repaire…)."""
    m = _ACT.match(zone.lower())
    if not m or m.group(1) != "g":
        return None
    return int(m.group(2))


@dataclass
class Step:
    index: int
    zone: str
    area: str
    text: str

    @property
    def is_town(self) -> bool:
        return is_town(self.zone)

    @property
    def act(self) -> int:
        return act_of(self.zone) or 0

    def parts(self, fr: bool = False) -> list[tuple[str, bool]]:
        """Texte découpé en morceaux (texte, mis_en_évidence) pour l'affichage (fr=True : version française)."""
        out = []
        text = (route_fr().get(self.text) or self.text) if fr else self.text
        for piece in re.split(r"(「[^」]*」)", text):
            if piece.startswith("「"):
                out.append((piece[1:-1], True))
            elif piece:
                out.append((piece, False))
        return out


class Route:
    def __init__(self, steps: list[Step]):
        self.steps = steps

    def __len__(self) -> int:
        return len(self.steps)

    @classmethod
    def default(cls) -> "Route":
        text = (DATA / "default_en.csv").read_text(encoding="utf-8")
        lines = [ln for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]
        steps: list[Step] = []
        for ln in lines[1:]:  # la 1re ligne = en-têtes ; le texte peut contenir des virgules
            cols = ln.split(",", 2)
            if len(cols) < 3:
                continue
            row = {"id": cols[0], "area_name": cols[1], "quest": cols[2]}
            raw = (row.get("quest") or "").strip()
            zone = (row.get("id") or "").strip().lower()
            m = _VER.match(raw)
            tag = m.group(1) if m else ""
            # Jeu en 1.0 : plus d'interludes, pas d'étapes « 0.x »
            if tag == "0.x" or zone.startswith("p") or (is_town(zone) and INTERLUDE_START in raw):
                continue
            steps.append(Step(len(steps), zone, (row.get("area_name") or "").strip(), raw[m.end():] if m else raw))
        return cls(steps)

    def area_name(self, zone: str) -> str:
        z = zone.lower()
        for s in self.steps:
            if s.zone == z:
                return s.area
        return ""

    def zones_named(self, area: str) -> set[str]:
        n = norm(re.sub(r"^the ", "", area, flags=re.I))
        return {s.zone for s in self.steps if norm(re.sub(r"^the ", "", s.area, flags=re.I)) == n}

    def first_index(self, zone: str) -> Optional[int]:
        z = zone.lower()
        return next((s.index for s in self.steps if s.zone == z), None)

    def next_position(self, cursor: int, zone: str, done_zones: frozenset = frozenset()) -> Optional[int]:
        """Nouvelle position quand on entre dans une zone ; None = ne pas bouger.

        - Zone de l'étape actuelle : on reste.
        - Ville : seulement si c'est l'étape suivante (passer en ville pour vendre ne fait pas avancer).
        - Sinon : première étape future dans cette zone (on peut sauter des étapes).
        - Jamais en arrière, sauf retour de la ville vers la zone d'avant (portail avant le boss).
        """
        z = zone.lower()
        if not self.steps:
            return None
        cursor = max(0, min(cursor, len(self.steps) - 1))
        st = self.steps
        if st[cursor].zone == z:
            return None
        if st[cursor].is_town and cursor + 1 < len(st) and st[cursor + 1].zone == z:
            return cursor + 1
        if st[cursor].is_town and cursor > 0 and st[cursor - 1].zone == z and z not in done_zones:
            return cursor - 1  # (pas si le boss de cette zone est déjà vaincu : on y retourne pour autre chose)
        if is_town(z):
            return cursor + 1 if cursor + 1 < len(st) and st[cursor + 1].zone == z else None
        for j in range(cursor + 1, len(st)):
            if st[j].zone == z:
                revisit = any(s.zone == z for s in st[:cursor])
                town_between = any(st[k].is_town for k in range(cursor + 1, j))
                if revisit and town_between:
                    return None
                return j
        return None


# ---------------------------------------------------------------------------
# Astuces de zone, livres de passifs, récompenses « au choix »
# ---------------------------------------------------------------------------
@lru_cache(maxsize=1)
def route_fr() -> dict[str, str]:
    """Texte des étapes en français (les noms du jeu restent en anglais)."""
    p = DATA / "route_fr.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}


@lru_cache(maxsize=1)
def zone_tips() -> dict[str, str]:
    """Conseil de trajet par zone, en français si disponible."""
    out = json.loads((DATA / "zone_tips_en.json").read_text(encoding="utf-8")).get("tips", {})
    for z, v in zones_1_0().get("zones", {}).items():
        if v.get("tip_fr") or v.get("tip_en"):
            out[z] = v.get("tip_fr") or v["tip_en"]
    return out


@lru_cache(maxsize=1)
def zones_1_0() -> dict:
    p = DATA / "zones_1_0.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}


def zone_level(zone: str) -> Optional[int]:
    return (zones_1_0().get("zones", {}).get(zone) or {}).get("lvl")


def zone_bosses(zone: str) -> list[str]:
    return (zones_1_0().get("zones", {}).get(zone) or {}).get("bosses") or []


def act_target_level(act: int) -> Optional[int]:
    return (zones_1_0().get("recommended_levels") or {}).get(f"end_of_act_{act}")


@lru_cache(maxsize=1)
def _passives() -> list[dict]:
    return json.loads((DATA / "quest_passives_en.json").read_text(encoding="utf-8")).get("sources", [])


@lru_cache(maxsize=1)
def _rewards() -> list[dict]:
    return json.loads((DATA / "rewards_en.json").read_text(encoding="utf-8")).get("slots", [])


def _matches(entry: dict, step: Step) -> bool:
    if entry.get("zone", "").lower() != step.zone:
        return False
    m = entry.get("match") or ""
    if not m or m == "reward":
        return True
    return m.lower() in step.text.lower()


def passive_books(step: Step) -> list[str]:
    """Points de passif gagnés à cette étape (« The Crowbell → Book of Specialisation »)."""
    return [e["label"] for e in _passives() if _matches(e, step)]


def generic_rewards(step: Step) -> list[dict]:
    """Récompenses à choisir à cette étape, avec le conseil général (si le build n'en donne pas)."""
    out = []
    for e in _rewards():
        if _matches(e, step) and len(e.get("options") or []) > 1:
            out.append(e)
    return out


@lru_cache(maxsize=1)
def encounters() -> dict:
    return json.loads((DATA / "encounters_en.json").read_text(encoding="utf-8")).get("zones", {})


def bosses_in_step(step: Step) -> list[str]:
    """Noms mis en évidence (「…」) dans le texte de l'étape = boss à tuer, dans l'ordre."""
    return [t for t, hl in step.parts() if hl]


def fixed_rewards(step: Step) -> list[str]:
    """Récompenses sans choix gagnées à cette étape (« +10% to Cold Resistance »)."""
    out = []
    for e in _rewards():
        opts = e.get("options") or []
        if _matches(e, step) and len(opts) == 1:
            out.append(", ".join(opts[0]))
    return out


def passives_before(route: Route, cursor: int) -> int:
    """Nombre de livres de passifs prévus avant cette étape (pour « tu devrais avoir X points »)."""
    return sum(len(passive_books(s)) for s in route.steps[:cursor])


# ---------------------------------------------------------------- quêtes 1.0 (bonus permanents)
@lru_cache(maxsize=1)
def quests_1_0() -> list[dict]:
    p = DATA / "quests_1_0.json"
    return json.loads(p.read_text(encoding="utf-8")).get("quests", []) if p.is_file() else []


def short_reward(q: dict) -> str:
    """Récompense en quelques mots (« +2 points passifs », « +30 Spirit »…)."""
    import re
    r, t = q.get("reward") or "", q.get("type")
    if t == "passive_points":
        return "+2 points passifs"
    if t == "spirit":
        m = re.search(r"\+\d+ to Maximum Spirit", r)
        return m.group(0).replace(" to Maximum", "") if m else "Spirit"
    if t == "choice":
        return "au choix : " + " / ".join(o.split(",")[0] for o in q.get("options", []))
    r = r.split(";")[0].split(" (")[0] if t != "life" else r.split(";")[0]
    return r if len(r) <= 60 else r[:57] + "…"


def act_quests(act: int) -> list[dict]:
    return [q for q in quests_1_0() if q.get("act") == act and q.get("reward")]
