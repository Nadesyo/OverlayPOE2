"""Points de passif : numéro (Maxroll / PoB) ↔ code du journal (« projectiles22 ») ↔ nom et effets.

Table tirée de l'arbre 1.0 de Path of Building PoE2 (MIT) : data/passives.json.
"""
from __future__ import annotations

import json
from functools import lru_cache
from typing import Optional

from .gems import DATA


@lru_cache(maxsize=1)
def _table() -> tuple[dict, dict]:
    by_num = json.loads((DATA / "passives.json").read_text(encoding="utf-8"))
    by_sid = {e["id"]: num for num, e in by_num.items() if "id" in e}
    return by_num, by_sid


def info(num) -> dict:
    return _table()[0].get(str(num), {})


def sid_of(num) -> str:
    return info(num).get("id", "")


def num_of(sid: str) -> Optional[str]:
    return _table()[1].get(sid)


# Classe de base du personnage : certains points changent de nom et d'effet selon la classe
# (ex. « Projectile Damage » devient « Melee and Projectile Damage » pour la Huntress).
CLASS = ""
ASC_TO_CLASS = {
    "Ritualist": "Huntress", "Amazon": "Huntress", "Spirit Walker": "Huntress",
    "Deadeye": "Ranger", "Pathfinder": "Ranger",
    "Titan": "Warrior", "Warbringer": "Warrior", "Smith of Kitava": "Warrior",
    "Witchhunter": "Mercenary", "Gemling Legionnaire": "Mercenary", "Tactician": "Mercenary",
    "Invoker": "Monk", "Acolyte of Chayula": "Monk", "Martial Artist": "Monk",
    "Infernalist": "Witch", "Blood Mage": "Witch", "Lich": "Witch", "Abyssal Lich": "Witch",
    "Stormweaver": "Sorceress", "Chronomancer": "Sorceress", "Disciple of Varashta": "Sorceress",
    "Oracle": "Druid", "Shaman": "Druid",
}


def set_class(cls: str) -> None:
    global CLASS
    CLASS = ASC_TO_CLASS.get(cls, cls or "")


def _opt(num) -> dict:
    return (info(num).get("o") or {}).get(CLASS) or {}


def name(num) -> str:
    return _opt(num).get("n") or info(num).get("n", f"#{num}")


def stats(num) -> str:
    return " · ".join(_opt(num).get("s") or info(num).get("s", []))


def is_ascendancy(num) -> bool:
    return bool(info(num).get("a"))


def kind(num) -> str:
    return info(num).get("k", "")
