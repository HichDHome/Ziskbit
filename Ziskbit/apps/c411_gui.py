# -*- coding: utf-8 -*-
"""Fenêtre locale de surveillance C411 (état + surveillances) pour Ziskbit."""

import geometrie_volets
import json
import os
import re
import subprocess
import sys
import threading
import tkinter as tk
import urllib.error
import urllib.request
import webbrowser

import erreurs
import interface
import migration_appdata
import ui_commun
from ui_commun import (BG, PANEL, TEXT, MUTED, ACCENT, TEAL, DANGER, LINE,
                       RoundedPanel, PillButton, _iconer)
from pathlib import Path
from tkinter import ttk

APPDATA = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
CONFIG_PATH = APPDATA / "Ziskbit" / "c411-service.json"

ETIQUETTES_ETAT = {
    "actif": "Actif",
    "demarrage": "Démarrage",
    "pause": "Suspendu",
    "pause_ratio": "Pause ratio",
    "passage": "Passage en cours",
    "tache": "Tâche en cours",
    "panne": "En panne",
    "configuration_incomplete": "Configuration incomplète",
    "arret": "Arrêté",
    "hors_ligne": "Service non lancé",
}

ETATS_QBIT = {
    "downloading": "Téléchargement", "forcedDL": "Téléchargement",
    "stalledDL": "En attente (DL)", "metaDL": "Métadonnées",
    "queuedDL": "En file (DL)", "uploading": "Partagé", "forcedUP": "Partagé",
    "stalledUP": "Partagé", "queuedUP": "En file (UP)",
    "pausedDL": "En pause", "stoppedDL": "En pause",
    "pausedUP": "Terminé", "stoppedUP": "Terminé",
    "checkingDL": "Vérification", "checkingUP": "Vérification",
    "moving": "Déplacement", "error": "Erreur", "missingFiles": "Fichiers manquants",
}


def format_taille(n) -> str:
    n = float(n or 0)
    for unite in ("o", "Ko", "Mo", "Go", "To"):
        if n < 1024 or unite == "To":
            return f"{n:.1f} {unite}"
        n /= 1024
    return f"{n:.1f} To"


def format_vitesse(n) -> str:
    return "—" if float(n or 0) < 1024 else format_taille(n) + "/s"


def format_etat_qbit(code: str) -> str:
    return ETATS_QBIT.get(code, code or "—")


def lire_config() -> dict:
    """Port et jeton du service C411, depuis %LOCALAPPDATA%\\Ziskbit\\c411-service.json."""
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}


def api_get(base: str, chemin: str, timeout: float = 4.0) -> dict:
    with urllib.request.urlopen(base.rstrip("/") + chemin, timeout=timeout) as reponse:
        return json.loads(reponse.read().decode("utf-8"))


def api_post(base: str, chemin: str, jeton: str, donnees: dict, timeout: float = 15.0) -> dict:
    corps = json.dumps(donnees, ensure_ascii=False).encode("utf-8")
    requete = urllib.request.Request(base.rstrip("/") + chemin, data=corps, method="POST",
                                     headers={"Content-Type": "application/json",
                                              "X-Ziskbit-Token": jeton})
    with urllib.request.urlopen(requete, timeout=timeout) as reponse:
        return json.loads(reponse.read().decode("utf-8"))


def demarrer_service() -> str:
    """Tente de démarrer le service via c411-control.ps1, à côté du script ou à la racine."""
    candidats = [Path(__file__).resolve().parent / "c411-control.ps1",
                 Path(__file__).resolve().parent.parent / "c411-control.ps1"]
    for controle in candidats:
        if controle.is_file():
            subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                 "-File", str(controle), "-Action", "start"],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return "Service relancé, reconnecte-toi dans quelques secondes."
    return "c411-control.ps1 introuvable : lance le service depuis le tableau de bord web."


def service_local() -> tuple[dict, dict]:
    """Arborescence C411 + mapping des catégories qBittorrent, lus dans
    c411-service.py voisin (source unique, si à jour)."""
    try:
        import importlib.util
        chemin = Path(__file__).resolve().parent / "c411-service.py"
        spec = importlib.util.spec_from_file_location("c411_service_voisin", chemin)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return dict(module.ARBRE_C411), dict(getattr(module, "CATEGORIES_QBIT", {}))
    except Exception:
        return dict(ARBRE_SECOURS), {}


ARBRE_SECOURS = {
    "Films & Vidéos": {
        "Film": ["2000"], "Série TV": ["5000"], "Animation": ["2000", "5060"],
        "Animation Série": ["5060"], "Documentaire": ["5070"], "Série Documentaire": ["5070"],
        "Emission TV": ["5050"], "Concert": ["3020"], "Spectacle": ["2000"], "Sport": ["2000"],
        "Vidéo-clips": ["2000"], "Autre": ["2000"],
    },
    "Ebook": {
        "Ebooks": ["7020"], "BDs": ["7030"], "Comics": ["7030"],
        "Magazines": ["7010"], "Livres audio": ["3030"],
    },
    "Musique": {"Musique": ["3000"], "Podcast Radio": ["3000"], "Samples": ["3000"]},
    "Logiciel": {
        "Windows": ["4000"], "Linux": ["4000"], "Mac": ["4000"],
        "Smartphone": ["4000"], "Formation": ["4000"], "Autre": ["4000"],
    },
    "Jeu Vidéo": {
        "Windows": ["4050"], "Linux": ["4050"], "Mac": ["4050"],
        "PlayStation": ["1080", "1110", "1150"], "Xbox": ["1040", "1050", "1140"],
        "Wii": ["1030"], "NDS / 3DS": ["1010"], "Autre": ["1000", "4050"],
    },
    "Émulation": {"Émulateurs": ["1000"], "Roms": ["1000"]},
    "GPS": {"GPS": ["4000"], "Android": ["4000"], "Autre": ["4000"]},
}


def lire_prefs() -> dict:
    """Préférences de la fenêtre (mode étendu…), dans %LOCALAPPDATA%\\Ziskbit\\c411-gui.json."""
    try:
        return json.loads((APPDATA / "Ziskbit" / "c411-gui.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}


def ecrire_prefs(prefs: dict) -> None:
    try:
        (APPDATA / "Ziskbit").mkdir(parents=True, exist_ok=True)
        (APPDATA / "Ziskbit" / "c411-gui.json").write_text(
            json.dumps(prefs, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


class SurveillanceC411:
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title("Ziskbit · Surveillance C411")
        _iconer(root, "ziskbit-c411.ico", "Ziskbit.C411")
        root.configure(bg=BG)

        # Affichage : écran large (WQHD et plus) → mode étendu par défaut,
        # sinon mode compact. Le bouton en titre bascule (et mémorise).
        self.largeur_ecran = root.winfo_screenwidth()
        self.hauteur_ecran = root.winfo_screenheight()
        self.wqhd = self.largeur_ecran >= 2400 and self.hauteur_ecran >= 1300
        prefs = lire_prefs()
        self.etendu = bool(prefs.get("etendu", self.wqhd))

        cfg = lire_config()
        self.base = f"http://127.0.0.1:{int(cfg.get('port') or 8412)}"
        self.jeton = str(cfg.get("token") or "")
        self.arbre, self.categories_qbit = service_local()
        self.surveillances = []
        self.editee = -1
        self.vignettes: dict[str, object] = {}
        self.vignettes_en_cours: set[str] = set()
        self.vignettes_echecs: set[str] = set()
        self._fiche_cache: dict[str, tuple] = {}

        self._style()
        self._construire()
        self.actualiser_surveillances()
        self.poll_etat()
        self.poll_torrents()

    def _appliquer_taille(self):
        if self.etendu:
            largeur = max(1320, min(self.largeur_ecran - 60, 1500))
            hauteur = min(self.hauteur_ecran - 90, 1360)
        else:
            largeur = 780
            hauteur = min(1020, self.hauteur_ecran - 90)
        x = max(0, (self.largeur_ecran - largeur) // 2)
        y = max(0, (self.hauteur_ecran - hauteur) // 2 - 20)
        self.root.minsize(460, 380)
        self.root.geometry(f"{largeur}x{hauteur}+{x}+{y}")

    def _basculer_affichage(self):
        self.etendu = not self.etendu
        prefs = lire_prefs()
        prefs["etendu"] = self.etendu
        ecrire_prefs(prefs)
        self._construire()

    def _style(self):
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TFrame", background=BG)
        style.configure("TLabel", background=BG, foreground=TEXT, font=("Segoe UI", 10))
        style.configure("TCombobox", fieldbackground=PANEL, background=PANEL,
                        foreground=TEXT, arrowcolor=TEXT)

    def _construire(self):
        for enfant in self.root.winfo_children():
            enfant.destroy()
        self._appliquer_taille()

        titre = tk.Frame(self.root, bg=BG)
        titre.pack(fill="x", padx=24, pady=(20, 8))

        parent = interface.volet_defilant(self.root, fond=BG)
        tk.Label(titre, text="Ziskbit / C411", bg=BG, fg=TEXT,
                 font=("Segoe UI Semibold", 18)).pack(side="left")
        tk.Label(titre, text="SURVEILLANCE LOCALE", bg=BG, fg=MUTED,
                 font=("Consolas", 8, "bold")).pack(side="right", padx=(0, 14))
        PillButton(titre, "Mode étendu" if not self.etendu else "Mode compact",
                   self._basculer_affichage, width=120, height=30).pack(side="right")

        if self.etendu:
            # Deux colonnes côte à côte : tout est visible au démarrage.
            colonne_g = tk.Frame(parent, bg=BG)
            colonne_g.pack(side="left", fill="both", expand=True)
            colonne_d = tk.Frame(parent, bg=BG)
            colonne_d.pack(side="left", fill="both", expand=True)
            parent_etat = colonne_g
            self._construire_recherche(colonne_d)
            self._construire_telechargements(colonne_d)
        else:
            parent_etat = parent
            self._construire_recherche(parent)
            self._construire_telechargements(parent)

        etat = RoundedPanel(parent_etat, pad=16)
        etat.pack(fill="x", padx=24, pady=6)
        ligne = etat.content
        self.etat_var = tk.StringVar(value="Connexion…")
        self.ratio_var = tk.StringVar(value="—")
        self.dernier_var = tk.StringVar(value="—")
        for txt, var, coul in (("État du moteur", self.etat_var, TEAL),
                               ("Ratio c411", self.ratio_var, TEXT),
                               ("Dernier passage", self.dernier_var, TEXT)):
            col = tk.Frame(ligne, bg=PANEL)
            col.pack(side="left", expand=True, fill="x")
            tk.Label(col, text=txt.upper(), bg=PANEL, fg=MUTED,
                     font=("Consolas", 8, "bold")).pack(anchor="w")
            tk.Label(col, textvariable=var, bg=PANEL, fg=coul,
                     font=("Segoe UI Semibold", 13)).pack(anchor="w")

        self.statut_var = tk.StringVar(value="")
        tk.Label(parent_etat, textvariable=self.statut_var, bg=BG, fg=MUTED,
                 font=("Segoe UI", 9), wraplength=640, justify="left").pack(fill="x", padx=28)

        panneau = RoundedPanel(parent_etat, pad=16)
        panneau.pack(fill="x", padx=24, pady=(6, 20))
        contenu = panneau.content

        tk.Label(contenu, text="SURVEILLANCES", bg=PANEL, fg=MUTED,
                 font=("Consolas", 8, "bold")).pack(anchor="w")
        tk.Label(contenu, text="Tu listes ce que tu attends : à chaque passage, le moteur le cherche sur C411, "
                               "télécharge la meilleure release et la range dans la catégorie qBittorrent de ton "
                               "choix (3ᵉ menu) — ou rangement automatique. Une bulle t'annonce chaque téléchargement. "
                               "Rien d'autre n'est téléchargé.",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 8), wraplength=640,
                 justify="left").pack(anchor="w", pady=(2, 8))

        formulaire = tk.Frame(contenu, bg=PANEL)
        formulaire.pack(fill="x")
        self.champ_nom = tk.Entry(formulaire, font=("Segoe UI", 10), relief="flat",
                                  highlightthickness=1, highlightbackground=LINE,
                                  highlightcolor=ACCENT)
        self.champ_nom.pack(side="left", fill="x", expand=True, ipady=5)
        self.champ_nom.bind("<Return>", lambda _e: self.enregistrer())
        self.combo_domaine = ttk.Combobox(formulaire, state="readonly", width=16)
        self.combo_domaine.pack(side="left", padx=(6, 0))
        self.combo_domaine.bind("<<ComboboxSelected>>", lambda _e: self._remplir_sous())
        self.combo_sous = ttk.Combobox(formulaire, state="readonly", width=16)
        self.combo_sous.pack(side="left", padx=(6, 0))
        self.combo_qbit = ttk.Combobox(formulaire, state="readonly", width=14)
        self.combo_qbit.configure(values=["(automatique)"])
        self.combo_qbit.set("(automatique)")
        self.combo_qbit.pack(side="left", padx=(6, 0))
        self._afficher_arbre()

        boutons = tk.Frame(contenu, bg=PANEL)
        boutons.pack(anchor="w", pady=8)
        self.bouton_principal = PillButton(boutons, "＋ Ajouter", self.enregistrer, variant="teal")
        self.bouton_principal.pack(side="left")
        PillButton(boutons, "Annuler", self.annuler_edition).pack(side="left", padx=(8, 8))
        PillButton(boutons, "Actualiser", self.actualiser_surveillances).pack(side="left")
        PillButton(boutons, "Tableau de bord web", lambda: webbrowser.open(self.base + "/")).pack(side="left", padx=(8, 0))
        PillButton(boutons, "Démarrer le service", self._demarrer_service).pack(side="left", padx=(8, 0))

        self.compte_var = tk.StringVar(value="0 / 15")
        tk.Label(contenu, textvariable=self.compte_var, bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 8)).pack(anchor="w")

        self.zone_liste = tk.Frame(contenu, bg=PANEL)
        self.zone_liste.pack(fill="both", expand=True, pady=(4, 0))

        self._construire_journal(colonne_g if self.etendu else parent)
        if not self.etendu:
            # En mode étendu, recherche et téléchargements sont déjà construits
            # dans la colonne de droite : on ne les duplique pas ici.
            self._construire_recherche(parent)
            self._construire_telechargements(parent)

    def _construire_journal(self, parent):
        panneau = RoundedPanel(parent, pad=16)
        panneau.pack(fill="both", expand=True, padx=24, pady=(0, 20))
        contenu = panneau.content
        tk.Label(contenu, text="JOURNAL DU MOTEUR", bg=PANEL, fg=MUTED,
                 font=("Consolas", 8, "bold")).pack(anchor="w")
        tk.Label(contenu, text="Ce que le moteur fait à chaque passage : recherches, ajouts, rangements, refus.",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 8), wraplength=640,
                 justify="left").pack(anchor="w", pady=(2, 6))
        cadre = tk.Frame(contenu, bg=PANEL)
        cadre.pack(fill="both", expand=True)
        self.journal_text = tk.Text(cadre, height=14 if self.etendu else 8,
                                    font=("Consolas", 8), bg=PANEL, fg=TEXT,
                                    relief="flat", borderwidth=0, wrap="word",
                                    state="disabled", padx=6, pady=4)
        barre = ttk.Scrollbar(cadre, orient="vertical", command=self.journal_text.yview)
        self.journal_text.configure(yscrollcommand=barre.set)
        self.journal_text.pack(side="left", fill="both", expand=True)
        barre.pack(side="right", fill="y")
        self.journal_text.tag_configure("normal", foreground=TEXT)
        self.journal_text.tag_configure("important", foreground=ACCENT,
                                        font=("Consolas", 8, "bold"))
        self._journal_contenu = ""
        self.poll_journal()

    def poll_journal(self):
        def travail():
            try:
                data = api_get(self.base, "/journal?lignes=40")
            except Exception as exc:
                data = {"ok": False, "message": erreurs.court(exc)}
            self.root.after(0, lambda: self._afficher_journal(data))
        threading.Thread(target=travail, daemon=True).start()
        self.root.after(8000, self.poll_journal)

    def _afficher_journal(self, data):
        lignes = data.get("lignes") if isinstance(data, dict) else None
        if not lignes:
            return
        texte = "\n".join(lignes)
        if texte == self._journal_contenu:
            return
        self._journal_contenu = texte
        mots = ("ajout", "nouveau torrent", "rangé", "catégorie", "refus", "erreur", "exclu")
        try:
            self.journal_text.configure(state="normal")
            self.journal_text.delete("1.0", "end")
            for ligne in lignes:
                bas = ligne.lower()
                tag = "important" if any(m in bas for m in mots) else "normal"
                self.journal_text.insert("end", ligne + "\n", tag)
            self.journal_text.see("end")
            self.journal_text.configure(state="disabled")
        except tk.TclError:
            pass

    def _construire_recherche(self, parent):
        panneau = RoundedPanel(parent, pad=16)
        panneau.pack(fill="x", padx=24, pady=(0, 20))
        contenu = panneau.content

        tk.Label(contenu, text="RECHERCHE C411", bg=PANEL, fg=MUTED,
                 font=("Consolas", 8, "bold")).pack(anchor="w")
        tk.Label(contenu, text="Cherche un titre sur C411 : télécharge-le tout de suite "
                               "(mêmes protections que le moteur : doublon, espace disque, ratio, budget) "
                               "ou transforme-le en surveillance.",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 8), wraplength=640,
                 justify="left").pack(anchor="w", pady=(2, 8))

        ligne = tk.Frame(contenu, bg=PANEL)
        ligne.pack(fill="x")
        # Filtre en cascade : domaine, puis sous-catégorie (remplie selon le domaine).
        self.combo_dom_recherche = ttk.Combobox(ligne, state="readonly", width=15)
        self.combo_dom_recherche.pack(side="left", padx=(0, 4))
        self.combo_sous_recherche = ttk.Combobox(ligne, state="readonly", width=15)
        self.combo_sous_recherche.pack(side="left", padx=(0, 6))
        self.combo_dom_recherche.bind("<<ComboboxSelected>>", lambda _e: self._remplir_sous_recherche())
        self._remplir_categories_recherche()
        self.champ_recherche = tk.Entry(ligne, font=("Segoe UI", 10), relief="flat",
                                        highlightthickness=1, highlightbackground=LINE,
                                        highlightcolor=ACCENT)
        self.champ_recherche.pack(side="left", fill="x", expand=True, ipady=5)
        self.champ_recherche.bind("<Return>", lambda _e: self.rechercher())
        self.bouton_recherche = PillButton(ligne, "Chercher", self.rechercher, variant="accent", width=100)
        self.bouton_recherche.pack(side="left", padx=(8, 0))

        cadre = tk.Frame(contenu, bg=PANEL)
        cadre.pack(fill="both", expand=True, pady=(8, 0))
        colonnes = ("titre", "taille", "seeders", "freeleech", "statut")
        self.resultats = ttk.Treeview(cadre, columns=colonnes, show="headings",
                                      height=10 if self.etendu else 6)
        largeurs = {"titre": 280, "taille": 70, "seeders": 60, "freeleech": 60, "statut": 90}
        titres = {"titre": "Titre", "taille": "Taille", "seeders": "Seeders",
                  "freeleech": "Freeleech", "statut": "Statut"}
        for col in colonnes:
            self.resultats.heading(col, text=titres[col])
            self.resultats.column(col, width=largeurs[col], anchor="w" if col == "titre" else "e",
                                  stretch=(col == "titre"))
        barre = ttk.Scrollbar(cadre, orient="vertical", command=self.resultats.yview)
        self.resultats.configure(yscrollcommand=barre.set)
        self.resultats.pack(side="left", fill="both", expand=True)
        barre.pack(side="right", fill="y")
        style = ttk.Style(self.root)
        style.configure("Recherche.Treeview", background=PANEL, fieldbackground=PANEL,
                        foreground=TEXT, rowheight=24, font=("Segoe UI", 9), borderwidth=0)
        style.configure("Recherche.Treeview.Heading", background=BG, foreground=MUTED,
                        font=("Consolas", 8, "bold"), borderwidth=0)
        self.resultats.configure(style="Recherche.Treeview")
        style.map("Recherche.Treeview", background=[("selected", "#e5e8ff")],
                  foreground=[("selected", TEXT)])

        boutons = tk.Frame(contenu, bg=PANEL)
        boutons.pack(anchor="w", pady=8)
        PillButton(boutons, "⬇ Télécharger la sélection", self.telecharger_selection,
                   variant="teal", width=190).pack(side="left")
        PillButton(boutons, "＋ Surveiller ce titre", self.surveiller_selection,
                   width=160).pack(side="left", padx=(8, 0))

        self.message_recherche = tk.StringVar(value="")
        tk.Label(contenu, textvariable=self.message_recherche, bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 8), wraplength=640, justify="left").pack(fill="x")

        bloc = tk.Frame(contenu, bg=PANEL)
        bloc.pack(fill="x", pady=(8, 0))
        self.affiche_label = tk.Label(bloc, bg=PANEL, anchor="nw")
        self.affiche_label.pack(side="left", padx=(0, 12))
        self.details_text = tk.Label(bloc, bg=PANEL, fg=TEXT, font=("Segoe UI", 8),
                                     wraplength=470, justify="left", anchor="nw")
        self.details_text.pack(side="left", fill="both", expand=True)
        self._details_photo = None
        self._details_rid = ""
        self.resultats.bind("<<TreeviewSelect>>", lambda _e: self.afficher_details())

    def _remplir_categories_recherche(self):
        """Filtre de la recherche : menus en cascade domaine → sous-catégorie."""
        domaines = ["Tous domaines"] + list(self.arbre)
        self.combo_dom_recherche.configure(values=domaines)
        if self.combo_dom_recherche.get() not in domaines:
            self.combo_dom_recherche.set("Tous domaines")
        self._remplir_sous_recherche()

    def _remplir_sous_recherche(self):
        domaine = self.combo_dom_recherche.get()
        sous = ["Toutes"] + (list(self.arbre.get(domaine, {})) if domaine != "Tous domaines" else [])
        self.combo_sous_recherche.configure(values=sous)
        if self.combo_sous_recherche.get() not in sous:
            self.combo_sous_recherche.set("Toutes")

    def _numeros_categorie_choisie(self) -> str:
        domaine, sous = self.combo_dom_recherche.get(), self.combo_sous_recherche.get()
        if domaine == "Tous domaines":
            return ""
        if sous == "Toutes":
            numeros = [n for nums in self.arbre.get(domaine, {}).values() for n in nums]
        else:
            numeros = self.arbre.get(domaine, {}).get(sous, ())
        return ",".join(dict.fromkeys(str(n) for n in numeros))

    def rechercher(self):
        q = self.champ_recherche.get().strip()
        if len(q) < 2:
            self.message_recherche.set("Tape au moins 2 caractères à chercher.")
            return
        chemin = "/recherche?q=" + urllib.parse.quote(q)
        numeros = self._numeros_categorie_choisie()
        if numeros:
            chemin += "&cat=" + urllib.parse.quote(numeros)
        self.bouton_recherche.set_text("Recherche…")
        self.message_recherche.set("Recherche en cours sur C411…")
        def travail():
            try:
                data = api_get(self.base, chemin, timeout=90)
            except Exception as exc:
                data = {"ok": False, "message": erreurs.court(exc)}
            self.root.after(0, lambda: self._afficher_resultats(data))
        threading.Thread(target=travail, daemon=True).start()

    def _afficher_resultats(self, data):
        self.bouton_recherche.set_text("Chercher")
        self.resultats.delete(*self.resultats.get_children())
        if not data.get("ok"):
            self.message_recherche.set(data.get("message") or "Recherche impossible.")
            return
        resultats = data.get("resultats") or []
        if not resultats:
            self.message_recherche.set("Aucun résultat sur C411 pour cette recherche.")
            return
        self.message_recherche.set(f"{len(resultats)} résultat(s) — sélectionne une ligne pour agir.")
        for r in resultats:
            statut = "déjà présent" if r.get("present") else ""
            self.resultats.insert("", "end", iid=str(r.get("id")),
                                  values=(r.get("titre", ""), format_taille(r.get("taille")),
                                          r.get("seeders", 0), "oui" if r.get("freeleech") else "—", statut))
        self._precharger_fiches([str(r.get("id")) for r in resultats[:8] if re.fullmatch(r"[0-9a-fA-F]{40}", str(r.get("id") or ""))])

    def _precharger_fiches(self, ids: list):
        """Précharge fiches (affiche + synopsis) et affiches des premiers
        résultats en arrière-plan : un clic est alors servi depuis le cache
        (service 30 min + cache GUI), sans attendre le réseau."""
        self._fiche_cache.clear()
        def travail():
            for rid in ids:
                try:
                    data = api_get(self.base, "/recherche/details?id=" + urllib.parse.quote(rid),
                                   timeout=90)
                except Exception:
                    continue
                brut = None
                source = data.get("affiche") if isinstance(data, dict) else None
                if source:
                    try:
                        brut = urllib.request.urlopen(source, timeout=20).read()
                    except Exception:
                        brut = None
                self.root.after(0, lambda rid=rid, data=data, brut=brut:
                                self._fiche_cache.__setitem__(rid, (data, brut)))
        threading.Thread(target=travail, daemon=True).start()

    def telecharger_selection(self):
        selection = self.resultats.selection()
        if not selection:
            self.message_recherche.set("Sélectionne d'abord un résultat dans la liste.")
            return
        rid = selection[0]
        self.message_recherche.set("Ajout en cours…")
        def travail():
            try:
                data = api_post(self.base, "/action/ajout", self.jeton, {"id": rid}, timeout=120)
            except Exception as exc:
                data = {"ok": False, "message": erreurs.court(exc)}
            self.root.after(0, lambda: self._apres_ajout(data))
        threading.Thread(target=travail, daemon=True).start()

    def _apres_ajout(self, data):
        if data.get("ok"):
            self.message_recherche.set("Ajouté à qBittorrent — la bulle arrive avec le téléchargement.")
        else:
            self.message_recherche.set(data.get("message") or "Ajout refusé.")

    def surveiller_selection(self):
        selection = self.resultats.selection()
        if not selection:
            self.message_recherche.set("Sélectionne d'abord un résultat dans la liste.")
            return
        titre = self.resultats.item(selection[0], "values")[0]
        self.champ_nom.delete(0, "end")
        self.champ_nom.insert(0, titre)
        self.champ_nom.focus_set()
        self.message_recherche.set("Titre mis dans les surveillances : choisis la catégorie puis « ＋ Ajouter ».")

    def afficher_details(self):
        selection = self.resultats.selection()
        if not selection:
            return
        rid = selection[0]
        if rid in self._fiche_cache:  # préchargé : affichage immédiat, sans réseau
            data, brut = self._fiche_cache[rid]
            self._details_rid = rid
            self.affiche_label.config(image="")
            self._details_photo = None
            self._montrer_details(rid, data, brut)
            return
        self._details_rid = rid
        self.affiche_label.config(image="")
        self._details_photo = None
        self.details_text.config(text="Détails…")
        def travail():
            try:
                data = api_get(self.base, "/recherche/details?id=" + urllib.parse.quote(rid), timeout=90)
            except Exception as exc:
                data = {"ok": False, "message": erreurs.court(exc)}
            brut = None
            source = data.get("affiche") if isinstance(data, dict) else None
            if source:
                try:
                    brut = urllib.request.urlopen(source, timeout=20).read()
                except Exception:
                    brut = None
            self.root.after(0, lambda: self._montrer_details(rid, data, brut))
        threading.Thread(target=travail, daemon=True).start()

    def _montrer_details(self, rid, data, brut=None):
        if self._details_rid != rid or not self.resultats.selection() \
                or self.resultats.selection()[0] != rid:
            return  # la sélection a changé pendant le chargement
        self._fiche_cache[rid] = (data, brut)
        if not data.get("ok"):
            self.details_text.config(text=data.get("message") or "Pas de fiche pour ce torrent.")
            return
        if brut:
            try:
                import io
                from PIL import Image, ImageTk
                image = Image.open(io.BytesIO(brut))
                image.thumbnail((150, 220))
                self._details_photo = ImageTk.PhotoImage(image)
                self.affiche_label.config(image=self._details_photo)
            except Exception:
                pass  # pas d'affiche, le synopsis suffit
        self.details_text.config(text=data.get("synopsis") or "Pas de synopsis pour ce torrent.")

    def _construire_telechargements(self, parent):
        panneau = RoundedPanel(parent, pad=16)
        panneau.pack(fill="both", expand=True, padx=24, pady=(0, 20))
        contenu = panneau.content
        entete = tk.Frame(contenu, bg=PANEL)
        entete.pack(fill="x")
        tk.Label(entete, text="TÉLÉCHARGEMENTS QBITTORRENT", bg=PANEL, fg=MUTED,
                 font=("Consolas", 8, "bold")).pack(side="left")
        self.compte_dl_var = tk.StringVar(value="")
        tk.Label(entete, textvariable=self.compte_dl_var, bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 8)).pack(side="right")

        cadre = tk.Frame(contenu, bg=PANEL)
        cadre.pack(fill="both", expand=True, pady=(6, 0))
        colonnes = ("nom", "categorie", "taille", "prog", "vitesse", "ratio", "etat")
        self.tableau = ttk.Treeview(cadre, columns=colonnes, show="tree headings",
                                    height=15 if self.etendu else 8)
        largeurs = {"nom": 250, "categorie": 120, "taille": 60, "prog": 70,
                    "vitesse": 75, "ratio": 45, "etat": 100}
        titres = {"nom": "Nom", "categorie": "Catégorie", "taille": "Taille", "prog": "Progression",
                  "vitesse": "Vitesse", "ratio": "Ratio", "etat": "État"}
        # Colonne #0 = vignette de l'affiche.
        self.tableau.heading("#0", text="")
        self.tableau.column("#0", width=52, minwidth=44, stretch=False)
        for col in colonnes:
            self.tableau.heading(col, text=titres[col])
            self.tableau.column(col, width=largeurs[col], anchor="w" if col in ("nom", "categorie", "etat") else "e",
                                stretch=(col in ("nom", "categorie")))
        barre = ttk.Scrollbar(cadre, orient="vertical", command=self.tableau.yview)
        self.tableau.configure(yscrollcommand=barre.set)
        self.tableau.pack(side="left", fill="both", expand=True)
        barre.pack(side="right", fill="y")
        self.tableau.tag_configure("surveille", foreground=ACCENT)
        style = ttk.Style(self.root)
        style.configure("Telechargements.Treeview", background=PANEL, fieldbackground=PANEL,
                        foreground=TEXT, rowheight=56, font=("Segoe UI", 9), borderwidth=0)
        style.configure("Telechargements.Treeview.Heading", background=BG, foreground=MUTED,
                        font=("Consolas", 8, "bold"), borderwidth=0)
        self.tableau.configure(style="Telechargements.Treeview")
        style.map("Telechargements.Treeview", background=[("selected", "#e5e8ff")],
                  foreground=[("selected", TEXT)])

        self.erreur_dl_var = tk.StringVar(value="")
        tk.Label(contenu, textvariable=self.erreur_dl_var, bg=PANEL, fg=DANGER,
                 font=("Segoe UI", 8), wraplength=640, justify="left").pack(fill="x", pady=(6, 0))

    def _url_etat(self) -> str:
        return f"Connecté à {self.base}"

    def _afficher_arbre(self):
        domaines = [""] + list(self.arbre)
        self.combo_domaine.configure(values=domaines)
        domaine = self.combo_domaine.get()
        if domaine and domaine in self.arbre:
            self.combo_sous.configure(values=[""] + list(self.arbre[domaine]))

    def poll_etat(self):
        def travail():
            try:
                s = api_get(self.base, "/status")
                self.root.after(0, lambda: self._afficher_etat(s, None))
            except Exception as exc:
                self.root.after(0, lambda: self._afficher_etat(None, exc))
        threading.Thread(target=travail, daemon=True).start()
        self.root.after(3000, self.poll_etat)

    def _afficher_etat(self, s, erreur):
        if erreur or not s:
            self.etat_var.set("Service non lancé")
            self.ratio_var.set("—")
            self.dernier_var.set("—")
            return
        self.etat_var.set(ETIQUETTES_ETAT.get(s.get("state"), s.get("state") or "—"))
        ratio = s.get("ratio")
        self.ratio_var.set("—" if ratio is None else f"{float(ratio):.2f}")
        dernier = s.get("last_pass_at")
        import time as _time
        self.dernier_var.set("—" if not dernier else _time.strftime("%d/%m %H:%M", _time.localtime(dernier)))

    def _demarrer_service(self):
        self.statut_var.set(demarrer_service())

    def poll_torrents(self):
        def travail():
            try:
                data = api_get(self.base, "/torrents")
                self.root.after(0, lambda: self._afficher_torrents(data))
            except urllib.error.HTTPError as exc:
                message = ("Le service C411 qui tourne est une ancienne version : "
                           "copie le nouveau c411-service.py dans le dossier d'installation puis redémarre le service."
                           if exc.code == 404 else erreurs.http(exc.code))
                self.root.after(0, lambda: self._afficher_torrents({"ok": False, "error": message}))
            except Exception as exc:
                self.root.after(0, lambda: self._afficher_torrents({"ok": False, "error": erreurs.court(exc)}))
        threading.Thread(target=travail, daemon=True).start()
        self.root.after(5000, self.poll_torrents)

    def _afficher_torrents(self, data):
        self.tableau.delete(*self.tableau.get_children())
        if not data.get("ok"):
            self.erreur_dl_var.set(f"qBittorrent injoignable : {data.get('error', 'erreur inconnue')}")
            self.compte_dl_var.set("")
            return
        self.erreur_dl_var.set("")
        torrents = data.get("torrents") or []
        en_cours = sum(1 for t in torrents if t.get("vitesse_dl", 0) > 0 or str(t.get("etat", "")).endswith("DL"))
        self.compte_dl_var.set(f"{len(torrents)} torrents · {en_cours} en cours")
        for i, t in enumerate(torrents):
            progression = f"{float(t.get('progression') or 0) * 100:.0f} %"
            valeurs = (t.get("nom", ""), t.get("categorie") or "—",
                       format_taille(t.get("taille")), progression,
                       format_vitesse(t.get("vitesse_dl")), f"{float(t.get('ratio') or 0):.2f}",
                       format_etat_qbit(str(t.get("etat", ""))))
            hash_t = str(t.get("hash") or "")
            iid = hash_t or f"r{i}"
            image = self.vignettes.get(hash_t)
            self.tableau.insert("", "end", iid=iid, values=valeurs,
                                image=image,
                                tags=("surveille",) if t.get("surveille") else ())
            self._charger_vignette(hash_t)

    def _charger_vignette(self, hash_t: str):
        """Affiche du torrent : téléchargée hors thread, posée via root.after."""
        if not hash_t or hash_t in self.vignettes or hash_t in self.vignettes_en_cours \
                or hash_t in self.vignettes_echecs:
            return
        self.vignettes_en_cours.add(hash_t)
        def travail():
            brut = None
            try:
                data = api_get(self.base, "/recherche/details?id=" + urllib.parse.quote(hash_t),
                               timeout=90)
                source = data.get("affiche") if isinstance(data, dict) else None
                if source:
                    brut = urllib.request.urlopen(source, timeout=20).read()
            except Exception:
                brut = None
            self.root.after(0, lambda: self._poser_vignette(hash_t, brut))
        threading.Thread(target=travail, daemon=True).start()

    def _poser_vignette(self, hash_t: str, brut):
        self.vignettes_en_cours.discard(hash_t)
        if not brut:
            self.vignettes_echecs.add(hash_t)  # pas d'affiche : on ne réessaie pas à chaque rafraîchissement
            return
        try:
            import io
            from PIL import Image, ImageTk
            image = Image.open(io.BytesIO(brut))
            image.thumbnail((40, 52))
            photo = ImageTk.PhotoImage(image)
        except Exception:
            self.vignettes_echecs.add(hash_t)
            return
        self.vignettes[hash_t] = photo
        try:
            self.tableau.item(hash_t, image=photo)
        except tk.TclError:
            pass  # la ligne a disparu entre-temps

    def actualiser_surveillances(self):
        def travail():
            try:
                data = api_get(self.base, "/surveillances")
                self.root.after(0, lambda: self._charger(data, None))
            except Exception as exc:
                self.root.after(0, lambda: self._charger(None, exc))
        threading.Thread(target=travail, daemon=True).start()

    def _charger(self, data, erreur):
        self.zone_liste.destroy()
        self.zone_liste = tk.Frame(self.zone_liste.master, bg=PANEL)
        self.zone_liste.pack(fill="both", expand=True, pady=(4, 0))
        if erreur:
            self.statut_var.set(f"Service injoignable ({erreur}) — clique « Démarrer le service ».")
            self.surveillances = []
        else:
            self.statut_var.set(self._url_etat())
            if not data.get("arbre"):
                self.statut_var.set(self._url_etat() + "  ·  service ancien : mets à jour c411-service.py puis redémarre-le pour les catégories automatiques.")
            self.arbre = data.get("arbre") or self.arbre
            self.categories_qbit = data.get("categories_qbit") or self.categories_qbit
            disponibles = data.get("qbit_disponibles") or []
            self.combo_qbit.configure(values=["(automatique)"] + disponibles)
            self._remplir_categories_recherche()
            self.surveillances = [s for s in (data.get("surveillances") or []) if isinstance(s, dict)]
            self._afficher_arbre()
        self.compte_var.set(f"{len(self.surveillances)} / {data.get('max', 15) if data else 15}")
        if not self.surveillances:
            tk.Label(self.zone_liste, text="Aucune surveillance. Ajoute un titre ci-dessus.",
                     bg=PANEL, fg=MUTED, font=("Segoe UI", 9)).pack(anchor="w", pady=6)
            return
        for i, s in enumerate(self.surveillances):
            ligne = tk.Frame(self.zone_liste, bg=PANEL)
            ligne.pack(fill="x", pady=2)
            tk.Label(ligne, text=s.get("nom", ""), bg=PANEL, fg=TEXT,
                     font=("Segoe UI Semibold", 10)).pack(side="left")
            if s.get("categorie") or s.get("qbit"):
                cible = str(s.get("qbit", "")).strip() or self.categories_qbit.get(s.get("categorie", ""))
                source = s.get("categorie", "")
                if cible:
                    etiquette = (f"{source} → {cible}" if source else f"→ {cible} (choix manuel)")
                else:
                    etiquette = f"{source} (sans rangement)"
                tk.Label(ligne, text=etiquette, bg="#eef1ff", fg=ACCENT,
                         font=("Segoe UI Semibold", 8), padx=8, pady=2).pack(side="left", padx=(8, 0))
            PillButton(ligne, "Modifier", lambda i=i: self.modifier(i), width=70, height=26).pack(side="right")
            PillButton(ligne, "Supprimer", lambda i=i: self.supprimer(i), variant="danger", width=80, height=26).pack(side="right", padx=(0, 6))

    def _remplir_sous(self):
        domaine = self.combo_domaine.get()
        sous = list(self.arbre.get(domaine, {}))
        self.combo_sous.configure(values=[""] + sous)
        self.combo_sous.set("" if not sous else self.combo_sous.get() if self.combo_sous.get() in sous else "")

    def _categorie_choisie(self) -> str:
        domaine, sous = self.combo_domaine.get(), self.combo_sous.get()
        return f"{domaine} · {sous}" if domaine and sous else ""

    def _choisir_categorie(self, valeur: str):
        domaine, _, sous = valeur.partition(" · ")
        if domaine in self.arbre and sous in self.arbre[domaine]:
            self.combo_domaine.set(domaine)
            self._remplir_sous()
            self.combo_sous.set(sous)
        else:
            self.combo_domaine.set("")
            self.combo_sous.set("")
            self.combo_sous.configure(values=[""])

    def modifier(self, i):
        s = self.surveillances[i]
        self.editee = i
        self.champ_nom.delete(0, "end")
        self.champ_nom.insert(0, s.get("nom", ""))
        self._choisir_categorie(str(s.get("categorie") or ""))
        self.combo_qbit.set(str(s.get("qbit", "")).strip() or "(automatique)")
        self.bouton_principal.set_text("Enregistrer")
        self.champ_nom.focus_set()

    def annuler_edition(self):
        self.editee = -1
        self.champ_nom.delete(0, "end")
        self._choisir_categorie("")
        self.combo_qbit.set("(automatique)")
        self.bouton_principal.set_text("＋ Ajouter")

    def enregistrer(self):
        nom = self.champ_nom.get().strip()
        if not nom:
            self.statut_var.set("Indique d'abord un titre à surveiller.")
            return
        qbit = self.combo_qbit.get().strip()
        if qbit == "(automatique)":
            qbit = ""
        liste = [dict(s) for s in self.surveillances]
        item = {"nom": nom, "categorie": self._categorie_choisie(), "qbit": qbit}
        if 0 <= self.editee < len(liste):
            liste[self.editee] = item
        else:
            if len(liste) >= 15:
                self.statut_var.set("15 surveillances maximum.")
                return
            liste.append(item)
        self.statut_var.set("Enregistrement…")
        def travail():
            try:
                api_post(self.base, "/surveillances", self.jeton, {"surveillances": liste})
                self.root.after(0, self._apres_enregistrement)
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", "replace")
                self.root.after(0, lambda: self.statut_var.set("Refusé par le service : " + detail[:150]))
            except Exception as exc:
                self.root.after(0, lambda: self.statut_var.set("Échec : " + erreurs.court(exc)))
        threading.Thread(target=travail, daemon=True).start()

    def _apres_enregistrement(self):
        self.annuler_edition()
        self.statut_var.set("Enregistré — le moteur redémarre et ne cherchera que tes surveillances.")
        self.actualiser_surveillances()

    def supprimer(self, i):
        liste = [dict(s) for k, s in enumerate(self.surveillances) if k != i]
        self.statut_var.set("Suppression…")
        def travail():
            try:
                api_post(self.base, "/surveillances", self.jeton, {"surveillances": liste})
                self.root.after(0, self.actualiser_surveillances)
            except Exception as exc:
                self.root.after(0, lambda: self.statut_var.set("Échec : " + erreurs.court(exc)))
        threading.Thread(target=travail, daemon=True).start()


def main() -> int:
    root = tk.Tk()
    SurveillanceC411(root)
    if sys.platform == "win32":
        try:
            root.attributes("-topmost", False)
        except tk.TclError:
            pass
    geometrie_volets.restaurer(root, "c411")
    geometrie_volets.brancher_fermeture(root, "c411")
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
