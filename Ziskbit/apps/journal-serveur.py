# -*- coding: utf-8 -*-
"""Journal des services du serveur Ziskbit — fenêtre de consultation.

Affiche les journaux de la caméra et des interrupteurs, avec actualisation
automatique toutes les 5 secondes et bouton « Actualiser ».

Lancement : pythonw apps\\journal-serveur.py
"""
import os
import tkinter as tk
from pathlib import Path
from tkinter import ttk

SERVICES = Path(os.environ.get("ZISKBIT_CONFIG_DIR") or r"C:\SERVICES")
LOGS = (
    ("Caméra", Path(os.environ.get("TEMP", str(SERVICES))) / "ziskbit-camera-surveillance.log"),
    ("Interrupteurs", SERVICES / "tuya" / "interrupteurs-service.log"),
)
LIGNES_MAX = 300


class Journal(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Ziskbit · Serveur — Journal des services")
        self.geometry("900x500")
        notebook = ttk.Notebook(self)
        notebook.pack(fill="both", expand=True, padx=8, pady=8)
        self.zones = {}
        for nom, chemin in LOGS:
            onglet = ttk.Frame(notebook)
            notebook.add(onglet, text=nom)
            zone = tk.Text(onglet, wrap="none", font=("Consolas", 9))
            scroll = ttk.Scrollbar(onglet, orient="vertical", command=zone.yview)
            zone.configure(yscrollcommand=scroll.set)
            zone.pack(side="left", fill="both", expand=True)
            scroll.pack(side="right", fill="y")
            self.zones[nom] = (zone, chemin)
        barre = ttk.Frame(self)
        barre.pack(fill="x", padx=8, pady=(0, 8))
        ttk.Button(barre, text="Actualiser", command=self.actualiser).pack(side="left")
        ttk.Label(barre, text="Actualisation automatique toutes les 5 s.").pack(side="left", padx=10)
        self.actualiser()
        self.after(5000, self._boucle)

    def _boucle(self):
        self.actualiser()
        self.after(5000, self._boucle)

    def actualiser(self):
        for nom, (zone, chemin) in self.zones.items():
            try:
                lignes = chemin.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                lignes = ["(journal illisible ou absent : %s)" % chemin]
            zone.configure(state="normal")
            zone.delete("1.0", "end")
            zone.insert("end", "\n".join(lignes[-LIGNES_MAX:]))
            zone.configure(state="disabled")
            zone.see("end")


if __name__ == "__main__":
    Journal().mainloop()
