# -*- coding: utf-8 -*-
"""Fenêtre locale de surveillance C411 — coque inspirée des services VOD.

Barre latérale d'icônes (Tendances, Nouveautés, Recherche, Surveillance, Journal),
barre de titre avec l'état du moteur, page Tendances avec ligne de filtres
(groupes, tri) et grille de grandes jaquettes : titre et ancienneté dessous.
Le journal s'ouvre dans sa propre fenêtre.
"""

import json
import os
import queue as _queue
import re
import sys
import threading
import time
import tkinter as tk

import geometrie_volets
import c411_control

# Police UI choisie au lancement (Candara si disponible).
POLICE = "Segoe UI"


def _choisir_polices(root: tk.Tk):
    """Police sans serif plus ronde et moderne si elle est installée
    (Candara, Corbel, Trebuchet MS…), Segoe UI en secours."""
    global POLICE
    try:
        familles = set(root.tk.call("font", "families"))
    except tk.TclError:
        return
    for candidate in ("Candara", "Corbel", "Trebuchet MS", "Segoe UI Variable Text", "Segoe UI"):
        if candidate in familles:
            POLICE = candidate
            return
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


def _dimension_ecran(fen, largeur, hauteur):
    """Borne une geometry a l'ecran, notamment sur les ecrans verticaux."""
    disponible_largeur = max(320, fen.winfo_screenwidth() - 40)
    disponible_hauteur = max(240, fen.winfo_screenheight() - 40)
    largeur = max(320, min(int(largeur), disponible_largeur))
    hauteur = max(240, min(int(hauteur), disponible_hauteur))
    x = max(0, (fen.winfo_screenwidth() - largeur) // 2)
    y = max(0, (fen.winfo_screenheight() - hauteur) // 2)
    return largeur, hauteur, x, y


def _preparer_fenetre(fen, cle, largeur, hauteur, minsize=(420, 300), sur_fermer=None):
    """Restaure la geometry d'un volet et la sauvegarde a sa fermeture."""
    largeur, hauteur, x, y = _dimension_ecran(fen, largeur, hauteur)
    fen.minsize(min(minsize[0], largeur), min(minsize[1], hauteur))
    if not geometrie_volets.restaurer(fen, cle):
        fen.geometry(f"{largeur}x{hauteur}+{x}+{y}")

    def fermer():
        geometrie_volets.sauvegarder(fen, cle)
        if sur_fermer is not None:
            sur_fermer()
        fen.destroy()

    fen.protocol("WM_DELETE_WINDOW", fermer)


def _repartir_lignes(largeurs, largeur):
    """Repartit des largeurs sur des lignes sans depasser ``largeur``."""
    lignes = []
    ligne = []
    utilise = 0
    for index, largeur_element in enumerate(largeurs):
        largeur_element = max(1, int(largeur_element))
        if ligne and utilise + largeur_element > max(1, int(largeur)):
            lignes.append(ligne)
            ligne = []
            utilise = 0
        ligne.append(index)
        utilise += largeur_element
    if ligne:
        lignes.append(ligne)
    return lignes


class LigneFlexible(tk.Frame):
    """Une barre dont les elements passent sur la ligne suivante si necesaire."""

    def __init__(self, parent, bg=BG, **kwargs):
        super().__init__(parent, bg=bg, **kwargs)
        self._elements = []
        self._largeur_reflow = 0
        self._wraps_adaptes = set()
        self._en_reflow = False
        # Les enfants sont places en absolu : leur demande de taille ne doit
        # pas imposer une largeur minimale a cette barre.
        self.pack_propagate(False)
        self.bind("<Configure>", self._reflow)

    def ajouter(self, widget, padx=0, pady=0, expand=False, side="left"):
        self._elements.append((widget, padx, pady, expand, side))
        self._largeur_reflow = 0
        self._reflow()
        return widget

    @staticmethod
    def _marges(valeur):
        if isinstance(valeur, (tuple, list)):
            gauche = int(valeur[0] or 0) if valeur else 0
            droite = int(valeur[1] or 0) if len(valeur) > 1 else gauche
            return gauche, droite
        marge = int(valeur or 0)
        return marge, marge

    def _reflow(self, _event=None):
        if self._en_reflow or not self._elements:
            return
        largeur_actuelle = self.winfo_width()
        # Avant le premier passage Tk, utiliser une largeur de travail ; le
        # <Configure> suivant refliera avec la largeur reelle du parent.
        largeur = largeur_actuelle if largeur_actuelle >= 40 else 320
        self._en_reflow = True
        try:
            infos = []
            for widget, padx, pady, expand, side in self._elements:
                gauche, droite = self._marges(padx)
                haut, bas = self._marges(pady)
                disponible = max(40, largeur - gauche - droite)
                try:
                    exigee = widget.winfo_reqwidth()
                    if isinstance(widget, tk.Label):
                        if exigee > disponible:
                            widget.configure(wraplength=disponible)
                            self._wraps_adaptes.add(widget)
                            exigee = widget.winfo_reqwidth()
                        elif widget in self._wraps_adaptes:
                            widget.configure(wraplength=0)
                            self._wraps_adaptes.discard(widget)
                            exigee = widget.winfo_reqwidth()
                            if exigee > disponible:
                                widget.configure(wraplength=disponible)
                                self._wraps_adaptes.add(widget)
                                exigee = widget.winfo_reqwidth()
                    hauteur = widget.winfo_reqheight()
                except Exception:
                    exigee, hauteur = 80, 30
                infos.append({"widget": widget, "largeur": max(40, exigee),
                              "hauteur": max(1, hauteur), "gauche": gauche,
                              "droite": droite, "haut": haut, "bas": bas,
                              "expand": expand, "side": side})
            lignes = _repartir_lignes([i["largeur"] + i["gauche"] + i["droite"] for i in infos], largeur)
            y = 0
            largeur_demandee = 1
            for ligne in lignes:
                total = sum(i["largeur"] + i["gauche"] + i["droite"] for i in (infos[n] for n in ligne))
                supplement = max(0, largeur - total)
                extensibles = [n for n in ligne if infos[n]["expand"]]
                x = 0
                hauteur_ligne = 0
                for n in ligne:
                    info = infos[n]
                    largeur_element = info["largeur"]
                    if info["expand"] and extensibles:
                        largeur_element += supplement / len(extensibles)
                    # Ne jamais laisser un element depasser la barre, meme si
                    # sa demande initiale etait plus large que l'ecran.
                    maximum = max(40, largeur - info["gauche"] - info["droite"])
                    largeur_element = min(largeur_element, maximum)
                    widget = info["widget"]
                    widget.place(x=int(x + info["gauche"]), y=int(y + info["haut"]),
                                 width=max(1, int(largeur_element)), height=max(1, int(info["hauteur"])))
                    x += info["gauche"] + int(largeur_element) + info["droite"]
                    hauteur_ligne = max(hauteur_ligne, info["haut"] + info["hauteur"] + info["bas"])
                largeur_demandee = max(largeur_demandee, x)
                y += hauteur_ligne
            # Avec pack(fill="x"), la largeur reelle est imposée par le parent.
            # Avec pack(anchor="w"), on conserve la largeur des lignes.
            if largeur_actuelle < 40:
                self.configure(width=max(1, largeur_demandee), height=max(1, y))
            else:
                self.configure(width=largeur_actuelle, height=max(1, y))
            self._largeur_reflow = largeur_actuelle
        finally:
            self._en_reflow = False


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
                         fill=fg, font=(POLICE, 9, "bold"))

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
        self.glyphe = glyphe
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
    with c411_control.ouvre_local().open(base.rstrip("/") + chemin,
                                         timeout=timeout) as reponse:
        return json.loads(reponse.read().decode("utf-8"))


def api_post(base: str, chemin: str, jeton: str, donnees: dict, timeout: float = 15.0) -> dict:
    # Ne jamais envoyer le blob DPAPI : recharger le jeton déchiffré si nécessaire.
    if not jeton or str(jeton).startswith("dpapi:"):
        jeton = c411_control.lire_config()["token"]
    corps = json.dumps(donnees, ensure_ascii=False).encode("utf-8")
    requete = urllib.request.Request(base.rstrip("/") + chemin, data=corps, method="POST",
                                     headers={"Content-Type": "application/json",
                                              "X-Ziskbit-Token": jeton})
    with c411_control.ouvre_local().open(requete, timeout=timeout) as reponse:
        return json.loads(reponse.read().decode("utf-8"))


def demarrer_service() -> str:
    """Relance le moteur C411 sans tuer le serveur HTTP local."""
    try:
        return c411_control.redemarrer()
    except Exception as exc:
        return erreurs.court(exc)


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
        "Film": ["2030"], "Série TV": ["5000"], "Animation": ["2060"],
        "Animation Série": ["5070"], "Documentaire": ["2070"], "Série Documentaire": ["2000"],
        "Emission TV": ["5080"], "Concert": ["2090"], "Spectacle": ["2080"], "Sport": ["5060"],
        "Vidéo-clips": ["2050"], "Collection": ["2010"],
    },
    "Ebook": {
        "Ebooks": ["7020"], "BDs": ["7030"], "Comics": ["7030"],
        "Magazines": ["7010"], "Livres audio": ["3030"],
    },
    "Musique": {"Musique": ["3010"], "Podcast Radio": ["3050"], "Samples": ["3050"]},
    "Logiciel": {
        "Windows": ["4000"], "Linux": ["4030"], "Mac": ["4030"],
        "Smartphone": ["4060"], "Formation": ["4040"], "Autre": ["4050"],
    },
    "Jeu Vidéo": {
        "Windows": ["4050"], "Linux": ["4050"], "Mac": ["4050"],
        "PlayStation": ["1080"], "Xbox": ["1040"],
        "Wii": ["1030"], "NDS / 3DS": ["1030", "1090"], "Autre": ["1090"],
    },
    "Émulation": {"Émulateurs": ["4050"], "Roms": ["1090"]},
    "GPS": {"GPS": ["4050", "4060"], "Android": ["4060"], "Autre": ["4050"]},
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
             ("nouveautes", "✦", "Nouveautés"),
             ("recherche", "⌕", "Recherche"),
             ("surveillances", "☰", "Surveillance"))

    def __init__(self, root: tk.Tk):
        self.root = root
        _choisir_polices(root)
        root.title("Ziskbit · C411")
        _iconer(root, "ziskbit-c411.ico", "Ziskbit.C411")
        root.configure(bg=BG)

        self.largeur_ecran = root.winfo_screenwidth()
        self.hauteur_ecran = root.winfo_screenheight()
        prefs = lire_prefs()
        self.etendu = bool(prefs.get("etendu", self.largeur_ecran >= 2400))
        self.titres_par_ligne = int(prefs.get("titres_par_ligne", 8) or 8)
        if self.titres_par_ligne not in (8, 12, 16):
            self.titres_par_ligne = 8
        self.tendances_masquees = set(prefs.get("tendances_masquees", []) or [])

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
        self.vignettes_echecs: dict[str, float] = {}  # hash -> date du dernier échec
        self._fiche_cache: dict[str, tuple] = {}
        self.cartes_recherche: dict[str, dict] = {}
        self._ordre_resultats: list[str] = []
        self._rid_selection = ""
        self._file_vignettes = _queue.Queue()
        self._file_meta = _queue.Queue()
        self._images_pil: dict = {}
        self._images_brutes: dict = {}
        self._photos_taille: dict = {}
        self._survol_courant: dict = {}
        self._widgets_cartes: dict = {}  # widget -> (clé carte, page) pour le survol
        self._after_adapt: dict = {}  # debounce des adaptations au redimensionnement
        self._ui_queue = _queue.Queue()
        self._vignettes_workers_started = False
        self.cartes: dict[str, dict] = {}
        self._ordre_cartes: list[str] = []
        self.cartes_nouveautes: dict[str, dict] = {}
        self._ordre_nouveautes: list[str] = []
        self.journal_fenetre = None
        self._tendance_data: list = []
        self._nouveautes_data: list = []
        self._filtre_groupe = "Tout"
        self._filtre_groupe_nouveautes = "Tout"
        self._tri = "seeders"  # ou "ajout"
        self.profil_marge_var = tk.StringVar(value="⬇ …")
        self.profil_zen_var = tk.StringVar(value="Z …")
        self._textes_adaptatifs = []

        self._style()
        self._construire_coque()
        self._montrer_page("tendances")
        self.root.after(200, self._poll_ui_queue)
        self.actualiser_surveillances()
        self.poll_etat()
        self.poll_profil()
        self.poll_tendances()
        self.poll_journal()
        self.root.after(120, self._survol_polling)
        self.root.bind_all("<MouseWheel>", self._molette)
        self.root.bind_all("<Button-4>", self._molette)
        self.root.bind_all("<Button-5>", self._molette)

    def _poser_ui(self, callback):
        """Planifie un callback sur le thread principal via la file d'UI :
        sûr même sans boucle tkinter active (tests comprises)."""
        self._ui_queue.put(callback)

    def _poll_ui_queue(self):
        while True:
            try:
                callback = self._ui_queue.get_nowait()
            except _queue.Empty:
                break
            try:
                callback()
            except Exception:
                pass  # callback obsolete (fenêtre reconstruite) : on ignore
        self.root.after(200, self._poll_ui_queue)

    # ------------------------------------------------------------------- coque VOD
    def _style(self):
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TFrame", background=BG)
        style.configure("TLabel", background=BG, foreground=TEXT, font=(POLICE, 10))
        style.configure("TCombobox", fieldbackground=CARTE, background=CARTE,
                        foreground=TEXT, arrowcolor=TEXT, bordercolor=LINE,
                        lightcolor=CARTE, darkcolor=CARTE)
        style.map("TCombobox", fieldbackground=[("readonly", CARTE)],
                  foreground=[("readonly", TEXT)])
        style.configure("Resultats.Treeview", background=BG, fieldbackground=BG,
                        foreground=TEXT, rowheight=26, font=(POLICE, 9), borderwidth=0)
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
        largeur, hauteur, x, y = _dimension_ecran(self.root, largeur, hauteur)
        self.largeur_fenetre, self.hauteur_fenetre = largeur, hauteur
        self.root.minsize(min(480, largeur), min(360, hauteur))
        self.root.geometry(f"{largeur}x{hauteur}+{x}+{y}")

    def _basculer_affichage(self):
        self.etendu = not self.etendu
        prefs = lire_prefs()
        prefs["etendu"] = self.etendu
        ecrire_prefs(prefs)
        self._appliquer_taille()
        self._positionner_cartes()
        self._positionner_cartes(nom="nouveautes")
        self._positionner_resultats()

    def _construire_coque(self):
        self._appliquer_taille()
        # Barre latérale d'icônes : elle s'ouvre au survol (libellés en fondu,
        # type Plex) et se referme quand la souris s'en éloigne.
        # L'espaceur garde le contenu à 64 px en permanence : le volet latéral
        # est posé AU-DESSUS (place), il ne pousse jamais les jaquettes.
        espaceur = tk.Frame(self.root, bg=BAR, width=64)
        espaceur.pack(side="left", fill="y")
        espaceur.pack_propagate(False)
        latte = tk.Frame(self.root, bg=BAR, width=64, highlightthickness=0)
        self.latte = latte
        self._latte_etendu = False
        self._latte_largeur = 64
        self._latte_anim = False
        self._icones_texte = []
        self.icônes = {}
        for nom, glyphe, titre in self.PAGES:
            icône = IcôneLatérale(latte, glyphe, lambda n=nom: self._montrer_page(n), titre)
            icône.pack(pady=10)
            self.icônes[nom] = icône
            self._icones_texte.append(icône)
        icône = IcôneLatérale(latte, "≡", self.ouvrir_journal, "Journal")
        icône.pack(pady=10)
        self._icones_texte.append(icône)
        icône = IcôneLatérale(latte, "↗", lambda: webbrowser.open(self.base + "/"),
                              "Tableau de bord web")
        icône.pack(pady=10)
        self._icones_texte.append(icône)
        Bouton(latte, "↻", self._demarrer_service, width=44, height=30).pack(pady=10)

        # Contenu : barre de titre puis pages
        droite = tk.Frame(self.root, bg=BG)
        droite.pack(side="left", fill="both", expand=True)
        self.contenu = droite
        latte.place(x=0, y=0, relheight=1.0, width=64)
        latte.lift()
        barre = LigneFlexible(droite, bg=BG)
        barre.pack(fill="x", padx=24, pady=(16, 8))
        self.titre_page_var = tk.StringVar(value="Tendances")
        barre.ajouter(tk.Label(barre, textvariable=self.titre_page_var, bg=BG, fg=TEXT,
                               font=(POLICE, 17, "bold")), padx=(0, 12))
        # Compteurs C411 : icônes inspirées du site, valeurs en Go et en Zen.
        self.profil_zone = tk.Frame(barre, bg=BG)
        self.profil_marge_label = tk.Label(
            self.profil_zone, textvariable=self.profil_marge_var, bg=BG, fg=TEAL,
            font=(POLICE, 9, "bold"), cursor="hand2")
        self.profil_marge_label.pack(side="left", padx=(0, 10))
        self.profil_zen_label = tk.Label(
            self.profil_zone, textvariable=self.profil_zen_var, bg=BG, fg="#e5b94f",
            font=(POLICE, 9, "bold"), cursor="hand2")
        self.profil_zen_label.pack(side="left")
        for label in (self.profil_marge_label, self.profil_zen_label):
            label.bind("<ButtonRelease-1>", lambda _e: self.actualiser_profil(True))
        barre.ajouter(self.profil_zone, padx=(0, 12))
        self.etat_var = tk.StringVar(value="Connexion…")
        self.etat_label = tk.Label(barre, textvariable=self.etat_var, bg=BG, fg=MUTED,
                                   font=(POLICE, 10, "bold"))
        barre.ajouter(self.etat_label, padx=(0, 12), side="right")
        barre.ajouter(Bouton(barre, "Mode compact" if self.etendu else "Mode étendu",
                             self._basculer_affichage, width=116), side="right")

        self.host = tk.Frame(droite, bg=BG)
        self.host.pack(fill="both", expand=True, padx=24, pady=(0, 16))
        self.pages = {}
        self._construire_tendances()
        self._construire_nouveautes()
        self._construire_recherche()
        self._construire_surveillances()
        self.host.bind("<Configure>", self._adapter_textes)
        self._adapter_textes()

    def _adapter_textes(self, _event=None):
        """Adapte les wraplength aux largeurs reelles du contenu."""
        try:
            largeur = self.host.winfo_width()
        except tk.TclError:
            return
        if largeur < 80:
            return
        for label in list(self._textes_adaptatifs):
            try:
                if not label.winfo_exists():
                    continue
                disponible = largeur - 48
                if label is getattr(self, "details_text", None) and self.bloc_fiche.winfo_ismapped():
                    disponible = self.bloc_fiche.winfo_width() - 170
                label.configure(wraplength=max(120, int(disponible)))
            except (tk.TclError, AttributeError):
                continue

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
        if nom == "nouveautes":
            self._recharger_nouveautes()

    def _animer_latte(self, etendre: bool):
        """Volet latéral superposé : seule la largeur glisse (le contenu ne
        bouge pas). Libellés posés une fois, rétraction rapide à la sortie."""
        if self._latte_anim:
            return
        self._latte_anim = True
        self.latte.lift()
        depart = self._latte_largeur
        cible = 220 if etendre else 64
        etapes = 8 if etendre else 4
        if etendre:
            self._texte_latte(True)
        def pas(i):
            if i > etapes:
                self._latte_anim = False
                self._latte_etendu = etendre
                self._latte_largeur = cible
                self.latte.place_configure(width=cible)
                if not etendre:
                    self._texte_latte(False)
                return
            f = i / etapes
            self._latte_largeur = int(depart + (cible - depart) * f)
            self.latte.place_configure(width=self._latte_largeur)
            self.root.after(20 if etendre else 15, lambda i=i: pas(i + 1))
        pas(1)

    def _texte_latte(self, libelles: bool):
        for icône in self._icones_texte:
            if libelles:
                icône.pack_configure(anchor="w", padx=14)
                # width=3 d'origine tronquait les libellés : on le libère.
                icône.configure(text=f"{icône.glyphe}  {icône.infobulle}", anchor="w",
                                width=24, font=("Segoe UI Symbol", 12), fg=TEXT)
            else:
                icône.pack_configure(anchor="center", padx=0)
                icône.configure(text=icône.glyphe, anchor="center", width=3,
                                font=("Segoe UI Symbol", 16),
                                fg=ACCENT if icône.actif else MUTED)

    # ------------------------------------------------------------------ tendances
    def _construire_tendances(self):
        page = tk.Frame(self.host, bg=BG)
        self.pages["tendances"] = page

        # Ligne de filtres : groupes + tri + compteur (comme une bibliothèque VOD)
        filtres = LigneFlexible(page, bg=BG)
        filtres.pack(fill="x", pady=(0, 10))
        self.boutons_filtres = {}
        for groupe in ("Tout", "Films", "Série TV", "Animation", "Jeux PC"):
            b = tk.Label(filtres, text=groupe, bg=BG, fg=MUTED,
                         font=(POLICE, 10, "bold"), cursor="hand2", padx=10, pady=4)
            filtres.ajouter(b)
            b.bind("<ButtonRelease-1>", lambda _e, g=groupe: self._filtrer_groupe(g))
            self.boutons_filtres[groupe] = b
        self.tri_var = tk.StringVar(value="Par seeders")
        tri = tk.Label(filtres, textvariable=self.tri_var, bg=BG, fg=ACCENT,
                       font=(POLICE, 10, "bold"), cursor="hand2", padx=10, pady=4)
        filtres.ajouter(tri, padx=(14, 0))
        tri.bind("<ButtonRelease-1>", lambda _e: self._basculer_tri())
        filtres.ajouter(tk.Label(filtres, text="Par ligne", bg=BG, fg=MUTED,
                                 font=(POLICE, 9)), padx=(14, 4))
        self.combo_ligne = ttk.Combobox(filtres, state="readonly", width=4,
                                       values=["8", "12", "16"])
        self.combo_ligne.set(str(self.titres_par_ligne))
        filtres.ajouter(self.combo_ligne)
        self.combo_ligne.bind("<<ComboboxSelected>>", self._changer_titres_par_ligne)
        self.bouton_masques = tk.Label(filtres, text="Masqués (0)", bg=BG, fg=MUTED,
                                       font=(POLICE, 9), cursor="hand2")
        filtres.ajouter(self.bouton_masques, padx=(14, 0))
        self.bouton_masques.bind("<ButtonRelease-1>", lambda _e: self._afficher_masques())
        self.compte_tend_var = tk.StringVar(value="")
        filtres.ajouter(tk.Label(filtres, textvariable=self.compte_tend_var, bg=BG, fg=MUTED,
                                 font=(POLICE, 9)), side="right")

        # Grille de jaquettes, défilement vertical
        cadre = tk.Frame(page, bg=BG)
        cadre.pack(fill="both", expand=True)
        self.canvas_cartes = tk.Canvas(cadre, bg=BG, highlightthickness=0)
        barre_v = ttk.Scrollbar(cadre, orient="vertical", command=self._deplacer_cartes)
        self.canvas_cartes.configure(yscrollcommand=barre_v.set)
        self.canvas_cartes.pack(side="left", fill="both", expand=True)
        barre_v.pack(side="right", fill="y")
        self.canvas_cartes.bind("<Configure>",
                                lambda _e: self._planifier_adaptation("tendances", self._adapter_grille_tendances))
        # La molette est gérée globalement (bind_all) : un canvas Tkinter ne
        # défile pas nativement et les events ne traversent pas les jaquettes.
        # Le survol est géré par _survol_polling (poll du curseur) : les events
        # <Motion> du canvas ne remontent pas à travers les widgets embarqués.
        self.vide_dl_var = tk.StringVar(value="Chargement des tendances…")
        tk.Label(page, textvariable=self.vide_dl_var, bg=BG, fg=MUTED,
                 font=(POLICE, 9)).pack(anchor="w", pady=(4, 0))
        self.erreur_dl_var = tk.StringVar(value="")
        self.erreur_dl_label = tk.Label(page, textvariable=self.erreur_dl_var, bg=BG, fg=DANGER,
                                        font=(POLICE, 8), wraplength=620, justify="left")
        self.erreur_dl_label.pack(fill="x", pady=(4, 0))
        self._textes_adaptatifs.append(self.erreur_dl_label)
        self.action_dl_var = tk.StringVar(value="")
        tk.Label(page, textvariable=self.action_dl_var, bg=BG, fg=TEXT,
                 font=(POLICE, 9)).pack(anchor="w", pady=(2, 0))

    def _construire_nouveautes(self):
        page = tk.Frame(self.host, bg=BG)
        self.pages["nouveautes"] = page

        filtres = LigneFlexible(page, bg=BG)
        filtres.pack(fill="x", pady=(0, 10))
        self.boutons_filtres_nouveautes = {}
        for groupe in ("Tout", "Films", "Série TV", "Animation", "Jeux PC"):
            b = tk.Label(filtres, text=groupe, bg=BG, fg=MUTED,
                         font=(POLICE, 10, "bold"), cursor="hand2", padx=10, pady=4)
            filtres.ajouter(b)
            b.bind("<ButtonRelease-1>", lambda _e, g=groupe: self._filtrer_groupe_nouveautes(g))
            self.boutons_filtres_nouveautes[groupe] = b
        filtres.ajouter(tk.Label(filtres, text="100 plus récentes · date décroissante", bg=BG,
                                 fg=ACCENT, font=(POLICE, 9, "bold")), padx=(14, 0))
        self.compte_nouveautes_var = tk.StringVar(value="")
        filtres.ajouter(tk.Label(filtres, textvariable=self.compte_nouveautes_var, bg=BG, fg=MUTED,
                                 font=(POLICE, 9)), side="right")

        cadre = tk.Frame(page, bg=BG)
        cadre.pack(fill="both", expand=True)
        self.canvas_nouveautes = tk.Canvas(cadre, bg=BG, highlightthickness=0)
        barre_v = ttk.Scrollbar(cadre, orient="vertical", command=self._deplacer_nouveautes)
        self.canvas_nouveautes.configure(yscrollcommand=barre_v.set)
        self.canvas_nouveautes.pack(side="left", fill="both", expand=True)
        barre_v.pack(side="right", fill="y")
        self.canvas_nouveautes.bind(
            "<Configure>",
            lambda _e: self._planifier_adaptation("nouveautes", self._adapter_grille_nouveautes))
        self.vide_nouveautes_var = tk.StringVar(value="Chargement des nouveautés…")
        tk.Label(page, textvariable=self.vide_nouveautes_var, bg=BG, fg=MUTED,
                 font=(POLICE, 9)).pack(anchor="w", pady=(4, 0))
        self.erreur_nouveautes_var = tk.StringVar(value="")
        self.erreur_nouveautes_label = tk.Label(page, textvariable=self.erreur_nouveautes_var, bg=BG, fg=DANGER,
                                                font=(POLICE, 8), wraplength=620, justify="left")
        self.erreur_nouveautes_label.pack(fill="x", pady=(4, 0))
        self._textes_adaptatifs.append(self.erreur_nouveautes_label)
        self.action_nouveautes_var = tk.StringVar(value="")
        tk.Label(page, textvariable=self.action_nouveautes_var, bg=BG, fg=TEXT,
                 font=(POLICE, 9)).pack(anchor="w", pady=(2, 0))

    def _filtrer_groupe_nouveautes(self, groupe: str):
        self._filtre_groupe_nouveautes = groupe
        for g, b in self.boutons_filtres_nouveautes.items():
            b.configure(fg=ACCENT if g == groupe else MUTED)
        self._afficher_cartes(nom="nouveautes")

    def _filtrer_groupe(self, groupe: str):
        self._filtre_groupe = groupe
        for g, b in self.boutons_filtres.items():
            b.configure(fg=ACCENT if g == groupe else MUTED)
        self._afficher_cartes()

    def _basculer_tri(self):
        self._tri = "ajout" if self._tri == "seeders" else "seeders"
        self.tri_var.set("Par date d'ajout" if self._tri == "ajout" else "Par seeders")
        self._afficher_cartes()

    def _calcul_grille(self, canvas, minimum: int):
        """Calcule (taille, colonnes, pas_x) pour afficher **2 lignes
        entièrement visibles**, titres inclus, avec un peu de marge.

        La hauteur disponible pilote la taille : w ≤ (H - 240) / 3 car une
        ligne fait 1,5·w + 96 px. Le nombre de colonnes suit l'option
        d'affichage (8, 12 ou 16 titres par ligne), avec 12 px d'espacement."""
        try:
            largeur = canvas.winfo_width()
            hauteur = canvas.winfo_height()
        except tk.TclError:
            largeur = hauteur = 0
        if largeur < 50 or hauteur < 50:
            largeur = max(minimum * 3, int(self.largeur_fenetre * 0.6))
            hauteur = max(minimum * 4, int(self.hauteur_fenetre * 0.6))
        w_hauteur = (hauteur - 240) // 3  # garde ~40 px de marge verticale
        # Nombre de titres par ligne choisi dans l'option d'affichage
        # (8, 12 ou 16) ; réduit jusqu'a une colonne si la largeur est juste.
        cols = int(getattr(self, "titres_par_ligne", 8) or 8)
        if cols not in (8, 12, 16):
            cols = 8
        while cols > 1 and (largeur + 12) // cols - 28 < 80:
            cols -= 1
        # Une carte fait w + 16 px et la colonne w + 28 px. Le maximum
        # suivant garantit cols * pas_x - 12 <= largeur, meme a 560 px.
        w_largeur = max(1, (largeur + 12) // cols - 28)
        if w_hauteur < 120:
            # Pas assez de hauteur pour deux lignes lisibles : on conserve
            # la taille demandee tant qu'elle tient dans la largeur.
            w = min(max(minimum, 80), w_largeur)
        else:
            # La hauteur réduit la taille des jaquettes, pas le nombre de
            # colonnes ; la grille est centrée s'il reste de la place.
            w = min(w_hauteur, w_largeur)
        w = max(1, min(w, w_largeur))
        pas_x = w + 28  # 16 px de carte + 12 px d'espacement
        return (w, int(w * 1.5)), cols, pas_x

    def _canvas_grille(self, nom: str):
        return self.canvas_nouveautes if nom == "nouveautes" else self.canvas_cartes

    def _collection_grille(self, nom: str) -> dict:
        return self.cartes_nouveautes if nom == "nouveautes" else self.cartes

    def _ordre_grille(self, nom: str) -> list:
        return self._ordre_nouveautes if nom == "nouveautes" else self._ordre_cartes

    def _taille_affiche(self, nom: str = "tendances") -> tuple[int, int]:
        return self._calcul_grille(self._canvas_grille(nom), 180)[0]

    def _image_cadre(self, src, taille):
        """Portraits : recadrage plein format. Visuels paysage (bannières
        Steam des jeux) : fond flouté + image entière centrée, pour ne ni
        déformer ni couper le titre/artwork."""
        from PIL import Image, ImageEnhance, ImageOps, ImageFilter
        w, h = taille
        if src.width > src.height * 1.2:
            fond = ImageOps.fit(src, (w, h), Image.LANCZOS).filter(
                ImageFilter.GaussianBlur(18))
            fond = ImageEnhance.Brightness(fond).enhance(0.75)
            im = ImageOps.contain(src, (w, h), Image.LANCZOS)
            fond.paste(im, ((w - im.width) // 2, (h - im.height) // 2))
            return fond
        return ImageOps.fit(src, (w, h), Image.LANCZOS)

    def _photo_jaquette(self, hash_t: str, taille):
        """Photo « plein format » : recadrée pour remplir tout le cadre
        portrait, même si la source est un bandeau panoramique."""
        if not taille:
            taille = self._taille_affiche()
        cle = (hash_t, tuple(taille))
        photo = self._photos_taille.get(cle)
        if photo is None:
            src = self._images_pil.get(hash_t)
            if src is None:
                return None
            from PIL import Image, ImageOps, ImageTk
            photo = ImageTk.PhotoImage(self._image_cadre(src, tuple(taille)))
            self._photos_taille[cle] = photo
        return photo

    def _mélanger(self, de: str, vers: str, alpha: float) -> str:
        """Interpolation de couleurs hexadécimales pour les fondus."""
        a = tuple(int(de[i:i + 2], 16) for i in (1, 3, 5))
        b = tuple(int(vers[i:i + 2], 16) for i in (1, 3, 5))
        return "#%02x%02x%02x" % tuple(round(x + (y - x) * alpha) for x, y in zip(a, b))

    def _tronquer(self, texte, largeur_px: int) -> str:
        max_car = max(20, (largeur_px // 6) * 2)
        texte = str(texte)
        return texte if len(texte) <= max_car else texte[:max_car - 1] + "…"

    def _attacher_survol(self, carte: dict, nom: str):
        for w in (carte["cadre"], carte["zone_img"], carte["image"], carte["titre"],
                  carte["meta"], carte["overlay"], carte["olabel"]):
            w.bind("<ButtonRelease-1>",
                   lambda _e, c=carte: self._clic_carte(c, nom))
            w.bind("<Double-Button-1>",
                   lambda _e, c=carte, n=nom: self._double_clic_carte(c, n))
            if nom in ("tendances", "nouveautes"):
                w.bind("<Button-3>",
                       lambda ev, c=carte, n=nom: self._menu_contexte_tendance(c, ev, n))

    def _clic_carte(self, carte: dict, nom: str):
        if nom == "recherche":
            self._selectionner_carte(carte["hash"])

    def _double_clic_carte(self, carte: dict, nom: str):
        """Double-clic : télécharge le titre dans qBittorrent."""
        hash_t = str(carte.get("hash") or "")
        if not hash_t:
            return
        if nom == "recherche":
            self._selectionner_carte(hash_t)
            self.telecharger_selection()
        else:
            self._telecharger_tendance(hash_t, nom)

    def _telecharger_tendance(self, hash_t: str, nom: str = "tendances"):
        action_var = self.action_nouveautes_var if nom == "nouveautes" else self.action_dl_var
        erreur_var = self.erreur_nouveautes_var if nom == "nouveautes" else self.erreur_dl_var
        action_var.set("Ajout à qBittorrent…")
        erreur_var.set("")
        def travail():
            try:
                data = api_post(self.base, "/action/ajout", self.jeton, {"id": hash_t}, timeout=120)
            except Exception as exc:
                data = {"ok": False, "message": erreurs.court(exc)}
            self._poser_ui(lambda: self._apres_ajout_tendances(data, nom))
        threading.Thread(target=travail, daemon=True).start()

    def _apres_ajout_tendances(self, data, nom: str = "tendances"):
        action_var = self.action_nouveautes_var if nom == "nouveautes" else self.action_dl_var
        erreur_var = self.erreur_nouveautes_var if nom == "nouveautes" else self.erreur_dl_var
        if data.get("ok"):
            action_var.set("Ajouté à qBittorrent.")
            erreur_var.set("")
        else:
            action_var.set("")
            erreur_var.set(data.get("message") or "Ajout refusé.")

    def _sauvegarder_masques(self):
        prefs = lire_prefs()
        prefs["tendances_masquees"] = sorted(self.tendances_masquees)
        ecrire_prefs(prefs)

    def _menu_contexte_tendance(self, carte: dict, event, nom: str = "tendances"):
        """Clic droit sur une grille : télécharger ou lire le synopsis."""
        hash_t = str(carte.get("hash") or "")
        if not hash_t:
            return
        menu = tk.Menu(self.root, tearoff=0)
        menu.add_command(label="Télécharger", command=lambda: self._telecharger_tendance(hash_t, nom))
        menu.add_command(label="Lire le synopsis", command=lambda: self._lire_synopsis_tendance(hash_t))
        if nom == "tendances":
            menu.add_separator()
            menu.add_command(label="Masquer", command=lambda: self._masquer_tendance(carte))
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _lire_synopsis_tendance(self, hash_t: str):
        fiche = self._fiche_cache.get(hash_t)
        if fiche and isinstance(fiche[0], dict) and fiche[0].get("ok"):
            self._fenetre_synopsis(hash_t, fiche[0])
            return
        def travail():
            try:
                data = api_get(self.base, "/recherche/details?id=" + urllib.parse.quote(hash_t),
                               timeout=60)
            except Exception as exc:
                data = {"ok": False, "message": erreurs.court(exc)}
            self._poser_ui(lambda: self._fenetre_synopsis(hash_t, data))
        threading.Thread(target=travail, daemon=True).start()

    def _fenetre_synopsis(self, hash_t: str, infos: dict):
        carte = (self.cartes.get(hash_t) or self.cartes_nouveautes.get(hash_t)
                 or self.cartes_recherche.get(hash_t))
        titre = carte["titre"].cget("text") if carte is not None else hash_t
        fen = tk.Toplevel(self.root)
        fen.title(f"Ziskbit · Synopsis — {titre}")
        fen.configure(bg=BG)
        _iconer(fen, "ziskbit-c411.ico", "Ziskbit.C411")

        # Une fiche lisible, pas une simple zone de texte : dimensions adaptatives,
        # titre et métadonnées aérés, corps du synopsis triplé (10 -> 30).
        ecran_largeur = self.root.winfo_screenwidth()
        ecran_hauteur = self.root.winfo_screenheight()
        largeur = max(320, min(1200, ecran_largeur - 80))
        hauteur = max(300, min(850, ecran_hauteur - 80))
        _preparer_fenetre(fen, "c411_synopsis", largeur, hauteur, minsize=(420, 300))

        cadre = tk.Frame(fen, bg=CARTE, padx=24, pady=20,
                         highlightthickness=1, highlightbackground=LINE)
        cadre.pack(fill="both", expand=True, padx=18, pady=18)
        entete = tk.Frame(cadre, bg=CARTE)
        entete.pack(fill="x", pady=(0, 16))
        tk.Label(entete, text="FICHE C411", bg=CARTE, fg=ACCENT,
                 font=(POLICE, 11, "bold")).pack(anchor="w")
        titre_label = tk.Label(entete, text=titre, bg=CARTE, fg=TEXT,
                               font=(POLICE, 18, "bold"), justify="left", anchor="w",
                               wraplength=max(120, largeur - 100))
        titre_label.pack(fill="x", anchor="w", pady=(4, 0))
        meta = " · ".join(p for p in (infos.get("resolution"), infos.get("format"),
                                      infos.get("extension")) if p)
        meta_label = None
        if meta:
            meta_label = tk.Label(entete, text=meta, bg=CARTE, fg=MUTED,
                                  font=(POLICE, 14), justify="left", anchor="w",
                                  wraplength=max(120, largeur - 100))
            meta_label.pack(fill="x", anchor="w", pady=(8, 0))

        corps = infos.get("synopsis") or infos.get("message") or "Pas de synopsis."
        texte = tk.Text(cadre, wrap="word", bg=CARTE, fg=TEXT,
                        font=(POLICE, 30), spacing1=10, spacing2=6, spacing3=10,
                        width=30, height=15, padx=8, pady=8, relief="flat", borderwidth=0,
                        insertbackground=TEXT, selectbackground=ACCENT,
                        selectforeground="#ffffff")
        barre = ttk.Scrollbar(cadre, orient="vertical", command=texte.yview)
        texte.configure(yscrollcommand=barre.set)
        texte.pack(side="left", fill="both", expand=True)
        barre.pack(side="right", fill="y")
        texte.insert("1.0", corps)
        texte.configure(state="disabled")

        def molette_synopsis(event):
            delta = getattr(event, "delta", 0)
            if delta:
                sens = -1 if delta > 0 else 1
            else:
                sens = -1 if getattr(event, "num", 5) == 4 else 1
            texte.yview_scroll(sens * 3, "units")
            return "break"  # ne pas faire défiler la grille C411 derrière
        for evenement in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            texte.bind(evenement, molette_synopsis)

        def adapter(_e=None):
            try:
                disponible = max(120, cadre.winfo_width() - 52)
            except tk.TclError:
                return
            titre_label.configure(wraplength=disponible)
            if meta_label is not None:
                meta_label.configure(wraplength=disponible)
        fen.bind("<Configure>", adapter)

    def _masquer_tendance(self, carte: dict):
        """Masque localement ; le remplacement arrive au prochain rafraîchissement."""
        hash_t = str(carte.get("hash") or "")
        if not hash_t:
            return
        self.tendances_masquees.add(hash_t)
        self._sauvegarder_masques()
        # Aucun rechargement des tendencies : cela économise les appels API.
        self._afficher_cartes(charger_visibles=False)

    def _afficher_masques(self):
        """Réaffiche les masqués localement, sans forcer une actualisation API."""
        if not self.tendances_masquees:
            return
        self.tendances_masquees.clear()
        self._sauvegarder_masques()
        self._afficher_cartes(charger_visibles=False)

    def _enregistrer_survol(self, cle: str, nom: str, carte: dict):
        """Associe tous les widgets de la carte à sa clé : permet de retrouver
        la carte sous le curseur avec winfo_containing."""
        carte["cle"], carte["nom"] = cle, nom
        carte["widgets"] = (carte["cadre"], carte["zone_img"], carte["image"],
                            carte["titre"], carte["meta"], carte["overlay"], carte["olabel"])
        for w in carte["widgets"]:
            self._widgets_cartes[str(w)] = (cle, nom)

    def _oublier_survol(self, carte: dict):
        for w in carte.get("widgets", ()):
            self._widgets_cartes.pop(str(w), None)

    def _carte_sous_curseur(self):
        """Renvoie (clé, page) de la carte sous le curseur, ou None. Fiable
        même avec des widgets embarqués dans un canvas."""
        try:
            x, y = self.root.winfo_pointerxy()
            rx, ry = self.root.winfo_rootx(), self.root.winfo_rooty()
            if not (rx <= x < rx + self.root.winfo_width()
                    and ry <= y < ry + self.root.winfo_height()):
                return None
            w = self.root.winfo_containing(x, y)
            while w is not None:
                info = self._widgets_cartes.get(str(w))
                if info is not None:
                    return info
                parent = w.winfo_parent()
                w = self.root.nametowidget(parent) if parent else None
        except tk.TclError:
            return None
        return None

    def _survol_polling(self):
        """Surveille le curseur toutes les 60 ms : les events Enter/Leave et
        <Motion> du canvas ne sont pas fiables à travers les widgets embarqués."""
        try:
            cible = self._carte_sous_curseur()
            for nom, collection in (("tendances", self.cartes),
                                    ("nouveautes", self.cartes_nouveautes),
                                    ("recherche", self.cartes_recherche)):
                courant = self._survol_courant.get(nom)
                if cible is not None and cible[1] == nom:
                    if cible[0] != courant:
                        if courant is not None and courant in collection:
                            self._survol(collection[courant], nom, False)
                        self._survol_courant[nom] = cible[0]
                        self._survol(collection[cible[0]], nom, True)
                elif courant is not None:
                    self._survol_courant[nom] = None
                    if courant in collection:
                        self._survol(collection[courant], nom, False)
            # Volet latéral : s'ouvre au survol de la barre d'icônes.
            try:
                x, y = self.root.winfo_pointerxy()
                lx, ly = self.latte.winfo_rootx(), self.latte.winfo_rooty()
                dans_latte = (lx <= x < lx + self.latte.winfo_width()
                              and ly <= y < ly + self.latte.winfo_height())
            except tk.TclError:
                dans_latte = False
            if dans_latte and not self._latte_etendu and not self._latte_anim:
                self._animer_latte(True)
            elif not dans_latte and self._latte_etendu and not self._latte_anim:
                self._animer_latte(False)
        except tk.TclError:
            return
        self.root.after(60, self._survol_polling)

    def _survol(self, carte: dict, nom: str, entrant: bool):
        if carte.get("anim"):
            return
        if not entrant:
            # Laisse un court répit : la souris passe peut-être d'un enfant à l'autre.
            self.root.after(40, lambda: self._verifier_sortie(carte))
            return
        self._animer_carte(carte, 1.006, 0.0)  # mouvement ÷ 8

    def _verifier_sortie(self, carte: dict):
        if carte.get("anim") or not carte["cadre"].winfo_exists():
            return
        cible = self._carte_sous_curseur()
        if cible is not None and cible == (carte.get("cle"), carte.get("nom")):
            return  # la souris est toujours sur la carte
        self._animer_carte(carte, 1.0, 0.0)

    def _animer_carte(self, carte: dict, zoom_cible: float, ov_cible: float):
        """Zoom de la carte et apparition/disparition de l'info en douceur."""
        carte["anim"] = True
        zoom_depart, ov_depart = carte.get("zoom", 1.0), carte.get("ov", 0.0)
        etapes = 8
        if zoom_cible > zoom_depart:
            carte["canvas"].tag_raise(carte["window"])
        def pas(i):
            try:
                if not carte["cadre"].winfo_exists():
                    carte["anim"] = False
                    return  # carte reconstruite pendant le redimensionnement
            except tk.TclError:
                carte["anim"] = False
                return
            if i > etapes:
                carte["anim"] = False
                carte["zoom"], carte["ov"] = zoom_cible, ov_cible
                if ov_cible == 0.0:
                    carte["overlay"].place_forget()
                    carte["canvas"].tag_lower(carte["window"])
                return
            f = i / etapes
            self._appliquer_carte(carte, zoom_depart + (zoom_cible - zoom_depart) * f,
                                  ov_depart + (ov_cible - ov_depart) * f)
            self.root.after(28, lambda i=i: pas(i + 1))  # ralenti ×0,7
        pas(1)

    def _appliquer_carte(self, carte: dict, zoom: float, ov: float):
        base = carte["taille"]
        w, h = max(1, int(base[0] * zoom)), max(1, int(base[1] * zoom))
        carte["zone_img"].configure(width=w, height=h)
        # La fenêtre canvas doit suivre : sans cela le zoom est rogné à l'affichage.
        carte["canvas"].itemconfigure(carte["window"], width=w + 16, height=h + 96)
        from PIL import Image, ImageOps, ImageTk
        src = carte.get("photo_source") or self._images_pil.get(carte.get("hash"))
        if src is not None:
            photo = ImageTk.PhotoImage(self._image_cadre(src, (w, h)))
            carte["image"].configure(image=photo)
            carte["photo"] = photo
        overlay = carte.get("overlay")
        if overlay is not None:
            fond = self._mélanger(CARTE, "#0b1118", ov)
            overlay.configure(bg=fond)
            carte["olabel"].configure(bg=fond, fg=self._mélanger(CARTE, TEXT, ov))
            haut = int(base[1] * 0.5 * ov)
            if haut <= 0:
                overlay.place_forget()
            else:
                overlay.place(relx=0, rely=1, anchor="sw", width=w, height=haut)

    def _changer_titres_par_ligne(self, _e=None):
        """Applique l'option « titres par ligne » (8, 12 ou 16) et la mémorise."""
        try:
            self.titres_par_ligne = int(self.combo_ligne.get())
        except (ValueError, tk.TclError):
            return
        prefs = lire_prefs()
        prefs["titres_par_ligne"] = self.titres_par_ligne
        ecrire_prefs(prefs)
        if self.cartes:
            for cle in list(self.cartes):
                self.canvas_cartes.delete(self.cartes[cle]["window"])
                self._oublier_survol(self.cartes[cle])
                self.cartes[cle]["cadre"].destroy()
            self.cartes = {}
            self._survol_courant["tendances"] = None
            self._afficher_cartes()
        if self.cartes_nouveautes:
            for cle in list(self.cartes_nouveautes):
                self.canvas_nouveautes.delete(self.cartes_nouveautes[cle]["window"])
                self._oublier_survol(self.cartes_nouveautes[cle])
                self.cartes_nouveautes[cle]["cadre"].destroy()
            self.cartes_nouveautes = {}
            self._survol_courant["nouveautes"] = None
            self._afficher_cartes(nom="nouveautes")
        if self.cartes_recherche and getattr(self, "_derniers_resultats", None):
            self._afficher_resultats(self._derniers_resultats)
        self._positionner_cartes()
        self._positionner_cartes(nom="nouveautes")
        self._positionner_resultats()

    def _planifier_adaptation(self, cle: str, callback):
        """Debounce : on n'adapte la grille qu'une fois le redimensionnement
        terminé, pour éviter les saccades pendant le glissement de la fenêtre."""
        ancien = self._after_adapt.get(cle)
        if ancien is not None:
            try:
                self.root.after_cancel(ancien)
            except tk.TclError:
                pass
        self._after_adapt[cle] = self.root.after(150, callback)

    def _adapter_grille_tendances(self):
        """Redimensionnement : si la taille des jaquettes change, on reconstruit
        la grille (les images en cache sont réutilisées, rien n'est retéléchargé)."""
        if not self.cartes:
            self._positionner_cartes()
            return
        if next(iter(self.cartes.values()))["taille"] != self._taille_affiche():
            for cle in list(self.cartes):
                self.canvas_cartes.delete(self.cartes[cle]["window"])
                self._oublier_survol(self.cartes[cle])
                self.cartes[cle]["cadre"].destroy()
            self.cartes = {}
            self._survol_courant["tendances"] = None
            self._afficher_cartes()
        else:
            self._positionner_cartes()

    def _adapter_grille_nouveautes(self):
        if not self.cartes_nouveautes:
            self._positionner_cartes(nom="nouveautes")
            return
        if next(iter(self.cartes_nouveautes.values()))["taille"] != self._taille_affiche("nouveautes"):
            for cle in list(self.cartes_nouveautes):
                self.canvas_nouveautes.delete(self.cartes_nouveautes[cle]["window"])
                self._oublier_survol(self.cartes_nouveautes[cle])
                self.cartes_nouveautes[cle]["cadre"].destroy()
            self.cartes_nouveautes = {}
            self._survol_courant["nouveautes"] = None
            self._afficher_cartes(nom="nouveautes")
        else:
            self._positionner_cartes(nom="nouveautes")

    def _adapter_grille_recherche(self):
        if not self.cartes_recherche:
            self._positionner_resultats()
            return
        if next(iter(self.cartes_recherche.values()))["taille"] != self._taille_affiche_recherche():
            if getattr(self, "_derniers_resultats", None):
                self._afficher_resultats(self._derniers_resultats)
        else:
            self._positionner_resultats()

    def _positionner_cartes(self, _e=None, charger_visibles=True, nom: str = "tendances"):
        """Position absolue des cartes : permet le zoom au survol sans
        déplacer les voisines (contrairement à une grille)."""
        canvas = self._canvas_grille(nom)
        cartes = self._collection_grille(nom)
        ordre = self._ordre_grille(nom)
        try:
            largeur = canvas.winfo_width()
        except tk.TclError:
            return
        if largeur < 50:
            return
        taille, cols, pas_x = self._calcul_grille(canvas, 180)
        haut_carte = taille[1] + 96
        decalage = max(6, (largeur - (cols * pas_x - 12)) // 2)
        for i, cle in enumerate(ordre):
            carte = cartes.get(cle)
            if carte is not None:
                x = (i % cols) * pas_x + decalage
                y = (i // cols) * haut_carte + 6
                canvas.coords(carte["window"], x, y)
                carte["x"], carte["y"] = x, y
        lignes = (len(ordre) + cols - 1) // cols
        canvas.configure(scrollregion=(0, 0, largeur, lignes * haut_carte + 12))
        if charger_visibles:
            self._charger_visibles(canvas, cartes, ordre, 180)

    def _nouvelle_carte(self, hash_t: str, t: dict, nom: str = "tendances") -> dict:
        """Carte VOD en position absolue sur le canvas (zoom au survol)."""
        canvas = self._canvas_grille(nom)
        taille = self._taille_affiche(nom)
        cadre = tk.Frame(canvas, bg=BG, width=taille[0] + 16)
        window = canvas.create_window((0, 0), anchor="nw", window=cadre)
        canvas.itemconfigure(window, width=taille[0] + 16, height=taille[1] + 96)
        zone_img = tk.Frame(cadre, bg=CARTE, width=taille[0], height=taille[1])
        zone_img.pack(padx=8, pady=(8, 6))
        zone_img.pack_propagate(False)
        image = tk.Label(zone_img, bg=CARTE, fg=MUTED, text="affiche…",
                         font=(POLICE, 9))
        image.place(relx=0.5, rely=0.5, anchor="center")
        overlay = tk.Frame(zone_img, bg=CARTE)
        olabel = tk.Label(overlay, text=self._texte_overlay_tendances(t), bg=CARTE, fg=CARTE,
                          font=(POLICE, 9), justify="left", anchor="nw",
                          wraplength=taille[0] - 16)
        olabel.pack(fill="both", expand=True, padx=8, pady=6)
        titre = tk.Label(cadre, text=self._tronquer(t.get("titre", ""), taille[0]), bg=BG, fg=TEXT,
                         font=(POLICE, 10, "bold"), wraplength=taille[0],
                         justify="left", anchor="nw", height=2)
        titre.pack(fill="x", padx=8)
        meta = tk.Label(cadre, text="", bg=BG, fg=MUTED, font=(POLICE, 9),
                        wraplength=taille[0], justify="left", anchor="nw", height=2)
        meta.pack(fill="x", padx=8, pady=(2, 0))
        carte = {"cadre": cadre, "window": window, "canvas": canvas,
                 "zone_img": zone_img, "image": image, "titre": titre, "meta": meta,
                 "overlay": overlay, "olabel": olabel, "photo": None, "taille": taille,
                 "hash": hash_t, "zoom": 1.0, "ov": 0.0, "anim": False,
                 "photo_source": self._images_pil.get(hash_t)}
        self._attacher_survol(carte, nom)
        return carte

    def _texte_overlay_tendances(self, t: dict) -> str:
        return (f"{t.get('groupe', '')} · {age_texte(t.get('ajoute'))}\n"
                f"{format_taille(t.get('taille'))} · ▲ {t.get('seeders', 0)} seeders"
                f" · ▼ {t.get('leechers', 0)} leechers")

    def _labels_categories(self) -> dict:
        return {str(n): f"{d} · {s}" for d in self.arbre for s, nums in self.arbre[d].items()
                for n in nums}

    def poll_tendances(self):
        self._recharger_tendances()
        if getattr(self, "page_courante", "") == "nouveautes":
            self._recharger_nouveautes()
        self.root.after(60000, self.poll_tendances)  # les grilles changent peu : 1 min

    def _recharger_tendances(self):
        chemin = "/tendances?limite=200"
        if self.tendances_masquees:
            chemin += "&masques=" + urllib.parse.quote(",".join(sorted(self.tendances_masquees)))
        def travail():
            try:
                data = api_get(self.base, chemin, timeout=90)
            except Exception as exc:
                data = {"ok": False, "error": erreurs.court(exc)}
            self._poser_ui(lambda: self._afficher_tendances(data))
        threading.Thread(target=travail, daemon=True).start()

    def _afficher_tendances(self, data):
        if not data.get("ok"):
            self.erreur_dl_var.set(f"C411 injoignable : {data.get('error', data.get('message', 'erreur'))}")
            self.compte_tend_var.set("")
            return
        self.erreur_dl_var.set("")
        self._tendance_data = data.get("tendances") or []
        self._afficher_cartes()

    def _recharger_nouveautes(self):
        chemin = "/recents?limite=100"
        def travail():
            try:
                data = api_get(self.base, chemin, timeout=90)
            except Exception as exc:
                data = {"ok": False, "error": erreurs.court(exc)}
            self._poser_ui(lambda: self._afficher_nouveautes(data))
        threading.Thread(target=travail, daemon=True).start()

    def _afficher_nouveautes(self, data):
        if not data.get("ok"):
            self.erreur_nouveautes_var.set(
                f"C411 injoignable : {data.get('error', data.get('message', 'erreur'))}")
            self.compte_nouveautes_var.set("")
            return
        self.erreur_nouveautes_var.set("")
        self._nouveautes_data = data.get("recents") or []
        self._afficher_cartes(nom="nouveautes")

    def _afficher_cartes(self, charger_visibles=True, nom: str = "tendances"):
        """Applique les filtres et reconstruit la grille demandée.

        ``charger_visibles=False`` sert aux masquages locaux : aucun chargement
        de jaquettes ou de métadonnées n'est déclenché à ce moment-là.
        """
        canvas = self._canvas_grille(nom)
        cartes = self._collection_grille(nom)
        if nom == "nouveautes":
            source = self._nouveautes_data
            filtre = self._filtre_groupe_nouveautes
        else:
            source = self._tendance_data
            filtre = self._filtre_groupe
        donnees = [t for t in source if filtre == "Tout" or t.get("groupe") == filtre]
        if nom != "nouveautes":
            donnees = [t for t in donnees
                       if str(t.get("id") or "") not in self.tendances_masquees]
            if self._tri == "ajout":
                donnees.sort(key=lambda t: float(t.get("ajoute") or 0), reverse=True)
            else:
                donnees.sort(key=lambda t: int(t.get("seeders") or 0), reverse=True)
        else:
            # Le service livre déjà les 100 plus récentes ; ce tri conserve
            # l'ordre même si une réponse ancienne est rejouée par le volet.
            donnees.sort(key=lambda t: float(t.get("ajoute") or 0), reverse=True)
        # Filet de sécurité pour les anciens caches : une seule carte par hash.
        vus = set()
        uniques = []
        for i, t in enumerate(donnees):
            cle = str(t.get("id") or "") or f"local-{i}"
            if cle in vus:
                continue
            vus.add(cle)
            uniques.append((cle, t))
        donnees = [t for _, t in uniques]
        if nom == "nouveautes":
            self.compte_nouveautes_var.set(f"{len(donnees)} nouveautés · 100 max")
            self.vide_nouveautes_var.set("" if donnees else "Aucune nouveauté dans ce groupe.")
        else:
            self.compte_tend_var.set(f"{len(donnees)} titres · 48 h (jeux PC : 30 jours)")
            if getattr(self, "bouton_masques", None) is not None:
                self.bouton_masques.configure(text=f"Masqués ({len(self.tendances_masquees)})")
            self.vide_dl_var.set("" if donnees else "Aucun titre dans ce groupe.")

        for cle, t in uniques:
            hash_t = str(t.get("id") or "")
            if cle not in cartes:
                cartes[cle] = self._nouvelle_carte(hash_t, t, nom)
                self._enregistrer_survol(cle, nom, cartes[cle])
            carte = cartes[cle]
            carte["poids"] = format_taille(t.get("taille"))
            carte["titre"].configure(text=t.get("titre", ""))
            carte["olabel"].configure(text=self._texte_overlay_tendances(t))
            fiche = self._fiche_cache.get(hash_t) if hash_t else None
            infos = fiche[0] if fiche and isinstance(fiche[0], dict) and fiche[0].get("ok") else None
            self._meta_carte(carte, infos)
            if hash_t:
                photo = self._photo_jaquette(hash_t, carte["taille"])
                if photo is not None:
                    carte["photo"] = photo
                    carte["image"].configure(image=photo)
        for cle in list(cartes):
            if cle not in vus:
                canvas.delete(cartes[cle]["window"])
                self._oublier_survol(cartes[cle])
                cartes[cle]["cadre"].destroy()
                del cartes[cle]
        ordre = [cle for cle, _ in uniques]
        if nom == "nouveautes":
            self._ordre_nouveautes = ordre
        else:
            self._ordre_cartes = ordre
        self._positionner_cartes(charger_visibles=charger_visibles, nom=nom)

    def _charger_visibles(self, canvas, cartes: dict, ordre: list, minimum: int):
        """Ne met en file que les jaquettes visibles à l'écran (+ une ligne de
        marge) : le reste charge au scroll, ce qui allège le démarrage."""
        try:
            hauteur = canvas.winfo_height()
            haut = canvas.canvasy(0)
        except tk.TclError:
            return
        if hauteur < 50:
            return
        taille, cols, pas_x = self._calcul_grille(canvas, minimum)
        haut_carte = taille[1] + 96
        premiere = max(0, int(haut // haut_carte) - 1)
        derniere = int((haut + hauteur) // haut_carte) + 1
        for i, cle in enumerate(ordre):
            if i < premiere * cols or i > derniere * cols:
                continue
            carte = cartes.get(cle)
            if carte is None:
                continue
            hash_t = carte.get("hash")
            if hash_t:
                self._charger_vignette(hash_t, cle, cartes)

    def _molette(self, event):
        """Molette : fait défiler la grille de la page courante (même quand la
        souris est sur une jaquette), puis charge les nouvelles visibles."""
        page = getattr(self, "page_courante", "tendances")
        if page == "recherche":
            canvas, apres = self.canvas_resultats, self._charger_visibles_recherche
        elif page == "nouveautes":
            canvas, apres = self.canvas_nouveautes, self._charger_visibles_nouveautes
        elif page == "tendances":
            canvas, apres = self.canvas_cartes, self._charger_visibles_tendances
        else:
            return  # autres pages : comportement natif conservé
        delta = getattr(event, "delta", 0)
        if delta:
            sens = -1 if delta > 0 else 1
        else:
            sens = -1 if getattr(event, "num", 5) == 4 else 1
        canvas.yview_scroll(sens * 3, "units")
        self.root.after(80, apres)

    def _deplacer_cartes(self, *args):
        self.canvas_cartes.yview(*args)
        self.root.after(80, self._charger_visibles_tendances)

    def _deplacer_nouveautes(self, *args):
        self.canvas_nouveautes.yview(*args)
        self.root.after(80, self._charger_visibles_nouveautes)

    def _deplacer_resultats(self, *args):
        self.canvas_resultats.yview(*args)
        self.root.after(80, self._charger_visibles_recherche)

    def _charger_visibles_tendances(self):
        self._charger_visibles(self.canvas_cartes, self.cartes, self._ordre_cartes, 180)

    def _charger_visibles_nouveautes(self):
        self._charger_visibles(self.canvas_nouveautes, self.cartes_nouveautes,
                               self._ordre_nouveautes, 180)

    def _charger_visibles_recherche(self):
        self._charger_visibles(self.canvas_resultats, self.cartes_recherche,
                               self._ordre_resultats, 150)

    def _charger_vignette(self, hash_t: str, cle: str, cartes: dict | None = None, r: dict | None = None):
        """Met la jaquette en file d'attente : des workers bornés (4) la
        téléchargent, pour ne pas saturer le service avec des dizaines de
        requêtes simultanées. Les jaquettes en cache sont posées direct."""
        if cartes is None:
            cartes = self.cartes
        if not hash_t or hash_t in self.vignettes_en_cours:
            return
        echec = self.vignettes_echecs.get(hash_t)
        if echec and time.time() - echec < 3600:
            return  # échec récent : on réessaiera au prochain passage (1 h)
        self.vignettes_echecs.pop(hash_t, None)
        if hash_t in self._images_pil:
            for collection in (self.cartes, self.cartes_nouveautes, self.cartes_recherche):
                for cle2, carte in collection.items():
                    if cle2 == hash_t or carte.get("rid") == hash_t:
                        photo = self._photo_jaquette(hash_t, carte.get("taille"))
                        carte["photo"] = photo
                        carte["image"].configure(image=photo)
            return
        self._demarrer_workers_vignettes()
        self.vignettes_en_cours.add(hash_t)
        self._file_vignettes.put((hash_t, cle, cartes, r))

    def _demarrer_workers_vignettes(self):
        if self._vignettes_workers_started:
            return
        self._vignettes_workers_started = True
        for _ in range(8):
            threading.Thread(target=self._worker_vignettes, daemon=True).start()
        # Workers métadonnées séparés : les fiches se chargent en parallèle
        # des images au lieu d'attendre chaque image.
        for _ in range(2):
            threading.Thread(target=self._worker_meta, daemon=True).start()

    def _worker_vignettes(self):
        while True:
            hash_t, cle, cartes, r = self._file_vignettes.get()
            # 1) L'image d'abord : lecture directe du cache disque local si elle
            # existe (zéro requête HTTP), sinon endpoint du service.
            brut = None
            cache_local = os.path.join(os.environ.get("LOCALAPPDATA", ""),
                                       "Ziskbit", "c411-cache", "affiches",
                                       hash_t.lower() + ".bin")
            try:
                if os.path.isfile(cache_local):
                    with open(cache_local, "rb") as f:
                        brut = f.read()
            except OSError:
                brut = None
            if not brut:
                try:
                    with urllib.request.urlopen(self.base + "/affiche?id=" + urllib.parse.quote(hash_t),
                                                timeout=45) as reponse:
                        brut = reponse.read()
                except Exception:
                    brut = None
            self._poser_ui(lambda h=hash_t, c=cle, b=brut, cs=cartes:
                           self._poser_image(h, c, b, cs))
            # 2) Les métadonnées (fiche, extension) partent sur une file
            # séparée : elles se chargent en parallèle des autres images.
            self._file_meta.put((hash_t, cle, cartes, r))
            self._file_vignettes.task_done()

    def _worker_meta(self):
        while True:
            hash_t, cle, cartes, r = self._file_meta.get()
            data = None
            try:
                data = api_get(self.base, "/recherche/details?id=" + urllib.parse.quote(hash_t),
                               timeout=90)
            except Exception:
                data = None
            self._poser_ui(lambda h=hash_t, c=cle, d=data, cs=cartes, rr=r:
                           self._poser_meta(h, c, d, cs, rr))
            self._file_meta.task_done()

    def _poser_image(self, hash_t: str, cle: str, brut, cartes: dict):
        carte = cartes.get(cle)
        if not brut:
            self.vignettes_echecs[hash_t] = time.time()
            self.vignettes_en_cours.discard(hash_t)
            return
        try:
            import io
            from PIL import Image
            image = Image.open(io.BytesIO(brut))
            self._images_pil[hash_t] = image.copy()
            self._images_brutes[hash_t] = brut
            taille = carte.get("taille") if carte is not None else None
            photo = self._photo_jaquette(hash_t, taille)
        except Exception:
            self.vignettes_echecs[hash_t] = time.time()
            self.vignettes_en_cours.discard(hash_t)
            return
        self.vignettes[hash_t] = photo
        for collection in (self.cartes, self.cartes_nouveautes, self.cartes_recherche):
            for cle2, carte2 in collection.items():
                if cle2 == hash_t or cle2 == cle or carte2.get("rid") == hash_t:
                    photo2 = self._photo_jaquette(hash_t, carte2.get("taille"))
                    carte2["photo"] = photo2
                    carte2["photo_source"] = self._images_pil.get(hash_t)
                    carte2["image"].configure(image=photo2)
        self.vignettes_en_cours.discard(hash_t)

    def _meta_carte(self, carte: dict, infos: dict | None = None):
        """Sous la carte : poids du fichier + format (résolution, format,
        extension) quand la fiche est connue."""
        parties = [carte.get("poids") or ""]
        if infos:
            for champ in ("resolution", "format", "extension"):
                if infos.get(champ):
                    parties.append(str(infos[champ]))
        carte["meta"].configure(text=" · ".join(p for p in parties if p))

    def _poser_meta(self, hash_t: str, cle: str, data, cartes: dict, r: dict | None):
        if isinstance(data, dict) and data.get("ok"):
            self._fiche_cache[hash_t] = (data, self._images_brutes.get(hash_t))
            carte = cartes.get(cle)
            if carte is not None:
                self._meta_carte(carte, data)

    def _construire_recherche(self):
        contenu = tk.Frame(self.host, bg=BG)
        self.pages["recherche"] = contenu
        description_recherche = tk.Label(contenu, text="Cherche un titre sur C411, limite-le à une catégorie. Clique une jaquette "
                               "pour la fiche, puis télécharge ou surveille.",
                 bg=BG, fg=MUTED, font=(POLICE, 9), wraplength=900,
                 justify="left")
        description_recherche.pack(anchor="w", pady=(0, 10))
        self._textes_adaptatifs.append(description_recherche)

        ligne = LigneFlexible(contenu, bg=BG)
        ligne.pack(fill="x")
        self.combo_dom_recherche = ttk.Combobox(ligne, state="readonly", width=17)
        ligne.ajouter(self.combo_dom_recherche, padx=(0, 4))
        self.combo_sous_recherche = ttk.Combobox(ligne, state="readonly", width=17)
        ligne.ajouter(self.combo_sous_recherche, padx=(0, 6))
        self.combo_dom_recherche.bind("<<ComboboxSelected>>", lambda _e: self._remplir_sous_recherche())
        self._remplir_categories_recherche()
        self.champ_recherche = tk.Entry(ligne, font=(POLICE, 10), relief="flat", bg=CARTE,
                                        fg=TEXT, insertbackground=TEXT,
                                        highlightthickness=1, highlightbackground=LINE,
                                        highlightcolor=ACCENT)
        ligne.ajouter(self.champ_recherche, expand=True)
        self.champ_recherche.bind("<Return>", lambda _e: self.rechercher())
        self.bouton_recherche = Bouton(ligne, "Chercher", self.rechercher, variant="accent", width=96)
        ligne.ajouter(self.bouton_recherche, padx=(8, 0))

        boutons = LigneFlexible(contenu, bg=BG)
        boutons.pack(anchor="w", pady=(8, 4))
        boutons.ajouter(Bouton(boutons, "⬇ Télécharger la sélection", self.telecharger_selection,
                               variant="teal", width=190))
        boutons.ajouter(Bouton(boutons, "＋ Surveiller ce titre", self.surveiller_selection,
                               width=160), padx=(8, 0))
        self.message_recherche = tk.StringVar(value="")
        self.message_recherche_label = tk.Label(contenu, textvariable=self.message_recherche, bg=BG, fg=MUTED,
                                                font=(POLICE, 9), wraplength=900, justify="left")
        self.message_recherche_label.pack(anchor="w")
        self._textes_adaptatifs.append(self.message_recherche_label)

        # Grille type Plex Desktop : jaquettes, titre, poids, résolution, extension
        cadre = tk.Frame(contenu, bg=BG)
        cadre.pack(fill="both", expand=True, pady=(6, 0))
        self.canvas_resultats = tk.Canvas(cadre, bg=BG, highlightthickness=0)
        barre = ttk.Scrollbar(cadre, orient="vertical", command=self._deplacer_resultats)
        self.canvas_resultats.configure(yscrollcommand=barre.set)
        self.canvas_resultats.pack(side="left", fill="both", expand=True)
        barre.pack(side="right", fill="y")
        self.canvas_resultats.bind("<Configure>",
                                   lambda _e: self._planifier_adaptation("recherche", self._adapter_grille_recherche))
        # Molette gérée globalement, voir _molette.
        # Survol géré par _survol_polling, voir canvas_cartes.

        # Fiche (affiche + synopsis) : affichée à la sélection d'une jaquette
        self.bloc_fiche = LigneFlexible(contenu, bg=BG)
        self.affiche_label = tk.Label(self.bloc_fiche, bg=BG, anchor="nw")
        self.bloc_fiche.ajouter(self.affiche_label, padx=(0, 12))
        self.details_text = tk.Label(self.bloc_fiche, bg=BG, fg=TEXT, font=(POLICE, 9),
                                     wraplength=620, justify="left", anchor="nw")
        self.bloc_fiche.ajouter(self.details_text, expand=True)
        self._textes_adaptatifs.append(self.details_text)
        self._details_photo = None
        self._details_rid = ""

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

    def _categorie_recherche_complete(self) -> str:
        domaine, sous = self.combo_dom_recherche.get(), self.combo_sous_recherche.get()
        if domaine == "Tous domaines" or sous == "Toutes":
            return ""
        valeur = f"{domaine} · {sous}"
        return valeur if domaine in self.arbre and sous in self.arbre[domaine] else ""

    def rechercher(self):
        q = self.champ_recherche.get().strip()
        if len(q) < 2:
            self.message_recherche.set("Tape au moins 2 caractères à chercher.")
            return
        chemin = "/recherche?q=" + urllib.parse.quote(q)
        numeros = self._numeros_categorie_choisie()
        if numeros:
            chemin += "&cat=" + urllib.parse.quote(numeros)
        categorie_complete = self._categorie_recherche_complete()
        if categorie_complete:
            chemin += "&categorie=" + urllib.parse.quote(categorie_complete)
        self.bouton_recherche.set_text("Recherche…")
        self.message_recherche.set("Recherche en cours sur C411…")
        # On vide la grille : sinon les anciens résultats restent affichés
        # pendant la recherche et prêtent à confusion.
        for cle in list(self.cartes_recherche):
            self.canvas_resultats.delete(self.cartes_recherche[cle]["window"])
            self._oublier_survol(self.cartes_recherche[cle])
            self.cartes_recherche[cle]["cadre"].destroy()
        self.cartes_recherche = {}
        self._ordre_resultats = []
        self._rid_selection = ""
        self.bloc_fiche.pack_forget()
        def travail():
            try:
                data = api_get(self.base, chemin, timeout=90)
            except Exception as exc:
                data = {"ok": False, "message": erreurs.court(exc)}
            self._poser_ui(lambda: self._afficher_resultats(data))
        threading.Thread(target=travail, daemon=True).start()

    def _meta_release(self, r: dict) -> str:
        """Poids · résolution · format, lus dans le résultat de recherche."""
        parts = [format_taille(r.get("taille"))]
        if r.get("resolution"):
            parts.append(str(r["resolution"]))
        if r.get("format"):
            parts.append(str(r["format"]))
        return " · ".join(parts)

    def _taille_affiche_recherche(self) -> tuple[int, int]:
        return self._calcul_grille(self.canvas_resultats, 150)[0]

    def _positionner_resultats(self, _e=None):
        try:
            largeur = self.canvas_resultats.winfo_width()
        except tk.TclError:
            return
        if largeur < 50:
            return
        taille, cols, pas_x = self._calcul_grille(self.canvas_resultats, 150)
        haut_carte = taille[1] + 96
        decalage = max(6, (largeur - (cols * pas_x - 12)) // 2)
        for i, rid in enumerate(self._ordre_resultats):
            carte = self.cartes_recherche.get(rid)
            if carte is not None:
                x = (i % cols) * pas_x + decalage
                y = (i // cols) * haut_carte + 6
                self.canvas_resultats.coords(carte["window"], x, y)
                carte["x"], carte["y"] = x, y
        lignes = (len(self._ordre_resultats) + cols - 1) // cols
        self.canvas_resultats.configure(scrollregion=(0, 0, largeur, lignes * haut_carte + 12))
        self._charger_visibles_recherche()

    def _nouvelle_carte_recherche(self, rid: str, r: dict) -> dict:
        cadre = tk.Frame(self.canvas_resultats, bg=BG, width=self._taille_affiche_recherche()[0] + 16)
        taille = self._taille_affiche_recherche()
        window = self.canvas_resultats.create_window((0, 0), anchor="nw", window=cadre)
        self.canvas_resultats.itemconfigure(window, width=taille[0] + 16, height=taille[1] + 96)
        zone_img = tk.Frame(cadre, bg=CARTE, width=taille[0], height=taille[1],
                            highlightthickness=2, highlightbackground=LINE)
        zone_img.pack(padx=8, pady=(8, 6))
        zone_img.pack_propagate(False)
        image = tk.Label(zone_img, bg=CARTE, fg=MUTED, text="affiche…",
                         font=(POLICE, 9))
        image.place(relx=0.5, rely=0.5, anchor="center")
        overlay = tk.Frame(zone_img, bg=CARTE)
        olabel = tk.Label(overlay, text=self._meta_release(r), bg=CARTE, fg=CARTE,
                          font=(POLICE, 9), justify="left", anchor="nw",
                          wraplength=taille[0] - 16)
        olabel.pack(fill="both", expand=True, padx=8, pady=6)
        titre = tk.Label(cadre, text=self._tronquer(r.get("titre", ""), taille[0]), bg=BG, fg=TEXT,
                         font=(POLICE, 10, "bold"), wraplength=taille[0],
                         justify="left", anchor="nw", height=2)
        titre.pack(fill="x", padx=8)
        meta = tk.Label(cadre, text=self._meta_release(r), bg=BG, fg=MUTED,
                        font=(POLICE, 9), wraplength=taille[0],
                        justify="left", anchor="nw", height=2)
        meta.pack(fill="x", padx=8, pady=(2, 0))
        carte = {"cadre": cadre, "window": window, "canvas": self.canvas_resultats,
                 "zone_img": zone_img, "image": image, "titre": titre, "meta": meta,
                 "overlay": overlay, "olabel": olabel, "photo": None, "taille": taille,
                 "hash": rid, "zoom": 1.0, "ov": 0.0, "anim": False,
                 "categorie_complete": r.get("categorie_complete") or "",
                 "poids": format_taille(r.get("taille")),
                 "photo_source": self._images_pil.get(rid)}
        self._attacher_survol(carte, "recherche")
        return carte

    def _selectionner_carte(self, rid: str):
        self._rid_selection = rid
        for cle, carte in self.cartes_recherche.items():
            carte["zone_img"].configure(highlightbackground=ACCENT if cle == rid else LINE)
        self.afficher_details()

    def _afficher_resultats(self, data):
        self._derniers_resultats = data
        self.bouton_recherche.set_text("Chercher")
        for cle in list(self.cartes_recherche):
            self.canvas_resultats.delete(self.cartes_recherche[cle]["window"])
            self._oublier_survol(self.cartes_recherche[cle])
            self.cartes_recherche[cle]["cadre"].destroy()
        self.cartes_recherche = {}
        self._ordre_resultats = []
        self._rid_selection = ""
        self.bloc_fiche.pack_forget()
        if not data.get("ok"):
            self.message_recherche.set(data.get("message") or "Recherche impossible.")
            return
        resultats = data.get("resultats") or []
        if not resultats:
            self.message_recherche.set("Aucun résultat sur C411 pour cette recherche.")
            return
        self.message_recherche.set(f"{len(resultats)} résultat(s) — clique une jaquette pour la fiche. "
                                   "Les jaquettes se chargent en arrière-plan.")
        for r in resultats:
            rid = str(r.get("id") or "")
            if not re.fullmatch(r"[0-9a-fA-F]{40}", rid) or rid in self.cartes_recherche:
                continue
            self.cartes_recherche[rid] = self._nouvelle_carte_recherche(rid, r)
            self._enregistrer_survol(rid, "recherche", self.cartes_recherche[rid])
            self._ordre_resultats.append(rid)
        self._positionner_resultats()

    def telecharger_selection(self):
        rid = self._rid_selection
        if not rid:
            self.message_recherche.set("Clique d'abord une jaquette dans la grille.")
            return
        self.message_recherche.set("Ajout en cours…")
        corps = {"id": rid}
        categorie_complete = self.cartes_recherche[rid].get("categorie_complete") or ""
        if categorie_complete:
            corps["categorie"] = categorie_complete
        def travail():
            try:
                data = api_post(self.base, "/action/ajout", self.jeton, corps, timeout=120)
            except Exception as exc:
                data = {"ok": False, "message": erreurs.court(exc)}
            self._poser_ui(lambda: self._apres_ajout(data))
        threading.Thread(target=travail, daemon=True).start()

    def _apres_ajout(self, data):
        if data.get("ok"):
            self.message_recherche.set("Ajouté à qBittorrent — la bulle arrive avec le téléchargement.")
        else:
            self.message_recherche.set(data.get("message") or "Ajout refusé.")

    def surveiller_selection(self):
        rid = self._rid_selection
        if not rid:
            self.message_recherche.set("Clique d'abord une jaquette dans la grille.")
            return
        titre = self.cartes_recherche[rid]["titre"].cget("text")
        self._choisir_categorie(str(self.cartes_recherche[rid].get("categorie_complete") or ""))
        self.champ_nom.delete(0, "end")
        self.champ_nom.insert(0, titre)
        self._montrer_page("surveillances")
        self.champ_nom.focus_set()
        self.message_recherche.set("Titre mis dans les surveillances : choisis la catégorie puis « ＋ Ajouter ».")

    def afficher_details(self):
        rid = self._rid_selection
        if not rid:
            return
        self.bloc_fiche.pack(fill="x", pady=(10, 0))
        self.affiche_label.config(image="")
        self._details_photo = None
        if rid in self._fiche_cache:  # jaquette déjà chargée : fiche instantanée
            data, brut = self._fiche_cache[rid]
            brut = self._images_brutes.get(rid) or brut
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
            self._poser_ui(lambda: self._montrer_details(rid, data, brut))
        threading.Thread(target=travail, daemon=True).start()

    def _montrer_details(self, rid, data, brut=None):
        if self._details_rid != rid or self._rid_selection != rid:
            return  # la sélection a changé pendant le chargement
        self._fiche_cache[rid] = (data, brut)
        if not data.get("ok"):
            self.details_text.config(text=data.get("message") or "Pas de fiche pour ce torrent.")
            return
        if brut:
            try:
                import io
                from PIL import Image, ImageOps, ImageTk
                image = Image.open(io.BytesIO(brut))
                self._details_photo = ImageTk.PhotoImage(self._image_cadre(image, (150, 220)))
                self.affiche_label.config(image=self._details_photo)
                self.bloc_fiche._largeur_reflow = 0
                self.bloc_fiche._reflow()
            except Exception:
                pass
        synopsis = data.get("synopsis") or "Pas de synopsis pour ce torrent."
        meta = " · ".join(p for p in (data.get("resolution"), data.get("format"),
                                      data.get("extension")) if p)
        self.details_text.config(text=(meta + "\n\n" if meta else "") + synopsis)

    def _construire_surveillances(self):
        contenu = tk.Frame(self.host, bg=BG)
        self.pages["surveillances"] = contenu
        description_surveillance = tk.Label(contenu, text="Les titres que tu attends : à chaque passage, le moteur les cherche sur C411, "
                               "télécharge la meilleure release et la range dans la catégorie qBittorrent de ton choix. "
                               "Rien d'autre n'est téléchargé.",
                 bg=BG, fg=MUTED, font=(POLICE, 9), wraplength=900,
                 justify="left")
        description_surveillance.pack(anchor="w", pady=(0, 10))
        self._textes_adaptatifs.append(description_surveillance)

        formulaire = LigneFlexible(contenu, bg=BG)
        formulaire.pack(fill="x")
        self.champ_nom = tk.Entry(formulaire, font=(POLICE, 10), relief="flat", bg=CARTE,
                                  fg=TEXT, insertbackground=TEXT,
                                  highlightthickness=1, highlightbackground=LINE,
                                  highlightcolor=ACCENT)
        formulaire.ajouter(self.champ_nom, expand=True)
        self.champ_nom.bind("<Return>", lambda _e: self.enregistrer())
        self.combo_domaine = ttk.Combobox(formulaire, state="readonly", width=16)
        formulaire.ajouter(self.combo_domaine, padx=(6, 0))
        self.combo_domaine.bind("<<ComboboxSelected>>", lambda _e: self._remplir_sous())
        self.combo_sous = ttk.Combobox(formulaire, state="readonly", width=16)
        formulaire.ajouter(self.combo_sous, padx=(6, 0))
        self.combo_qbit = ttk.Combobox(formulaire, state="readonly", width=14)
        self.combo_qbit.configure(values=["(automatique)"])
        self.combo_qbit.set("(automatique)")
        formulaire.ajouter(self.combo_qbit, padx=(6, 0))
        self._afficher_arbre()

        boutons = LigneFlexible(contenu, bg=BG)
        boutons.pack(anchor="w", pady=10)
        self.bouton_principal = Bouton(boutons, "＋ Ajouter", self.enregistrer, variant="teal")
        boutons.ajouter(self.bouton_principal)
        boutons.ajouter(Bouton(boutons, "Annuler", self.annuler_edition), padx=(8, 0))
        boutons.ajouter(Bouton(boutons, "Actualiser", self.actualiser_surveillances), padx=(8, 0))
        boutons.ajouter(Bouton(boutons, "Démarrer / relancer", self._demarrer_service), padx=(8, 0))

        self.compte_var = tk.StringVar(value="0 / 15")
        tk.Label(contenu, textvariable=self.compte_var, bg=BG, fg=MUTED,
                 font=(POLICE, 9)).pack(anchor="w")
        self.statut_var = tk.StringVar(value="")
        self.statut_label = tk.Label(contenu, textvariable=self.statut_var, bg=BG, fg=MUTED,
                                     font=(POLICE, 9), wraplength=900, justify="left")
        self.statut_label.pack(anchor="w", pady=(2, 6))
        self._textes_adaptatifs.append(self.statut_label)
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
                self._poser_ui(lambda: self._charger(data, None))
            except Exception as exc:
                self._poser_ui(lambda e=exc: self._charger(None, e))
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
                     bg=BG, fg=MUTED, font=(POLICE, 9)).pack(anchor="w", pady=6)
            return
        for i, s in enumerate(self.surveillances):
            ligne = LigneFlexible(self.zone_liste, bg=BG)
            ligne.pack(fill="x", pady=3)
            nom_label = tk.Label(ligne, text=s.get("nom", ""), bg=BG, fg=TEXT,
                                 font=(POLICE, 10, "bold"), wraplength=900, justify="left")
            ligne.ajouter(nom_label)
            self._textes_adaptatifs.append(nom_label)
            if s.get("categorie") or s.get("qbit"):
                cible = str(s.get("qbit", "")).strip() or self.categories_qbit.get(s.get("categorie", ""))
                source = s.get("categorie", "")
                if cible:
                    etiquette = (f"{source} → {cible}" if source else f"→ {cible} (choix manuel)")
                else:
                    etiquette = f"{source} (sans rangement)"
                ligne.ajouter(tk.Label(ligne, text=etiquette, bg="#22304a", fg=ACCENT,
                                       font=(POLICE, 8, "bold"), padx=8, pady=2,
                                       wraplength=900, justify="left"), padx=(8, 0))
            ligne.ajouter(Bouton(ligne, "Modifier", lambda i=i: self.modifier(i), width=70, height=26),
                          side="right")
            ligne.ajouter(Bouton(ligne, "Supprimer", lambda i=i: self.supprimer(i), variant="danger",
                                 width=80, height=26), padx=(0, 6), side="right")

    def _remplir_sous(self):
        domaine = self.combo_domaine.get()
        sous = list(self.arbre.get(domaine, {}))
        self.combo_sous.configure(values=[""] + sous)
        self.combo_sous.set("" if not sous else self.combo_sous.get() if self.combo_sous.get() in sous else "")

    def _categorie_choisie(self) -> str:
        domaine, sous = self.combo_domaine.get(), self.combo_sous.get()
        return f"{domaine} · {sous}" if domaine and sous else ""

    def _choisir_categorie(self, valeur: str):
        if valeur == "Films & Vidéos · Autre":
            valeur = "Films & Vidéos · Collection"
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
                self._poser_ui(self._apres_enregistrement)
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", "replace")
                self._poser_ui(lambda: self.statut_var.set("Refusé par le service : " + detail[:150]))
            except Exception as exc:
                self._poser_ui(lambda e=exc: self.statut_var.set("Échec : " + erreurs.court(e)))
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
                self._poser_ui(self.actualiser_surveillances)
            except Exception as exc:
                self._poser_ui(lambda e=exc: self.statut_var.set("Échec : " + erreurs.court(e)))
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
        _preparer_fenetre(fenetre, "c411_journal", 820, 520, minsize=(420, 300),
                          sur_fermer=lambda: setattr(self, "journal_fenetre", None))
        self.journal_fenetre = fenetre
        _iconer(fenetre, "ziskbit-c411.ico", "Ziskbit.C411")
        tk.Label(fenetre, text="JOURNAL DU MOTEUR", bg=BG, fg=MUTED,
                 font=("Consolas", 9, "bold")).pack(anchor="w", padx=16, pady=(12, 2))
        description_journal = tk.Label(fenetre, text="Recherches, ajouts, rangements, refus — actualisé toutes les 8 secondes.",
                 bg=BG, fg=MUTED, font=(POLICE, 9), wraplength=700, justify="left")
        description_journal.pack(anchor="w", padx=16, pady=(0, 8))
        fenetre.bind("<Configure>", lambda _e: description_journal.configure(
            wraplength=max(120, fenetre.winfo_width() - 32)))
        cadre = tk.Frame(fenetre, bg=BG)
        cadre.pack(fill="both", expand=True, padx=16, pady=(0, 16))
        self.journal_text = tk.Text(cadre, font=("Consolas", 9), bg=CARTE, fg=TEXT,
                                    insertbackground=TEXT, relief="flat", borderwidth=0,
                                    width=40, height=15, wrap="word", state="disabled", padx=8, pady=6)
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
            self._poser_ui(lambda: self._afficher_journal(data))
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
    def actualiser_profil(self, force: bool = False):
        """Charge la marge et le Zen sans bloquer tkinter."""
        chemin = "/profil?actualiser=1" if force else "/profil"
        def travail():
            try:
                data = api_get(self.base, chemin, timeout=90)
            except Exception as exc:
                data = {"ok": False, "message": erreurs.court(exc)}
            self._poser_ui(lambda: self._afficher_profil(data))
        threading.Thread(target=travail, daemon=True).start()

    def poll_profil(self):
        # Le service met le profil en cache 5 min : ce poll ne multiplie pas
        # les appels à C411, et un clic sur le libellé force le rafraîchissement.
        self.actualiser_profil()
        self.root.after(60000, self.poll_profil)

    def _afficher_profil(self, data):
        if not data or not data.get("ok"):
            self.profil_marge_var.set("⬇ —")
            self.profil_zen_var.set("Z —")
            self.profil_marge_label.configure(fg=MUTED)
            self.profil_zen_label.configure(fg=MUTED)
            return
        if data.get("en_cours") and data.get("marge") is None and data.get("zen") is None:
            self.profil_marge_var.set("⬇ …")
            self.profil_zen_var.set("Z …")
            return
        marge = data.get("marge")
        zen = data.get("zen")
        self.profil_marge_var.set(
            "⬇ " + format_taille(marge).replace(".", ",") if marge is not None else "⬇ —")
        self.profil_zen_var.set(
            "Z " + f"{int(zen):,}".replace(",", " ") if zen is not None else "Z —")
        bloque = (data.get("telechargement_autorise") is False
                  or (marge is not None and marge <= 0))
        self.profil_marge_label.configure(fg=DANGER if bloque else (TEAL if marge is not None else MUTED))
        self.profil_zen_label.configure(fg="#e5b94f" if zen is not None else MUTED)

    def poll_etat(self):
        def travail():
            try:
                s = api_get(self.base, "/status")
                self._poser_ui(lambda: self._afficher_etat(s, None))
            except Exception as exc:
                self._poser_ui(lambda e=exc: self._afficher_etat(None, e))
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
        self.statut_var.set("Relance du moteur C411…")
        def travail():
            message = demarrer_service()
            self._poser_ui(lambda: self.statut_var.set(message))
        threading.Thread(target=travail, daemon=True).start()


def _maximiser_fenetre(root: tk.Tk):
    if sys.platform == "win32":
        try:
            root.attributes("-zoomed", True)
            return
        except tk.TclError:
            pass
    try:
        root.state("zoomed")
    except tk.TclError:
        root.geometry(f"{root.winfo_screenwidth()}x{root.winfo_screenheight()}")


def main() -> int:
    root = tk.Tk()
    SurveillanceC411(root)
    cle = "c411"
    mem = geometrie_volets.lire()
    if mem.get(cle + "_max") == "1":
        _maximiser_fenetre(root)
    elif not geometrie_volets.restaurer(root, cle):
        _maximiser_fenetre(root)  # première ouverture : fenêtre maximisée

    def fermer():
        # Mémorise position + taille, et l'état maximisé, pour la prochaine
        # ouverture (même script que les autres volets Ziskbit).
        geometrie_volets.sauvegarder(root, cle)
        try:
            mem = geometrie_volets.lire()
            mem[cle + "_max"] = "1" if root.state() == "zoomed" else "0"
            geometrie_volets.FICHIER.write_text(
                json.dumps(mem, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", fermer)
    if sys.platform == "win32":
        try:
            root.attributes("-topmost", False)
        except tk.TclError:
            pass
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
