"""Import complet d'un build depuis une adresse Maxroll ou Mobalytics.

Maxroll : on lit le « planner » lié au guide (toutes les variantes, gemmes par acte, ordre des gemmes,
notes du guide). Adresses acceptées : /poe2/build-guides/…, /poe2/planner/<id>, /poe2/pob/<id>.
Mobalytics : on lit les données de la page (variantes, gemmes, récompenses de quête, descriptions).
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import re
import os
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from typing import Callable, Optional

from . import gems, glossaire, passives
from .build import (ENDGAME, Build, Group, Note, OrderItem, QuestChoice, Stage, acts_from_name,
                    annotate_stages)

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
Progress = Callable[[str], None]
TERMS: set[str] = set()  # noms du jeu vus dans les notes (objets, gemmes, passifs) : jamais traduits
KINDS: dict[str, str] = {}  # texte → "pro" / "con" (colonnes « points forts / faibles » de Maxroll)


class ImportError_(Exception):
    pass


class Blocked(ImportError_):
    """Le site refuse les téléchargements automatiques (protection anti-robots)."""

    def __init__(self, url: str):
        super().__init__("Ce site bloque les téléchargements automatiques. Ouvre la page dans ton navigateur, "
                         "fais Ctrl+S (« Page web complète » ou « HTML »), puis glisse le fichier dans l'overlay.")
        self.url = url


def fetch(url: str, headers: Optional[dict] = None) -> str:
    h = {"User-Agent": UA, "Accept": "*/*"}
    h.update(headers or {})
    req = urllib.request.Request(url, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        if e.code in (403, 429, 503):
            raise Blocked(url) from e
        raise


def import_url(url: str, progress: Progress = lambda s: None) -> Build:
    url = url.strip().strip('"')
    if os.path.isfile(url):
        return import_file(url, progress)
    if not url.startswith("http"):
        url = "https://" + url
    if "maxroll.gg" in url:
        return import_maxroll(url, progress)
    if "mobalytics.gg" in url:
        return import_mobalytics(url, progress)
    raise ImportError_("Adresse non reconnue : colle un lien Maxroll ou Mobalytics.")


# ---------------------------------------------------------------------------
# Texte riche (format « Lexical » utilisé par Maxroll et Mobalytics)
# ---------------------------------------------------------------------------
def lexical_blocks(root) -> list[tuple[str, bool]]:
    """Découpe un document Lexical en blocs de texte (paragraphes, puces). Renvoie (texte, est_un_avertissement)."""
    blocks: list[tuple[str, bool]] = []

    def text_of(node) -> str:
        if isinstance(node, dict):
            t = node.get("type")
            if t == "text":
                return node.get("text", "")
            if t in ("embed", "static-data-widget"):
                txt = node.get("text") or node.get("label") or ""
                if node.get("embedType") == "poe2-item" and re.fullmatch(r"[A-Za-z0-9]+", txt) \
                        and re.search(r"[a-z][A-Z]", txt):
                    return ""  # étiquette interne du planner (« CampaignBows ») : on l'enlève
                if txt:
                    TERMS.add(txt)
                return txt
            if t == "linebreak":
                return "\n"
            return "".join(text_of(c) for c in node.get("children", []))
        return ""

    def walk(node, warn=False, kind=""):
        if not isinstance(node, dict):
            return
        t = node.get("type") or ""
        if t == "pros-cons-container":
            cols = [c for c in node.get("children", []) if isinstance(c, dict)]
            for i, c in enumerate(cols):
                walk(c, warn, "pro" if i == 0 else "con")
            return
        if t in ("disclaimer", "disclaimer-container", "callout"):
            title = "".join(text_of(c) for c in node.get("children", []) if c.get("type") == "disclaimer-title")
            dtype = str(node.get("disclaimerType") or "")
            is_warn = dtype in ("warning", "danger", "important", "error") or bool(
                re.search(r"warn|important|caution", title, re.I))
            for c in node.get("children", []):
                if c.get("type") != "disclaimer-title":
                    walk(c, is_warn)
            return
        if t in ("paragraph", "listitem", "heading", "quote"):
            own = [c for c in node.get("children", []) if not (isinstance(c, dict) and c.get("type") == "list")]
            txt = "".join(text_of(c) for c in own).strip()
            for part in re.split(r"\n(?=- |• )|\n{2,}", txt):
                part = re.sub(r"^[-•]\s*", "", part.strip())
                if part and t != "heading":
                    part = re.sub(r"[ \t]+", " ", part)
                    part = re.sub(r" ([,.;:])", r"\1", part)
                    blocks.append((part, warn))
                    if kind:
                        KINDS[part] = kind
            for c in node.get("children", []):
                if isinstance(c, dict) and c.get("type") == "list":
                    walk(c, warn, kind)
            return
        for c in node.get("children", []):
            walk(c, warn, kind)

    if isinstance(root, dict):
        walk(root.get("root", root))
    # dédoublonne en gardant l'ordre
    seen, out = set(), []
    for txt, w in blocks:
        if len(txt) < 4 or txt in seen:
            continue
        seen.add(txt)
        out.append((txt, w))
    return out


ASCENDANCIES = {"Huntress1": "Amazon", "Huntress2": "Ritualist", "Ranger1": "Deadeye", "Ranger3": "Pathfinder",
                "Warrior1": "Titan", "Warrior2": "Warbringer", "Warrior3": "Smith of Kitava",
                "Sorceress1": "Stormweaver", "Sorceress2": "Chronomancer", "Witch1": "Infernalist",
                "Witch2": "Blood Mage", "Witch3": "Lich", "Monk2": "Invoker", "Monk3": "Acolyte of Chayula",
                "Mercenary1": "Tactician", "Mercenary2": "Witchhunter", "Mercenary3": "Gemling Legionnaire",
                "Druid1": "Oracle", "Druid2": "Shaman"}

# ---------------------------------------------------------------------------
# Maxroll
# ---------------------------------------------------------------------------
def _maxroll_profile(pid: str) -> dict:
    raw = fetch(f"https://planners.maxroll.gg/profiles/load/poe2/{pid}",
                {"Origin": "https://maxroll.gg", "Referer": "https://maxroll.gg/"})
    return json.loads(raw)


def _eq_variant(eq: dict, step_name: str) -> Optional[dict]:
    """Variante d'équipement (avec « Stat Priority ») qui correspond à l'étape de gemmes."""
    vs = [v for v in eq.get("variants") or [] if v.get("priority")]
    if not vs:
        return None
    clean = lambda s: re.sub(r"\{[^}]*\}", "", s or "").strip().lower()  # noqa: E731
    sn = clean(step_name)
    for v in vs:
        if clean(v.get("name")) == sn:
            return v
    words = set(re.findall(r"[a-z]+", sn)) - {"act", "the", "and", "of"}
    best = max(vs, key=lambda v: len(words & set(re.findall(r"[a-z]+", clean(v.get("name"))))))
    if words & set(re.findall(r"[a-z]+", clean(best.get("name")))):
        return best
    act = eq.get("active", 0)
    allv = eq.get("variants") or []
    if isinstance(act, int) and 0 <= act < len(allv) and allv[act].get("priority"):
        return allv[act]
    return vs[0]


def import_maxroll(url: str, progress: Progress) -> Build:
    planner_id = None
    title = ""
    if m := re.search(r"/poe2/planner/([a-z0-9]+)", url):
        planner_id = m.group(1)
    elif m := re.search(r"/poe2/pob/([a-z0-9]+)", url):
        progress("Lecture du code Path of Building…")
        prof = _maxroll_profile(m.group(1))
        data = json.loads(prof["data"])
        if data.get("pobCode"):
            b = build_from_pob(data["pobCode"], prof.get("name") or "Build", "maxroll", url)
            return b
        planner_id = m.group(1)
    else:
        progress("Lecture de la page du guide…")
        page = fetch(url)
        ids = re.findall(r"maxroll\.gg/poe2/planner/([a-z0-9]+)", page)
        if not ids:
            pobs = re.findall(r"maxroll\.gg/poe2/pob/([a-z0-9]+)", page)
            if pobs:
                return import_maxroll(f"https://maxroll.gg/poe2/pob/{pobs[0]}", progress)
            raise ImportError_("Aucun planner Maxroll trouvé sur cette page.")
        planner_id = ids[0]
        if tm := re.search(r"<title>([^<]+)</title>", page):
            title = re.sub(r"\s*[-|–].*$", "", tm.group(1)).strip()
            title = re.sub(r"\s+Build Guide\b.*$", "", title, flags=re.I).strip()

    progress("Téléchargement du planner Maxroll…")
    prof = _maxroll_profile(planner_id)
    data = json.loads(prof["data"])
    build = Build(name=title or prof.get("name") or "Build Maxroll", source="maxroll", url=url,
                  author=(prof.get("user") or {}).get("username", ""),
                  imported=dt.date.today().isoformat())

    profiles = [p for p in data.get("profiles", []) if not p.get("hidden")] or data.get("profiles", [])
    for p in profiles:
        build.ascendancy = build.ascendancy or ASCENDANCIES.get(p.get("ascendancy", ""), p.get("ascendancy", ""))
        if not build.quests and p.get("questMods"):
            build.quests = maxroll_quests(p["questMods"])
        variant = p.get("name", "")
        notes_by_widget = p.get("widgetNotes") or {}
        variant_notes: list[Note] = []
        seen_txt: set[str] = set()
        for widget in ("equipment", "skills", "passives", "ascendancy"):
            for txt, warn in lexical_blocks(notes_by_widget.get(widget)):
                if txt not in seen_txt:
                    seen_txt.add(txt)
                    variant_notes.append(Note(txt, warn=warn, cat=widget))
        steps = (p.get("skills") or {}).get("steps") or []
        eq = p.get("equipment") or {}
        tree_vars = (p.get("passives") or {}).get("variants") or []
        for k, st in enumerate(steps):
            sname = re.sub(r"\{[^}]*\}", "", st.get("name", "")).strip() or variant
            stage = Stage(name=sname, variant=variant, acts=acts_from_name(sname) or acts_from_name(variant))
            tv = _tree_variant(tree_vars, sname, (p.get("passives") or {}).get("active", 0))
            if tv:
                hist = [str(n) for n in tv.get("history", [])]
                stage.passives = [n for n in hist if not passives.is_ascendancy(n)]
                stage.asc = [n for n in hist if passives.is_ascendancy(n)]
                # Maxroll : 0 = Force, 1 = Dextérité, 2 = Intelligence (vérifié sur des builds Str / Dex / Int)
                stage.attrs = {str(k): ("Str", "Dex", "Int")[v] for k, v in (tv.get("attributes") or {}).items()
                               if v in (0, 1, 2)}
            ev = _eq_variant(eq, sname)
            if ev:
                stage.prio = {slot: {"req": [o["id"] for o in v.get("required", []) if o.get("id")],
                                     "opt": [o["id"] for o in v.get("optional", []) if o.get("id")]}
                              for slot, v in (ev.get("priority") or {}).items()}
            for sk in st.get("skills", []):
                gl = [g for g in sk.get("gems", []) if g.get("id")]
                if not gl:
                    continue
                main = gl[0]["id"]
                sup = [g["id"] for g in gl[1:] if gems.is_support(g["id"])]
                if not gems.is_real_gem(main) and not sup:
                    continue
                main_name = gems.name(main, gl[0].get("minion") or "")
                stage.groups.append(Group(main_name, [gems.name(s) for s in sup], gems.short_id(main),
                                          [gems.short_id(s) for s in sup]))
            for gid in st.get("gemOrder") or []:
                if gems.is_real_gem(gid):
                    stage.order.append(OrderItem(gems.name(gid), gems.kind(gid), gems.short_id(gid)))
            stage.notes = [Note(n.en, n.fr, n.warn, n.cat) for n in variant_notes]  # notes de la variante, à chaque étape
            build.stages.append(stage)

    for key in ("intro",):
        for txt, warn in lexical_blocks((data.get("globalNotes") or {}).get(key)):
            build.notes.append(Note(txt, warn=warn, cat="intro", kind=KINDS.get(txt, "")))
    build.terms = sorted(TERMS)
    annotate_stages(build.stages)
    if not build.stages:
        raise ImportError_("Ce planner Maxroll ne contient pas d'étapes de gemmes.")
    return build


def _tree_variant(variants: list, step_name: str, active) -> Optional[dict]:
    """Arbre de passifs qui correspond à l'étape (« Thorns Swap » ↔ « ThornsSwap »), sinon le seul / l'actif."""
    if not variants:
        return None
    n = gems.norm(step_name)
    for v in variants:
        if gems.norm(v.get("name", "")) == n:
            return v
    if len(variants) == 1:
        return variants[0]
    i = active if isinstance(active, int) and 0 <= active < len(variants) else 0
    return variants[i]


def build_from_pob(code: str, name: str, source: str, url: str) -> Build:
    """Code Path of Building → étapes (un « SkillSet » par étape)."""
    s = code.strip().replace("-", "+").replace("_", "/")
    s += "=" * (-len(s) % 4)
    xml = zlib.decompress(base64.b64decode(s)).decode("utf-8", errors="replace")
    root = ET.fromstring(xml)
    b = root.find("Build")
    build = Build(name=name, source=source, url=url, imported=dt.date.today().isoformat())
    if b is not None:
        build.cls = b.get("className", "")
        build.ascendancy = b.get("ascendClassName", "")
    skills = root.find("Skills")
    for ss in (skills.findall("SkillSet") if skills is not None else []):
        sname = re.sub(r"\{[^}]*\}", "", ss.get("title", "")).strip() or "Build"
        stage = Stage(name=sname, acts=acts_from_name(sname))
        for sk in ss.findall("Skill"):
            if sk.get("enabled") == "false":
                continue
            gs = [g for g in sk.findall("Gem") if g.get("enabled") != "false"]
            names = [g.get("nameSpec") or "" for g in gs]
            ids = [(g.get("gemId") or "").rsplit("/", 1)[-1] for g in gs]
            if not names:
                continue
            sup_idx = [i for i in range(1, len(gs)) if "Support" in ids[i] or "Support" in (gs[i].get("skillId") or "")]
            build_group = Group(names[0], [names[i] for i in sup_idx] or names[1:], ids[0], [ids[i] for i in sup_idx])
            stage.groups.append(build_group)
        build.stages.append(stage)
    annotate_stages(build.stages)
    return build


# ---------------------------------------------------------------------------
# Mobalytics
# ---------------------------------------------------------------------------
def _preloaded_state(page: str) -> dict:
    i = page.find("window.__PRELOADED_STATE__")
    if i < 0:
        raise ImportError_("Données Mobalytics introuvables dans la page.")
    j = page.find("=", i) + 1
    state, _ = json.JSONDecoder().raw_decode(page[j:].lstrip())
    return state


def _find_all(o, pred, out=None):
    if out is None:
        out = []
    if isinstance(o, dict):
        if pred(o):
            out.append(o)
        for v in o.values():
            _find_all(v, pred, out)
    elif isinstance(o, list):
        for v in o:
            _find_all(v, pred, out)
    return out


_ROMAN = {"i", "ii", "iii", "iv", "v"}
_SMALL = {"of", "the", "and", "in", "on", "to", "a"}


def _slug_name(slug: str) -> str:
    words = slug.split("-")
    out = []
    for n, w in enumerate(words):
        if w in _ROMAN:
            out.append(w.upper())
        elif n and w in _SMALL:
            out.append(w)
        else:
            out.append(w[:1].upper() + w[1:])
    return " ".join(out)


def import_file(path: str, progress: Progress = lambda s: None) -> Build:
    """Page enregistrée (Ctrl+S) depuis le navigateur, ou code Path of Building dans un fichier texte."""
    with open(path, encoding="utf-8", errors="replace") as f:
        page = f.read()
    if "__PRELOADED_STATE__" in page:
        canon = re.search(r'<link[^>]+rel="canonical"[^>]+href="([^"]+)"', page)
        return mobalytics_from_html(page, canon.group(1) if canon else path, progress)
    ids = re.findall(r"maxroll\.gg/poe2/(?:planner|pob)/[a-z0-9]+", page)
    if ids:
        return import_maxroll("https://" + ids[0], progress)
    code = re.sub(r"\s+", "", page)
    if re.fullmatch(r"[A-Za-z0-9_\-+/=]{200,}", code):
        name = os.path.splitext(os.path.basename(path))[0]
        return build_from_pob(code, name, "pob", path)
    raise ImportError_("Fichier non reconnu (page Mobalytics, page Maxroll ou code PoB attendu).")


def import_mobalytics(url: str, progress: Progress) -> Build:
    progress("Lecture de la page Mobalytics…")
    return mobalytics_from_html(fetch(url), url, progress)


def mobalytics_from_html(page: str, url: str, progress: Progress) -> Build:
    state = _preloaded_state(page)
    docs = _find_all(state, lambda o: isinstance(o.get("data"), dict) and "buildVariants" in o["data"])
    if not docs:
        raise ImportError_("Ce lien Mobalytics ne ressemble pas à un build.")
    doc = docs[0]
    data = doc["data"]
    title = data.get("name") or ""
    if not title and (tm := re.search(r"<title>([^<]+)</title>", page)):
        title = re.sub(r"\s*[-|–].*$", "", tm.group(1)).strip()
    build = Build(name=title or "Build Mobalytics", source="mobalytics", url=url,
                  imported=dt.date.today().isoformat())

    # Titres et descriptions des variantes
    var_widgets = _find_all(state, lambda o: o.get("__typename", "").endswith("WidgetContentVariantsV1"))
    titles: dict[str, tuple[str, list]] = {}
    for w in var_widgets:
        for cv in (w.get("data") or {}).get("childrenVariants") or []:
            desc = ((cv.get("description") or {}).get("value")) or {}
            titles[str(cv.get("id"))] = (cv.get("title") or "", lexical_blocks(desc))

    for v in (data.get("buildVariants") or {}).get("values") or []:
        vid = str(v.get("id"))
        vtitle, blocks = titles.get(vid, (f"Variante {vid}", []))
        stage = Stage(name=vtitle, variant="", acts=acts_from_name(vtitle))
        for g in ((v.get("skillGems") or {}).get("gems")) or []:
            act = g.get("activeSkill") or {}
            main = act.get("name") or _slug_name(act.get("gemSlug", ""))
            sups = [_slug_name(s.get("gemSlug", "")) for s in g.get("subSkills") or [] if s.get("gemType") == "SUPPORT"]
            if main:
                stage.groups.append(Group(main, sups))
        stage.notes = [Note(t, warn=w, cat="variant") for t, w in blocks]
        build.stages.append(stage)

    for q in ((data.get("questRewards") or {}).get("quests")) or []:
        quest = q.get("quest") or {}
        reward = q.get("reward") or {}
        act_num = int(re.sub(r"\D", "", quest.get("act", "")) or 0)
        text = reward.get("bakedDescription") or ", ".join(reward.get("modifiers") or [])
        if text:
            build.quests.append(QuestChoice(act_num, quest.get("area", ""), quest.get("name", ""), text))

    annotate_stages(build.stages)
    if not build.stages:
        raise ImportError_("Aucune variante trouvée dans ce build Mobalytics.")
    return build


# ---------------------------------------------------------------------------
def translate_build(build: Build, translator, progress: Progress = lambda s: None) -> None:
    """Ajoute la traduction française des notes (les noms de gemmes restent en anglais)."""
    keep: set[str] = set()
    for s in build.stages:
        for g in s.groups:
            keep.add(g.main)
            keep.update(g.supports)
        keep.update(o.name for o in s.order)
    keep.update(TERMS)
    keep.update({"Spirit", "Thorns", "Armour Break", "Huntress", "Ranger", "Ritualist", "Act", "Gold"})
    notes = [n for n in build.notes] + [n for s in build.stages for n in s.notes]
    total = len(notes) + len(build.quests)
    done = 0
    start = time.time()
    for n in notes + list(build.quests):
        # 2 minutes au plus : au-delà (traducteur lent ou bloqué), le reste reste en anglais
        late = time.time() - start > 120 or translator.offline()
        if isinstance(n, QuestChoice):
            if not n.reward_fr and not late:
                n.reward_fr = translator.translate(n.reward_en, keep)
        elif not n.fr:
            n.fr = glossaire.phrase(n.en) or ("" if late else translator.translate(n.en, keep))
        done += 1
        if done % 5 == 0 or done == total:
            progress(f"Traduction des astuces… {done}/{total}"
                     + (" (traducteur indisponible : le reste reste en anglais)" if late else ""))
    translator.save()


# Choix de récompenses Maxroll (« questMods ») : index → option, vérifié sur la section Story Rewards du guide.
MAXROLL_QUESTS = {
    "Medallion": (2, "Valley of the Titans", "Medallion (Clan Relics)",
                  ["+1 Charm Slot, 30% increased Charm Charges gained",
                   "+1 Charm Slot, 30% increased Charm Effect Duration"]),
    "Venom Draught": (3, "Ziggurat Encampment", "Venom Draught",
                      ["25% increased Stun Threshold", "30% increased Elemental Ailment Threshold",
                       "25% increased Mana Regeneration Rate"]),
    "Goddess of Justice": (4, "Abandoned Prison", "Goddess of Justice",
                           ["30% increased Life Recovery from Flasks", "30% increased Mana Recovery from Flasks"]),
    "Great White One": (4, "Whakapanu Island", "Great White One → aileron à Kaimana (Karui Lesson)",
                        ["30% increased Global Armour, Evasion and Energy Shield",
                         "15% of Armour also applies to Elemental Damage, Deflection = 12% of Evasion, "
                         "12% faster start of Energy Shield Recharge"]),
    "Tawhoa's Test": (4, "Halls of the Dead", "Tattoo of Tawhoa", ["+5 to Dexterity", "+5% to Lightning Resistance"]),
    "Tasalio's Test": (4, "Halls of the Dead", "Tattoo of Tasalio", ["+5 to Intelligence", "+5% to Cold Resistance"]),
    "Ngamahu's Test": (4, "Halls of the Dead", "Tattoo of Ngamahu", ["+5 to Strength", "+5% to Fire Resistance"]),
}


def maxroll_quests(quest_mods: dict) -> list[QuestChoice]:
    out = []
    for key, idx in (quest_mods or {}).items():
        for name, (act, area, label, options) in MAXROLL_QUESTS.items():
            if key.endswith(name) and isinstance(idx, int) and 0 <= idx < len(options):
                out.append(QuestChoice(act, area, label, options[idx]))
    return sorted(out, key=lambda q: q.act)
