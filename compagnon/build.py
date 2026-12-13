"""Modèle d'un build importé (Maxroll / Mobalytics) et choix de l'étape selon l'acte."""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

ENDGAME = 99  # « acte » utilisé pour les cartes / l'endgame


@dataclass
class Note:
    en: str
    fr: str = ""
    warn: bool = False  # encadré « Warning » du guide → affiché en orange
    cat: str = ""  # section du guide : equipment / skills / passives / ascendancy / intro / variant
    html: bool = False  # texte déjà mis en forme (priorités de stats)
    kind: str = ""  # intro : "pro" (point fort) / "con" (point faible)

    @property
    def text(self) -> str:
        return self.fr or self.en


@dataclass
class Group:
    main: str
    supports: list[str] = field(default_factory=list)
    main_id: str = ""
    support_ids: list[str] = field(default_factory=list)


@dataclass
class OrderItem:
    name: str
    kind: str  # skill / support / spirit
    gem_id: str = ""


@dataclass
class Stage:
    name: str
    variant: str = ""
    acts: list[int] = field(default_factory=list)
    groups: list[Group] = field(default_factory=list)
    order: list[OrderItem] = field(default_factory=list)
    notes: list[Note] = field(default_factory=list)
    passives: list[str] = field(default_factory=list)  # numéros des points, dans l'ordre du guide
    asc: list[str] = field(default_factory=list)  # points d'ascendance, dans l'ordre
    attrs: dict = field(default_factory=dict)
    prio: dict = field(default_factory=dict)  # emplacement → {"req": [codes de stats], "opt": [...]}  # nœud « Attribute » → "Str" / "Dex" / "Int"
    lv: list[int] = field(default_factory=list)  # [min, max] si l'étape est définie par niveau (« Level 6-14 »)
    anchor: str = ""  # zone de départ si l'étape porte un nom de zone (« Grelwood »)

    @property
    def is_endgame(self) -> bool:
        return ENDGAME in self.acts

    @property
    def title(self) -> str:
        return f"{self.variant} · {self.name}" if self.variant and self.variant != self.name else self.name


@dataclass
class QuestChoice:
    act: int
    area: str
    quest: str
    reward_en: str
    reward_fr: str = ""


@dataclass
class Build:
    name: str
    source: str  # maxroll / mobalytics
    url: str
    cls: str = ""
    ascendancy: str = ""
    author: str = ""
    stages: list[Stage] = field(default_factory=list)
    notes: list[Note] = field(default_factory=list)  # notes générales (introduction…)
    quests: list[QuestChoice] = field(default_factory=list)
    imported: str = ""
    terms: list[str] = field(default_factory=list)  # noms du jeu cités dans le guide (mis en gras)

    # ---- stockage -------------------------------------------------------
    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=1)

    @classmethod
    def from_dict(cls, d: dict) -> "Build":
        stages = []
        for s in d.get("stages", []):
            stages.append(Stage(
                name=s["name"], variant=s.get("variant", ""), acts=list(s.get("acts", [])),
                groups=[Group(**g) for g in s.get("groups", [])],
                order=[OrderItem(**o) for o in s.get("order", [])],
                notes=[Note(**n) for n in s.get("notes", [])],
                passives=list(s.get("passives", [])), asc=list(s.get("asc", [])),
                lv=list(s.get("lv", [])), anchor=s.get("anchor", ""), attrs=dict(s.get("attrs", {})),
                prio=dict(s.get("prio", {})),
            ))
        return cls(
            name=d["name"], source=d.get("source", ""), url=d.get("url", ""), cls=d.get("cls", ""),
            ascendancy=d.get("ascendancy", ""), author=d.get("author", ""), stages=stages,
            notes=[Note(**n) for n in d.get("notes", [])],
            quests=[QuestChoice(**q) for q in d.get("quests", [])], imported=d.get("imported", ""),
            terms=list(d.get("terms", [])),
        )

    @classmethod
    def load(cls, path: Path) -> "Build":
        return cls.from_dict(json.loads(path.read_text(encoding="utf-8")))

    def save(self, folder: Path) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / (slug(self.name + "-" + self.source) + ".json")
        path.write_text(self.to_json(), encoding="utf-8")
        return path

    # ---- choix de l'étape ------------------------------------------------
    def stage_for(self, act: Optional[int], level: int = 0, cursor: int = -1,
                  area_idx: Optional[dict] = None, progress: float = 0.0) -> Optional[int]:
        """Étape à afficher selon l'acte, le niveau et la position dans la route.

        Priorité : zone / tranche de niveau étroite > acte > tranche de niveau large ; à égalité, la plus avancée.
        Plusieurs étapes pour le même acte (« Step 1 / Step 2 ») : réparties selon l'avancée dans l'acte."""
        if not self.stages:
            return None
        if act is None or act == ENDGAME:
            return self.stage_for_act(ENDGAME)
        area_idx = area_idx or {}
        # plages des étapes « zone » : de leur zone jusqu'à la zone suivante du même profil
        anchors = sorted((area_idx[s.anchor], i) for i, s in enumerate(self.stages)
                         if s.anchor and s.anchor in area_idx)
        ranked: list[tuple[int, int]] = []
        for i, s in enumerate(self.stages):
            if s.acts and all(a == ENDGAME for a in s.acts):
                continue
            if s.anchor:
                pos = [k for k, (ai, j) in enumerate(anchors) if j == i]
                if pos and cursor >= 0:
                    k = pos[0]
                    lo = anchors[k][0]
                    hi = anchors[k + 1][0] if k + 1 < len(anchors) else None
                    if lo <= cursor and (hi is None or cursor < hi) and (hi is not None or act in s.acts):
                        ranked.append((3, i))
            elif s.lv:
                lo, hi = s.lv[0], s.lv[1] if len(s.lv) > 1 else 100
                if level and lo <= level <= hi:
                    ranked.append((3 if hi - lo <= 25 else 1, i))
            elif act in s.acts:
                ranked.append((2, i))
        if not ranked:
            return self.stage_for_act(act)
        best = max(r for r, _ in ranked)
        cands = [i for r, i in ranked if r == best]
        last = cands[-1]
        if best == 2:
            same = [i for i in cands if self.stages[i].acts == self.stages[last].acts]
            if len(same) > 1:
                return same[min(int(progress * len(same)), len(same) - 1)]
        return last

    def stage_for_act(self, act: int) -> Optional[int]:
        """Index de l'étape à afficher pour cet acte (dernière étape qui couvre l'acte)."""
        if not self.stages:
            return None
        if act == ENDGAME:
            # 1re étape « cartes » : purement endgame, ou nommée « Early Mapping » ; pas « Act 3 to Maps »
            for i, s in enumerate(self.stages):
                if ENDGAME in s.acts and (all(a == ENDGAME for a in s.acts)
                                          or re.search(r"early map", s.name, re.I)):
                    return i
        best = None
        for i, s in enumerate(self.stages):
            if act in s.acts:
                best = i if best is None or act != ENDGAME else best  # endgame : la première étape endgame
        if best is not None:
            return best
        # Sinon, la dernière étape dont les actes sont avant celui-ci
        before = [i for i, s in enumerate(self.stages) if s.acts and max(a for a in s.acts) < act]
        if before:
            return before[-1]
        return 0


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60] or "build"


_ACT_RANGE = re.compile(r"act\s*(\d+)(?:\s*(?:-|–|&|to|and|~)\s*(?:act\s*)?(\d+))?", re.I)
_ENDGAME_WORDS = re.compile(r"endgame|end game|maps?\b|mapping|atlas|t\d+\b|tier|pinnacle|bossing|red maps|"
                            r"min[- ]?max|aspirational|mageblood|late game|midgame|mid game", re.I)
_END_CAMPAIGN = re.compile(r"end of campaign|campaign end|cruel|post[- ]campaign", re.I)


def acts_from_name(name: str) -> list[int]:
    """'Act 1' → [1], 'Act 3-5' → [3,4,5], 'Red Maps' → [99], 'End of Campaign & Early Mapping' → [] (réglé ensuite)."""
    if _END_CAMPAIGN.search(name):
        return []
    m = _ACT_RANGE.search(name)
    if m:
        lo = int(m.group(1))
        hi = int(m.group(2) or lo)
        acts = list(range(lo, max(lo, hi) + 1))
        if re.search(r"to (?:endgame|end game|maps?|mapping)", name, re.I):
            acts = list(range(lo, 7)) + [ENDGAME]
        return acts
    if _ENDGAME_WORDS.search(name):
        return [ENDGAME]
    return []


_LV_RANGE = re.compile(r"(?:\blevel\s*|\blvl\s*|^)(\d{1,3})\s*(?:-|–|to)\s*(\d{1,3})\b", re.I)
_LV_PLUS = re.compile(r"(?:\blevel\s*|\blvl\s*|^)(\d{1,3})\s*\+", re.I)
_LV_ONE = re.compile(r"\b(?:level|lvl)\s*(\d{1,3})\b", re.I)
_CAMPAIGN = re.compile(r"campaign|leveling|levelling", re.I)
_ZONE_ALIAS = {"beach": "The Riverbank", "ogham": "Ogham Farmlands"}


def _levels(name: str) -> list[int]:
    if _ACT_RANGE.search(name):
        return []
    if m := _LV_RANGE.search(name):
        return [int(m.group(1)), int(m.group(2))]
    if m := _LV_PLUS.search(name):
        return [int(m.group(1)), 100]
    if m := _LV_ONE.search(name):
        return [int(m.group(1))]  # le max est réglé avec l'étape suivante
    return []


def _zone_anchor(name: str) -> str:
    """« Grim Tangle » → « The Grim Tangle » (zone de la route de campagne)."""
    try:
        from .route import Route
        areas = {s.area for s in Route.default().steps if not s.is_town}
    except Exception:  # noqa: BLE001
        return ""
    low = name.lower()
    for a in sorted(areas, key=len, reverse=True):
        short = a.lower().removeprefix("the ")
        if re.search(rf"\b{re.escape(short)}\b", low):
            return a
    for k, a in _ZONE_ALIAS.items():
        if re.search(rf"\b{k}\b", low):
            return a
    return ""


def annotate_stages(stages: list[Stage], last_act: int = 6) -> None:
    """Comprend les noms d'étapes : actes, tranches de niveau, zones, phases (« Early Campaign »)."""
    from .route import act_of, Route
    zone_of = {s.area: s.zone for s in Route.default().steps}
    for s in stages:
        n = s.name
        if m := re.search(r"act\s*(\d)\s*(?:\+|/\s*end of campaign)", n, re.I):
            s.acts = list(range(int(m.group(1)), last_act + 1))
        s.lv = _levels(n)
        if s.lv:
            s.acts = []
        if not s.acts and not s.lv:
            s.anchor = _zone_anchor(n)
            if s.anchor:
                s.acts = [act_of(zone_of.get(s.anchor, "")) or 1]
        if not s.acts and not s.lv and not s.anchor and _CAMPAIGN.search(n) and not _ENDGAME_WORDS.search(n):
            s.acts = ([1, 2, 3] if re.search(r"early", n, re.I) else [3, 4, 5] if re.search(r"mid", n, re.I)
                      else [4, 5, 6] if re.search(r"late", n, re.I) else list(range(1, last_act + 1)))
    # par profil (étapes consécutives d'une même variante)
    groups: list[list[Stage]] = []
    for s in stages:
        if groups and groups[-1][0].variant == s.variant:
            groups[-1].append(s)
        else:
            groups.append([s])
    for gi, g in enumerate(groups):
        for k, s in enumerate(g):
            if len(s.lv) == 1:
                nxt = next((t.lv[0] for t in g[k + 1:] if t.lv), None)
                s.lv.append(max(s.lv[0], nxt - 1) if nxt else 100)
        fill_missing_acts(g, last_act, first_group=gi == 0)


def fill_missing_acts(stages: list[Stage], last_act: int = 6, first_group: bool = True) -> None:
    """Les étapes sans acte (« End of Campaign… », « Leveling ») prennent les actes qui suivent la précédente."""
    prev_max = 0
    for i, s in enumerate(stages):
        if s.lv:
            continue
        if s.acts:
            prev_max = max([a for a in s.acts if a != ENDGAME] or [prev_max])
            continue
        if _END_CAMPAIGN.search(s.name):
            s.acts = list(range(prev_max + 1, last_act + 1)) or [last_act]
            if re.search(r"map", s.name, re.I):
                s.acts.append(ENDGAME)
        elif i == 0:
            s.acts = list(range(1, last_act + 1)) if first_group else [ENDGAME]
        elif stages[i - 1].acts == [ENDGAME]:
            s.acts = [ENDGAME]  # après une étape endgame, on reste en endgame
        else:
            s.acts = [ENDGAME] if prev_max >= last_act else list(range(prev_max + 1, last_act + 1))
        prev_max = max([a for a in s.acts if a != ENDGAME] or [prev_max])
