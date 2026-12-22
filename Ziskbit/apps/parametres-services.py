# -*- coding: utf-8 -*-
"""Paramètres des services — version limitée.

Volet léger pour régler les services déployés sur une machine (ex. le PC
serveur), sans charger tout le volet Configuration :

- **Caméra** : activation, flux RTSP, dossier des clips, sensibilité,
  conservation (jours et taille). Les autres clés de la config sont
  préservées.
- **Interrupteurs** : état du service et nombre d'interrupteurs activés
  (les actions se règlent dans le volet Éclairage).

Dépendances : tkinter + bibliothèque standard uniquement.

Lancement : pythonw apps\\parametres-services.py
  --camera CHEMIN   config camera (défaut : %LOCALAPPDATA%\\Ziskbit\\camera-surveillance.json)
La config Tuya se lit via ZISKBIT_TUYA_DIR (défaut : ~/tuya).
"""

import ctypes
import json
import os
import sys
import tkinter as tk
from pathlib import Path
from tkinter import ttk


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


def charger_json(chemin, defaut):
    try:
        data = json.loads(Path(chemin).read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else dict(defaut)
    except Exception:
        return dict(defaut)


def sauvegarder_json(chemin, data):
    """Écrit atomiquement en UTF-8 SANS BOM (le code Python lit en utf-8)."""
    import tempfile
    chemin = Path(chemin)
    temp_name = None
    try:
        chemin.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=str(chemin.parent),
                prefix=chemin.name + ".", suffix=".tmp", delete=False) as f:
            temp_name = f.name
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(temp_name, chemin)
    finally:
        if temp_name:
            try:
                Path(temp_name).unlink()
            except OSError:
                pass


CONFIG_CAMERA_DEFAUT = {
    "actif": True,
    "stream_url": "",
    "dossier": "",
    "sensibilite": 6,
    "jours_conservation": 7,
    "taille_max_mo": 2048,
}


class VoletServices(tk.Tk):
    def __init__(self, chemin_camera, dossier_tuya):
        super().__init__()
        self.title("Ziskbit · Paramètres des services")
        self.geometry("560x480")
        self.chemin_camera = Path(chemin_camera)
        self.dossier_tuya = Path(dossier_tuya)
        self.camera = charger_json(self.chemin_camera, CONFIG_CAMERA_DEFAUT)
        self._construire()
        self._rafraichir_statut()

    # ------------------------------------------------------------------
    def _construire(self):
        style = ttk.Style(self)
        style.theme_use("clam")

        notebook = ttk.Notebook(self)
        notebook.pack(fill="both", expand=True, padx=12, pady=12)

        # ---- Onglet Caméra ----
        page_cam = ttk.Frame(notebook, padding=16)
        notebook.add(page_cam, text="Caméra")
        self.var_actif = tk.BooleanVar(value=bool(self.camera.get("actif", True)))
        self.var_flux = tk.StringVar(value=str(self.camera.get("stream_url", "")))
        self.var_dossier = tk.StringVar(value=str(self.camera.get("dossier", "")))
        self.var_sensibilite = tk.IntVar(value=int(self.camera.get("sensibilite", 6)))
        self.var_jours = tk.IntVar(value=int(self.camera.get("jours_conservation", 7)))
        self.var_taille = tk.IntVar(value=int(self.camera.get("taille_max_mo", 2048)))

        ttk.Checkbutton(page_cam, text="Surveillance active",
                        variable=self.var_actif).grid(row=0, column=0, columnspan=2, sticky="w", pady=6)
        ttk.Label(page_cam, text="Flux RTSP :").grid(row=1, column=0, sticky="w", pady=6)
        ttk.Entry(page_cam, textvariable=self.var_flux, width=48).grid(row=1, column=1, sticky="we", pady=6)
        ttk.Label(page_cam, text="Dossier des clips :").grid(row=2, column=0, sticky="w", pady=6)
        ttk.Entry(page_cam, textvariable=self.var_dossier, width=48).grid(row=2, column=1, sticky="we", pady=6)
        ttk.Label(page_cam, text="Sensibilité (1 = très sensible, 20 = gros mouvements) :").grid(row=3, column=0, sticky="w", pady=6)
        ttk.Scale(page_cam, from_=1, to=20, orient="horizontal",
                  variable=self.var_sensibilite).grid(row=3, column=1, sticky="we", pady=6)
        ttk.Label(page_cam, text="Conservation (jours) :").grid(row=4, column=0, sticky="w", pady=6)
        ttk.Spinbox(page_cam, from_=1, to=365, textvariable=self.var_jours, width=8).grid(row=4, column=1, sticky="w", pady=6)
        ttk.Label(page_cam, text="Taille maximale des clips (Mo) :").grid(row=5, column=0, sticky="w", pady=6)
        ttk.Spinbox(page_cam, from_=100, to=100000, increment=100,
                    textvariable=self.var_taille, width=8).grid(row=5, column=1, sticky="w", pady=6)
        page_cam.columnconfigure(1, weight=1)

        boutons = ttk.Frame(page_cam)
        boutons.grid(row=6, column=0, columnspan=2, pady=18, sticky="e")
        ttk.Button(boutons, text="Recharger", command=self._recharger).pack(side="left", padx=6)
        ttk.Button(boutons, text="Enregistrer", command=self._enregistrer).pack(side="left", padx=6)

        self.var_statut_cam = tk.StringVar()
        ttk.Label(page_cam, textvariable=self.var_statut_cam, foreground="#666666").grid(
            row=7, column=0, columnspan=2, sticky="w", pady=6)

        # ---- Onglet Interrupteurs ----
        page_btn = ttk.Frame(notebook, padding=16)
        notebook.add(page_btn, text="Interrupteurs")
        self.var_statut_btn = tk.StringVar()
        self.var_nbtn = tk.StringVar()
        ttk.Label(page_btn, textvariable=self.var_statut_btn, font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=8)
        ttk.Label(page_btn, textvariable=self.var_nbtn).pack(anchor="w", pady=4)
        ttk.Label(page_btn, wraplength=500, justify="left", text=(
            "Les actions de chaque interrupteur (clic, double-clic, appui long) "
            "se règlent dans le volet Éclairage. Ce volet affiche seulement "
            "l'état du service de surveillance.")).pack(anchor="w", pady=12)

    # ------------------------------------------------------------------
    def _recharger(self):
        self.camera = charger_json(self.chemin_camera, CONFIG_CAMERA_DEFAUT)
        self.var_actif.set(bool(self.camera.get("actif", True)))
        self.var_flux.set(str(self.camera.get("stream_url", "")))
        self.var_dossier.set(str(self.camera.get("dossier", "")))
        self.var_sensibilite.set(int(self.camera.get("sensibilite", 6)))
        self.var_jours.set(int(self.camera.get("jours_conservation", 7)))
        self.var_taille.set(int(self.camera.get("taille_max_mo", 2048)))
        self._rafraichir_statut()

    def _enregistrer(self):
        self.camera["actif"] = bool(self.var_actif.get())
        self.camera["stream_url"] = self.var_flux.get().strip()
        self.camera["dossier"] = self.var_dossier.get().strip()
        self.camera["sensibilite"] = int(self.var_sensibilite.get())
        self.camera["jours_conservation"] = int(self.var_jours.get())
        self.camera["taille_max_mo"] = int(self.var_taille.get())
        try:
            sauvegarder_json(self.chemin_camera, self.camera)
        except OSError as exc:
            self.var_statut_cam.set("Erreur d'enregistrement : {}".format(exc))
            return
        self.var_statut_cam.set("Enregistré dans {}".format(self.chemin_camera))
        self._rafraichir_statut()

    def _rafraichir_statut(self):
        lock_cam = self.chemin_camera.parent / "camera-surveillance.lock"
        # On teste les deux emplacements : config locale et config serveur
        # déportée (ZISKBIT_CONFIG_DIR).
        lock_defaut = Path(os.environ.get("LOCALAPPDATA", "")) / "Ziskbit" / "camera-surveillance.lock"
        actif = service_actif(lock_cam) or service_actif(lock_defaut)
        self.var_statut_cam.set(
            "Service camera : {}".format("ACTIF" if actif else "INACTIF"))

        lock_btn = self.dossier_tuya / "interrupteurs-service.lock"
        actif_btn = service_actif(lock_btn)
        self.var_statut_btn.set(
            "Service interrupteurs : {}".format("ACTIF" if actif_btn else "INACTIF"))
        try:
            cfg = charger_json(self.dossier_tuya / "lampe_gui_config.json", {})
            n = len(cfg.get("enabled_buttons", []))
            self.var_nbtn.set("{} interrupteur(s) activé(s) pour la surveillance.".format(n))
        except Exception:
            self.var_nbtn.set("Configuration Tuya introuvable : {}".format(self.dossier_tuya))


def main():
    chemin_camera = None
    if "--camera" in sys.argv:
        index = sys.argv.index("--camera")
        if index + 1 >= len(sys.argv):
            raise SystemExit("--camera nécessite un chemin de fichier JSON")
        chemin_camera = sys.argv[index + 1]
    if not chemin_camera:
        dossier_config = Path(
            os.environ.get("ZISKBIT_CONFIG_DIR") or
            (Path(os.environ.get("LOCALAPPDATA", "")) / "Ziskbit"))
        chemin_camera = str(dossier_config / "camera-surveillance.json")
    dossier_tuya = os.environ.get("ZISKBIT_TUYA_DIR") or os.path.join(
        os.path.expanduser("~"), "tuya")
    VoletServices(chemin_camera, dossier_tuya).mainloop()


if __name__ == "__main__":
    main()
