# -*- coding: utf-8 -*-
"""Fenêtre locale de surveillance C411 — interface sombre inspirée des services VOD.

Au démarrage : état du moteur, **derniers téléchargements en cartes d'affiches**,
surveillances et recherche (filtre en cascade, fiche affiche + synopsis).
Le journal du moteur s'ouvre dans **sa propre fenêtre** (bouton « Journal »).
"""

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
from ui_commun import _iconer, points_arrondi
from pathlib import Path
from tkinter import ttk

# --- Thème sombre (local au volet : le kit partagé ui_commun ne change pas) ---
BG = "#0e1116"        # fond de la fenêtre
PANEL = "#161c26"     # cartes
CARTE = "#1e2632"     # cartes d'affiches
CARTE_SURVOL = "#26303f"
TEXT = "#e9edf5"
MUTED = "#8a94a6"
ACCENT = "#5b8cff"
TEAL = "#2fb3a3"
DANGER = "#e05d5d"
LINE = "#28303e"
OMBRE = "#05070a"      # ombre des cartes (Tk n'accepte pas l'alpha #AARRGGBB)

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
    "erreur": "Erreur",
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


class Carte(tk.Frame):
    """Panneau arrondi sombre (version locale de ui_commun.RoundedPanel)."""

    def __init__(self, parent, fill=PANEL, pad=16, radius=18):
        super().__init__(parent, bg=BG, bd=0, highlightthickness=0)
        self.fill, self.pad, self.radius = fill, pad, radius
        self.canvas = tk.Canvas(self, bg=BG, bd=0, highlightthickness=0, height=40)
        self.canvas.pack(fill="both", expand=True)
        self.content = tk.Frame(self.canvas, bg=fill, bd=0, highlightthickness=0)
        self.window = self.canvas.create_window((pad, pad), anchor="nw", window=self.content)
        self.canvas.bind("<Configure>", self._resize)
        self.content.bind("<Configure>", self._content_resize)
        self._background = []

    def _content_resize(self, event=None):
        hauteur = self.content.winfo_reqheight() + self.pad * 2 + 5
        if abs(self.canvas.winfo_height() - hauteur) > 2:
            self.canvas.configure(height=hauteur)
        self._dessiner()

    def _resize(self, event):
        self.canvas.coords(self.window, self.pad, self.pad)
        self.canvas.itemconfigure(self.window, width=max(1, event.width - self.pad * 2))
        self._dessiner(event.width, event.height)

    def _dessiner(self, largeur=None, hauteur=None):
        largeur = largeur or self.canvas.winfo_width()
        hauteur = hauteur or self.canvas.winfo_height()
        if largeur < 3 or hauteur < 3:
            return
        for item in self._background:
            self.canvas.delete(item)
        self._background.clear()
        ombre = self.canvas.create_polygon(
            *points_arrondi(3, 5, largeur - 3, hauteur - 2, self.radius),
            smooth=True, splinesteps=20, fill=OMBRE, outline="")
        self._background.append(ombre)
        panneau = self.canvas.create_polygon(
            *points_arrondi(2, 1, largeur - 4, hauteur - 6, self.radius),
            smooth=True, splinesteps=20, fill=self.fill, outline=LINE, width=1)
        self._background.append(panneau)
        self.canvas.tag_lower(ombre)
        self.canvas.tag_raise(panneau, ombre)
        self.canvas.tag_raise(self.window, panneau)


class Bouton(tk.Canvas):
    """Bouton pilule sombre, survol, variants : accent, teal, danger, quiet."""

    PALETTES = {
        "accent": (ACCENT, "#ffffff"),
        "teal": (TEAL, "#08110f"),
        "danger": (DANGER, "#ffffff"),
        "quiet": ("#232c3a", TEXT),
    }
    SURVOLS = {"accent": "#7ba2ff", "teal": "#45c7b7", "danger": "#ef7676",
               "quiet": "#2e3a4d"}

    def __init__(self, parent, texte, commande, variant="quiet", width=None, height=34):
        self.label, self.commande, self.variant = texte, commande, variant
        self.largeur = width or max(72, len(texte) * 7 + 26)
        self.hauteur = height
        super().__init__(parent, width=self.largeur, height=height, bg=parent.cget("background"),
                         highlightthickness=0, bd=0, cursor="hand2")
        self._peindre(False)
        self.bind("<Enter>", lambda _e: self._peindre(True))
        self.bind("<Leave>", lambda _e: self._peindre(False))
        self.bind("<ButtonRelease-1>", self._clic)

    def _peindre(self, survol):
        fond, fg = self.PALETTES[self.variant]
        if survol:
            fond = self.SURVOLS.get(self.variant, fond)
        self.delete("all")
        self.create_polygon(
            *points_arrondi(1, 1, self.largeur - 1, self.hauteur - 1, self.hauteur / 2),
            smooth=True, splinesteps=16, fill=fond, outline="")
        self.create_text(self.largeur / 2, self.hauteur / 2, text=self.label,
                         fill=fg, font=("Segoe UI Semibold", 9))

    def _clic(self, _event):
        if self.commande:
            self.commande()

    def set_text(self, texte):
        self.label = texte
        self.largeur = max(72, len(texte) * 7 + 26)
        self.configure(width=self.largeur)
        self._peindre(False)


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
    """Relance le service via c411-control.ps1 (il répare aussi un moteur en panne)."""
    candidats = [Path(__file__).resolve().parent / "c411-control.ps1",
                 Path(__file__).resolve().parent.parent / "c411-control.ps1"]
    for controle in candidats:
        if controle.is_file():
            subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                 "-File", str(controle), "-Action", "restart"],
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

        self.largeur_ecran = root.winfo_screenwidth()
        self.hauteur_ecran = root.winfo_screenheight()
        self.wqhd = self.largeur_ecran >= 2400 and self.hauteur_ecran >= 1300
        prefs = lire_prefs()
        self.etendu = bool(prefs.get("etendu", self.wqhd))

        cfg = lire_config()
        self.base = f"http://127.0.0.1:{int(cfg.get('port') or 8412)}"
        jeton = str(cfg.get("token") or "")
        try:
            import securite
            jeton = securite.dechiffrer_secret(jeton)  # le jeton peut être stocké chiffré (DPAPI)
        except Exception:
            pass
        self.jeton = jeton
        self.arbre, self.categories_qbit = service_local()
        self.surveillances = []
        self.editee = -1
        self.vignettes: dict[str, object] = {}
        self.vignettes_en_cours: set[str] = set()
        self.vignettes_echecs: set[str] = set()
        self._fiche_cache: dict[str, tuple] = {}
        self.cartes: dict[str, dict] = {}
        self.journal_fenetre = None

        self._style()
        self._construire()
        self.actualiser_surveillances()
        self.poll_etat()
        self.poll_torrents()
        self.poll_journal()

    # ------------------------------------------------------------------ affichage
    def _style(self):
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TFrame", background=BG)
        style.configure("TLabel", background=BG, foreground=TEXT, font=("Segoe UI", 10))
        style.configure("TCombobox", fieldbackground=CARTE, background=CARTE,
                        foreground=TEXT, arrowcolor=TEXT, bordercolor=LINE,
                        lightcolor=CARTE, darkcolor=CARTE)
        style.map("TCombobox", fieldbackground=[("readonly", CARTE)],
                  foreground=[("readonly", TEXT)])
        style.configure("Resultats.Treeview", background=PANEL, fieldbackground=PANEL,
                        foreground=TEXT, rowheight=26, font=("Segoe UI", 9), borderwidth=0)
        style.configure("Resultats.Treeview.Heading", background=PANEL, foreground=MUTED,
                        font=("Consolas", 8, "bold"), borderwidth=0)
        style.map("Resultats.Treeview", background=[("selected", "#2c3a55")],
                  foreground=[("selected", TEXT)])

    def _appliquer_taille(self):
        if self.etendu:
            largeur = max(1320, min(self.largeur_ecran - 60, 1500))
            hauteur = min(self.hauteur_ecran - 90, 1360)
        else:
            largeur = 820
            hauteur = min(1040, self.hauteur_ecran - 90)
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

    def _construire(self):
        for enfant in self.root.winfo_children():
            enfant.destroy()
        self.cartes = {}
        self._appliquer_taille()

        titre = tk.Frame(self.root, bg=BG)
        titre.pack(fill="x", padx=24, pady=(18, 6))
        tk.Label(titre, text="Ziskbit / C411", bg=BG, fg=TEXT,
                 font=("Segoe UI Semibold", 18)).pack(side="left")
        Bouton(titre, "Mode compact" if self.etendu else "Mode étendu",
               self._basculer_affichage, width=120).pack(side="right")
        Bouton(titre, "Journal", self.ouvrir_journal).pack(side="right", padx=(0, 8))
        Bouton(titre, "Tableau de bord", lambda: webbrowser.open(self.base + "/")).pack(side="right", padx=(0, 8))

        parent = interface.volet_defilant(self.root, fond=BG)
        if self.etendu:
            colonne_g = tk.Frame(parent, bg=BG)
            colonne_g.pack(side="left", fill="both", expand=True)
            colonne_d = tk.Frame(parent, bg=BG)
            colonne_d.pack(side="left", fill="both", expand=True)
            self._construire_etat(colonne_g)
            self._construire_surveillances(colonne_g)
            self._construire_telechargements(colonne_d)
            self._construire_recherche(colonne_d)
        else:
            self._construire_etat(parent)
            self._construire_telechargements(parent)
            self._construire_surveillances(parent)
            self._construire_recherche(parent)

    def _titre_panel(self, contenu, texte: str):
        tk.Label(contenu, text=texte, bg=PANEL, fg=MUTED,
                 font=("Consolas", 8, "bold")).pack(anchor="w")

    def _construire_etat(self, parent):
        carte = Carte(parent)
        carte.pack(fill="x", padx=24, pady=(0, 14))
        ligne = carte.content
        self.etat_var = tk.StringVar(value="Connexion…")
        self.ratio_var = tk.StringVar(value="—")
        self.dernier_var = tk.StringVar(value="—")
        for txt, var, coul in (("ÉTAT DU MOTEUR", self.etat_var, TEAL),
                               ("RATIO C411", self.ratio_var, TEXT),
                               ("DERNIER PASSAGE", self.dernier_var, TEXT)):
            col = tk.Frame(ligne, bg=PANEL)
            col.pack(side="left", expand=True, fill="x")
            tk.Label(col, text=txt, bg=PANEL, fg=MUTED,
                     font=("Consolas", 8, "bold")).pack(anchor="w")
            tk.Label(col, textvariable=var, bg=PANEL, fg=coul,
                     font=("Segoe UI Semibold", 14)).pack(anchor="w", pady=(2, 0))
        self.statut_var = tk.StringVar(value="")
        tk.Label(parent, textvariable=self.statut_var, bg=BG, fg=MUTED,
                 font=("Segoe UI", 9), wraplength=640, justify="left").pack(fill="x", padx=28, pady=(0, 10))

    # -------------------------------------------------------------- surveillances
    def _construire_surveillances(self, parent):
        carte = Carte(parent)
        carte.pack(fill="x", padx=24, pady=(0, 14))
        contenu = carte.content
        self._titre_panel(contenu, "SURVEILLANCES")
        tk.Label(contenu, text="Les titres que tu attends : à chaque passage, le moteur les cherche sur C411, "
                               "télécharge la meilleure release et la range dans la catégorie qBittorrent de ton choix. "
                               "Rien d'autre n'est téléchargé.",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 8), wraplength=620,
                 justify="left").pack(anchor="w", pady=(2, 8))

        formulaire = tk.Frame(contenu, bg=PANEL)
        formulaire.pack(fill="x")
        self.champ_nom = tk.Entry(formulaire, font=("Segoe UI", 10), relief="flat", bg=CARTE,
                                  fg=TEXT, insertbackground=TEXT,
                                  highlightthickness=1, highlightbackground=LINE,
                                  highlightcolor=ACCENT)
        self.champ_nom.pack(side="left", fill="x", expand=True, ipady=5)
        self.champ_nom.bind("<Return>", lambda _e: self.enregistrer())
        self.combo_domaine = ttk.Combobox(formulaire, state="readonly", width=15)
        self.combo_domaine.pack(side="left", padx=(6, 0))
        self.combo_domaine.bind("<<ComboboxSelected>>", lambda _e: self._remplir_sous())
        self.combo_sous = ttk.Combobox(formulaire, state="readonly", width=15)
        self.combo_sous.pack(side="left", padx=(6, 0))
        self.combo_qbit = ttk.Combobox(formulaire, state="readonly", width=13)
        self.combo_qbit.configure(values=["(automatique)"])
        self.combo_qbit.set("(automatique)")
        self.combo_qbit.pack(side="left", padx=(6, 0))
        self._afficher_arbre()

        boutons = tk.Frame(contenu, bg=PANEL)
        boutons.pack(anchor="w", pady=8)
        self.bouton_principal = Bouton(boutons, "＋ Ajouter", self.enregistrer, variant="teal")
        self.bouton_principal.pack(side="left")
        Bouton(boutons, "Annuler", self.annuler_edition).pack(side="left", padx=(8, 0))
        Bouton(boutons, "Actualiser", self.actualiser_surveillances).pack(side="left", padx=(8, 0))
        Bouton(boutons, "Démarrer / relancer", self._demarrer_service).pack(side="left", padx=(8, 0))

        self.compte_var = tk.StringVar(value="0 / 15")
        tk.Label(contenu, textvariable=self.compte_var, bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 8)).pack(anchor="w")
        self.zone_liste = tk.Frame(contenu, bg=PANEL)
        self.zone_liste.pack(fill="both", expand=True, pady=(4, 0))

    def _afficher_arbre(self):
        domaines = [""] + list(self.arbre)
        self.combo_domaine.configure(values=domaines)
        domaine = self.combo_domaine.get()
        if domaine and domaine in self.arbre:
            self.combo_sous.configure(values=[""] + list(self.arbre[domaine]))

    # -------------------------------------------------------------- téléchargements
    def _construire_telechargements(self, parent):
        carte = Carte(parent)
        carte.pack(fill="both", expand=True, padx=24, pady=(0, 14))
        contenu = carte.content
        entete = tk.Frame(contenu, bg=PANEL)
        entete.pack(fill="x")
        self._titre_panel(entete, "DERNIERS TÉLÉCHARGEMENTS")
        self.compte_dl_var = tk.StringVar(value="")
        tk.Label(entete, textvariable=self.compte_dl_var, bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 8)).pack(side="right")

        cadre = tk.Frame(contenu, bg=PANEL)
        cadre.pack(fill="both", expand=True, pady=(6, 0))
        self.canvas_cartes = tk.Canvas(cadre, bg=PANEL, highlightthickness=0, height=252)
        barre_h = ttk.Scrollbar(cadre, orient="horizontal", command=self.canvas_cartes.xview)
        self.canvas_cartes.configure(xscrollcommand=barre_h.set)
        self.canvas_cartes.pack(side="top", fill="both", expand=True)
        barre_h.pack(side="bottom", fill="x")
        self.zone_cartes = tk.Frame(self.canvas_cartes, bg=PANEL)
        self.canvas_cartes.create_window((0, 0), anchor="nw", window=self.zone_cartes)
        self.zone_cartes.bind("<Configure>",
                              lambda _e: self.canvas_cartes.configure(
                                  scrollregion=self.canvas_cartes.bbox("all")))
        self.vide_dl_var = tk.StringVar(value="Chargement…")
        tk.Label(contenu, textvariable=self.vide_dl_var, bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).pack(anchor="w", pady=(4, 0))
        self.erreur_dl_var = tk.StringVar(value="")
        tk.Label(contenu, textvariable=self.erreur_dl_var, bg=PANEL, fg=DANGER,
                 font=("Segoe UI", 8), wraplength=620, justify="left").pack(fill="x", pady=(4, 0))

    def _nouvelle_carte(self, hash_t: str, t: dict) -> dict:
        cadre = tk.Frame(self.zone_cartes, bg=CARTE, highlightthickness=1,
                         highlightbackground=LINE)
        cadre.pack(side="left", padx=6, pady=8)
        image = tk.Label(cadre, bg=CARTE, fg=MUTED, text="…", width=14, height=8,
                         font=("Segoe UI", 9))
        image.pack(padx=8, pady=(8, 4))
        titre = tk.Label(cadre, text=t.get("nom", ""), bg=CARTE, fg=TEXT,
                         font=("Segoe UI Semibold", 9), wraplength=118, justify="left",
                         anchor="nw", width=16, height=3)
        titre.pack(padx=8)
        info = tk.Label(cadre, text="", bg=CARTE, fg=MUTED, font=("Segoe UI", 8),
                        wraplength=118, justify="left", anchor="nw", width=16, height=4)
        info.pack(padx=8, pady=(2, 8))
        return {"cadre": cadre, "image": image, "titre": titre, "info": info, "photo": None}

    def _mettre_a_jour_cartes(self, torrents: list):
        vus = set()
        for i, t in enumerate(torrents[:24]):
            hash_t = str(t.get("hash") or "")
            cle = hash_t or f"local-{i}"
            vus.add(cle)
            if cle not in self.cartes:
                self.cartes[cle] = self._nouvelle_carte(hash_t, t)
            carte = self.cartes[cle]
            progression = f"{float(t.get('progression') or 0) * 100:.0f} %"
            etat = format_etat_qbit(str(t.get("etat", "")))
            infos = (f"{etat} · {progression}\n{format_taille(t.get('taille'))} · "
                     f"{format_vitesse(t.get('vitesse_dl'))}\n{t.get('categorie') or '—'}")
            carte["titre"].configure(text=t.get("nom", ""))
            carte["info"].configure(text=infos)
            if hash_t:
                photo = self.vignettes.get(hash_t)
                if photo is not None:
                    carte["photo"] = photo
                    carte["image"].configure(image=photo, text="", width=0, height=0)
                self._charger_vignette(hash_t, cle)
        for cle in list(self.cartes):
            if cle not in vus:
                self.cartes[cle]["cadre"].destroy()
                del self.cartes[cle]
        self.vide_dl_var.set("" if torrents else "Aucun téléchargement : tout est rangé.")

    def _charger_vignette(self, hash_t: str, cle: str):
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
            self.root.after(0, lambda: self._poser_vignette(hash_t, cle, brut))
        threading.Thread(target=travail, daemon=True).start()

    def _poser_vignette(self, hash_t: str, cle: str, brut):
        self.vignettes_en_cours.discard(hash_t)
        if not brut:
            self.vignettes_echecs.add(hash_t)
            return
        try:
            import io
            from PIL import Image, ImageTk
            image = Image.open(io.BytesIO(brut))
            image.thumbnail((110, 158))
            photo = ImageTk.PhotoImage(image)
        except Exception:
            self.vignettes_echecs.add(hash_t)
            return
        self.vignettes[hash_t] = photo
        carte = self.cartes.get(cle)
        if carte is not None:
            carte["photo"] = photo
            carte["image"].configure(image=photo, text="", width=0, height=0)

    # ------------------------------------------------------------------ recherche
    def _construire_recherche(self, parent):
        carte = Carte(parent)
        carte.pack(fill="x", padx=24, pady=(0, 14))
        contenu = carte.content
        self._titre_panel(contenu, "RECHERCHE C411")
        tk.Label(contenu, text="Cherche un titre sur C411, limite-le à une catégorie, puis télécharge-le "
                               "ou transforme-le en surveillance. Clique une ligne pour la fiche.",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 8), wraplength=620,
                 justify="left").pack(anchor="w", pady=(2, 8))

        ligne = tk.Frame(contenu, bg=PANEL)
        ligne.pack(fill="x")
        self.combo_dom_recherche = ttk.Combobox(ligne, state="readonly", width=15)
        self.combo_dom_recherche.pack(side="left", padx=(0, 4))
        self.combo_sous_recherche = ttk.Combobox(ligne, state="readonly", width=15)
        self.combo_sous_recherche.pack(side="left", padx=(0, 6))
        self.combo_dom_recherche.bind("<<ComboboxSelected>>", lambda _e: self._remplir_sous_recherche())
        self._remplir_categories_recherche()
        self.champ_recherche = tk.Entry(ligne, font=("Segoe UI", 10), relief="flat", bg=CARTE,
                                        fg=TEXT, insertbackground=TEXT,
                                        highlightthickness=1, highlightbackground=LINE,
                                        highlightcolor=ACCENT)
        self.champ_recherche.pack(side="left", fill="x", expand=True, ipady=5)
        self.champ_recherche.bind("<Return>", lambda _e: self.rechercher())
        self.bouton_recherche = Bouton(ligne, "Chercher", self.rechercher, variant="accent", width=96)
        self.bouton_recherche.pack(side="left", padx=(8, 0))

        cadre = tk.Frame(contenu, bg=PANEL)
        cadre.pack(fill="both", expand=True, pady=(8, 0))
        colonnes = ("titre", "taille", "seeders", "freeleech", "statut")
        self.resultats = ttk.Treeview(cadre, columns=colonnes, show="headings",
                                      height=8 if self.etendu else 6)
        largeurs = {"titre": 260, "taille": 70, "seeders": 60, "freeleech": 60, "statut": 90}
        titres = {"titre": "Titre", "taille": "Taille", "seeders": "Seeders",
                  "freeleech": "Freeleech", "statut": "Statut"}
        for col in colonnes:
            self.resultats.heading(col, text=titres[col])
            self.resultats.column(col, width=largeurs[col], anchor="w" if col == "titre" else "e",
                                  stretch=(col == "titre"))
        barre = ttk.Scrollbar(cadre, orient="vertical", command=self.resultats.yview)
        self.resultats.configure(yscrollcommand=barre.set, style="Resultats.Treeview")
        self.resultats.pack(side="left", fill="both", expand=True)
        barre.pack(side="right", fill="y")

        boutons = tk.Frame(contenu, bg=PANEL)
        boutons.pack(anchor="w", pady=8)
        Bouton(boutons, "⬇ Télécharger la sélection", self.telecharger_selection,
               variant="teal", width=190).pack(side="left")
        Bouton(boutons, "＋ Surveiller ce titre", self.surveiller_selection,
               width=160).pack(side="left", padx=(8, 0))

        self.message_recherche = tk.StringVar(value="")
        tk.Label(contenu, textvariable=self.message_recherche, bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 8), wraplength=620, justify="left").pack(fill="x")

        bloc = tk.Frame(contenu, bg=PANEL)
        bloc.pack(fill="x", pady=(8, 0))
        self.affiche_label = tk.Label(bloc, bg=PANEL, anchor="nw")
        self.affiche_label.pack(side="left", padx=(0, 12))
        self.details_text = tk.Label(bloc, bg=PANEL, fg=TEXT, font=("Segoe UI", 8),
                                     wraplength=460, justify="left", anchor="nw")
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
        self._precharger_fiches([str(r.get("id")) for r in resultats[:8]
                                 if re.fullmatch(r"[0-9a-fA-F]{40}", str(r.get("id") or ""))])

    def _precharger_fiches(self, ids: list):
        """Précharge fiches et affiches des premiers résultats : un clic est
        servi depuis le cache (service 30 min + cache GUI), sans attendre."""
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
        self.affiche_label.config(image="")
        self._details_photo = None
        if rid in self._fiche_cache:  # préchargé : affichage immédiat, sans réseau
            data, brut = self._fiche_cache[rid]
            self._details_rid = rid
            self._montrer_details(rid, data, brut)
            return
        self._details_rid = rid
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

    # --------------------------------------------------------------------- journal
    def ouvrir_journal(self):
        """Ouvre le journal du moteur dans sa propre fenêtre (ou la donne au premier plan)."""
        if self.journal_fenetre is not None and self.journal_fenetre.winfo_exists():
            self.journal_fenetre.lift()
            self.journal_fenetre.focus_set()
            return
        fenetre = tk.Toplevel(self.root)
        fenetre.title("Ziskbit · Journal du moteur C411")
        fenetre.configure(bg=BG)
        fenetre.geometry("820x520")
        fenetre.minsize(480, 300)
        self.journal_fenetre = fenetre
        _iconer(fenetre, "ziskbit-c411.ico", "Ziskbit.C411")
        tk.Label(fenetre, text="JOURNAL DU MOTEUR", bg=BG, fg=MUTED,
                 font=("Consolas", 9, "bold")).pack(anchor="w", padx=16, pady=(12, 2))
        tk.Label(fenetre, text="Recherches, ajouts, rangements, refus — actualisé toutes les 8 secondes.",
                 bg=BG, fg=MUTED, font=("Segoe UI", 9)).pack(anchor="w", padx=16, pady=(0, 8))
        cadre = tk.Frame(fenetre, bg=BG)
        cadre.pack(fill="both", expand=True, padx=16, pady=(0, 16))
        self.journal_text = tk.Text(cadre, font=("Consolas", 9), bg=CARTE, fg=TEXT,
                                    insertbackground=TEXT, relief="flat", borderwidth=0,
                                    wrap="word", state="disabled", padx=8, pady=6)
        barre = ttk.Scrollbar(cadre, orient="vertical", command=self.journal_text.yview)
        self.journal_text.configure(yscrollcommand=barre.set)
        self.journal_text.pack(side="left", fill="both", expand=True)
        barre.pack(side="right", fill="y")
        self.journal_text.tag_configure("normal", foreground=TEXT)
        self.journal_text.tag_configure("important", foreground=ACCENT,
                                        font=("Consolas", 9, "bold"))
        self._journal_contenu = ""
        self._afficher_journal({"ok": True, "lignes": []}, force=True)

    def poll_journal(self):
        def travail():
            try:
                data = api_get(self.base, "/journal?lignes=40")
            except Exception as exc:
                data = {"ok": False, "message": erreurs.court(exc)}
            self.root.after(0, lambda: self._afficher_journal(data))
        threading.Thread(target=travail, daemon=True).start()
        self.root.after(8000, self.poll_journal)

    def _afficher_journal(self, data, force: bool = False):
        fenetre = self.journal_fenetre
        if fenetre is None or not fenetre.winfo_exists():
            return
        lignes = data.get("lignes") if isinstance(data, dict) else None
        if not lignes and not force:
            return
        lignes = lignes or []
        texte = "\n".join(lignes)
        if texte == self._journal_contenu and not force:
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

    # -------------------------------------------------------------------- pollinage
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
        if not data.get("ok"):
            self.erreur_dl_var.set(f"qBittorrent injoignable : {data.get('error', 'erreur inconnue')}")
            self.compte_dl_var.set("")
            self.vide_dl_var.set("")
            return
        self.erreur_dl_var.set("")
        torrents = data.get("torrents") or []
        en_cours = sum(1 for t in torrents if t.get("vitesse_dl", 0) > 0 or str(t.get("etat", "")).endswith("DL"))
        self.compte_dl_var.set(f"{len(torrents)} torrents · {en_cours} en cours")
        self._mettre_a_jour_cartes(torrents)

    # --------------------------------------------------------------- surveillances (suite)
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
            self.statut_var.set(f"Service injoignable ({erreur}) — clique « Démarrer / relancer ».")
            self.surveillances = []
        else:
            self.statut_var.set(f"Connecté à {self.base}")
            if not data.get("arbre"):
                self.statut_var.set(self.statut_var.get() + "  ·  service ancien : mets à jour c411-service.py puis redémarre-le.")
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
                tk.Label(ligne, text=etiquette, bg="#22304a", fg=ACCENT,
                         font=("Segoe UI Semibold", 8), padx=8, pady=2).pack(side="left", padx=(8, 0))
            Bouton(ligne, "Modifier", lambda i=i: self.modifier(i), width=70, height=26).pack(side="right")
            Bouton(ligne, "Supprimer", lambda i=i: self.supprimer(i), variant="danger",
                   width=80, height=26).pack(side="right", padx=(0, 6))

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
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
