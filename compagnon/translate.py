"""Traduction automatique anglais → français des astuces des guides.

Utilise le point d'accès public de Google Traduction (sans clé). Seul le texte du guide est envoyé.
Les noms du jeu (gemmes, objets, zones) sont protégés pour rester en anglais.
Un cache évite de retraduire le même texte.
"""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Iterable

_URL = "https://translate.googleapis.com/translate_a/single?client=gtx&sl=en&tl=fr&dt=t&q="
_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) PoE2-Compagnon"


class Translator:
    def __init__(self, cache_path: Path):
        self.cache_path = cache_path
        self.lock = threading.Lock()
        try:
            self.cache: dict[str, str] = json.loads(cache_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.cache = {}

    def save(self) -> None:
        with self.lock:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.cache_path.write_text(json.dumps(self.cache, ensure_ascii=False, indent=0), encoding="utf-8")

    def translate(self, text: str, keep: Iterable[str] = ()) -> str:
        """Traduit un texte. `keep` = termes à garder tels quels (noms de gemmes, objets…)."""
        text = text.strip()
        if not text or not re.search(r"[A-Za-z]{3}", text):
            return text
        key = text
        if key in self.cache:
            return self.cache[key]
        protected, mapping = _protect(text, keep)
        try:
            out = _google(protected)
        except Exception:
            return ""  # pas de réseau : on garde l'anglais
        out = _restore(out, mapping)
        with self.lock:
            self.cache[key] = out
        return out


def _google(text: str) -> str:
    req = urllib.request.Request(_URL + urllib.parse.quote(text), headers={"User-Agent": _UA})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                data = json.loads(r.read().decode("utf-8"))
            return "".join(part[0] for part in data[0] if part and part[0])
        except Exception:
            if attempt == 2:
                raise
            time.sleep(1.5 * (attempt + 1))
    return text


def _protect(text: str, keep: Iterable[str]) -> tuple[str, dict[str, str]]:
    """Remplace les noms du jeu par des jetons que Google ne traduit pas (⟦0⟧, ⟦1⟧…)."""
    mapping: dict[str, str] = {}
    terms = sorted({k for k in keep if k and len(k) > 2}, key=len, reverse=True)
    out = text
    for term in terms:
        for plural in ("s", ""):
            pattern = re.compile(r"(?<![A-Za-z\[])" + re.escape(term) + plural + r"(?![A-Za-z])")
            if pattern.search(out):
                token = f"[{len(mapping)}]"
                mapping[token] = term + plural
                out = pattern.sub(token, out)
    return out, mapping


def _restore(text: str, mapping: dict[str, str]) -> str:
    for token, term in mapping.items():
        num = token.strip("[]")
        text = re.sub(r"\[\s*" + num + r"\s*\]", term, text)
    return text
