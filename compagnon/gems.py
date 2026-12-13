"""Noms des gemmes (identifiants du jeu → nom anglais affiché en jeu).

Les tables viennent de POE2 Saegida (MIT) : data/gem_names_game.json et data/gem_ids_pob.json.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).parent / "data"


@lru_cache(maxsize=1)
def _tables() -> tuple[dict, dict]:
    game = json.loads((DATA / "gem_names_game.json").read_text(encoding="utf-8"))["ids"]
    pob = json.loads((DATA / "gem_ids_pob.json").read_text(encoding="utf-8"))["ids"]
    return game, pob


def short_id(gem_id: str) -> str:
    """'Metadata/Items/Gems/SkillGemLightningArrow' → 'SkillGemLightningArrow'."""
    return gem_id.rsplit("/", 1)[-1]


def name(gem_id: str, minion: str = "") -> str:
    sid = short_id(gem_id)
    game, pob = _tables()
    n = (game.get(sid) or {}).get("en") or (pob.get(sid) or {}).get("name")
    if n:
        # « Companion: {0} » → « Companion: Mighty Silverfist » (ou « Companion » sans précision)
        return n.replace("{0}", minion).rstrip(": ") if "{0}" in n else n
    # Repli : 'SupportGemPrimalArmamentTwo' → 'Primal Armament Two'
    base = re.sub(r"^(SkillGem|SupportGem|Gem)", "", sid)
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", base).strip() or sid


def is_support(gem_id: str) -> bool:
    return "SupportGem" in short_id(gem_id)


def is_spirit(gem_id: str) -> bool:
    _, pob = _tables()
    return bool(pob.get(short_id(gem_id), {}).get("spirit"))


def is_real_gem(gem_id: str) -> bool:
    """Les attaques de base (PlayerDefault…) et les compétences d'ascendance ne sont pas des gemmes."""
    sid = short_id(gem_id)
    return "PlayerDefault" not in sid and "Ascendancy" not in sid


def kind(gem_id: str) -> str:
    """skill / support / spirit : le type de gemme non taillée qu'il faut pour la graver."""
    if is_support(gem_id):
        return "support"
    return "spirit" if is_spirit(gem_id) else "skill"


@lru_cache(maxsize=1)
def _info() -> dict:
    p = DATA / "gem_info.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}


def info(gem_name: str) -> dict:
    """Fiche de la gemme (Path of Building, MIT) : t=type, tags, w=arme, r=[Str,Dex,Int], tier, d=description, fr."""
    return _info().get(gem_name) or {}


def tier(gem_name: str) -> int:
    """'Rage III' → 3. Les supports de rang II/III demandent une gemme non taillée de niveau plus haut."""
    t = gem_name.rsplit(" ", 1)[-1]
    return {"II": 2, "III": 3, "IV": 4, "V": 5}.get(t, 1)


def norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())
