# -*- coding: utf-8 -*-
"""Fenêtre locale de surveillance C411 — coque inspirée des services VOD.

Barre latérale d'icônes (Tendances, Recherche, Surveillances, Journal),
barre de titre avec l'état du moteur, page Tendances avec ligne de filtres
(groupes, tri) et grille de grandes jaquettes : titre et ancienneté dessous.
Le journal s'ouvre dans sa propre fenêtre.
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
import migration_appdata
from ui_commun import _iconer, points_arrondi
from pathlib import Path
from tkinter import ttk

# --- Thème sombre VOD (local au volet : le kit partagé ui_commun ne change pas)
BG = "#0e1116"          # fond principal
BAR = "#0a0d12"         # barre latérale
CARTE = "#1e2632"       # champs de saisie, zones d'image en attente
TEXT = "#e9edf5"
MUTED = "#8a94a6"
ACCENT = "#5b8cff"
TEAL = "#2fb3a3"
DANGER = "#e05d5d"
LINE = "#28303e"

APPDATA = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
CONFIG_PATH = APPDATA / "Ziskbit" / "c411-service.json"

ETIQUETTES_ETAT = {
    "actif": "Actif", "demarrage": "Démarrage", "pause": "Suspendu",
    "pause_ratio": "Pause ratio", "passage": "Passage en cours", "tache": "Tâche en cours",
    "panne": "En panne", "configuration_incomplete": "Configuration incomplète",
    "arret": "Arrêté", "hors_ligne": "Service non lancé", "erreur": "Erreur",
}


class Bouton(tk.Canvas):
    """Bouton pilule sombre : accent, teal, danger, quiet."""

    PALETTES = {
        "accent": (ACCENT, "#ffffff"),
        "teal": (TEAL, "#08110f"),
        "danger": (DANGER, "#ffffff"),
        "quiet": ("#232c3a", TEXT),
    }
    SURVOLS = {"accent": "#7ba2ff", "teal": "#45c7b7", "danger": "#ef7676",
               "quiet": "#2e3a4d"}

    def __init__(self, parent, texte, commande, variant="quiet", width=None, height=32):
        self.label, self.commande, self.variant = texte, commande, variant
        self.largeur = width or max(70, len(texte) * 7 + 24)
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
        self.largeur = max(70, len(texte) * 7 + 24)
        self.configure(width=self.largeur)
        self._peindre(False)


class IcôneLatérale(tk.Label):
    """Bouton icône de la barre latérale VOD (glyphe + survol)."""

    def __init__(self, parent, glyphe, commande, infobulle=""):
        super().__init__(parent, text=glyphe, bg=BAR, fg=MUTED,
                         font=("Segoe UI Symbol", 16), width=3, height=2,
                         cursor="hand2")
        self.commande = commande
        self.infobulle = infobulle
        self.actif = False
        self.bind("<Enter>", lambda _e: self.configure(fg=TEXT))
        self.bind("<Leave>", lambda _e: self._peindre())
        self.bind("<ButtonRelease-1>", lambda _e: self.commande())
        self._peindre()

    def _peindre(self):
        self.configure(fg=ACCENT if self.actif else MUTED)

    def set_actif(self, actif):
        self.actif = actif
        self._peindre()


def format_taille(n) -> str:
    n = float(n or 0)
    for unite in ("o", "Ko", "Mo", "Go", "To"):
        if n < 1024 or unite == "To":
            return f"{n:.1f} {unite}"
        n /= 1024
    return f"{n:.1f} To"


def age_texte(ajoute) -> str:
    """« il y a 3 h », « il y a un jour », « il y a 2 jours… » comme une VOD."""
    import time as _time
    try:
        heures = max(0, (_time.time() - float(ajoute)) / 3600)
    except (TypeError, ValueError):
        return ""
    if heures < 1:
        return "il y a moins d'1 h"
    if heures < 24:
        return f"il y a {int(heures)} h"
    jours = int(heures // 24)
    return "il y a un jour" if jours == 1 else f"il y a {jours} jours"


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
    PAGES = (("tendances", "⌂", "Tendances"),
             ("recherche", "⌕", "Recherche"),
             ("surveillances", "☰", "Surveillances"))

    def __init__(self, root: tk.Tk):
        self.root = root
        root.title("Ziskbit · C411")
        _iconer(root, "ziskbit-c411.ico", "Ziskbit.C411")
        root.configure(bg=BG)

        self.largeur_ecran = root.winfo_screenwidth()
        self.hauteur_ecran = root.winfo_screenheight()
        prefs = lire_prefs()
        self.etendu = bool(prefs.get("etendu", self.largeur_ecran >= 2400))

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
        self._ordre_cartes: list[str] = []
        self.journal_fenetre = None
        self._tendance_data: list = []
        self._filtre_groupe = "Tout"
        self._tri = "seeders"  # ou "ajout"

        self._style()
        self._construire_coque()
        self._montrer_page("tendances")
        self.actualiser_surveillances()
        self.poll_etat()
        self.poll_tendances()
        self.poll_journal()

    # ------------------------------------------------------------------- coque VOD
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
        style.configure("Resultats.Treeview", background=BG, fieldbackground=BG,
                        foreground=TEXT, rowheight=26, font=("Segoe UI", 9), borderwidth=0)
        style.configure("Resultats.Treeview.Heading", background=BG, foreground=MUTED,
                        font=("Consolas", 8, "bold"), borderwidth=0)
        style.map("Resultats.Treeview", background=[("selected", "#2c3a55")],
                  foreground=[("selected", TEXT)])

    def _appliquer_taille(self):
        if self.etendu:
            largeur = max(1320, min(self.largeur_ecran - 60, 1560))
            hauteur = min(self.hauteur_ecran - 90, 1380)
        else:
            largeur = 1100
            hauteur = min(900, self.hauteur_ecran - 90)
        self.largeur_fenetre, self.hauteur_fenetre = largeur, hauteur
        x = max(0, (self.largeur_ecran - largeur) // 2)
        y = max(0, (self.hauteur_ecran - hauteur) // 2 - 20)
        self.root.minsize(760, 480)
        self.root.geometry(f"{largeur}x{hauteur}+{x}+{y}")

    def _basculer_affichage(self):
        self.etendu = not self.etendu
        prefs = lire_prefs()
        prefs["etendu"] = self.etendu
        ecrire_prefs(prefs)
        self._appliquer_taille()
        self._reorganiser_cartes()

    def _construire_coque(self):
        self._appliquer_taille()
        # Barre latérale d'icônes
        latte = tk.Frame(self.root, bg=BAR, width=64)
        latte.pack(side="left", fill="y")
        latte.pack_propagate(False)
        self.icônes = {}
        for nom, glyphe, titre in self.PAGES:
            icône = IcôneLatérale(latte, glyphe, lambda n=nom: self._montrer_page(n), titre)
            icône.pack(pady=10)
            self.icônes[nom] = icône
        IcôneLatérale(latte, "≡", self.ouvrir_journal, "Journal").pack(pady=10)
        IcôneLatérale(latte, "↗", lambda: webbrowser.open(self.base + "/"),
                      "Tableau de bord web").pack(pady=10)
        Bouton(latte, "↻", self._demarrer_service, width=44, height=30).pack(pady=10)

        # Contenu : barre de titre puis pages
        droite = tk.Frame(self.root, bg=BG)
        droite.pack(side="left", fill="both", expand=True)
        barre = tk.Frame(droite, bg=BG)
        barre.pack(fill="x", padx=24, pady=(16, 8))
        self.titre_page_var = tk.StringVar(value="Tendances")
        tk.Label(barre, textvariable=self.titre_page_var, bg=BG, fg=TEXT,
                 font=("Segoe UI Semibold", 17)).pack(side="left")
        self.etat_var = tk.StringVar(value="Connexion…")
        self.etat_label = tk.Label(barre, textvariable=self.etat_var, bg=BG, fg=MUTED,
                                   font=("Segoe UI Semibold", 10))
        self.etat_label.pack(side="right", padx=(0, 12))
        Bouton(barre, "Mode compact" if self.etendu else "Mode étendu",
               self._basculer_affichage, width=116).pack(side="right")

        self.host = tk.Frame(droite, bg=BG)
        self.host.pack(fill="both", expand=True, padx=24, pady=(0, 16))
        self.pages = {}
        self._construire_tendances()
        self._construire_recherche()
        self._construire_surveillances()

    def _montrer_page(self, nom: str):
        for cle, page in self.pages.items():
            if cle == nom:
                page.pack(fill="both", expand=True)
            else:
                page.pack_forget()
        for cle, icône in self.icônes.items():
            icône.set_actif(cle == nom)
        titres = dict((cle, titre) for cle, _, titre in self.PAGES)
        self.titre_page_var.set(titres.get(nom, nom))
        self.page_courante = nom

    # ------------------------------------------------------------------ tendances
    def _construire_tendances(self):
        page = tk.Frame(self.host, bg=BG)
        self.pages["tendances"] = page

        # Ligne de filtres : groupes + tri + compteur (comme une bibliothèque VOD)
        filtres = tk.Frame(page, bg=BG)
        filtres.pack(fill="x", pady=(0, 10))
        self.boutons_filtres = {}
        for groupe in ("Tout", "Films", "Série TV", "Animation", "Jeux PC"):
            b = tk.Label(filtres, text=groupe, bg=BG, fg=MUTED,
                         font=("Segoe UI Semibold", 10), cursor="hand2", padx=10, pady=4)
            b.pack(side="left")
            b.bind("<ButtonRelease-1>", lambda _e, g=groupe: self._filtrer_groupe(g))
            self.boutons_filtres[groupe] = b
        self.tri_var = tk.StringVar(value="Par seeders")
        tri = tk.Label(filtres, textvariable=self.tri_var, bg=BG, fg=ACCENT,
                       font=("Segoe UI Semibold", 10), cursor="hand2", padx=10, pady=4)
        tri.pack(side="left", padx=(14, 0))
        tri.bind("<ButtonRelease-1>", lambda _e: self._basculer_tri())
        self.compte_tend_var = tk.StringVar(value="")
        tk.Label(filtres, textvariable=self.compte_tend_var, bg=BG, fg=MUTED,
                 font=("Segoe UI", 9)).pack(side="right")

        # Grille de jaquettes, défilement vertical
        cadre = tk.Frame(page, bg=BG)
        cadre.pack(fill="both", expand=True)
        self.canvas_cartes = tk.Canvas(cadre, bg=BG, highlightthickness=0)
        barre_v = ttk.Scrollbar(cadre, orient="vertical", command=self.canvas_cartes.yview)
        self.canvas_cartes.configure(yscrollcommand=barre_v.set)
        self.canvas_cartes.pack(side="left", fill="both", expand=True)
        barre_v.pack(side="right", fill="y")
        self.zone_cartes = tk.Frame(self.canvas_cartes, bg=BG)
        self.canvas_cartes.create_window((0, 0), anchor="nw", window=self.zone_cartes)
        self.canvas_cartes.bind("<Configure>", self._reorganiser_cartes)
        self.zone_cartes.bind("<Configure>",
                              lambda _e: self.canvas_cartes.configure(
                                  scrollregion=self.canvas_cartes.bbox("all")))
        self.vide_dl_var = tk.StringVar(value="Chargement des tendances…")
        tk.Label(page, textvariable=self.vide_dl_var, bg=BG, fg=MUTED,
                 font=("Segoe UI", 9)).pack(anchor="w", pady=(4, 0))
        self.erreur_dl_var = tk.StringVar(value="")
        tk.Label(page, textvariable=self.erreur_dl_var, bg=BG, fg=DANGER,
                 font=("Segoe UI", 8), wraplength=620, justify="left").pack(fill="x", pady=(4, 0))

    def _filtrer_groupe(self, groupe: str):
        self._filtre_groupe = groupe
        for g, b in self.boutons_filtres.items():
            b.configure(fg=ACCENT if g == groupe else MUTED)
        self._afficher_cartes()

    def _basculer_tri(self):
        self._tri = "ajout" if self._tri == "seeders" else "seeders"
        self.tri_var.set("Par date d'ajout" if self._tri == "ajout" else "Par seeders")
        self._afficher_cartes()

    def _taille_affiche(self) -> tuple[int, int]:
        """Jaquettes agrandies : 13 % de la largeur de fenêtre minimum (180 px)."""
        largeur = max(180, int(self.largeur_fenetre * 0.13))
        return largeur, int(largeur * 1.5)

    def _reorganiser_cartes(self, _e=None):
        try:
            largeur = self.canvas_cartes.winfo_width()
        except tk.TclError:
            return
        if largeur < 50:
            return
        taille_carte = self._taille_affiche()[0] + 28
        cols = max(1, (largeur - 12) // taille_carte)
        for i, cle in enumerate(self._ordre_cartes):
            carte = self.cartes.get(cle)
            if carte is not None:
                carte["cadre"].grid(row=i // cols, column=i % cols, padx=6, pady=(6, 14))

    def _nouvelle_carte(self, hash_t: str, t: dict) -> dict:
        """Carte VOD : jaquette, titre et ancienneté/seeders directement sur le fond."""
        cadre = tk.Frame(self.zone_cartes, bg=BG)
        taille = self._taille_affiche()
        zone_img = tk.Frame(cadre, bg=CARTE, width=taille[0], height=taille[1])
        zone_img.pack(padx=8, pady=(8, 6))
        zone_img.pack_propagate(False)
        image = tk.Label(zone_img, bg=CARTE, fg=MUTED, text="affiche…",
                         font=("Segoe UI", 9))
        image.place(relx=0.5, rely=0.5, anchor="center")
        titre = tk.Label(cadre, text=t.get("titre", ""), bg=BG, fg=TEXT,
                         font=("Segoe UI Semibold", 10), wraplength=taille[0],
                         justify="left", anchor="nw")
        titre.pack(fill="x", padx=8)
        meta = tk.Label(cadre, text="", bg=BG, fg=MUTED, font=("Segoe UI", 9),
                        wraplength=taille[0], justify="left", anchor="nw")
        meta.pack(fill="x", padx=8, pady=(2, 0))
        return {"cadre": cadre, "image": image, "titre": titre, "meta": meta, "photo": None}

    def _labels_categories(self) -> dict:
        return {str(n): f"{d} · {s}" for d in self.arbre for s, nums in self.arbre[d].items()
                for n in nums}

    def poll_tendances(self):
        def travail():
            try:
                data = api_get(self.base, "/tendances?limite=96", timeout=90)
            except Exception as exc:
                data = {"ok": False, "error": erreurs.court(exc)}
            self.root.after(0, lambda: self._afficher_tendances(data))
        threading.Thread(target=travail, daemon=True).start()
        self.root.after(60000, self.poll_tendances)  # les tendances changent peu : 1 min

    def _afficher_tendances(self, data):
        if not data.get("ok"):
            self.erreur_dl_var.set(f"C411 injoignable : {data.get('error', data.get('message', 'erreur'))}")
            self.compte_tend_var.set("")
            return
        self.erreur_dl_var.set("")
        self._tendance_data = data.get("tendances") or []
        self._afficher_cartes()

    def _afficher_cartes(self):
        """Applique le filtre de groupe et le tri, puis reconstruit la grille."""
        donnees = [t for t in self._tendance_data
                   if self._filtre_groupe == "Tout" or t.get("groupe") == self._filtre_groupe]
        if self._tri == "ajout":
            donnees.sort(key=lambda t: float(t.get("ajoute") or 0), reverse=True)
        else:
            donnees.sort(key=lambda t: int(t.get("seeders") or 0), reverse=True)
        self.compte_tend_var.set(f"{len(donnees)} titres · 48 h (jeux PC : 30 jours)")
        self.vide_dl_var.set("" if donnees else "Aucun titre dans ce groupe.")

        vus = set()
        for i, t in enumerate(donnees):
            hash_t = str(t.get("id") or "")
            cle = hash_t or f"local-{i}"
            vus.add(cle)
            if cle not in self.cartes:
                self.cartes[cle] = self._nouvelle_carte(hash_t, t)
                self._ordre_cartes.append(cle)
            carte = self.cartes[cle]
            meta = f"{age_texte(t.get('ajoute'))} · ▲ {t.get('seeders', 0)} seeders"
            carte["titre"].configure(text=t.get("titre", ""))
            carte["meta"].configure(text=meta)
            if hash_t:
                photo = self.vignettes.get(hash_t)
                if photo is not None:
                    carte["photo"] = photo
                    carte["image"].configure(image=photo)
                self._charger_vignette(hash_t, cle)
        for cle in list(self.cartes):
            if cle not in vus:
                self.cartes[cle]["cadre"].destroy()
                del self.cartes[cle]
                self._ordre_cartes = [c for c in self._ordre_cartes if c != cle]
        # L'ordre d'affichage suit le filtre/tri : on réordonne la liste
        self._ordre_cartes = [str(t.get("id") or f"local-{i}") for i, t in enumerate(donnees)]
        self._reorganiser_cartes()

    def _charger_vignette(self, hash_t: str, cle: str):
        """Jaquette : téléchargée hors thread, posée via root.after."""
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
            image.thumbnail(self._taille_affiche())
            photo = ImageTk.PhotoImage(image)
        except Exception:
            self.vignettes_echecs.add(hash_t)
            return
        self.vignettes[hash_t] = photo
        carte = self.cartes.get(cle)
        if carte is not None:
            carte["photo"] = photo
            carte["image"].configure(image=photo)

    # ------------------------------------------------------------------ recherche
    def _construire_recherche(self):
        contenu = tk.Frame(self.host, bg=BG)
        self.pages["recherche"] = contenu
        tk.Label(contenu, text="Cherche un titre sur C411, limite-le à une catégorie, puis télécharge-le "
                               "ou transforme-le en surveillance. Clique une ligne pour la fiche.",
                 bg=BG, fg=MUTED, font=("Segoe UI", 9), wraplength=900,
                 justify="left").pack(anchor="w", pady=(0, 10))

        ligne = tk.Frame(contenu, bg=BG)
        ligne.pack(fill="x")
        self.combo_dom_recherche = ttk.Combobox(ligne, state="readonly", width=17)
        self.combo_dom_recherche.pack(side="left", padx=(0, 4))
        self.combo_sous_recherche = ttk.Combobox(ligne, state="readonly", width=17)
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

        cadre = tk.Frame(contenu, bg=BG)
        cadre.pack(fill="both", expand=True, pady=(10, 0))
        colonnes = ("titre", "taille", "seeders", "freeleech", "statut")
        self.resultats = ttk.Treeview(cadre, columns=colonnes, show="headings", height=12)
        largeurs = {"titre": 320, "taille": 70, "seeders": 60, "freeleech": 60, "statut": 90}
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

        boutons = tk.Frame(contenu, bg=BG)
        boutons.pack(anchor="w", pady=10)
        Bouton(boutons, "⬇ Télécharger la sélection", self.telecharger_selection,
               variant="teal", width=190).pack(side="left")
        Bouton(boutons, "＋ Surveiller ce titre", self.surveiller_selection,
               width=160).pack(side="left", padx=(8, 0))

        self.message_recherche = tk.StringVar(value="")
        tk.Label(contenu, textvariable=self.message_recherche, bg=BG, fg=MUTED,
                 font=("Segoe UI", 9), wraplength=900, justify="left").pack(fill="x")

        bloc = tk.Frame(contenu, bg=BG)
        bloc.pack(fill="x", pady=(10, 0))
        self.affiche_label = tk.Label(bloc, bg=BG, anchor="nw")
        self.affiche_label.pack(side="left", padx=(0, 12))
        self.details_text = tk.Label(bloc, bg=BG, fg=TEXT, font=("Segoe UI", 9),
                                     wraplength=620, justify="left", anchor="nw")
        self.details_text.pack(side="left", fill="both", expand=True)
        self._details_photo = None
        self._details_rid = ""
        self.resultats.bind("<<TreeviewSelect>>", lambda _e: self.afficher_details())

    def _remplir_categories_recherche(self):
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
        self.message_recherche.set(f"{len(resultats)} résultat(s) — sélectionne une ligne pour la fiche.")
        for r in resultats:
            statut = "déjà présent" if r.get("present") else ""
            self.resultats.insert("", "end", iid=str(r.get("id")),
                                  values=(r.get("titre", ""), format_taille(r.get("taille")),
                                          r.get("seeders", 0), "oui" if r.get("freeleech") else "—", statut))
        self._precharger_fiches([str(r.get("id")) for r in resultats[:8]
                                 if re.fullmatch(r"[0-9a-fA-F]{40}", str(r.get("id") or ""))])

    def _precharger_fiches(self, ids: list):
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
        self._montrer_page("surveillances")
        self.champ_nom.focus_set()
        self.message_recherche.set("Titre mis dans les surveillances : choisis la catégorie puis « ＋ Ajouter ».")

    def afficher_details(self):
        selection = self.resultats.selection()
        if not selection:
            return
        rid = selection[0]
        self.affiche_label.config(image="")
        self._details_photo = None
        if rid in self._fiche_cache:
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
            return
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
                pass
        self.details_text.config(text=data.get("synopsis") or "Pas de synopsis pour ce torrent.")

    # --------------------------------------------------------------- surveillances
    def _construire_surveillances(self):
        contenu = tk.Frame(self.host, bg=BG)
        self.pages["surveillances"] = contenu
        tk.Label(contenu, text="Les titres que tu attends : à chaque passage, le moteur les cherche sur C411, "
                               "télécharge la meilleure release et la range dans la catégorie qBittorrent de ton choix. "
                               "Rien d'autre n'est téléchargé.",
                 bg=BG, fg=MUTED, font=("Segoe UI", 9), wraplength=900,
                 justify="left").pack(anchor="w", pady=(0, 10))

        formulaire = tk.Frame(contenu, bg=BG)
        formulaire.pack(fill="x")
        self.champ_nom = tk.Entry(formulaire, font=("Segoe UI", 10), relief="flat", bg=CARTE,
                                  fg=TEXT, insertbackground=TEXT,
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

        boutons = tk.Frame(contenu, bg=BG)
        boutons.pack(anchor="w", pady=10)
        self.bouton_principal = Bouton(boutons, "＋ Ajouter", self.enregistrer, variant="teal")
        self.bouton_principal.pack(side="left")
        Bouton(boutons, "Annuler", self.annuler_edition).pack(side="left", padx=(8, 0))
        Bouton(boutons, "Actualiser", self.actualiser_surveillances).pack(side="left", padx=(8, 0))
        Bouton(boutons, "Démarrer / relancer", self._demarrer_service).pack(side="left", padx=(8, 0))

        self.compte_var = tk.StringVar(value="0 / 15")
        tk.Label(contenu, textvariable=self.compte_var, bg=BG, fg=MUTED,
                 font=("Segoe UI", 9)).pack(anchor="w")
        self.statut_var = tk.StringVar(value="")
        tk.Label(contenu, textvariable=self.statut_var, bg=BG, fg=MUTED,
                 font=("Segoe UI", 9), wraplength=900, justify="left").pack(anchor="w", pady=(2, 6))
        self.zone_liste = tk.Frame(contenu, bg=BG)
        self.zone_liste.pack(fill="both", expand=True, pady=(4, 0))

    def _afficher_arbre(self):
        domaines = [""] + list(self.arbre)
        self.combo_domaine.configure(values=domaines)
        domaine = self.combo_domaine.get()
        if domaine and domaine in self.arbre:
            self.combo_sous.configure(values=[""] + list(self.arbre[domaine]))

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
        self.zone_liste = tk.Frame(self.zone_liste.master, bg=BG)
        self.zone_liste.pack(fill="both", expand=True, pady=(4, 0))
        if erreur:
            self.statut_var.set(f"Service injoignable ({erreur}) — clique « Démarrer / relancer ».")
            self.surveillances = []
        else:
            self.statut_var.set(f"Connecté à {self.base}")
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
                     bg=BG, fg=MUTED, font=("Segoe UI", 9)).pack(anchor="w", pady=6)
            return
        for i, s in enumerate(self.surveillances):
            ligne = tk.Frame(self.zone_liste, bg=BG)
            ligne.pack(fill="x", pady=3)
            tk.Label(ligne, text=s.get("nom", ""), bg=BG, fg=TEXT,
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

    # --------------------------------------------------------------------- journal
    def ouvrir_journal(self):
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
            self.etat_var.set("○ Service non lancé")
            self.etat_label.configure(fg=MUTED)
            return
        etat = ETIQUETTES_ETAT.get(s.get("state"), s.get("state") or "—")
        self.etat_var.set(f"● {etat}")
        if s.get("state") == "actif":
            self.etat_label.configure(fg=TEAL)
        elif s.get("state") in ("erreur", "panne"):
            self.etat_label.configure(fg=DANGER)
        else:
            self.etat_label.configure(fg=MUTED)

    def _demarrer_service(self):
        self.statut_var.set(demarrer_service())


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
