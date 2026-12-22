# -*- coding: utf-8 -*-
"""Panneau de bureau du serveur — version limitée aux services du serveur.

Widget tkinter posé sur le bureau du PC serveur (HICHEM) : horloge, usage
CPU/RAM/disque (WMI natif, aucune dépendance), cartes d'état des services
du serveur (interrupteurs, caméra) et raccourcis vers les exe.

Contrairement au panneau complet (apps/ziskbit-panel.py), il ne dépend
d'AUCUN service HTTP : il lit les verrous PID et les configs directement.

Dépendances : tkinter + bibliothèque standard uniquement.

Lancement : pythonw apps\\panneau-serveur.py
  --services-dir CHEMIN   dossier des services (défaut : C:\\SERVICES)
Position mémorisée dans %LOCALAPPDATA%\\Ziskbit\\panneau-serveur.json.
"""

import ctypes
import json
import os
import subprocess
import sys
import time
import tkinter as tk
from pathlib import Path

FOND = "#1e1e2e"
CARTE = "#2a2a3e"
TEXTE = "#e8e8f0"
MUTED = "#9a9ab0"
VERT = "#4ade80"
ROUGE = "#f87171"
ACCENT = "#8b5cf6"


# ---------------------------------------------------------------------
#  Mesures système (ctypes, bibliothèque standard uniquement)
# ---------------------------------------------------------------------

class MesuresSysteme:
    def __init__(self):
        self.kernel32 = ctypes.windll.kernel32
        self._last = None

    def cpu_pct(self):
        classe = ctypes.c_longlong
        idle, kernel, user = classe(), classe(), classe()
        if not self.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            return None
        now = (idle.value, kernel.value, user.value)
        if self._last is None:
            self._last = now
            return None
        d_idle = now[0] - self._last[0]
        d_total = (now[0] + now[1] + now[2]) - sum(self._last)
        self._last = now
        if d_total <= 0:
            return None
        return round(100 * (1 - d_idle / d_total))

    def ram(self):
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        statut = MEMORYSTATUSEX()
        statut.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if not self.kernel32.GlobalMemoryStatusEx(ctypes.byref(statut)):
            return None
        total_go = statut.ullTotalPhys / 1024**3
        util_go = (statut.ullTotalPhys - statut.ullAvailPhys) / 1024**3
        return util_go, total_go

    def disque_libre(self, racine="C:\\"):
        libre = ctypes.c_ulonglong()
        if not self.kernel32.GetDiskFreeSpaceExW(racine, None, None, ctypes.byref(libre)):
            return None
        return libre.value / 1024**3


def pid_vivant(pid):
    if pid <= 0:
        return False
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if handle:
            kernel32.CloseHandle(handle)
            return True
        return False
    except Exception:
        return False


def service_actif(lock):
    try:
        pid = int(Path(lock).read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return False
    return pid_vivant(pid)


def charger_json(chemin, defaut=None):
    try:
        data = json.loads(Path(chemin).read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else (defaut or {})
    except Exception:
        return defaut or {}


def go(octets_ou_go, already_go=False):
    return "{:.1f} Go".format(octets_ou_go if already_go else octets_ou_go / 1024**3)


# ---------------------------------------------------------------------
#  Panneau
# ---------------------------------------------------------------------

class PanneauServeur(tk.Tk):
    def __init__(self, services_dir):
        super().__init__()
        self.title("Ziskbit · Serveur")
        self.services_dir = Path(services_dir)
        self.mesures = MesuresSysteme()
        self.config_dir = Path(os.environ.get("LOCALAPPDATA", "")) / "Ziskbit"
        self._charger_position()
        self._construire()
        self.after(200, self._rafraichir)
        self.after(1000, self._horloge)
        self.protocol("WM_DELETE_WINDOW", self._fermer)

    # ------------------------------------------------------------------
    def _construire(self):
        self.configure(bg=FOND)
        entete = tk.Frame(self, bg=FOND, padx=14, pady=10)
        entete.pack(fill="x")
        tk.Label(entete, text="Ziskbit · Serveur", bg=FOND, fg=TEXTE,
                 font=("Segoe UI Semibold", 13)).pack(side="left")
        self.label_horloge = tk.Label(entete, bg=FOND, fg=MUTED, font=("Segoe UI", 11))
        self.label_horloge.pack(side="right")

        self.label_systeme = tk.Label(self, bg=FOND, fg=MUTED, font=("Segoe UI", 10))
        self.label_systeme.pack(fill="x", padx=14, pady=(0, 10))

        cartes = tk.Frame(self, bg=FOND, padx=14)
        cartes.pack(fill="x")
        self.carte_btn = self._carte(cartes, "Interrupteurs")
        self.carte_cam = self._carte(cartes, "Caméra")

        actions = tk.Frame(self, bg=FOND, padx=14, pady=12)
        actions.pack(fill="x")
        for texte, exe in (("Paramètres", "Ziskbit-Parametres.exe"),
                           ("Éclairage", "Ziskbit-Eclairage.exe")):
            b = tk.Button(actions, text=texte, bg=ACCENT, fg="white", relief="flat",
                          padx=14, pady=6, cursor="hand2",
                          command=lambda e=exe: self._lancer(e))
            b.pack(side="left", padx=(0, 8))

    def _carte(self, parent, titre):
        carte = tk.Frame(parent, bg=CARTE, padx=12, pady=10)
        carte.pack(side="left", fill="x", expand=True, padx=(0, 8))
        tk.Label(carte, text=titre, bg=CARTE, fg=TEXTE,
                 font=("Segoe UI Semibold", 11)).pack(anchor="w")
        statut = tk.Label(carte, bg=CARTE, fg=MUTED, font=("Segoe UI", 10))
        statut.pack(anchor="w", pady=(4, 0))
        detail = tk.Label(carte, bg=CARTE, fg=MUTED, font=("Segoe UI", 9))
        detail.pack(anchor="w")
        return {"statut": statut, "detail": detail}

    # ------------------------------------------------------------------
    def _horloge(self):
        self.label_horloge.config(text=time.strftime("%H:%M:%S · %d/%m/%Y"))
        self.after(1000, self._horloge)

    def _rafraichir(self):
        cpu = self.mesures.cpu_pct()
        ram = self.mesures.ram()
        disque = self.mesures.disque_libre()
        parts = []
        if cpu is not None:
            parts.append("CPU {} %".format(cpu))
        if ram:
            parts.append("RAM {:.1f} / {:.1f} Go".format(ram[0], ram[1]))
        if disque is not None:
            parts.append("Disque C: {:.0f} Go libres".format(disque))
        self.label_systeme.config(text="   ·   ".join(parts))

        # Interrupteurs
        tuya = Path(os.environ.get("ZISKBIT_TUYA_DIR") or self.services_dir / "tuya")
        actif = service_actif(tuya / "interrupteurs-service.lock")
        self._maj_carte(self.carte_btn, actif,
                        "service de surveillance")
        cfg = charger_json(tuya / "lampe_gui_config.json")
        n = len(cfg.get("enabled_buttons", []))
        self.carte_btn["detail"].config(text="{} interrupteur(s) activé(s)".format(n))

        # Caméra : config et verrou du serveur dans services_dir, avec
        # repli sur l'emplacement local pour les lancements en développement.
        lock_cam = self.services_dir / "camera-surveillance.lock"
        actif_cam = (service_actif(lock_cam) or
                     service_actif(self.config_dir / "camera-surveillance.lock"))
        self._maj_carte(self.carte_cam, actif_cam, "surveillance du portail")
        config_cam = charger_json(self.services_dir / "camera-surveillance.json")
        if not config_cam:
            config_cam = charger_json(self.config_dir / "camera-surveillance.json")
        dossier = Path(config_cam.get("dossier") or (self.config_dir / "camera"))
        try:
            n_clips = len([f for f in dossier.iterdir() if f.suffix.lower() == ".mp4"])
        except OSError:
            n_clips = 0
        self.carte_cam["detail"].config(
            text="{} clip(s) · {}".format(n_clips, dossier))

        self.after(2000, self._rafraichir)

    @staticmethod
    def _maj_carte(carte, actif, libelle):
        carte["statut"].config(
            text="{} · {}".format("ACTIF" if actif else "INACTIF", libelle),
            fg=VERT if actif else ROUGE)

    def _lancer(self, exe):
        chemin = self.services_dir / exe
        if chemin.exists():
            subprocess.Popen([str(chemin)])

    # ------------------------------------------------------------------
    def _charger_position(self):
        config = charger_json(self.config_dir / "panneau-serveur.json")
        geometry = config.get("geometry")
        if geometry:
            try:
                self.geometry(geometry)
            except tk.TclError:
                pass
        else:
            self.geometry("420x220+100+100")

    def _fermer(self):
        try:
            self.config_dir.mkdir(parents=True, exist_ok=True)
            with open(self.config_dir / "panneau-serveur.json", "w", encoding="utf-8") as f:
                json.dump({"geometry": self.winfo_geometry()}, f)
        except OSError:
            pass
        self.destroy()


def main():
    services_dir = r"C:\SERVICES"
    if "--services-dir" in sys.argv:
        index = sys.argv.index("--services-dir")
        if index + 1 < len(sys.argv):
            services_dir = sys.argv[index + 1]
    PanneauServeur(services_dir).mainloop()


if __name__ == "__main__":
    main()
