"""Lecture du journal du jeu (Client.txt), en lecture seule. Motifs repris de POE2 Saegida (MIT)."""
from __future__ import annotations

import os
import re
import string
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

_PREFIX = re.compile(r"^(?P<ts>\d{4}/\d{2}/\d{2} \d{2}:\d{2}:\d{2}) \d+ \w+ \[\w+ Client \d+\] (?P<body>.*)$")
_ZONE = re.compile(r'^Generating level (?P<level>\d+) area "(?P<code>[^"]+)"')
_LEVEL = re.compile(r"^: (?P<name>\S+) \((?P<cls>[^)]+)\) is now level (?P<level>\d+)")
_SLAIN = re.compile(r"^: (?P<name>\S+) has been slain\.")
_SPEECH = re.compile(r"^(?P<who>[A-Z][^:#@$%&\[\]]{1,60}): (?P<text>.+)$")  # dialogue d'un PNJ ou d'un boss
_REWARD = re.compile(r"^: (?P<name>\S+) ha(?:s|ve) received (?P<text>.+?)\.$")
_MARKUP = re.compile(r"\[(?:[^\[\]|]*\|)?([^\[\]]*)\]")  # « [Resistances|Cold Resistance] » → « Cold Resistance »
_SERVER = re.compile(r"^Connecting to instance server at (?P<ip>\d+\.\d+\.\d+\.\d+):\d+")
_CONNECT = re.compile(r"^Connect time to instance server was (?P<ms>\d+)ms")
# lignes techniques du jeu au même format « Nom: texte » (pas des dialogues)
_NOT_SPEECH = re.compile(r"hash|adapter|Duration|Unable|Failed|Invalid|File Not Found|No NPC|Error|Warning|"
                         r"Connect|Shader|Texture|Steam|device|bone ", re.I)
_LOADING = re.compile(r"^\[LOADING SCREEN\] \((?P<area>[^)]+)\)")
_ALLOC = re.compile(r"^Successfully allocated passive skill id: (?P<sid>[^,]+), name: (?P<name>.+)$")
_PASSIVE = re.compile(r"^: You have received (?P<n>\d+|a) (?P<weapon>Weapon Set )?Passive Skill Points?")


@dataclass
class Event:
    kind: str  # zone / level / death / passive
    zone: str = ""
    area_level: int = 0
    name: str = ""
    cls: str = ""
    level: int = 0
    points: int = 0
    ts: float = 0.0  # heure de la ligne du journal (secondes depuis 1970)


def parse(line: str) -> Optional[Event]:
    m = _PREFIX.match(line.rstrip("\r\n"))
    if not m:
        return None
    ev = _parse_body(m.group("body"))
    if ev:
        try:
            ev.ts = time.mktime(time.strptime(m.group("ts"), "%Y/%m/%d %H:%M:%S"))
        except (ValueError, OverflowError):
            pass
    return ev


def _parse_body(body: str) -> Optional[Event]:
    if z := _ZONE.match(body):
        return Event("zone", zone=z.group("code").lower(), name=z.group("code"), area_level=int(z.group("level")))
    if lv := _LEVEL.match(body):
        return Event("level", name=lv.group("name"), cls=lv.group("cls"), level=int(lv.group("level")))
    if sv := _SERVER.match(body):
        return Event("server", name=sv.group("ip"))
    if ct := _CONNECT.match(body):
        return Event("connect", level=int(ct.group("ms")))
    if ld := _LOADING.match(body):
        return Event("area", name=ld.group("area"))
    if a := _ALLOC.match(body):
        return Event("alloc", name=a.group("sid").strip(), cls=a.group("name").strip())
    if d := _SLAIN.match(body):
        return Event("death", name=d.group("name"))
    if (sp := _SPEECH.match(body)) and not _NOT_SPEECH.search(sp.group("who")):
        return Event("speech", name=sp.group("who").strip(), cls=sp.group("text").strip())
    if p := _PASSIVE.match(body):
        n = p.group("n")
        return Event("passive", points=1 if n == "a" else int(n), name="weapon" if p.group("weapon") else "")
    if rw := _REWARD.match(body):
        return Event("reward", name=rw.group("name"), cls=_MARKUP.sub(r"\1", rw.group("text")))
    return None


def find_client_txt() -> Optional[Path]:
    """Cherche Client.txt : bibliothèques Steam (libraryfolders.vdf), installation GGG, lecteurs courants."""
    cands: list[Path] = []
    rel = Path("steamapps/common/Path of Exile 2/logs/Client.txt")
    steam_roots = []
    for env in ("ProgramFiles(x86)", "ProgramFiles"):
        if os.environ.get(env):
            steam_roots.append(Path(os.environ[env]) / "Steam")
    for root in steam_roots:
        vdf = root / "steamapps/libraryfolders.vdf"
        try:
            for p in re.findall(r'"path"\s+"([^"]+)"', vdf.read_text(encoding="utf-8", errors="replace")):
                cands.append(Path(p.replace("\\\\", "\\")) / rel)
        except OSError:
            pass
        cands.append(root / rel)
    for env in ("ProgramFiles(x86)", "ProgramFiles"):
        if os.environ.get(env):
            cands.append(Path(os.environ[env]) / "Grinding Gear Games/Path of Exile 2/logs/Client.txt")
    for d in string.ascii_uppercase[2:]:
        for base in ("Steam", "SteamLibrary", "Program Files (x86)/Steam", "Games/Steam"):
            cands.append(Path(f"{d}:/{base}") / rel)
        cands.append(Path(f"{d}:/Grinding Gear Games/Path of Exile 2/logs/Client.txt"))
    found = [c for c in cands if c.is_file()]
    if not found:
        return None
    return max(found, key=lambda p: p.stat().st_mtime)  # le plus récent = celui qui sert


class LogTail:
    """Suit la fin du fichier. `history()` relit la fin pour retrouver où on en est au lancement."""

    def __init__(self, path: Path):
        self.path = path
        self.pos = path.stat().st_size if path.exists() else 0

    def history(self, max_bytes: int = 3_000_000, start: int = -1) -> list[Event]:
        """Relit le journal depuis `start` (déjà lu jusque-là), ou les derniers `max_bytes`."""
        size = self.path.stat().st_size
        with open(self.path, "rb") as f:
            if 0 <= start <= size:
                f.seek(start)
                if start:
                    f.readline()  # repartir au début d'une ligne
            else:
                f.seek(max(0, size - max_bytes))
            data = f.read().decode("utf-8", errors="replace")
        self.pos = size
        out = []
        for line in data.splitlines():
            if ev := parse(line):
                out.append(ev)
        return out

    def poll(self) -> list[Event]:
        try:
            size = self.path.stat().st_size
        except OSError:
            return []
        if size < self.pos:  # fichier recréé / vidé
            self.pos = 0
        if size == self.pos:
            return []
        with open(self.path, "rb") as f:
            f.seek(self.pos)
            data = f.read(size - self.pos)
        # ne garder que les lignes complètes
        cut = data.rfind(b"\n")
        if cut < 0:
            return []
        self.pos += cut + 1
        out = []
        for line in data[:cut].decode("utf-8", errors="replace").splitlines():
            if ev := parse(line):
                out.append(ev)
        return out
