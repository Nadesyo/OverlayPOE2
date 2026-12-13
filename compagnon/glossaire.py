"""Corrections du français des astuces (traduction automatique) et mise en forme courte.

- `fix_fr` corrige les contresens fréquents de la traduction automatique (vocabulaire du jeu).
- `PHRASES` : traductions faites à la main des points forts / faibles courants des guides Maxroll.
- `sentences` : découpe un long paragraphe en phrases courtes.
"""
from __future__ import annotations

import re

# Points forts / faibles fréquents (clé en minuscules) → français court.
PHRASES: dict[str, str] = {
    "1 button build, no combos": "1 seul bouton, pas de combo",
    "2-button build": "2 boutons seulement",
    "has literally only two buttons": "2 boutons seulement",
    "amazing aoe clear": "Nettoyage de zone excellent",
    "great aoe clear": "Bon nettoyage de zone",
    "great aoe coverage": "Grande zone d'effet",
    "great clear": "Bon nettoyage",
    "good clear": "Bon nettoyage",
    "great clear speed": "Nettoyage rapide",
    "fast map clear": "Maps nettoyées vite",
    "clearspeed": "Nettoyage rapide",
    "ascendancy power spike": "Gros gain à l'Ascendance",
    "avoids most damage": "Évite la plupart des dégâts",
    "big respec": "Gros respec à prévoir",
    "build enabling unique": "Dépend d'un objet Unique",
    "button intensive early on": "Beaucoup de boutons au début",
    "can be button intensive": "Parfois beaucoup de boutons",
    "can be squishy until mid setup": "Fragile avant le milieu de partie",
    "can get overrun with bad positioning": "Débordé si mal placé",
    "can't go ci": "Pas de Chaos Inoculation (CI) possible",
    "cheap to gear early": "Équipement pas cher au début",
    "chunky single target": "Bons dégâts sur un boss",
    "combo based": "Repose sur des combos",
    "complex rotation": "Rotation compliquée",
    "consistent damage": "Dégâts réguliers",
    "crowd controls packs and bosses": "Contrôle les groupes et les boss",
    "don't get hit playstyle": "Il ne faut pas se faire toucher",
    "don't get to enjoy bosses": "Les boss meurent trop vite pour être vus",
    "early bossing": "Bon contre les boss dès le début",
    "easy to acquire gear": "Équipement facile à trouver",
    "expensive": "Cher",
    "fast": "Rapide",
    "very fast": "Très rapide",
    "fast paced combat": "Combat rapide",
    "freezes everything": "Gèle tout",
    "freezing enemies": "Gèle les ennemis",
    "full screen freezes": "Gèle tout l'écran",
    "gear reliant": "Dépend beaucoup de l'équipement",
    "good boss damage": "Bons dégâts sur les boss",
    "high boss damage": "Gros dégâts sur les boss",
    "insane boss damage": "Énormes dégâts sur les boss",
    "great scaling": "Progresse très bien",
    "scaling is great": "Progresse très bien",
    "high damage": "Gros dégâts",
    "very high damage": "Très gros dégâts",
    "high mobility": "Très mobile",
    "high single target damage": "Gros dégâts sur une cible",
    "very high single target damage": "Très gros dégâts sur une cible",
    "very high single target dps": "Très gros dégâts sur une cible",
    "high suffix pressure": "Beaucoup de suffixes demandés sur l'équipement",
    "huge defensive shield": "Énorme bouclier défensif",
    "incredible recovery": "Récupération de vie énorme",
    "large es pool": "Gros Energy Shield",
    "leveling early is a bit weak": "Un peu faible au début",
    "low defenses": "Défenses faibles",
    "lower scaling in the very endgame": "Progresse moins en fin de jeu",
    "maximum flat thorns is easy to reach": "Thorns maximum facile à atteindre",
    "must tame specific companion": "Il faut apprivoiser un compagnon précis",
    "needs some gear for deep endgame": "Demande de l'équipement pour la fin de jeu",
    "not hc recommended": "Déconseillé en Hardcore",
    "not recommended for hc": "Déconseillé en Hardcore",
    "not made to facetank bosses": "Ne pas encaisser les boss de face",
    "not able to facetank": "Ne pas encaisser de face",
    "ranged playstyle": "Jeu à distance",
    "relies on cc for defense": "Se défend en contrôlant les ennemis",
    "rough act 1": "Acte 1 difficile",
    "tough act 1": "Acte 1 difficile",
    "same skills from level 1-100": "Mêmes compétences du niveau 1 à 100",
    "screen clutter": "Écran chargé",
    "visual clutter": "Écran chargé",
    "visual clutter early on": "Écran chargé au début",
    "visual clarity": "Écran lisible",
    "smooth gameplay": "Jeu fluide",
    "squishy early": "Fragile au début",
    "squishy on low gear": "Fragile avec peu d'équipement",
    "spiky defences": "Défenses irrégulières",
    "tanky": "Résistant",
    "very tanky": "Très résistant",
    "very good defense": "Très bonne défense",
    "very easy campaign": "Campagne très facile",
    "weak to damage over time": "Faible contre les dégâts sur la durée",
    "slow animations early on": "Animations lentes au début",
    "melee": "Corps à corps",
    "minions": "Serviteurs",
    "you are a wolf": "Vous êtes un loup",
}

# Contresens de la traduction automatique → vocabulaire du jeu (motif, remplacement). Ordre important.
_FIX: list[tuple[str, str]] = [
    (r"\bCette construction\b", "Ce build"), (r"\bcette construction\b", "ce build"),
    (r"\bLa construction\b", "Le build"), (r"\bla construction\b", "le build"),
    (r"\bUne construction\b", "Un build"), (r"\bune construction\b", "un build"),
    (r"\bde construction\b", "de build"), (r"\bConstruction\b", "Build"), (r"\bconstruction\b", "build"),
    (r"\bles constructions\b", "les builds"),
    (r"dégâts clairs", "nettoyage des monstres"),
    (r"capacité de compensation", "compétence de nettoyage"),
    (r"capacité de dégagement", "compétence de nettoyage"),
    (r"vitesse d'effacement", "vitesse de nettoyage"),
    (r"\bAutonomisez\b", "Renforcez (Empower)"), (r"\bautonomisez\b", "renforcez (Empower)"),
    (r"\bhabiliter\b", "renforcer"),
    (r"dégâts plats", "dégâts fixes"), (r"\bplat maximum\b", "maximum"),
    (r"mise à l'échelle", "progression"),
    (r"\bcompétences des serviteurs\b", "compétences de serviteurs (minions)"),
    (r"\bjet (?=[\"«])", "mod "), (r"\bjets (?=[\"«])", "mods "),
    (r"\bvendeurs\b", "marchands"),
    (r"\bles packs de monstres\b", "les groupes de monstres"), (r"\bpacks\b", "groupes"),
    (r"\bspammez\b", "enchaînez"), (r"\bspam\b", "enchaîne"),
    (r"\bTirez sur\b", "Tirez"),
    # « Act 2 » → « l'Acte 2 »
    (r"\b(dans|de|à|en|avant|après|jusqu'à) Acts? (\d)", r"\1 l'Acte \2"),
    (r"\bde l'Acte (\d) et au début de Act (\d)", r"de l'Acte \1 et au début de l'Acte \2"),
    (r"\bdu Act (\d)", r"de l'Acte \1"), (r"\bau Act (\d)", r"à l'Acte \1"),
    (r"\bActs (\d)", r"Actes \1"), (r"\bAct (\d)", r"Acte \1"),
    (r"\bdans l'Acte (\d) et au début de Act (\d)", r"dans l'Acte \1 et au début de l'Acte \2"),
    (r"\bde l'Acte", "de l'Acte"),
    (r"\bdans Maps\b", "dans les maps"), (r"\ben Maps\b", "en maps"),
    (r"\bEndgame\b", "fin de jeu (Endgame)"),
    (r"\bPrend en charge (les|des|tout|toute|une|un)\b", r"Soutient \1"), (r"\bprend en charge\b", "soutient"),
    # mots du jeu gardés en anglais (comme dans le jeu) : remettre le nom français avant
    (r"\b(Shocked|Ignited|Chilled|Frozen|Poisoned|Electrocuted|Maimed|Intimidated|Blinded|Cursed|Marked|Bleeding) ennemis\b",
     r"des ennemis \1"),
    (r"\b(Shocked|Ignited|Chilled|Frozen|Poisoned|Electrocuted|Maimed|Intimidated|Blinded|Cursed|Marked|Bleeding) cibles\b",
     r"des cibles \1"),
    (r"\b(Shocked|Ignited|Chilled|Frozen|Poisoned|Electrocuted|Maimed|Intimidated|Blinded|Cursed|Marked|Bleeding) ennemi\b",
     r"un ennemi \1"),
    (r"\b(Shocked|Ignited|Chilled|Frozen|Poisoned|Electrocuted|Maimed|Intimidated|Blinded|Cursed|Marked|Bleeding) cible\b",
     r"une cible \1"),
    (r"\b(Shocked|Ignited|Chilled|Desecrated|Jagged) [Ss]ol\b", r"\1 Ground"),
    (r"\bdes des\b", "des"), (r"\b(les|tuer les) des ennemis\b", r"\1 ennemis"),
    (r"\b(Elemental|Projectile|Persistent|Physical|Lightning|Fire|Cold|Chaos) ([Dd]égâts|[Cc]ompétences|[Rr]ésistances|[Aa]ttaques|surfaces)\b",
     lambda m: f"{m.group(2).lower()} {m.group(1)}"),
    (r"\b(quel|quelle|un|une|le|la|les|des|du) Chaining (\w+)( de foudre)?", r"\1 \2\3 (Chaining)"),
    (r"\bChaining (\w+)( de foudre)?", r"des \1\2 (Chaining)"),
    (r"\bEmpowering (votre|vos|la|le|les)\b", r"renforçant (Empower) \1"),
    (r"\bConsumes (votre|vos|un|une|le|la|les|tous|toutes|a)\b", r"consomme \1"),
    (r"\bconsomme votre ([A-Z]\w+ Charges)\b", r"consomme vos \1"),
    (r"\b(Elemental|Projectile|Persistent|Physical|Lightning|Fire|Cold|Chaos) ([Aa]ttaque|[Cc]ompétence)\b",
     lambda m: f"{m.group(2).lower()} {m.group(1)}"),
    (r"\bune? (froid|[Ff]eu|[Ff]oudre) Infusion\b",
     lambda m: "une " + {"froid": "Cold", "feu": "Fire", "foudre": "Lightning"}[m.group(1).lower()] + " Infusion"),
    (r"(^|[.!?] )consomme\b", r"\1Consomme"),
    (r"\bCritical Hit chance\b", "chance de Critical Hit"),
    (r"\bHeavy Stun accumulation\b", "accumulation de Heavy Stun"),
    (r"\s+([,.])", r"\1"),
]
_FIX_RE = [(re.compile(a), b) for a, b in _FIX]


def fix_fr(text: str) -> str:
    """Corrige une traduction automatique (vocabulaire du jeu, « Acte N »…)."""
    if not text:
        return text
    for rx, rep in _FIX_RE:
        text = rx.sub(rep, text)
    text = text.replace("de l'Acte", "de l'Acte").replace("de le build", "du build").replace("à le build", "au build")
    return text


def phrase(en: str) -> str:
    """Traduction faite à la main d'un point fort / faible court ('' si inconnu)."""
    return PHRASES.get(en.strip().rstrip(".!").lower(), "")


def sentences(text: str, longer_than: int = 170) -> list[str]:
    """Découpe un long paragraphe en phrases (les textes courts restent entiers)."""
    if len(text) <= longer_than:
        return [text]
    parts = re.split(r"(?<=[.!?»])\s+(?=[A-ZÀ-ÖØ-Ý«\"])", text)
    out: list[str] = []
    for p in parts:
        p = p.strip()
        if not p:
            continue
        if out and len(p) < 40:  # bout de phrase très court : on le recolle
            out[-1] += " " + p
        else:
            out.append(p)
    return out or [text]


# ---------------------------------------------------------------------------
# Lexique : mots du jeu restés en anglais → explication courte en français
# (motif anglais, nom affiché, explication). Montré dans la fiche de gemme et au survol des astuces.
# ---------------------------------------------------------------------------
LEXIQUE: list[tuple[str, str, str]] = [
    (r"Frenzy Charges?", "Frenzy Charge", "Charge de frénésie : s'accumule (durée limitée) ; certaines compétences la consomment pour un effet plus fort."),
    (r"Power Charges?", "Power Charge", "Charge de puissance : s'accumule ; souvent consommée par des compétences offensives."),
    (r"Endurance Charges?", "Endurance Charge", "Charge d'endurance : s'accumule ; souvent liée à la défense, consommée par certaines compétences."),
    (r"Heavy Stun(?:ned)?", "Heavy Stun", "Étourdissement lourd : barre d'étourdissement pleine, l'ennemi est immobilisé plusieurs secondes."),
    (r"Stun(?:ned)?", "Stun", "Étourdissement : interrompt l'action de la cible un court instant."),
    (r"Electrocut(?:e|ed|ion)", "Electrocute", "Électrocution : se remplit avec les dégâts de foudre ; la cible est paralysée un moment."),
    (r"Shock(?:ed|s)?", "Shock", "Électrisé : la cible subit plus de dégâts pendant un moment."),
    (r"Freez(?:e|es|ing)|Frozen", "Freeze", "Gel : se remplit avec les dégâts de froid ; la cible gelée ne peut plus agir un moment."),
    (r"Chill(?:ed|s)?", "Chill", "Refroidi : la cible est ralentie."),
    (r"Ignit(?:e|es|ed|ing)", "Ignite", "Brûlure : dégâts de feu sur la durée après un coup de feu."),
    (r"Bleed(?:ing|s)?|Blood Loss", "Bleeding", "Saignement : dégâts physiques sur la durée."),
    (r"Poison(?:ed|s)?", "Poison", "Poison : dégâts de chaos sur la durée, qui se cumulent."),
    (r"Elemental Ailments?", "Elemental Ailment", "Altération élémentaire : brûlure, gel, refroidi, électrisé, électrocution."),
    (r"Maim(?:ed|s)?", "Maim", "Mutilé : la cible est ralentie."),
    (r"Intimidat(?:e|ed|es)", "Intimidate", "Intimidé : la cible subit plus de dégâts d'attaque."),
    (r"Blind(?:ed)?", "Blind", "Aveuglé : la cible touche moins bien et esquive moins."),
    (r"Exposure", "Exposure", "Exposition : baisse la résistance de l'ennemi à un élément."),
    (r"(?:Break|Broken|Breaks) Armour|Armour Break", "Armour Break", "Briser l'armure : réduit l'armure de l'ennemi ; complètement brisée, il prend beaucoup plus de dégâts physiques."),
    (r"Cull(?:ing|ed)?", "Culling", "Achever : tue d'un coup un ennemi déjà très bas en vie."),
    (r"Critical Hits?", "Critical Hit", "Coup critique : coup qui fait beaucoup plus de dégâts."),
    (r"Empower(?:ed|ing|s)?", "Empower", "Renforcer : la prochaine attaque du type indiqué est améliorée (par exemple répétée)."),
    (r"Ancestral(?:ly)? Boost(?:ed)?", "Ancestral Boost", "Boost ancestral : la prochaine frappe de ce type est bien plus forte."),
    (r"Perfect Timing", "Perfect Timing", "Timing parfait : appuyer au bon moment donne un bonus."),
    (r"Consum(?:e|es|ed|ing)", "Consume", "Consommer : utiliser (et retirer) une charge, un cadavre ou une altération pour un effet bonus."),
    (r"Chain(?:ing|s)?", "Chain", "Rebond : le projectile ou l'éclair saute vers un autre ennemi proche."),
    (r"Pierc(?:e|es|ing)", "Pierce", "Transpercer : le projectile traverse l'ennemi et continue."),
    (r"Cooldowns?", "Cooldown", "Temps de recharge avant de pouvoir réutiliser la compétence."),
    (r"Persistent", "Persistent", "Persistant : reste actif en permanence et réserve de l'Esprit (Spirit)."),
    (r"Spirit", "Spirit", "Esprit : ressource réservée par les buffs persistants et les serviteurs."),
    (r"Presence", "Presence", "Présence : zone autour de toi où agissent tes auras et certains effets."),
    (r"Herald", "Herald", "Héraut : buff persistant qui ajoute un effet quand tu tues des ennemis."),
    (r"Aura", "Aura", "Aura : effet permanent autour de toi (sur toi, tes alliés ou les ennemis proches)."),
    (r"Trigger(?:ed|s)?", "Trigger", "Déclenché : lancé automatiquement quand une condition est remplie."),
    (r"Channel(?:l?ing|led)?", "Channel", "Canaliser : maintenir la touche ; l'effet continue ou monte tant que tu tiens."),
    (r"Curses?|Cursed", "Curse", "Malédiction : affaiblit les ennemis d'une zone."),
    (r"Marks?|Marked", "Mark", "Marque : sur une seule cible ; donne un effet quand elle est touchée ou activée."),
    (r"Rage", "Rage", "Rage : se gagne en frappant, augmente les dégâts d'attaque, retombe hors combat."),
    (r"Glory", "Glory", "Gloire : ressource gagnée en combat, dépensée par certaines compétences."),
    (r"Combo", "Combo", "Combo : compteur qui monte quand tu enchaînes les coups ; certaines compétences le dépensent."),
    (r"Totems?", "Totem", "Totem : objet posé au sol qui utilise une compétence à ta place."),
    (r"Minions?", "Minion", "Serviteur : créature invoquée qui se bat pour toi."),
    (r"Companions?", "Companion", "Compagnon : bête ou esprit qui te suit et se bat avec toi."),
    (r"Remnants?", "Remnant", "Reste : orbe laissé au sol, à ramasser pour un bonus."),
    (r"Runic Ward", "Runic Ward", "Garde runique : protection temporaire qui absorbe des coups."),
    (r"Ice Crystals?", "Ice Crystal", "Cristal de glace : créé par certaines compétences, explose quand on le frappe."),
    (r"Shapeshift(?:ed|ing)?", "Shapeshift", "Métamorphose : te transforme (ours, loup, wyverne…)."),
    (r"Leech(?:es|ed|ing)?", "Leech", "Vol de vie / mana : récupère une partie des dégâts infligés, sur la durée."),
    (r"Low Life", "Low Life", "Vie basse : moins de 35 % de ta vie."),
    (r"Energy Shield", "Energy Shield", "Bouclier d'énergie : protection au-dessus de la vie, qui se recharge."),
    (r"Evasion", "Evasion", "Évasion : chance d'éviter complètement les coups."),
    (r"Armour", "Armour", "Armure : réduit les dégâts physiques des coups reçus."),
    (r"Thorns", "Thorns", "Épines : dégâts renvoyés à l'ennemi qui te frappe."),
    (r"Hazards?", "Hazard", "Danger au sol : zone ou piège posé qui blesse les ennemis."),
    (r"Grenades?", "Grenade", "Grenade : lancée, rebondit puis explose après un délai."),
    (r"Warcr(?:y|ies)", "Warcry", "Cri de guerre : effet de zone, souvent renforce tes prochaines attaques."),
    (r"Slams?", "Slam", "Slam : frappe au sol qui touche une zone."),
    (r"Strikes?", "Strike", "Strike : frappe de corps à corps sur la cible devant toi."),
    (r"Debuffs?", "Debuff", "Effet négatif sur l'ennemi."),
    (r"Buffs?", "Buff", "Effet positif sur toi ou tes alliés."),
]
_LEX_RE = [(re.compile(r"(?<![\w-])(?:" + p + r")(?![\w-])"), name, d) for p, name, d in LEXIQUE]


def lexique_in(text: str, limit: int = 5) -> list[tuple[str, str]]:
    """Mots du jeu présents dans un texte anglais → [(nom, explication)] (sans doublon, dans l'ordre du lexique)."""
    out: list[tuple[str, str]] = []
    for rx, name, d in _LEX_RE:
        if rx.search(text) and all(n != name for n, _ in out):
            out.append((name, d))
            if len(out) >= limit:
                break
    return out


def lexique_def(name: str) -> str:
    for _p, n, d in LEXIQUE:
        if n == name:
            return d
    return ""


def lexique_pattern() -> str:
    """Motif unique pour repérer ces mots dans une astuce (sans les plus courants : Buff, Strike…)."""
    skip = {"Buff", "Debuff", "Strike", "Slam", "Armour", "Evasion", "Minion", "Aura", "Mark", "Spirit"}
    return "|".join(p for p, n, _d in LEXIQUE if n not in skip)


def lexique_name(word: str) -> str:
    for rx, name, _d in _LEX_RE:
        if rx.fullmatch(word):
            return name
    return ""
