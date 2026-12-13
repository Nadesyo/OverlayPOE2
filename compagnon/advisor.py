"""Conseils : gemme copiée (Ctrl+C) utile ou non, astuces liées au niveau, récompense à prendre ici."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from .build import ENDGAME, Build, Note, QuestChoice, Stage
from .gems import norm, tier
from .route import Route, Step


@dataclass
class Verdict:
    kind: str  # use / later / old / no / uncut
    title: str
    lines: list[str] = field(default_factory=list)


_UNCUT = re.compile(r"Uncut (Skill|Support|Spirit) Gem")
_UNCUT_LEVEL = (re.compile(r"\(Level (\d+)\)"), re.compile(r"^(?!Item)Level: ?(\d+)", re.M))


def parse_item(text: str) -> Optional[tuple[str, str, int]]:
    """Texte copié en jeu → (type, nom, niveau). type = skill / support / uncut-skill / uncut-support / uncut-spirit."""
    if "Item Class:" not in text and "Rarity:" not in text:
        return None
    if m := _UNCUT.search(text):
        lvl = 0
        for rx in _UNCUT_LEVEL:
            if lv := rx.search(text):
                lvl = int(lv.group(1))
                break
        return "uncut-" + m.group(1).lower(), m.group(0), lvl
    cls = re.search(r"^Item Class: (.+)$", text, re.M)
    cls_name = cls.group(1).strip() if cls else ""
    if "Gem" not in cls_name and "Rarity: Gem" not in text:
        return None
    lines = [ln.strip() for ln in text.splitlines()]
    name = ""
    for i, ln in enumerate(lines):
        if ln.startswith("Rarity:"):
            name = next((x for x in lines[i + 1:] if x and not x.startswith("--")), "")
            break
    lvl = 0
    if lv := re.search(r"^Level: (\d+)", text, re.M):
        lvl = int(lv.group(1))
    kind = "support" if "Support" in cls_name else "skill"
    return (kind, name, lvl) if name else None


def _where(stage: Stage, gem: str) -> Optional[str]:
    """Où va la gemme dans cette étape : « Gemme principale » ou « Support de X »."""
    n = norm(gem)
    for g in stage.groups:
        if norm(g.main) == n or norm(g.main).startswith(n):
            sup = ", ".join(g.supports) if g.supports else ""
            return "Compétence principale" + (f" — supports : {sup}" if sup else "")
        for s in g.supports:
            if norm(s) == n:
                return f"Support à mettre dans {g.main}"
    return None


def check_gem(text: str, build: Optional[Build], stage_idx: Optional[int], char_level: int) -> Optional[Verdict]:
    item = parse_item(text)
    if not item:
        return None
    kind, name, lvl = item
    if not build or stage_idx is None:
        return Verdict("no", name, ["Aucun build chargé. Importe un build (F9 puis ⚙)."])
    if kind.startswith("uncut"):
        return _uncut(build, stage_idx, kind.split("-")[1], lvl)
    stage = build.stages[stage_idx]
    if where := _where(stage, name):
        return Verdict("use", f"{name} : UTILE ✔", [where, f"Étape : {stage.title}"])
    for later in build.stages[stage_idx + 1:]:
        if where := _where(later, name):
            return Verdict("later", f"{name} : PLUS TARD", [f"Sert à l'étape « {later.title} »", where,
                                                           "Garde-la dans ton coffre."])
    for old in reversed(build.stages[:stage_idx]):
        if _where(old, name):
            return Verdict("old", f"{name} : PLUS UTILISÉE", [f"Servait à « {old.title} »", "Tu peux la vendre."])
    return Verdict("no", f"{name} : PAS DANS LE BUILD ✘", ["Ce build ne l'utilise pas. Vends-la ou laisse-la."])


def _uncut(build: Build, stage_idx: int, kind: str, lvl: int) -> Verdict:
    """Gemme non taillée : quelle gemme graver avec, dans l'ordre du guide."""
    stage = build.stages[stage_idx]
    order = [o for o in stage.order if o.kind == kind]
    if not order:  # pas d'ordre (Mobalytics) : on prend les gemmes de l'étape
        names = []
        for g in stage.groups:
            names += g.supports if kind == "support" else [g.main]
        seen, order_names = set(), []
        for n in names:
            if n not in seen:
                seen.add(n)
                order_names.append(n)
    else:
        seen, order_names = set(), []
        for o in order:
            if o.name not in seen:
                seen.add(o.name)
                order_names.append(o.name)
    label = {"skill": "compétence", "support": "support", "spirit": "esprit"}[kind]
    lines = []
    if kind == "support" and lvl:
        ok = [n for n in order_names if tier(n) <= lvl]
        too_high = [n for n in order_names if tier(n) > lvl]
        order_names = ok
        if too_high:
            lines.append("Besoin d'une gemme de plus haut niveau : " + ", ".join(too_high[:4]))
    if not order_names:
        return Verdict("uncut", f"Gemme de {label} non taillée", lines or ["Rien à graver pour ce build ici."])
    lines.insert(0, "Ordre du guide (prends la 1ʳᵉ que tu n'as pas) :")
    for i, n in enumerate(order_names[:8], 1):
        lines.insert(i, f"{i}. {n}")
    return Verdict("uncut", f"Gemme de {label} non taillée → grave :", lines)


# ---------------------------------------------------------------------------
_LEVEL_IN_NOTE = re.compile(r"\b(?:Level|Lvl|niveau)\s*(\d{1,2})\b", re.I)


def notes_now(stage: Stage, char_level: int) -> tuple[list[Note], list[Note]]:
    """Sépare les astuces « maintenant » (niveau proche cité dans le texte, ou avertissement) des autres."""
    now, other = [], []
    for n in stage.notes:
        levels = [int(x) for x in _LEVEL_IN_NOTE.findall(n.en)]
        close = any(lv - 4 <= char_level <= lv + 1 for lv in levels) if char_level else False
        (now if close or (n.warn and not levels) else other).append(n)
    return now, other


def build_rewards_here(build: Optional[Build], route: Route, step: Optional[Step], zone: str) -> list[QuestChoice]:
    """Choix de récompense du build pour la zone où l'on est (ou l'étape en cours)."""
    if not build or not build.quests:
        return []
    zones = {zone.lower()}
    if step:
        zones.add(step.zone)
    out = []
    for q in build.quests:
        if route.zones_named(q.area) & zones:
            out.append(q)
    return out


def act_rewards(build: Optional[Build], act: int) -> list[QuestChoice]:
    if not build:
        return []
    return [q for q in build.quests if q.act == act]


def stage_index(build: Optional[Build], act: Optional[int], area_level: int) -> Optional[int]:
    if not build or not build.stages:
        return None
    if act is None:
        return build.stage_for_act(ENDGAME) if area_level >= 65 else None
    return build.stage_for_act(act)
