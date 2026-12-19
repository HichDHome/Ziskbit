# -*- coding: utf-8 -*-
"""Interface « Écran du boîtier » de Ziskbit.

Petit outil de contrôle de l'écran segmenté du boîtier (piloté par le service
Gestion réseau via lcd-soeyi.py) : choix de ce qu'affiche chaque zone
(températures, fréquence, puissances, utilisation…), écran activé ou non,
test « 88 » de toutes les zones, état en direct et accès au journal.

Les réglages sont écrits dans %LOCALAPPDATA%\\Ziskbit\\lcd-soeyi.json et le
service les applique tout seul en une seconde (aucun redémarrage nécessaire).

Volet pilote du design system commun (ui_commun.py) : habillage uniquement,
la logique est inchangée.
"""

import importlib.util
import geometrie_volets
import json
import os
import subprocess
import time
import tkinter as tk
import urllib.request
from pathlib import Path
from tkinter import ttk, messagebox

import erreurs
import ui_commun as ui

PORT_STOCKAGE = 8415
FICHIER_CONFIG = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Ziskbit" / "lcd-soeyi.json"
FICHIER_LOG = Path(os.environ.get("TEMP", str(Path.home()))) / "ziskbit-lcd-soeyi.log"

_chargeur = importlib.util.spec_from_file_location(
    "ziskbit_lcd_soeyi_gui", Path(__file__).with_name("lcd-soeyi.py")
)
LCD = importlib.util.module_from_spec(_chargeur)
_chargeur.loader.exec_module(LCD)


def charger_config() -> dict:
    config = dict(LCD.CONFIG_DEFAUT)
    try:
        config.update(json.loads(FICHIER_CONFIG.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    return config


def enregistrer_config(config: dict) -> None:
    FICHIER_CONFIG.parent.mkdir(parents=True, exist_ok=True)
    FICHIER_CONFIG.write_text(
        json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8"
    )


class OutilEcran:
    def __init__(self, root: tk.Tk):
        self.root = root
        ui.preparer_fenetre(root, "Ziskbit · Écran du boîtier",
                            "ziskbit-ecran.ico", "Ziskbit.EcranBoitier",
                            taille="560x520", minsize=(520, 480))

        bandeau = ui.entete(root, "Écran du boîtier",
                            "Écran segmenté du boîtier — service Gestion réseau")
        self.point = ui.puce(bandeau, ui.FOND)
        self.point.pack(side="right", padx=(0, 6))
        self.etat_label = tk.Label(bandeau, text="…", bg=ui.FOND, fg=ui.ATTENUE,
                                   font=ui.F_SOUS_TITRE)
        self.etat_label.pack(side="right")

        panneau = ui.panneau(root)
        ui.titre_section(panneau, "CE QUE CHAQUE ZONE AFFICHE")

        self.config = charger_config()
        self.zones = []
        for cle, libelle, sources in [
            ("haut", "2 chiffres du haut", LCD.SOURCES_2_CHIFFRES),
            ("quatre", "4 chiffres (bas gauche)", LCD.SOURCES_4_CHIFFRES),
            ("bas", "2 chiffres bas droite", LCD.SOURCES_2_CHIFFRES),
        ]:
            ligne = ui.rangee(panneau)
            tk.Label(ligne, text=libelle, bg=ui.CHAMP, fg=ui.ENCRE,
                     font=ui.F_TEXTE, width=22, anchor="w").pack(side="left",
                                                                 padx=(10, 0), pady=6)
            boite = ttk.Combobox(ligne, state="readonly", width=26,
                                 values=[sources[s] for s in sources])
            inverse = {v: k for k, v in sources.items()}
            boite.set(sources.get(self.config.get(cle), list(sources.values())[0]))
            boite.pack(side="left", padx=(8, 10), pady=6)
            valeur = tk.Label(ligne, text="—", bg=ui.CHAMP, fg=ui.ATTENUE,
                              font=ui.F_MONO, width=7, anchor="e")
            valeur.pack(side="right", padx=(0, 10), pady=6)
            boite.bind("<<ComboboxSelected>>",
                       lambda _e, b=boite, inv=inverse, c=cle: self._change_zone(c, inv, b))
            self.zones.append((cle, sources, valeur))

        ligne = ui.rangee(panneau)
        tk.Label(ligne, text="Vitesse de rafraîchissement", bg=ui.CHAMP, fg=ui.ENCRE,
                 font=ui.F_TEXTE, width=22, anchor="w").pack(side="left",
                                                              padx=(10, 0), pady=6)
        correspondances = dict(LCD.VITESSE_PRESETS)
        intervalle = float(self.config.get("intervalle_mesures", LCD.INTERVALLE_MESURES))
        libelles = [texte for texte, _s in LCD.VITESSE_PRESETS]
        courant = next((t for t, s in LCD.VITESSE_PRESETS if abs(s - intervalle) < 0.01), None)
        if courant is None:
            courant = "Personnalisé (%g s)" % intervalle
            libelles.append(courant)
            correspondances[courant] = intervalle
        boite_vitesse = ttk.Combobox(ligne, state="readonly", width=26, values=libelles)
        boite_vitesse.set(courant)
        boite_vitesse.pack(side="left", padx=(8, 10), pady=6)
        self._vitesse_correspondances = correspondances
        boite_vitesse.bind("<<ComboboxSelected>>",
                           lambda _e: self._change_vitesse(boite_vitesse))
        tk.Label(panneau, text="L'écran ne clignote pas : une trame n'est écrite que si sa "
                              "valeur change. « Rapide » pour voir les valeurs bouger plus "
                              "souvent, « Calme » pour un affichage stable.",
                 bg=ui.CHAMP, fg=ui.ATTENUE, font=ui.F_SOUS_TITRE, wraplength=500,
                 justify="left").pack(anchor="w", padx=14, pady=(0, 4))

        self.actif = tk.BooleanVar(value=bool(self.config.get("actif", True)))
        ttk.Checkbutton(panneau, text="Écran activé (sinon toutes les zones affichent 0)",
                        variable=self.actif, command=self.enregistrer).pack(
            anchor="w", padx=14, pady=(8, 2))
        ligne = ui.rangee(panneau)
        tk.Label(ligne, text="Animation zone 4 chiffres", bg=ui.CHAMP, fg=ui.ENCRE,
                 font=ui.F_TEXTE, width=22, anchor="w").pack(side="left",
                                                              padx=(10, 0), pady=6)
        modes = LCD.MODES_ZONE_QUATRE
        if self.config.get("sablier_minutes"):
            courant = next((t for t, d, s in modes
                            if not d and s == self.config["sablier_minutes"]), "Normal")
        elif self.config.get("demo_quatre"):
            courant = "Défilement continu"
        else:
            courant = "Normal"
        boite_mode = ttk.Combobox(ligne, state="readonly", width=26,
                                  values=[t for t, _d, _s in modes])
        boite_mode.set(courant)
        boite_mode.pack(side="left", padx=(8, 10), pady=6)
        boite_mode.bind("<<ComboboxSelected>>", lambda _e: self._change_mode(boite_mode))

        boutons = tk.Frame(panneau, bg=ui.CARTE)
        boutons.pack(fill="x", padx=14, pady=(10, 12))
        ui.bouton(boutons, "Test (tous les 8)", self.tester)
        ui.bouton(boutons, "Ouvrir le journal", self.ouvrir_journal).pack(
            side="left", padx=(8, 0))

        ui.pied_de_page(root, "Les changements s'appliquent tout seuls en une seconde — "
                              "aucun redémarrage du service nécessaire.")

        self._rafraichir()

    # --- actions -----------------------------------------------------------

    def _change_vitesse(self, boite: ttk.Combobox) -> None:
        self.config["intervalle_mesures"] = self._vitesse_correspondances.get(
            boite.get(), LCD.INTERVALLE_MESURES)
        self.enregistrer()

    def _change_zone(self, cle: str, inverse: dict, boite: ttk.Combobox) -> None:
        self.config[cle] = inverse[boite.get()]
        self.enregistrer()

    def _change_mode(self, boite: ttk.Combobox) -> None:
        for libelle, demo, sablier in LCD.MODES_ZONE_QUATRE:
            if libelle == boite.get():
                self.config["demo_quatre"] = demo
                self.config["sablier_minutes"] = sablier
                # Nouveau sablier : on repart de zéro à la sélection.
                self.config["sablier_debut"] = time.time() if sablier else 0
                break
        self.enregistrer()

    def enregistrer(self) -> None:
        self.config["actif"] = bool(self.actif.get())
        try:
            enregistrer_config(self.config)
        except OSError as exc:
            messagebox.showerror("Ziskbit · Écran du boîtier", erreurs.court(exc))

    def tester(self) -> None:
        self.config["test_jusqua"] = time.time() + 5
        self.enregistrer()

    def ouvrir_journal(self) -> None:
        if FICHIER_LOG.exists():
            subprocess.Popen(["notepad.exe", str(FICHIER_LOG)])
        else:
            messagebox.showinfo("Ziskbit · Écran du boîtier",
                                "Le journal n'existe pas encore : l'écran n'a jamais tourné.")

    # --- état en direct ----------------------------------------------------

    def _etat_api(self) -> dict | None:
        try:
            with urllib.request.urlopen(
                f"http://127.0.0.1:{PORT_STOCKAGE}/lcd", timeout=1.5
            ) as reponse:
                return json.loads(reponse.read().decode("utf-8"))
        except Exception:
            return None

    def _rafraichir(self) -> None:
        etat = self._etat_api()
        if etat is None:
            self.etat_label.config(text="Service Gestion réseau arrêté", fg=ui.ATTENUE)
            ui.changer_puce(self.point, ui.DANGER)
        elif etat.get("absent"):
            self.etat_label.config(text="Écran non détecté sur ce PC", fg=ui.ATTENUE)
            ui.changer_puce(self.point, ui.DANGER)
        elif etat.get("connecte") and etat.get("ecriture_ok", False):
            self.etat_label.config(
                text=f"Connecté — dernière trame {etat.get('derniere', '')}", fg=ui.VERT
            )
            ui.changer_puce(self.point, ui.VERT)
        else:
            self.etat_label.config(text="Écran présent mais écriture en échec", fg=ui.ATTENUE)
            ui.changer_puce(self.point, ui.DANGER)
        mesures = (etat or {}).get("mesures", {})
        for cle, sources, etiquette in self.zones:
            valeur = mesures.get(self.config.get(cle))
            if isinstance(valeur, (int, float)):
                etiquette.config(text=f"{valeur:g}", fg=ui.ENCRE)
            else:
                etiquette.config(text="—", fg=ui.ATTENUE)
        self.root.after(2000, self._rafraichir)


def main() -> None:
    root = tk.Tk()
    root.title("Ziskbit · Écran du boîtier")
    OutilEcran(root)
    geometrie_volets.restaurer(root, "ecran-boitier")
    geometrie_volets.brancher_fermeture(root, "ecran-boitier")
    root.mainloop()


if __name__ == "__main__":
    main()
