"""Priorités de stats par emplacement d'équipement (Maxroll « Stat Priority ») et vérification d'un objet copié.

Les codes de stats (« base_maximum_life ») sont traduits en texte du jeu (« # to maximum Life »)
grâce à data/stat_text.json ; le texte d'un objet copié en jeu (Ctrl+C) est comparé ligne par ligne.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from typing import Callable, Optional

from .gems import DATA

SLOT_FR = {
    "Weapon": "Arme", "Weapon2": "Arme (set 2)", "Offhand": "Main gauche", "Offhand2": "Main gauche (set 2)",
    "Helm": "Casque", "BodyArmour": "Armure", "Gloves": "Gants", "Boots": "Bottes", "Belt": "Ceinture",
    "Amulet": "Amulette", "Ring": "Anneau", "Ring2": "Anneau 2", "Ring3": "Anneau 3",
    "Flask1": "Fiole de vie", "Flask2": "Fiole de mana", "Charm1": "Charme", "Charm2": "Charme", "Charm3": "Charme",
}
SLOT_ORDER = ["Weapon", "Offhand", "Helm", "BodyArmour", "Gloves", "Boots", "Belt", "Amulet", "Ring", "Ring2",
              "Flask1", "Flask2", "Charm1", "Weapon2", "Offhand2", "Ring3", "Charm2", "Charm3"]

# « Item Class: … » du texte copié → emplacements possibles
_CLASS_SLOTS = [
    (r"Body Armour", ["BodyArmour"]), (r"Helmet", ["Helm"]), (r"Glove", ["Gloves"]), (r"Boot", ["Boots"]),
    (r"Belt", ["Belt"]), (r"Ring", ["Ring", "Ring2", "Ring3"]), (r"Amulet", ["Amulet"]),
    (r"Quiver|Shield|Buckler|Foci|Focus", ["Offhand", "Offhand2"]),
    (r"Life Flask", ["Flask1"]), (r"Mana Flask", ["Flask2"]), (r"Charm", ["Charm1", "Charm2", "Charm3"]),
]
_NOT_GEAR = re.compile(r"Gem|Jewel|Waystone|Currency|Tablet|Relic|Map|Fragment|Rune|Soul Core|Omen|Catalyst|Essence",
                       re.I)

_NUM = r"[+-]?\d+(?:\.\d+)?"
_SPECIAL: dict[str, tuple[str, str]] = {  # code → (libellé, regex sur une ligne de l'objet)
    "pseudo.pseudo_total_resistance": ("Résistances (total)", r"to (?:Fire|Cold|Lightning|Chaos|all Elemental) Resist"),
    "pseudo.pseudo_total_elemental_resistance": ("Résistances élémentaires (total)",
                                                 r"to (?:Fire|Cold|Lightning|all Elemental) Resist"),
    "pseudo.pseudo_total_all_elemental_resistances": ("+% à toutes les résistances élémentaires",
                                                      r"to all Elemental Resist"),
    "pseudo.pseudo_total_chaos_resistance": ("Résistance au chaos", r"to Chaos Resist"),
    "pseudo.pseudo_total_attributes": ("Attributs (total)", r"to (?:Strength|Dexterity|Intelligence|all Attributes)"),
    "pseudo.pseudo_total_strength": ("Force", r"to (?:Strength|all Attributes)"),
    "pseudo.pseudo_total_dexterity": ("Dextérité", r"to (?:Dexterity|all Attributes)"),
    "pseudo.pseudo_total_intelligence": ("Intelligence", r"to (?:Intelligence|all Attributes)"),
    "pseudo.pseudo_total_life": ("Vie (total)", r"to maximum Life"),
    "pseudo.pseudo_total_mana": ("Mana (total)", r"to maximum Mana"),
    "pseudo.pseudo_increased_energy_shield": ("% Energy Shield", r"increased Energy Shield"),
    "filters.armour_filters.ar": ("Armure (valeur)", r"^Armour: "),
    "filters.armour_filters.ev": ("Évasion (valeur)", r"^Evasion Rating: "),
    "filters.armour_filters.es": ("Energy Shield (valeur)", r"^Energy Shield: "),
    "filters.weapon_filters.pdps": ("DPS physique", r"^Physical Damage: "),
    "filters.weapon_filters.edps": ("DPS élémentaire", r"^(?:Elemental|Fire|Cold|Lightning) Damage: "),
    "filters.weapon_filters.crit": ("Chance de critique", r"^Critical Hit Chance: "),
}


@lru_cache(maxsize=1)
def _texts() -> dict[str, str]:
    p = DATA / "stat_text.json"
    return json.loads(p.read_text(encoding="utf-8")).get("stats", {}) if p.is_file() else {}


def _text(sid: str) -> str:
    t = _texts()
    if sid in t:
        return t[sid]
    # « …maximum_added… » : 2e moitié d'une ligne « Adds # to # … » → même texte que le minimum
    alt = sid.replace("maximum_added", "minimum_added").replace("_maximum_", "_minimum_")
    return t.get(alt, "")


def label(sid: str) -> str:
    if sid in _SPECIAL:
        return _SPECIAL[sid][0]
    return _text(sid).replace(" (local)", "") or sid.replace("_", " ")


@lru_cache(maxsize=4096)
def _matcher(sid: str) -> Optional[Callable[[str], bool]]:
    if sid in _SPECIAL:
        rx = re.compile(_SPECIAL[sid][1], re.I)
        return lambda line: bool(rx.search(line))
    t = _text(sid).replace(" (local)", "")
    if not t:
        return None
    pat = re.escape(t).replace(r"\#", _NUM)
    rx = re.compile(r"(?:^|\s)" + pat + r"(?:\s*\((?:implicit|rune|enchant|crafted|fractured|desecrated)\))?\s*$",
                    re.I)
    return lambda line: bool(rx.search(line))


def item_slots(text: str) -> list[str]:
    """Emplacements possibles de l'objet copié ([] si ce n'est pas de l'équipement)."""
    m = re.search(r"^Item Class: (.+)$", text, re.M)
    cls = m.group(1).strip() if m else ""
    if not cls or _NOT_GEAR.search(cls):
        return []
    for rx, slots in _CLASS_SLOTS:
        if re.search(rx, cls, re.I):
            return slots
    return ["Weapon", "Weapon2"]  # le reste : armes


def item_lines(text: str) -> list[str]:
    return [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.startswith("--")]


def merged(prio: dict, slots: list[str]) -> tuple[list[str], list[str]]:
    """Priorités (obligatoires, optionnelles) pour ces emplacements, sans doublon, dans l'ordre du guide."""
    req: list[str] = []
    opt: list[str] = []
    for s in slots:
        p = prio.get(s) or {}
        for sid in p.get("req", []):
            if sid not in req and not sid.endswith(("maximum_added_physical_damage", "maximum_added_lightning_damage",
                                                    "maximum_added_cold_damage", "maximum_added_fire_damage")):
                req.append(sid)
        for sid in p.get("opt", []):
            if sid not in req and sid not in opt and "maximum_added" not in sid:
                opt.append(sid)
    return req, opt


def _num(line: str) -> float:
    """Valeur d'une ligne : « +45 to maximum Life » → 45 ; « Adds 5 to 10 … » → 7.5."""
    nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", line)]
    if not nums:
        return 0.0
    if re.match(r"\s*Adds\b", line, re.I) and len(nums) >= 2:
        return (nums[0] + nums[1]) / 2
    return nums[0]


def category(slots: list[str]) -> str:
    """Famille d'emplacement : Ring2 → Ring, Weapon2 → Weapon…"""
    return re.sub(r"\d+$", "", slots[0]) if slots else ""


def check(text: str, prio: dict) -> Optional[tuple[str, list[str], list[tuple[str, bool, bool]]]]:
    """Objet copié → (nom, emplacements, [(libellé, présent, obligatoire, valeur)]) ; None si rien à dire."""
    slots = item_slots(text)
    if not slots or not prio:
        return None
    req, opt = merged(prio, slots)
    if not req and not opt:
        return None
    lines = item_lines(text)
    # nom : les lignes entre « Rarity: … » et le premier séparateur « -------- »
    raw = text.splitlines()
    name = ""
    for k, ln in enumerate(raw):
        if ln.startswith("Rarity:"):
            part = []
            for x in raw[k + 1:]:
                if x.startswith("--"):
                    break
                if x.strip():
                    part.append(x.strip())
            name = " ".join(part)
            break
    out = []
    for sid, required in [(s, True) for s in req] + [(s, False) for s in opt]:
        m = _matcher(sid)
        hits = [ln for ln in lines if m and m(ln)]
        out.append((label(sid), bool(hits), required, sum(_num(ln) for ln in hits)))
    return name, slots, out


def summary(prio: dict, slot: str) -> str:
    """« # to maximum Life · Résistances (total) · … » pour l'onglet Équipement."""
    req, opt = merged(prio, [slot])
    from html import escape
    parts = [f"<b>{escape(label(s))}</b>" for s in req] + [escape(label(s)) for s in opt]
    return " · ".join(parts)
