"""Ping du serveur de jeu (même mesure que la commande « ping » de Windows, sans droits administrateur).

L'adresse vient du journal du jeu (« Connecting to instance server at IP:port »).
On n'ouvre aucune connexion vers le serveur et on ne touche pas au jeu : simple écho ICMP toutes les 3 s.
"""
from __future__ import annotations

import ctypes
import socket
import struct
import threading
import time
from collections import deque
from typing import Optional


class _Reply(ctypes.Structure):
    _fields_ = [("Address", ctypes.c_ulong), ("Status", ctypes.c_ulong), ("RoundTripTime", ctypes.c_ulong),
                ("DataSize", ctypes.c_ushort), ("Reserved", ctypes.c_ushort), ("Data", ctypes.c_void_p),
                ("Ttl", ctypes.c_ubyte), ("Tos", ctypes.c_ubyte), ("Flags", ctypes.c_ubyte),
                ("OptionsSize", ctypes.c_ubyte), ("OptionsData", ctypes.c_void_p)]


def ping_once(ip: str, timeout_ms: int = 1000) -> Optional[int]:
    """Temps aller-retour en ms, ou None (perdu / bloqué / pas Windows)."""
    try:
        icmp = ctypes.windll.iphlpapi
        icmp.IcmpCreateFile.restype = ctypes.c_void_p
        icmp.IcmpSendEcho.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ushort,
                                      ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong]
        icmp.IcmpCloseHandle.argtypes = [ctypes.c_void_p]
        addr = struct.unpack("<L", socket.inet_aton(ip))[0]
    except (AttributeError, OSError):
        return None
    h = icmp.IcmpCreateFile()
    if not h or h == ctypes.c_void_p(-1).value:
        return None
    try:
        data = b"poe2compagnon"
        buf = ctypes.create_string_buffer(ctypes.sizeof(_Reply) + len(data) + 8)
        n = icmp.IcmpSendEcho(h, addr, data, len(data), None, buf, len(buf), timeout_ms)
        if n < 1:
            return None
        rep = _Reply.from_buffer(buf)
        return int(rep.RoundTripTime) if rep.Status == 0 else None
    finally:
        icmp.IcmpCloseHandle(h)


class Pinger:
    """Mesure en continu (fil séparé) ; `state()` donne (ms moyen, perte en %, adresse)."""

    def __init__(self, every: float = 3.0, keep: int = 10):
        self.every = every
        self.ip = ""
        self.results: deque = deque(maxlen=keep)
        self.lock = threading.Lock()
        self._stop = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def set_target(self, ip: str) -> None:
        with self.lock:
            if ip != self.ip:
                self.ip = ip
                self.results.clear()

    def state(self) -> tuple[Optional[int], int, str]:
        with self.lock:
            res = list(self.results)
            ip = self.ip
        ok = [r for r in res if r is not None]
        loss = round(100 * (len(res) - len(ok)) / len(res)) if res else 0
        avg = round(sum(ok) / len(ok)) if ok else None
        return avg, loss, ip

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.wait(self.every):
            ip = self.ip
            if not ip:
                continue
            t = ping_once(ip)
            with self.lock:
                if ip == self.ip:
                    self.results.append(t)
            time.sleep(0)
