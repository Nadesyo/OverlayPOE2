"""Mise à jour automatique du .exe depuis les « Releases » GitHub du dépôt (version.REPO).

Au démarrage (en arrière-plan) : on lit la dernière release ; si sa version est plus récente,
on télécharge le .exe, on vérifie sa taille (et son empreinte SHA-256 si GitHub la donne),
puis on le met à la place de l'ancien. Windows ne permet pas d'écraser un .exe qui tourne,
mais permet de le renommer : l'ancien devient « .old » (effacé au lancement suivant).
La nouvelle version est donc active au prochain lancement. Rien ne se passe hors du .exe (mode développeur).
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import urllib.request
from pathlib import Path
from typing import Callable, Optional

from .version import EXE_NAME, REPO, VERSION

API = f"https://api.github.com/repos/{REPO}/releases/latest"
UA = {"User-Agent": "PoE2-Compagnon-updater", "Accept": "application/vnd.github+json"}


def frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def _ver(tag: str) -> tuple:
    out = []
    for part in tag.strip().lstrip("vV").split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        out.append(int(digits) if digits else 0)
    return tuple(out + [0] * (3 - len(out)))


def cleanup_old() -> None:
    """Efface l'ancien .exe laissé par la mise à jour précédente."""
    if frozen():
        old = Path(sys.executable).with_suffix(".old")
        try:
            old.unlink(missing_ok=True)
        except OSError:
            pass


def latest() -> Optional[dict]:
    """Dernière release : {"version", "url", "size", "sha256", "notes"} ou None (pas de réseau, pas de release…)."""
    try:
        with urllib.request.urlopen(urllib.request.Request(API, headers=UA), timeout=10) as r:
            rel = json.loads(r.read().decode("utf-8"))
    except Exception:
        return None
    asset = next((a for a in rel.get("assets", []) if a.get("name", "").lower() == EXE_NAME.lower()), None)
    if not asset:
        return None
    digest = asset.get("digest") or ""
    return {"version": rel.get("tag_name", "").lstrip("vV"), "url": asset["browser_download_url"],
            "size": int(asset.get("size") or 0), "sha256": digest[7:] if digest.startswith("sha256:") else "",
            "notes": (rel.get("body") or "").strip()}


def check_and_install(log: Callable[[str], None] = lambda m: None) -> Optional[str]:
    """Vérifie et installe la mise à jour. Renvoie la nouvelle version installée, ou None."""
    if not frozen():
        return None
    info = latest()
    if not info or _ver(info["version"]) <= _ver(VERSION):
        return None
    exe = Path(sys.executable)
    tmp = exe.with_suffix(".new")
    log(f"mise à jour : {VERSION} → {info['version']}")
    try:
        h = hashlib.sha256()
        with urllib.request.urlopen(urllib.request.Request(info["url"], headers={"User-Agent": UA["User-Agent"]}),
                                    timeout=60) as r, open(tmp, "wb") as f:
            while chunk := r.read(1 << 16):
                f.write(chunk)
                h.update(chunk)
        if info["size"] and tmp.stat().st_size != info["size"]:
            raise OSError("taille différente")
        if info["sha256"] and h.hexdigest().lower() != info["sha256"].lower():
            raise OSError("empreinte SHA-256 différente")
        old = exe.with_suffix(".old")
        old.unlink(missing_ok=True)
        os.replace(exe, old)  # renommer le .exe en cours d'exécution est permis
        try:
            os.replace(tmp, exe)
        except OSError:
            os.replace(old, exe)  # on remet l'ancien
            raise
    except Exception as e:  # réseau coupé, antivirus, disque… : on réessaiera au prochain lancement
        log(f"mise à jour échouée : {e}")
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return None
    log(f"mise à jour installée : {info['version']}")
    return info["version"]
