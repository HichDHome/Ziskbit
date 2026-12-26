# -*- coding: utf-8 -*-
"""Volet « MIDI » de Ziskbit : pilotage des contrôleurs MIDI.

Deux volets dessinés d'après les layouts (Trigger Finger Pro, KeyLab
Essential 49 MK4), éditeur d'actions complet (programme, disquette .cfg,
fichier audio WAV/MP3, site web, raccourci clavier), mappings du contrôleur, profils automatiques par
fenêtre active, MIDI Learn en un clic et journal en direct. Démarre tout
seul le service d'écoute (midi-nexus.py) s'il ne tourne pas encore.
"""

import importlib.util
import json
import math
import os
import re
import subprocess
import statistics
import sys
import time
import tkinter as tk
import urllib.error
import urllib.request
from pathlib import Path
from tkinter import ttk

import erreurs
import interface
import midi_ha_bridge
import ui_commun
from ui_commun import RoundedPanel, PillButton, _iconer, melange

try:
    from PIL import Image, ImageTk
except ImportError:  # rendu vectoriel de secours si Pillow absent
    Image = ImageTk = None

DOSSIER = Path(__file__).resolve().parent
CHEMIN_SERVICE = DOSSIER / "midi-nexus.py"
URL_ETAT = "http://127.0.0.1:8416/etat"
FICHIER_LEARN = Path(os.environ.get("TEMP", os.path.expanduser("~"))) / "ziskbit_midi_learn.json"
FICHIER_GEOMETRIE = DOSSIER / "volets-geometrie.json"

BG = "#eff1f7"
PANEL = "#ffffff"
TEXT = "#202943"
MUTED = "#78829a"
ACCENT = "#5868f5"
TEAL = "#219991"
DANGER = "#d65e7c"
LINE = "#e1e5ef"
INACTIF = "#cdd3e3"

TYPES_ACTIONS = [
    ("none", "Ne rien faire (contrôle libre)"),
    ("launch_exe", "Ouvrir un programme"),
    ("disquette", "Ouvrir une disquette Ziskbit (.cfg)"),
    ("audio", "Lire un fichier audio (.wav / .mp3)"),
    ("url", "Ouvrir un site web"),
    ("hotkey", "Envoyer un raccourci clavier"),
    ("commande", "Exécuter une commande Windows"),
    ("voicemeeter", "Régler le son (Voicemeter)"),
    ("obs", "Piloter OBS"),
    ("lampe", "Régler les lumières"),
    ("home_assistant_scene", "Déclencher une scène Home Assistant"),
    ("home_assistant_script", "Exécuter un script Home Assistant"),
    ("home_assistant_service", "Appeler un service Home Assistant"),
]

# Actions proposées à l'utilisateur : une ligne = une action complète
# (type + cible déjà fixés quand c'est pertinent). Le format du deck ne
# change pas : on déduit (type, cible) du libellé choisi.
ACTIONS_VOLET = [
    # (libellé affiché, type, cible imposée ou None = libre)
    ("OBS — Changer de scène", "obs", "scene"),
    ("OBS — Enregistrer : démarrer / arrêter", "obs", "record"),
    ("OBS — Streamer : démarrer / arrêter", "obs", "stream"),
    ("OBS — Couper ou rétablir un son (mute)", "obs", "mute"),
    ("OBS — Volume d'une source (fader/knob)", "obs", "volume"),
    ("OBS — Sauver le replay", "obs", "replay"),
    ("Son — Régler Voicemeter (fader, knob, bouton)", "voicemeeter", None),
    ("Son — Lire un fichier .wav / .mp3", "audio", None),
    ("Lumière — Allumer / éteindre (bouton)", "lampe", "onoff"),
    ("Lumière — Luminosité", "lampe", "luminosite"),
    ("Lumière — Température du blanc", "lampe", "temperature"),
    ("Lumière — Couleur", "lampe", "couleur"),
    ("Lumière — Saturation", "lampe", "saturation"),
    ("Home Assistant — Scène", "home_assistant_scene", None),
    ("Home Assistant — Script", "home_assistant_script", None),
    ("Home Assistant — Service", "home_assistant_service", None),
    ("Ouvrir un programme", "launch_exe", None),
    ("Ouvrir une disquette Ziskbit (.cfg)", "disquette", None),
    ("Ouvrir un site web", "url", None),
    ("Envoyer un raccourci clavier", "hotkey", None),
    ("Exécuter une commande Windows", "commande", None),
    ("Ne rien faire (contrôle libre)", "none", None),
]

# Pastilles : pictogramme affiché sur la vignette à l'écran pour CE mapping.
# (libellé dans la liste déroulante, emoji stocké dans le champ « picto » ;
#  chaîne vide = pictogramme automatique selon le type d'action)
CHOIX_PASTILLE = [
    ("Auto (selon l'action)", ""),
    ("🎚️ Fader / volume", "🎚️"),
    ("🎛️ Knob / réglage", "🎛️"),
    ("💡 Lumière", "💡"),
    ("🎤 Micro", "🎤"),
    ("🚀 Programme", "🚀"),
    ("🎮 Disquette", "🎮"),
    ("🎥 OBS", "🎥"),
    ("⌨️ Raccourci clavier", "⌨️"),
    ("🌐 Site web", "🌐"),
    ("⚙️ Commande", "⚙️"),
    ("🔊 Volume", "🔊"),
    ("🔇 Muet", "🔇"),
    ("⏺ Enregistrement", "⏺"),
    ("🎨 Couleur", "🎨"),
    ("🌡️ Température", "🌡️"),
    ("🖥️ Écran / PC", "🖥️"),
    ("🎵 Musique", "🎵"),
    ("⏰ Minuteur", "⏰"),
    ("🔔 Notification", "🔔"),
]

MOTS_CLES_PORTS = {
    "m-audio-trigger-finger-pro": ("trigger", "m-audio"),
    "arturia-keylab-essential-49-mk4": ("keylab", "arturia"),
}

_spec = importlib.util.spec_from_file_location("midi_nexus", CHEMIN_SERVICE)
midi_nexus = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(midi_nexus)


def appareil_du_port(nom_port: str):
    bas = nom_port.lower()
    for identifiant, mots in MOTS_CLES_PORTS.items():
        if any(mot in bas for mot in mots):
            return identifiant
    return None


def charger_layouts() -> dict:
    layouts = {}
    for identifiant in midi_nexus._APPAREILS:
        chemin = DOSSIER / "layouts" / f"{identifiant}.json"
        try:
            layouts[identifiant] = json.loads(chemin.read_text(encoding="utf-8-sig"))
        except Exception:
            layouts[identifiant] = {"device_id": identifiant, "name": identifiant, "controls": []}
    return layouts


def _round_points(x1, y1, x2, y2, radius):
    # Shim local : coins légèrement arrondis (8 points), contrairement à
    # ui_commun.points_arrondi (coins pleinement ronds). Utilisé par
    # _polygone_arrondi() pour dessiner le corps du contrôleur.
    return x1 + radius, y1, x2 - radius, y1, x2, y1 + radius, x2, y2 - radius, \
        x2 - radius, y2, x1 + radius, y2, x1, y2 - radius, x1, y1 + radius


# Palette façon pads RVB du Trigger Finger Pro (rouge, bleu, vert, ambre...)
PALETTE_PADS = ["#d84343", "#3b63d8", "#3fae4a", "#e0912f", "#42c8c0", "#c8409a", "#d8d040", "#8a5ad8"]
# Palette proposée pour recopier une couleur de pad du matériel
PALETTE_MATERIEL = ["#d84343", "#e0912f", "#d8d040", "#3fae4a", "#42c8c0", "#3b63d8",
                    "#8a5ad8", "#c8409a", "#f0f0f0", "#9aa1b0", "#20242c", "#0a0c10"]
CORPS_FOND = "#23262e"
CORPS_BORD = "#0f1116"

# Libellés courts affichés en overlay sous les contrôles mappés.
LIBELLES_COURTS = {
    "launch_exe": "EXE", "disquette": "CFG", "audio": "Son", "url": "Web",
    "hotkey": "Touches", "commande": "Cmd", "voicemeeter": "VM", "obs": "OBS",
}
VUE_CONTROLEUR = "Mappings du contrôleur"


def _rangee_repliable(frame, espace=8, dessous=4):
    """Range des widgets sans débordement, avec des colonnes de largeur égale.

    Le helper général d'interface utilise les largeurs demandées par colonne ;
    avec des boutons de textes différents, cela déborde sur petit écran. Ici,
    la largeur de cellule est recalculée à partir de la largeur réelle du frame.
    """
    widgets = []

    def relayer(_event=None):
        largeur = frame.winfo_width()
        if largeur < 40 or not widgets:
            return
        cellule = max(1, max(w.winfo_reqwidth() for w in widgets))
        colonnes = min(len(widgets), max(1, int(largeur / (cellule + espace))))
        for colonne in range(32):
            frame.grid_columnconfigure(colonne, minsize=0, weight=0)
        for colonne in range(colonnes):
            frame.grid_columnconfigure(colonne, minsize=cellule)
        for indice, widget in enumerate(widgets):
            widget.grid(row=indice // colonnes, column=indice % colonnes,
                        sticky="w", padx=(0, espace), pady=(0, dessous))

    frame.bind("<Configure>", relayer)

    def ajouter(widget):
        widgets.append(widget)
        try:
            frame.after_idle(relayer)
        except Exception:
            pass

    return ajouter


class EtatPartage:
    """État commun aux deux fenêtres (une par contrôleur physique).

    Le deck, l'état du service, le mode apprentissage et les flashes de clic
    sont partagés ; chaque fenêtre garde son éditeur et son journal.
    """

    def __init__(self):
        self.deck = midi_nexus.charger_deck()
        self.dernier_etat = {}
        self.service_proc = None
        self.apprentissage = False
        self._flash_clic = {}
        self.fenetres = []
        self.maitre = None            # tk.Tk caché : survit à chaque volet

    def redessiner(self):
        for fen in self.fenetres:
            fen.redessiner()

    def statut(self, texte, couleur):
        for fen in self.fenetres:
            fen.statut.config(text=texte, fg=couleur)

    def maj_boutons_learn(self):
        for fen in self.fenetres:
            if fen.apprentissage:
                fen.bouton_learn.set_text("Apprentissage... (touche un pad)")
                fen.bouton_learn.variant = "vert"
            else:
                fen.bouton_learn.set_text("Apprendre un contrôle (MIDI Learn)")
                fen.bouton_learn.variant = "accent"
            fen.bouton_learn._paint(False)

    def deck_layouts(self) -> list:
        """Identifiants des contrôleurs, dans l'ordre des layouts chargés."""
        return list(charger_layouts().keys())

    def geometries_sauvegardees(self):
        """Positions et tailles des volets mémorisées à la fermeture."""
        try:
            donnees = json.loads(FICHIER_GEOMETRIE.read_text(encoding="utf-8"))
            return donnees if isinstance(donnees, dict) else {}
        except Exception:
            return {}

    def sauvegarder_geometrie_cle(self, cle, fenetre):
        """Mémorise la géométrie d'une fenêtre sous une clé stable."""
        try:
            geometries = self.geometries_sauvegardees()
            geometries[cle] = fenetre.winfo_geometry()
            FICHIER_GEOMETRIE.write_text(
                json.dumps(geometries, ensure_ascii=False, indent=2),
                encoding="utf-8")
        except Exception:
            pass

    def sauvegarder_geometrie(self, fen):
        """Mémorise la position et la taille du volet avant de le fermer,
        pour les retrouver à la réouverture."""
        self.sauvegarder_geometrie_cle(fen.identifiant, fen.fenetre)

    def geometrie_adaptee(self, fenetre, geo, minsize=(240, 120)):
        """Bornes une géométrie enregistrée à l'écran courant."""
        try:
            correspondance = re.match(r"^(\d+)x(\d+)(.*)$", geo)
            if not correspondance:
                return geo
            ecran_w = fenetre.winfo_screenwidth()
            ecran_h = fenetre.winfo_screenheight()
            largeur = max(minsize[0], min(
                int(correspondance.group(1)), max(minsize[0], ecran_w - 20)))
            hauteur = max(minsize[1], min(
                int(correspondance.group(2)), max(minsize[1], ecran_h - 60)))
            suffixe = correspondance.group(3)
            position = re.match(r"^([+-]\d+)([+-]\d+)$", suffixe)
            if position:
                x = int(position.group(1))
                y = int(position.group(2))
                x = max(0, min(x, max(0, ecran_w - largeur - 10)))
                y = max(0, min(y, max(0, ecran_h - hauteur - 10)))
                suffixe = f"{x:+d}{y:+d}"
            return f"{largeur}x{hauteur}{suffixe}"
        except Exception:
            return geo

    def geometry_volets(self, fenetre, cle, largeur, hauteur, minsize=(360, 360)):
        """Restaure une géométrie et la sauvegarde à la fermeture.

        Les fenêtres secondaires utilisent le même fichier que les volets
        principaux, avec des clés préfixées pour ne pas les confondre.
        """
        fenetre.minsize(*minsize)
        geometries = self.geometries_sauvegardees()
        geo = geometries.get(cle)
        restaure = bool(geo)
        if geo:
            try:
                fenetre.geometry(self.geometrie_adaptee(fenetre, geo, minsize))
            except Exception:
                restaure = False
                geo = None
        if not geo:
            defaut = self.geometrie_adaptee(
                fenetre, f"{int(largeur)}x{int(hauteur)}", minsize)
            fenetre.geometry(defaut)

        def memoriser(_event=None):
            try:
                # Pendant <Destroy>, winfo_exists() vaut déjà 0 alors que
                # winfo_geometry() donne encore la dernière géométrie.
                self.sauvegarder_geometrie_cle(cle, fenetre)
            except Exception:
                pass

        fenetre.bind("<Destroy>", memoriser, add="+")
        return restaure

    def fermer_volet(self, fen):
        """Ferme UN SEUL volet (le sien et ses Paramètres), sans toucher
        aux autres contrôleurs. Le processus ne s'arrête que quand le
        dernier volet est fermé."""
        self.sauvegarder_geometrie(fen)
        if fen in self.fenetres:
            self.fenetres.remove(fen)
        try:
            fen.fenetre_parametres.destroy()
        except Exception:
            pass
        try:
            fen.fenetre.destroy()
        except Exception:
            pass
        if not self.fenetres and self.maitre is not None:
            self.maitre.destroy()

    def fermer_tout(self):
        for fen in self.fenetres:
            self.sauvegarder_geometrie(fen)
            try:
                fen.deck = midi_nexus.charger_deck()
            except Exception:
                pass
        if self.fenetres:
            self.fenetres[0].root.destroy()


def _nettoyer_photo_tfp(image):
    """La photo du Trigger Finger Pro a un fond blanc autour du hardware
    (marges, coins arrondis, liseré d'ombre) : le rendre transparent pour
    que la fenêtre n'affiche que le matériel, sans bandes blanches. Seuls
    les pixels blancs CONNECTÉS au bord sont effacés — les blancs du
    hardware lui-même (labels des pads, texte…) sont préservés."""
    from collections import deque
    W, H = image.size
    px = image.load()
    alpha = Image.new("L", (W, H), 255)
    ap = alpha.load()

    def blanc(x, y):
        c = px[x, y]
        return c[0] > 244 and c[1] > 244 and c[2] > 244

    file = deque()
    for x in range(W):
        for y in (0, H - 1):
            if blanc(x, y) and ap[x, y]:
                ap[x, y] = 0
                file.append((x, y))
    for y in range(H):
        for x in (0, W - 1):
            if blanc(x, y) and ap[x, y]:
                ap[x, y] = 0
                file.append((x, y))
    while file:
        x, y = file.popleft()
        for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
            if 0 <= nx < W and 0 <= ny < H and ap[nx, ny] and blanc(nx, ny):
                ap[nx, ny] = 0
                file.append((nx, ny))
    image.putalpha(alpha)
    return image


class VoletMidi:
    """Fenêtre d'un contrôleur : photo réelle, éditeur d'action et journal.

    Deux fenêtres existent côte à côte (une M-Audio, une Arturia) ; elles
    partagent deck et service via `partage` (EtatPartage).
    """

    def __init__(self, root: tk.Tk, identifiant_appareil: str, partage: EtatPartage):
        self.root = root
        self.identifiant = identifiant_appareil
        self.partage = partage
        self.layouts = charger_layouts()
        self.layout = self.layouts.get(identifiant_appareil, {"controls": []})
        self.controle_actif = None
        self.panels_appareils = []
        self.panneau_editeur = None
        self._cache_photos = {}
        # Noms techniques des lampes choisies pour l'action MIDI. Liste vide =
        # toutes les lampes (comportement des anciens mappings).
        self.lampes_selectionnees = []
        self._lampes_labels = {}

        nom = self.layout.get("name") or identifiant_appareil
        root.title(f"Ziskbit · MIDI — {nom}")
        root.configure(bg=BG)
        # Minsize adaptée au ratio : le verrou de ratio (_ajuster_hauteur_fenetre)
        # doit toujours pouvoir atteindre sa cible, sinon le gestionnaire de
        # fenêtres la borne et la correction boucle sur elle-même.
        _ratio = max(0.5, float(self.layout.get("aspect_ratio", 3.0)))
        root.minsize(240, max(120, int(240 / _ratio)))
        _iconer(root, "ziskbit-midi.ico", "Ziskbit.MIDI")

        # Bandeau Windows supprimé : seule la photo du matériel apparaît.
        # Clic-droit sur une zone vide : menu (Paramètres / Fermer) ;
        # glisser au bouton droit ou milieu : déplacer la fenêtre ;
        # Alt+F4 : fermer le volet.
        root.overrideredirect(True)
        root.bind("<Alt-F4>", lambda _e: self.partage.fermer_volet(self))
        self._menu_volet = tk.Menu(root, tearoff=0, font=("Segoe UI", 9))
        self._menu_volet.add_command(label="Paramètres…",
                                     command=self.ouvrir_parametres)
        self._menu_volet.add_separator()
        self._menu_volet.add_command(label="Réduire",
                                     command=self.root.iconify)
        self._menu_volet.add_command(label="Agrandir / Restaurer",
                                     command=self._basculer_agrandi)
        self._menu_volet.add_command(label="Fermer le volet",
                                     command=lambda: self.partage.fermer_volet(self))
        self._glisser = None

        # Le volet EST la photo : le canvas est posé directement sur la
        # fenêtre — ni scrollbar, ni frame, aucune bordure autour.
        parent = root
        self.corps = parent          # racine (compat mesures responsive)
        self.fenetre = root          # Toplevel/racine de CE volet
        self._construire(parent)

        # Fenêtre Paramètres séparée : sortie, port, éditeur de
        # mapping, journal. Construite MASQUÉE : les panneaux arrondis y
        # mesurent leur contenu seulement une fois affichés — on les
        # rafraîchit donc au premier affichage (voir _raffraichir_panneaux).
        self._panneaux_parametres = []
        self.fenetre_parametres = tk.Toplevel(root)
        self.fenetre_parametres.title(f"Ziskbit · MIDI — Paramètres — {nom}")
        self.fenetre_parametres.configure(bg=BG)
        self.fenetre_parametres.withdraw()
        _iconer(self.fenetre_parametres, "ziskbit-midi.ico", "Ziskbit.MIDI")
        self._cle_geometrie_parametres = f"parametres:{identifiant_appareil}"
        self._parametres_geometrie_restauree = self.partage.geometry_volets(
            self.fenetre_parametres, self._cle_geometrie_parametres,
            860, 1260, minsize=(360, 480))
        def masquer_parametres():
            self.partage.sauvegarder_geometrie_cle(
                self._cle_geometrie_parametres, self.fenetre_parametres)
            self.fenetre_parametres.withdraw()
        self.fenetre_parametres.protocol("WM_DELETE_WINDOW", masquer_parametres)
        self._construire_parametres(interface.volet_defilant(self.fenetre_parametres))
        # Construits masqués, les RoundedPanel restent à leur hauteur de
        # création : au premier mapage (et à chaque réouverture), on
        # redéclenche leur mesure pour qu'ils épousent leur contenu.
        self._collecter_panneaux_parametres()
        self.fenetre_parametres.bind("<Map>", self._raffraichir_panneaux_parametres)

    def _collecter_panneaux_parametres(self):
        """Repère tous les RoundedPanel de la fenêtre Paramètres (construits
        masqués, ils ne se mesurent pas seuls tant qu'ils ne sont pas vus)."""
        self._panneaux_parametres = []
        pile = list(self.fenetre_parametres.winfo_children())
        while pile:
            w = pile.pop()
            if isinstance(w, RoundedPanel):
                self._panneaux_parametres.append(w)
            pile.extend(w.winfo_children())

    def _raffraichir_panneaux_parametres(self, _event=None):
        """Redéclenche la mesure de chaque panneau : hauteur du canvas = la
        hauteur réelle de son contenu (sinon il reste collé à sa hauteur de
        création, ~40 px, et l'éditeur paraît tronqué/vide)."""
        def ajuste():
            for panneau in self._panneaux_parametres:
                try:
                    panneau._content_resize()
                except Exception:
                    pass
        self.fenetre_parametres.after_idle(ajuste)

    def ouvrir_parametres(self):
        """Affiche la fenêtre Paramètres sans écraser sa géométrie restaurée."""
        fen = self.fenetre_parametres
        if ((fen.state() == "withdrawn" or not fen.winfo_ismapped())
                and not getattr(fen, "_geo_affichee", False)):
            if not self._parametres_geometrie_restauree:
                h = max(480, min(1260, fen.winfo_screenheight() - 90))
                largeur = max(360, min(860, fen.winfo_screenwidth() - 40))
                fen.geometry(f"{largeur}x{h}")
                try:
                    x = self.root.winfo_x() + self.root.winfo_width() + 20
                    y = max(10, self.root.winfo_y())
                    ecran_w = fen.winfo_screenwidth()
                    x = max(5, min(x, ecran_w - largeur - 20))
                    fen.geometry(f"{largeur}x{h}+{x}+{y}")
                except Exception:
                    pass
            fen._geo_affichee = True
        fen.deiconify()
        fen.lift()
        self._raffraichir_panneaux_parametres()
        try:
            fen.focus_set()
        except Exception:
            pass

    def hauteur_hors_photo(self) -> int:
        """Hauteur du contenu SAUF la photo — 0 : le volet principal ne
        contient plus que le canvas (la bande de légende est dessinée
        DANS le canvas, la fenêtre Paramètres porte tout le reste)."""
        return 0

    # Délégation de l'état partagé ------------------------------------------

    @property
    def deck(self):
        return self.partage.deck

    @deck.setter
    def deck(self, valeur):
        self.partage.deck = valeur

    @property
    def dernier_etat(self):
        return self.partage.dernier_etat

    @dernier_etat.setter
    def dernier_etat(self, valeur):
        self.partage.dernier_etat = valeur

    @property
    def service_proc(self):
        return self.partage.service_proc

    @service_proc.setter
    def service_proc(self, valeur):
        self.partage.service_proc = valeur

    @property
    def apprentissage(self):
        return self.partage.apprentissage

    @apprentissage.setter
    def apprentissage(self, valeur):
        self.partage.apprentissage = valeur

    @property
    def _flash_clic(self):
        return self.partage._flash_clic

    def redessiner(self):
        """Redessine LES CANVAS DE CETTE fenêtre (appelé par EtatPartage.redessiner)."""
        for cv in self.panels_appareils:
            self._dessiner_appareil(cv)

    # ------------------------------------------------------------------
    # Construction de l'interface
    # ------------------------------------------------------------------

    def _construire(self, parent):
        """Volet principal = STRICTEMENT la photo du matériel.

        Aucun panneau, aucune marge : la fenêtre fait la taille de l'image,
        redimensionnable en respectant son ratio (_ajuster_hauteur_fenetre).
        Statut, boutons, réglages et journal vivent dans la fenêtre
        Paramètres."""
        self._volet_appareil(parent, self.identifiant, self.layout)
        self.root.bind("<Configure>", self._ajuster_hauteur_fenetre)

    def _construire_parametres(self, parent):
        """Fenêtre Paramètres : statut, boutons, sortie, port,
        éditeur d'action et journal en direct."""
        self._entete(parent)
        self._bande_controles(parent)
        self._editeur(parent)
        self._journal_panel(parent)

    def _entete(self, parent):
        entete = RoundedPanel(parent)
        entete.pack(fill="x", padx=18, pady=(18, 8))
        c = entete.content
        nom = self.layout.get("name") or self.identifiant
        tk.Label(c, text=f"MIDI — {nom}", bg=PANEL, fg=TEXT,
                 font=("Segoe UI Semibold", 15)).pack(anchor="w")
        self.statut = tk.Label(c, text="Vérification du service...", bg=PANEL, fg=MUTED,
                               font=("Segoe UI", 9), anchor="w", justify="left")
        self.statut.pack(anchor="w", pady=(4, 8))
        interface.texte_fluide(self.statut)
        boutons = tk.Frame(c, bg=PANEL)
        boutons.pack(anchor="w", fill="x")
        ajouter_bouton = _rangee_repliable(boutons)
        self.bouton_service = PillButton(boutons, "Arrêter le service", self._basculer_service, "quiet")
        ajouter_bouton(self.bouton_service)
        self.bouton_actualiser = PillButton(boutons, "Actualiser le matériel", self._actualiser_materiel, "quiet")
        ajouter_bouton(self.bouton_actualiser)
        self.bouton_guide = PillButton(boutons, "Guide", self._ouvrir_guide, "quiet")
        ajouter_bouton(self.bouton_guide)
        self.bouton_parametres = PillButton(boutons, "Paramètres de mapping…", self.ouvrir_parametres, "quiet")
        ajouter_bouton(self.bouton_parametres)
        self.bouton_pastilles = PillButton(boutons, "Pastilles…", self._fenetre_pastilles, "quiet")
        ajouter_bouton(self.bouton_pastilles)
        self.bouton_gigue = PillButton(boutons, "Fiabilité knobs…", self._fenetre_gigue, "quiet")
        ajouter_bouton(self.bouton_gigue)
        self.bouton_learn = PillButton(boutons, "Apprendre un contrôle (MIDI Learn)", self._basculer_learn, "accent")
        ajouter_bouton(self.bouton_learn)
        note_learn = tk.Label(c, text="Touche un contrôle : il est capté au vol, puis tu choisis son action.",
                              bg=PANEL, fg=MUTED, font=("Segoe UI", 8))
        note_learn.pack(anchor="w", pady=(6, 0))
        interface.texte_fluide(note_learn)

    def _bande_controles(self, parent):
        bande = RoundedPanel(parent)
        bande.pack(fill="x", padx=18, pady=8)
        c = bande.content
        note_profils = tk.Label(c, text="Les profils OBS/DAW s'activent tout seuls quand l'application est au premier plan.",
                                bg=PANEL, fg=MUTED, font=("Segoe UI", 8))
        note_profils.pack(anchor="w", pady=(6, 0))
        interface.texte_fluide(note_profils)
        # Libellé au-dessus du champ : le combobox prend toute la largeur
        # disponible au lieu d'imposer sa largeur de 36 caractères.
        ligne_sortie = tk.Frame(c, bg=PANEL)
        ligne_sortie.pack(fill="x", pady=(8, 0))
        tk.Label(ligne_sortie, text="Sortie MIDI (FL Studio, DAW…) :", bg=PANEL, fg=TEXT,
                 font=("Segoe UI Semibold", 10)).pack(anchor="w", pady=(0, 2))
        self.combo_sortie = ttk.Combobox(ligne_sortie, state="readonly", width=12)
        self.combo_sortie.pack(fill="x", expand=True)
        self.combo_sortie.bind("<<ComboboxSelected>>", self._choisir_sortie)
        note_sortie = tk.Label(c, text="Choisis un port loopMIDI : le DAW reçoit tout en parallèle des mappings Ziskbit.",
                               bg=PANEL, fg=MUTED, font=("Segoe UI", 8))
        note_sortie.pack(anchor="w", pady=(4, 0))
        interface.texte_fluide(note_sortie)
        ligne_port = tk.Frame(c, bg=PANEL)
        ligne_port.pack(fill="x", pady=(8, 0))
        tk.Label(ligne_port, text="Port MIDI de ce contrôleur :", bg=PANEL, fg=TEXT,
                 font=("Segoe UI Semibold", 10)).pack(anchor="w", pady=(0, 2))
        self.combo_port = ttk.Combobox(ligne_port, state="readonly", width=12)
        self.combo_port.pack(fill="x", expand=True)
        self.combo_port.bind("<<ComboboxSelected>>", self._choisir_port_appareil)
        note_port = tk.Label(c, text="Laisse « automatique », sauf si le contrôleur arrive sur un port inattendu.",
                             bg=PANEL, fg=MUTED, font=("Segoe UI", 8))
        note_port.pack(anchor="w", pady=(4, 0))
        interface.texte_fluide(note_port)

    def _volet_appareil(self, parent, identifiant, layout):
        """Le contrôleur, SANS panneau ni marge : le canvas occupe toute la
        fenêtre, la photo toute la largeur, jusqu'au dernier pixel (aucune
        bande sous la photo : les libellés sont posés sur l'image)."""
        hauteur_legende = 0
        ratio = float(layout.get("aspect_ratio", 3.0))
        canvas = tk.Canvas(parent, bg=BG, bd=0, highlightthickness=0, height=200)
        canvas.pack(fill="both", expand=True)
        canvas.hauteur_legende = hauteur_legende
        canvas.identifiant = identifiant
        canvas.ratio = ratio
        canvas.items = {}
        canvas.bind("<Configure>", lambda event, cv=canvas: self._dessiner_appareil(cv))
        canvas.bind("<ButtonPress-1>", lambda event, cv=canvas: self._press_gauche(event, cv))
        canvas.bind("<B1-Motion>", self._glisser_volet)
        canvas.bind("<ButtonRelease-1>", lambda event, cv=canvas: self._fin_glisser(event, cv))
        canvas.bind("<ButtonPress-3>", lambda event, cv=canvas: self._debut_glisser(event))
        canvas.bind("<ButtonPress-2>", lambda event, cv=canvas: self._debut_glisser(event))
        canvas.bind("<B3-Motion>", self._glisser_volet)
        canvas.bind("<B2-Motion>", self._glisser_volet)
        canvas.bind("<ButtonRelease-3>", lambda event, cv=canvas: self._fin_glisser(event, cv))
        canvas.bind("<ButtonRelease-2>", lambda event, cv=canvas: self._fin_glisser(event, cv))
        self.panels_appareils.append(canvas)

    def _ajuster_hauteur_fenetre(self, _event=None):
        """Verrou de ratio : la fenêtre suit la forme du matériel.

        Hauteur de la fenêtre = photo (largeur / ratio) + bande de légende +
        barre de titre. Appelé au redimensionnement et après chaque redessin ;
        se corrige en silence si l'utilisateur a forcé une autre hauteur.
        """
        try:
            if not self.panels_appareils or not self.root.winfo_ismapped():
                return
            if getattr(self, "_geo_restaure", False):
                # Restauration de géométrie en cours : ne pas recaler la
                # hauteur sur une largeur pas encore effective.
                return
            cv = self.panels_appareils[0]
            chrome = max(0, self.root.winfo_rooty() - self.root.winfo_y())
            cible = int(cv.cget("height")) + chrome
            if cible < 120:
                return
            if abs(self.root.winfo_height() - cible) > 2:
                self.root.geometry("%dx%d" % (self.root.winfo_width(), cible))
        except Exception:
            pass

    def _polygone_arrondi(self, canvas, x1, y1, x2, y2, rayon):
        return canvas.create_polygon(_round_points(x1, y1, x2, y2, max(2, rayon)),
                                     fill=CORPS_FOND, outline="", smooth=True)

    def _dessiner_appareil(self, canvas):
        """Dessine le contrôleur : photo réelle + surcouches réactives si
        Pillow est disponible, sinon dessin vectoriel de secours."""
        canvas.delete("all")
        canvas.items = {}
        canvas.hotspots = {}
        largeur = canvas.winfo_width()
        if largeur < 20:
            return
        layout = self.layouts[canvas.identifiant]
        photo = layout.get("photo")
        if photo and ImageTk is not None:
            self._dessiner_appareil_photo(canvas, layout, photo)
        else:
            self._dessiner_appareil_vectoriel(canvas)
        # La hauteur de la fenêtre suit la nouvelle taille du canvas
        # (verrou de ratio, voir _ajuster_hauteur_fenetre).
        self.root.after_idle(self._ajuster_hauteur_fenetre)

    def _photo_base(self, identifiant, chemin):
        """Photo de référence dont les pistes de faders sont effacées : le fond
        du panneau est reconstitué par échantillonnage de part et d'autre de la
        piste. Les curseurs visibles sont donc uniquement les curseurs animés
        dessinés par-dessus — plus jamais le curseur fixe de la photo."""
        cache = getattr(self, "_cache_base", None)
        if cache is None:
            cache = self._cache_base = {}
        if identifiant in cache:
            return cache[identifiant]
        image = Image.open(chemin).convert("RGBA")
        W, H = image.size
        layout = charger_layouts().get(identifiant) or {}
        px = image.load()
        controles_faders = [
            c for c in layout.get("controls", [])
            if c.get("kind") == "fader"
            and not str(c.get("group", "")).startswith("wheels")
        ]
        if controles_faders and "m-audio" not in str(identifiant):
            # Arturia : les curseurs d'origine de la photo sont bien plus
            # larges que la piste (rect du layout) — un effacement étroit
            # en dégradé horizontal laisse des halos blancs et des traces
            # floues (« pixelisé »). On efface large (curseurs compris) et
            # on remplit d'une couleur de panneau UNIE, échantillonnée sur
            # le bandeau net juste au-dessus des faders. Les pistes et les
            # curseurs animés sont redessinés par-dessus par le volet.
            rects = []
            for ctrl in controles_faders:
                r = ctrl.get("rect") or {}
                rects.append((
                    max(3, int(r.get("x", 0) * W)),
                    max(0, int(r.get("y", 0) * H) - 1),
                    min(W - 4, int((r.get("x", 0) + r.get("w", 0)) * W)),
                    min(H - 1, int((r.get("y", 0) + r.get("h", 0)) * H) + 5),
                ))
            gauche_zone = min(r[0] for r in rects)
            droite_zone = max(r[2] for r in rects)
            haut_zone = min(r[1] for r in rects)
            echantillons = [
                px[xx, yy]
                for yy in range(max(0, haut_zone - 16), max(1, haut_zone - 4))
                for xx in range(gauche_zone, droite_zone, 3)
            ]
            if echantillons:
                fond = tuple(int(statistics.median(c[i] for c in echantillons))
                             for i in range(3)) + (255,)
            else:
                fond = (238, 238, 236, 255)
            for (x0, y0, x1, y1) in rects:
                larg = x1 - x0
                gd = max(0, x0 - int(larg * 0.55))
                dd = min(W, x1 + int(larg * 0.55))
                for yy in range(y0, y1 + 1):
                    for xx in range(gd, dd):
                        px[xx, yy] = fond
        else:
            for ctrl in controles_faders:
                r = ctrl.get("rect") or {}
                x0 = max(3, int(r.get("x", 0) * W))
                x1 = min(W - 4, int((r.get("x", 0) + r.get("w", 0)) * W))
                y0 = max(0, int(r.get("y", 0) * H) - 1)
                # +5 : emporte les petites graduations sous la piste (TFP) sans
                # toucher aux éléments plus bas (boutons, touches du clavier...).
                y1 = min(H - 1, int((r.get("y", 0) + r.get("h", 0)) * H) + 5)
                # Zone d'effacement volontairement étroite : au-delà, la photo
                # contient des lignes structurelles (couture du panneau à gauche
                # du fader 1, liseré du bloc CONTROL BANK à droite du fader 4)
                # qu'il faut préserver.
                gd = max(0, x0 - 2)
                dd = min(W, x1 + 3)
                for yy in range(y0, y1 + 1):
                    echantillons_g = [px[max(0, x0 - 6 + i), yy] for i in range(4)]
                    echantillons_d = [px[min(W - 1, x1 + 3 + i), yy] for i in range(4)]
                    # Médiane des 4 canaux R,V,B séparément : un pixel isolé
                    # (poussière, liseré) ne fausse pas la couleur de référence.
                    gauche = tuple(int(statistics.median(c[i] for c in echantillons_g)) for i in range(3))
                    droite = tuple(int(statistics.median(c[i] for c in echantillons_d)) for i in range(3))
                    lum_g = sum(gauche) // 3
                    lum_d = sum(droite) // 3
                    for xx in range(gd, dd):
                        if abs(lum_g - lum_d) > 20:
                            # Un des deux côtés touche un élément sombre : on
                            # s'appuie sur l'autre seul au lieu d'interpoler vers
                            # une couleur fausse.
                            c = gauche if lum_g >= lum_d else droite
                            px[xx, yy] = (c[0], c[1], c[2], 255)
                            continue
                        t = (xx - gd) / max(1, dd - gd)
                        px[xx, yy] = (
                            int(gauche[0] * (1 - t) + droite[0] * t),
                            int(gauche[1] * (1 - t) + droite[1] * t),
                            int(gauche[2] * (1 - t) + droite[2] * t),
                            255,
                        )
        if "m-audio" in str(identifiant):
            image = _nettoyer_photo_tfp(image)
        cache[identifiant] = image
        return image

    def _image_photo(self, identifiant, relatif, largeur_cible, hauteur_cible):
        """Photo mise à l'échelle de la zone (mise en cache)."""
        cle = (identifiant, largeur_cible, hauteur_cible)
        if cle in self._cache_photos:
            return self._cache_photos[cle]
        chemin = DOSSIER / relatif
        try:
            image = self._photo_base(identifiant, chemin)
            image = image.resize((largeur_cible, hauteur_cible), Image.LANCZOS)
            photo_tk = ImageTk.PhotoImage(image)
        except Exception as exc:
            midi_nexus.journaliser(f"photo du contrôleur illisible ({relatif}) : {exc}", "erreur")
            return None
        # On ne remplace que les tailles de CE contrôleur : l'autre appareil
        # garde sa PhotoImage référencée (sinon son image devient blanche).
        for ancienne in [c for c in self._cache_photos if c[0] == identifiant]:
            del self._cache_photos[ancienne]
        self._cache_photos[cle] = photo_tk
        return photo_tk

    def _dessiner_appareil_photo(self, canvas, layout, relatif):
        controls = layout.get("controls", [])
        ratio = float(layout.get("aspect_ratio", 3.0))
        largeur = canvas.winfo_width()
        h_controles = max(80, int(largeur / ratio))
        hauteur = h_controles + canvas.hauteur_legende
        if abs(int(canvas.cget("height")) - hauteur) > 2:
            canvas.configure(height=hauteur)
            return
        marge = 0          # strictement le hardware : la photo borde la fenêtre
        # La photo remplit EXACTEMENT le canvas (largeur et hauteur réelles) :
        # aucun écart d'arrondi, donc aucun liseré du fond sous l'image —
        # l'écart éventuel de ratio (< 5 px) est invisible.
        largeur_utile = max(1, canvas.winfo_width())
        h_controles = max(1, canvas.winfo_height())
        est_tfp = "m-audio" in str(canvas.identifiant)
        couleurs_appareil = self.deck["appareils"].get(canvas.identifiant, {}).get("couleurs", {})
        activite = (self.dernier_etat.get("activite") or {}).get(canvas.identifiant, {})

        photo_tk = self._image_photo(canvas.identifiant, relatif, largeur_utile, h_controles)
        if photo_tk is None:
            self._dessiner_appareil_vectoriel(canvas)
            return
        canvas.create_image(marge, 0, anchor="nw", image=photo_tk)

        def geom(ctrl):
            rect = ctrl.get("rect") or {}
            x = marge + float(rect.get("x", 0)) * largeur_utile
            y = float(rect.get("y", 0)) * h_controles
            w = max(5, float(rect.get("w", 0.05)) * largeur_utile)
            h = max(5, float(rect.get("h", 0.05)) * h_controles)
            return x, y, w, h

        # Écran du contrôleur (layout « ecran ») : le LCD de la photo est
        # recouvert et réécrit en dynamique, dans son style d'origine.
        ecran = layout.get("ecran")
        if ecran:
            self._dessiner_ecran_photo(canvas, ecran, geom)

        def texte_valeur(tx, ty, niveau, bulle=False):
            """Valeur MIDI 0-127 pendant le mouvement ; bulle sombre optionnelle
            pour rester lisible posée sur la photo."""
            t = str(int(round(niveau * 127)))
            taille = max(9, round(largeur_utile / 100))
            if bulle:
                demi_l = len(t) * taille * 0.62 / 2 + taille * 0.6
                demi_h = taille * 0.85
                pastille = self._polygone_arrondi(
                    canvas, tx - demi_l, ty - demi_h, tx + demi_l, ty + demi_h,
                    min(6, demi_h))
                canvas.itemconfig(pastille, fill="#14171d", outline="#6ef0dd")
            canvas.create_text(tx + 1, ty + 1, text=t, fill="#0e1116",
                               font=("Segoe UI", taille, "bold"))
            canvas.create_text(tx, ty, text=t, fill="#ffffff",
                               font=("Segoe UI", taille, "bold"))

        def etiquette_action(tx, ty, texte):
            """Libellé de l'action mappée, sous le contrôle, lisible sur la photo."""
            taille = max(8, round(largeur_utile / 130))
            canvas.create_text(tx + 1, ty + 1, text=texte, fill="#0e1116",
                               font=("Segoe UI", taille, "bold"))
            canvas.create_text(tx, ty, text=texte, fill="#6ef0dd",
                               font=("Segoe UI", taille, "bold"))

        for ctrl in controls:
            genre = str(ctrl.get("kind", ""))
            groupe = str(ctrl.get("group", ""))
            identifiant_ctrl = ctrl.get("id")
            x, y, w, h = geom(ctrl)
            canvas.hotspots[identifiant_ctrl] = (x + w / 2, y + h / 2, w / 2, h / 2)
            if genre == "key" or groupe.startswith("keys"):
                continue  # la photo montre déjà les touches
            info = activite.get(identifiant_ctrl) or {}
            valeur = info.get("valeur")
            frais = self._controle_frais(canvas.identifiant, identifiant_ctrl, info)
            entry_vue = self._entry_vue(identifiant_ctrl, canvas.identifiant)
            mappe = bool(midi_nexus.entry_valide(entry_vue))
            couleur_perso = couleurs_appareil.get(identifiant_ctrl)

            if genre == "pad":
                if frais:
                    # halo lumineux : double contour + remplissage clignotant
                    canvas.create_rectangle(x - 2, y - 2, x + w + 2, y + h + 2,
                                            fill="", outline="#ffffff", width=3)
                    canvas.create_rectangle(x, y, x + w, y + h, fill="#ffffff",
                                            outline="#ffffff", stipple="gray50")
                if couleur_perso and not frais:
                    canvas.create_rectangle(x, y, x + w, y + h, fill=couleur_perso,
                                            outline=couleur_perso, stipple="gray75")
                if mappe or frais or couleur_perso:
                    canvas.create_rectangle(x, y, x + w, y + h,
                                            fill="", outline="#ffffff" if frais else TEAL, width=2)
            elif genre == "fader":
                est_piste = not groupe.startswith("wheels")
                if est_piste:
                    # piste redessinée : la photo a été effacée à cet endroit ;
                    # fine et sombre, discrète sous les indicateurs de niveau
                    piste_l = w * (0.35 if est_tfp else 0.38)
                    piste = self._polygone_arrondi(canvas, x + w / 2 - piste_l / 2, y + 2,
                                                   x + w / 2 + piste_l / 2, y + h - 2,
                                                   min(4, piste_l / 2))
                    if est_tfp:
                        canvas.itemconfig(piste, fill="#101319", outline="#06080b")
                        canvas.create_line(x + w / 2 - piste_l / 2 + 2, y + 5,
                                           x + w / 2 - piste_l / 2 + 2, y + h - 5,
                                           fill="#262b33", width=1)
                    else:
                        canvas.itemconfig(piste, fill="#33363c", outline="#23262b")
                niveau = max(0.0, min(1.0, float(valeur))) if valeur is not None else None
                couleur = couleur_perso or TEAL
                if niveau is not None:
                    y_niveau = y + h - niveau * h
                    if frais:
                        # lueur de mouvement le long de la piste
                        canvas.create_line(x + w * 0.2, y_niveau, x + w * 0.8, y_niveau,
                                           fill=couleur, width=max(2, round(largeur_utile / 300)))
                    if est_piste:
                        if est_tfp:
                            cap_l = max(9.0, w * 0.5)
                            cap_h = max(9.0, h * 0.2)
                        else:
                            # curseur à peine plus large que la piste
                            cap_l = max(8.0, piste_l * 1.45)
                            cap_h = max(5.0, h * 0.12)
                        cx0 = x + w / 2 - cap_l / 2
                        cy0 = y_niveau - cap_h / 2
                        # ombre portée sous le curseur
                        canvas.create_line(cx0 + 1, cy0 + cap_h + 1, cx0 + cap_l, cy0 + cap_h + 1,
                                           fill="#000000", stipple="gray50", width=2)
                        corps = self._polygone_arrondi(canvas, cx0, cy0, cx0 + cap_l, cy0 + cap_h,
                                                       min(3, cap_h / 3))
                        if est_tfp:
                            canvas.itemconfig(corps, fill="#1a1d24", outline="#05070a")
                            canvas.create_line(cx0 + 1, cy0 + 1, cx0 + cap_l - 1, cy0 + 1,
                                               fill="#3d434e", width=1)
                            trait, ep_trait = (couleur_perso or "#f2f4f8"), max(2, round(cap_h * 0.12))
                        else:
                            canvas.itemconfig(corps, fill="#dfe2e7", outline="#9aa0ab")
                            canvas.create_line(cx0 + 1, cy0 + 1, cx0 + cap_l - 1, cy0 + 1,
                                               fill="#f6f7f9", width=1)
                            trait, ep_trait = (couleur_perso or "#20242c"), max(2, round(cap_h * 0.16))
                        # trait central du curseur, comme sur la photo
                        canvas.create_line(cx0 + 1, y_niveau, cx0 + cap_l - 1, y_niveau,
                                           fill=trait, width=ep_trait)
                    else:
                        # molettes : simple indicateur de niveau
                        canvas.create_line(x + w * 0.1, y_niveau, x + w * 0.9, y_niveau,
                                           fill=couleur, width=3)
                    if frais:
                        texte_valeur(x + w / 2, y - 9, niveau, bulle=True)
                if frais:
                    canvas.create_rectangle(x - 1, y - 1, x + w + 1, y + h + 1, fill="",
                                            outline="#ffffff", width=2)
            elif genre == "knob":
                couleur = couleur_perso or TEAL
                if valeur is None:
                    # pas encore de valeur reçue : cercle discret, pas d'arc trompeur
                    canvas.create_arc(x - 2, y - 2, x + w + 2, y + h + 2, start=125,
                                      extent=270, style="arc", outline="#8a919f", width=1)
                else:
                    niveau = max(0.0, min(1.0, float(valeur)))
                    canvas.create_arc(x - 2, y - 2, x + w + 2, y + h + 2, start=125,
                                      extent=-270 * niveau, style="arc", outline=couleur, width=3)
                    if frais:
                        texte_valeur(x + w / 2, y + h / 2, niveau, bulle=True)
                if frais:
                    canvas.create_oval(x - 1, y - 1, x + w + 1, y + h + 1,
                                       fill="", outline="#ffffff", width=3)
            else:
                if frais:
                    canvas.create_rectangle(x, y, x + w, y + h, fill="#ffffff",
                                            outline="#ffffff", stipple="gray50")
                if mappe and not frais:
                    canvas.create_rectangle(x, y, x + w, y + h, fill="", outline=TEAL, width=2)

            # Overlay : point teal = contrôle mappé (permanent, discret) ;
            # le libellé complet n'apparaît que sur le contrôle qu'on vient
            # de toucher — sur l'Arturia, faders et knobs sont si proches que
            # des libellés permanents se chevauchent et rendent la photo
            # illisible. La liste complète reste dans Paramètres.
            if mappe:
                canvas.create_oval(x + w - 3, y - 3, x + w + 3, y + 3,
                                   fill=TEAL, outline="#0e1116")
                if frais:
                    libelle = (str(entry_vue.get("titre") or "").strip()
                               or LIBELLES_COURTS.get(str(entry_vue.get("type") or ""), "Mappé"))
                    if len(libelle) > 22:
                        libelle = libelle[:21] + "…"
                    etiquette_action(x + w / 2, y + h + 10, libelle)

    def _dessiner_ecran_photo(self, canvas, rect, geom):
        """Réécrit l'écran LCD du contrôleur (rect « ecran » du layout) en
        dynamique, dans le style de l'affichage d'origine : mono cyan sur noir."""
        x, y, w, h = geom({"rect": rect})
        canvas.create_rectangle(x, y, x + w, y + h, fill="#04070b", outline="#0b1016")
        taille = max(8, int(h / 5.6))
        interligne = h / 3.9
        pas_caractere = taille * 0.60
        maxi = max(12, int((w - taille) / pas_caractere))
        for indice, ligne in enumerate(self._textes_ecran()):
            yy = y + (indice + 0.5) * interligne
            ligne = ligne[:maxi]
            # léger décalage sombre : effet de profondeur des pixels LCD
            canvas.create_text(x + taille * 0.6 + 1, yy + 1, text=ligne, anchor="w",
                               fill="#0a3a44", font=("Consolas", taille, "bold"))
            canvas.create_text(x + taille * 0.6, yy, text=ligne, anchor="w",
                               fill="#8ee9ff", font=("Consolas", taille, "bold"))

    def _textes_ecran(self):
        """Les 3 lignes affichées sur l'écran du contrôleur : banque/profil,
        dernier contrôle touché avec sa valeur, action mappée en face avant."""
        etat = self.dernier_etat or {}
        banque = etat.get("banque") or "A"
        profil = etat.get("profil") or "global"
        ligne1 = f"-BANKS- {banque}   PROFIL : {profil}"
        activite = (etat.get("activite") or {}).get(self.identifiant) or {}
        recent = None
        for control_id, info in activite.items():
            if recent is None or info.get("age", 99) < recent[1].get("age", 99):
                recent = (control_id, info)
        if recent and recent[1].get("age", 99) < 30:
            control_id, info = recent
            nom = self._nom_controle_lisible(control_id)
            valeur = int(round(max(0.0, min(1.0, float(info.get("valeur", 0)))) * 127))
            ligne2 = f"{nom:<12} {valeur:03d} / 127"
            entry_vue = self._entry_vue(control_id, self.identifiant)
            if midi_nexus.entry_valide(entry_vue):
                titre = (str(entry_vue.get("titre") or "").strip()
                         or LIBELLES_COURTS.get(str(entry_vue.get("type") or ""), "Mappé"))
                ligne3 = f"ACTION : {titre}"
            else:
                ligne3 = "NON ASSIGNÉ — CLIC DROIT POUR MAPPER"
        else:
            ligne2 = "PRÊT — EN ATTENTE DE MOUVEMENT"
            dm = etat.get("dernier") or {}
            titre = str(dm.get("titre") or "").strip()
            quand = str(dm.get("quand") or "").strip()
            ligne3 = f"DERNIER : {titre} À {quand}" if titre else "ZISKBIT · SERVICE ACTIF"
        return ligne1, ligne2, ligne3

    @staticmethod
    def _nom_controle_lisible(control_id):
        """« kl_fader_5 » → « FADER 5 », « pad_01 » → « PAD 1 »."""
        morceaux = [m for m in str(control_id).split("_") if m and not m.startswith("kl")]
        if len(morceaux) >= 2 and morceaux[-1].isdigit():
            return f"{morceaux[0].upper()} {int(morceaux[-1])}"
        return str(control_id).upper()

    def _dessiner_appareil_vectoriel(self, canvas):
        canvas.delete("all")
        canvas.items = {}
        canvas.hotspots = {}
        largeur = canvas.winfo_width()
        if largeur < 20:
            return
        layout = self.layouts[canvas.identifiant]
        controls = layout.get("controls", [])
        ratio = float(layout.get("aspect_ratio", 3.0))
        hauteur = max(80, int(largeur / ratio)) + canvas.hauteur_legende
        if abs(int(canvas.cget("height")) - hauteur) > 2:
            canvas.configure(height=hauteur)
            return
        h_controles = hauteur - canvas.hauteur_legende
        marge = 10
        largeur_utile = largeur - 2 * marge
        est_tfp = "m-audio" in str(canvas.identifiant)
        couleurs_appareil = self.deck["appareils"].get(canvas.identifiant, {}).get("couleurs", {})
        activite = (self.dernier_etat.get("activite") or {}).get(canvas.identifiant, {})
        tfp = canvas.identifiant == "m-audio-trigger-finger-pro"

        def texte_valeur(tx, ty, niveau):
            """Valeur MIDI 0-127 au-dessus du contrôle pendant le mouvement."""
            t = str(int(round(niveau * 127)))
            canvas.create_text(tx + 1, ty + 1, text=t, fill="#0e1116",
                               font=("Segoe UI", 8, "bold"))
            canvas.create_text(tx, ty, text=t, fill="#ffffff",
                               font=("Segoe UI", 8, "bold"))

        # --- corps du contrôleur ------------------------------------------------
        x0, y0, x1, y1 = marge, 4, largeur - marge, h_controles + 10
        corps = self._polygone_arrondi(canvas, x0, y0, x1, y1, 16)
        if tfp:
            canvas.itemconfig(corps, fill="#22242b", outline="#0d0f13")
            canvas.create_text(x1 - 14, y0 + 18, text="M-Audio  ·  TRIGGER FINGER PRO", anchor="e",
                               fill="#8d93a0", font=("Segoe UI Semibold", 9))
        else:
            canvas.itemconfig(corps, fill="#f4f4f2", outline="#d2d4d0")
            canvas.create_text(x1 - 14, y0 + 18, text="ARTURIA  ·  KEYLAB ESSENTIAL 49", anchor="e",
                               fill="#9a9da3", font=("Segoe UI Semibold", 9))

        # --- assiettes par zone (calculées depuis les rects du layout) ----------
        zones = {}
        for ctrl in controls:
            rect = ctrl.get("rect") or {}
            gx0 = marge + float(rect.get("x", 0)) * largeur_utile
            gy0 = 8 + float(rect.get("y", 0)) * h_controles
            gx1 = gx0 + max(6, float(rect.get("w", 0.05)) * largeur_utile)
            gy1 = gy0 + max(6, float(rect.get("h", 0.05)) * h_controles)
            z = zones.setdefault(str(ctrl.get("group", "")), [gx0, gy0, gx1, gy1])
            z[0] = min(z[0], gx0)
            z[1] = min(z[1], gy0)
            z[2] = max(z[2], gx1)
            z[3] = max(z[3], gy1)
        assiettes = {
            "m-audio-trigger-finger-pro": {
                "faders": "#b3b7c0", "knobs": "#b3b7c0", "pads_4x4": "#131519",
                "transport": "#2a2d34", "step_sequencer": "#101319",
            },
            "arturia-keylab-essential-49-mk4": {
                "kl_pads": "#d9d9d5", "kl_knobs": "#e9e9e5", "kl_faders": "#e9e9e5",
                "wheels": "#d6d6d2", "keys_49": "#3a3d43",
            },
        }
        for groupe, remplir_assiette in assiettes.get(canvas.identifiant, {}).items():
            if groupe not in zones:
                continue
            zx0, zy0, zx1, zy1 = zones[groupe]
            assiette = self._polygone_arrondi(canvas, zx0 - 8, zy0 - 8, zx1 + 8, zy1 + 8, 8)
            canvas.itemconfig(assiette, fill=remplir_assiette, outline="")

        # --- écran LCD du Trigger Finger Pro ------------------------------------
        if tfp:
            ex0, ey0 = x0 + 16, y0 + 10
            ex1, ey1 = x0 + 16 + largeur_utile * 0.34, y0 + 10 + h_controles * 0.08
            ecran = self._polygone_arrondi(canvas, ex0, ey0, ex1, ey1, 4)
            canvas.itemconfig(ecran, fill="#101a12", outline="#000000")
            profil = self.dernier_etat.get("profil") or "global"
            canvas.create_text((ex0 + ex1) / 2, (ey0 + ey1) / 2,
                               text=f"ZISKBIT · BANQUE {self.deck.get('banque', 'A')} · PROFIL {profil}",
                               fill="#7fe0a0", font=("Consolas", 8))

        # --- contrôles ------------------------------------------------------------
        numero_pad = 0
        for indice, ctrl in enumerate(controls):
            rect = ctrl.get("rect") or {}
            x = marge + float(rect.get("x", 0)) * largeur_utile
            y = 8 + float(rect.get("y", 0)) * h_controles
            w = max(6, float(rect.get("w", 0.05)) * largeur_utile)
            h = max(6, float(rect.get("h", 0.05)) * h_controles)
            genre = str(ctrl.get("kind", ""))
            groupe = str(ctrl.get("group", ""))
            identifiant_ctrl = ctrl.get("id")
            canvas.hotspots[identifiant_ctrl] = (x + w / 2, y + h / 2, w / 2, h / 2)
            info = activite.get(identifiant_ctrl) or {}
            valeur = info.get("valeur")
            frais = self._controle_frais(canvas.identifiant, identifiant_ctrl, info)
            texte = str((self._entry_vue(identifiant_ctrl, canvas.identifiant) or {}).get("badge") or "")
            entry_vue = self._entry_vue(identifiant_ctrl, canvas.identifiant)
            mappe = bool(midi_nexus.entry_valide(entry_vue))
            couleur_perso = couleurs_appareil.get(identifiant_ctrl)

            if genre == "key" or groupe.startswith("keys"):
                if frais:
                    remplir, contour = "#8ea0ff", "#5868f5"
                elif ctrl.get("shape") == "rect_black":
                    remplir, contour = "#1b1e26", "#000000"
                else:
                    remplir, contour = "#f6f7fa", "#c9cedb"
                item = canvas.create_rectangle(x, y, x + w, y + h, fill=remplir, outline=contour)
                canvas.items[item] = ctrl
                continue

            if genre == "pad":
                numero_pad += 1
                base = couleur_perso or PALETTE_PADS[(numero_pad * 3 + numero_pad // 8) % len(PALETTE_PADS)]
                remp = melange(base, "#ffffff", 0.55) if frais else melange(base, "#131519", 0.35)
                cadre = self._polygone_arrondi(canvas, x, y, x + w, y + h, min(7, w / 4))
                canvas.itemconfig(cadre, fill="#101216", outline="#04060a")
                plein = self._polygone_arrondi(canvas, x + 2, y + 2, x + w - 2, y + h - 2, min(5, w / 5))
                canvas.itemconfig(plein, fill=remp, outline="#ffffff" if frais else "", width=1)
                canvas.items[cadre] = ctrl
                item = plein
            elif genre == "fader":
                canvas.create_rectangle(x + w * 0.32, y, x + w * 0.68, y + h,
                                        fill="#14161c", outline="#0c0e13")
                if valeur is None:
                    if frais:
                        item = canvas.create_rectangle(x, y, x + w, y + h, fill="",
                                                       outline="#ffffff", width=2)
                    else:
                        item = canvas.create_rectangle(x, y, x + w, y + h, fill="", outline="")
                else:
                    niveau = max(0.0, min(1.0, float(valeur)))
                    y_curseur = y + h - niveau * h
                    remplir = couleur_perso or (TEAL if mappe else "#5b6270")
                    canvas.create_rectangle(x + w * 0.32, y_curseur, x + w * 0.68, y + h, fill=remplir, outline="")
                    item = canvas.create_rectangle(x, y_curseur - 5, x + w, y_curseur + 5,
                                                   fill="#d7dce6", outline="#9aa1b0")
                    if frais:
                        texte_valeur(x + w / 2, y - 9, niveau)
            elif genre == "knob":
                rayon = min(w, h) / 2
                cx, cy = x + w / 2, y + h / 2
                contour = "#ffffff" if frais else (TEAL if mappe else ("#565c68" if tfp else "#b0b3ba"))
                canvas.create_oval(cx - rayon, cy - rayon, cx + rayon, cy + rayon,
                                   fill="#31353f", outline=contour, width=2)
                if valeur is None:
                    if frais:
                        item = canvas.create_oval(x - 1, y - 1, x + w + 1, y + h + 1,
                                                  fill="", outline="#ffffff", width=2)
                    else:
                        item = canvas.create_oval(cx - rayon, cy - rayon, cx + rayon, cy + rayon,
                                                  fill="", outline="")
                else:
                    niveau = max(0.0, min(1.0, float(valeur)))
                    angle = (135 + 270 * niveau) * math.pi / 180
                    item = canvas.create_line(cx, cy,
                                              cx + rayon * 0.75 * math.cos(angle),
                                              cy - rayon * 0.75 * math.sin(angle),
                                              fill="#e8ecf4", width=2)
                    if frais:
                        texte_valeur(cx, cy, niveau)
            else:
                if groupe == "step_sequencer":
                    remp = "#ffffff" if frais else melange("#35b6c8", "#101319", 0.25)
                    contour = TEAL if mappe else ""
                elif groupe == "transport":
                    remp = "#ffffff" if frais else "#3a3f4b"
                    contour = TEAL if mappe else ""
                else:
                    base = couleur_perso or (TEAL if mappe else "#3a3f4b")
                    remp = "#ffffff" if frais else melange(base, "#22242b", 0.3)
                    contour = TEAL if mappe else ""
                item = self._polygone_arrondi(canvas, x, y, x + w, y + h, min(4, w / 4))
                canvas.itemconfig(item, fill=remp, outline=contour, width=1)

            canvas.items[item] = ctrl
            if texte and w > 24:
                canvas.create_text(x + w / 2, y + h / 2, text=texte, fill="#10131a",
                                   font=("Segoe UI", 7), width=w)
            # Overlay : libellé de l'action mappée, sous le contrôle —
            # ENROULÉ dans la largeur du contrôle (élargi de 24 px) : deux
            # contrôles voisins ne peuvent plus se chevaucher, même sur un
            # clavier où faders et knobs sont très rapprochés.
            if mappe:
                libelle = (str(entry_vue.get("titre") or "").strip()
                           or LIBELLES_COURTS.get(str(entry_vue.get("type") or ""), "Mappé"))
                if len(libelle) > 36:
                    libelle = libelle[:35] + "…"
                canvas.create_text(x + w / 2, y + h + 10, text=libelle,
                                   fill="#57e0d0", font=("Segoe UI", 7, "bold"),
                                   width=max(48, w + 24))

    def _controle_frais(self, identifiant_appareil: str, identifiant_ctrl: str, info: dict) -> bool:
        if bool(info) and (info.get("age", 99) < 0.45):
            return True
        horodatage = self._flash_clic.get((identifiant_appareil, identifiant_ctrl))
        return horodatage is not None and (time.monotonic() - horodatage) < 0.45

    def _retirer_flash_clic(self):
        maintenant = time.monotonic()
        expires = [cle for cle, t in self._flash_clic.items() if maintenant - t >= 0.45]
        if not expires:
            return
        for cle in expires:
            self._flash_clic.pop(cle, None)
        self.partage.redessiner()

    def _controle_sous(self, event, canvas: tk.Canvas):
        """Contrôle (dict layout) sous le pointeur, ou None."""
        hotspots = getattr(canvas, "hotspots", None)
        identifiant_ctrl = None
        if hotspots:
            candidates = []
            for cid, (cx, cy, dx, dy) in hotspots.items():
                if abs(event.x - cx) <= dx + 7 and abs(event.y - cy) <= dy + 7:
                    candidates.append(((event.x - cx) ** 2 + (event.y - cy) ** 2, cid))
            if candidates:
                _distance, identifiant_ctrl = min(candidates)
        if identifiant_ctrl is None:
            closest = canvas.find_closest(event.x, event.y)
            if not closest:
                return None
            ctrl_item = canvas.items.get(closest[0])
            if not ctrl_item:
                return None
            identifiant_ctrl = ctrl_item.get("id")
        if not identifiant_ctrl:
            return None
        return next((c for c in self.layout.get("controls", []) if c.get("id") == identifiant_ctrl),
                    {"id": identifiant_ctrl})

    def _selectionner_controle(self, canvas: tk.Canvas, identifiant_ctrl: str):
        """Sélectionne un contrôle : flash, éditeur chargé (fenêtre Paramètres
        ouverte au premier plan), dessin rafraîchi."""
        self.controle_actif = identifiant_ctrl
        self._flash_clic[(canvas.identifiant, identifiant_ctrl)] = time.monotonic()
        self.root.after(450, self._retirer_flash_clic)
        self.partage.redessiner()
        self._charger_editeur()
        self._maj_statut()
        self.ouvrir_parametres()

    def _clic_appareil(self, event, canvas: tk.Canvas):
        ctrl = self._controle_sous(event, canvas)
        if not ctrl:
            return
        self._selectionner_controle(canvas, ctrl.get("id"))

    def _basculer_agrandi(self):
        self._agrandi = not getattr(self, "_agrandi", False)
        try:
            self.root.attributes("-zoomed", self._agrandi)
        except Exception:
            pass

    def _press_gauche(self, event, canvas: tk.Canvas):
        """Clic gauche : sur un contrôle, son action ; sur une zone vide,
        glisser pour déplacer le volet ; près du bord droit ou du coin bas-
        droit, glisser pour redimensionner (la hauteur suit le ratio)."""
        larg = canvas.winfo_width()
        haut = canvas.winfo_height()
        marge = max(8, larg // 100)
        if event.x >= larg - marge or event.y >= haut - marge:
            self._glisser = {"x0": event.x_root, "y0": event.y_root,
                             "wx": self.root.winfo_x(), "wy": self.root.winfo_y(),
                             "largeur": larg, "moved": False, "mode": "redim",
                             "ratio": canvas.ratio, "bouton": 1}
            return
        if not self._controle_sous(event, canvas):
            self._glisser = {"x0": event.x_root, "y0": event.y_root,
                             "wx": self.root.winfo_x(), "wy": self.root.winfo_y(),
                             "moved": False, "mode": "deplace", "bouton": 1}
            return
        self._clic_appareil(event, canvas)

    def _debut_glisser(self, event):
        """Début d'un glisser (bouton droit ou milieu) pour déplacer le
        volet sans bandeau Windows."""
        self._glisser = {"x0": event.x_root, "y0": event.y_root,
                         "wx": self.root.winfo_x(), "wy": self.root.winfo_y(),
                         "moved": False, "mode": "deplace", "bouton": event.num}

    def _glisser_volet(self, event):
        g = self._glisser
        if not g:
            return
        dx, dy = event.x_root - g["x0"], event.y_root - g["y0"]
        if not g["moved"] and abs(dx) + abs(dy) < 4:
            return
        g["moved"] = True
        if g["mode"] == "redim":
            ratio = g.get("ratio") or 3.0
            pas = dx if abs(dx) >= abs(dy) * ratio else dy * ratio
            largeur = max(360, int(g["largeur"] + pas))
            self.root.geometry("%dx%d" % (largeur, self.root.winfo_height()))
        else:
            self.root.geometry("+%d+%d" % (g["wx"] + dx, g["wy"] + dy))

    def _fin_glisser(self, event, canvas: tk.Canvas):
        """Fin de glisser : un simple clic droit ouvre le menu du contrôle
        sous le curseur, ou le menu de la fenêtre sur une zone vide."""
        g, self._glisser = self._glisser, None
        if not g or g["moved"] or g.get("bouton") != 3:
            return
        if self._controle_sous(event, canvas):
            self._clic_droit_appareil(event, canvas)
        else:
            try:
                self._menu_volet.tk_popup(event.x_root, event.y_root)
            finally:
                self._menu_volet.grab_release()

    def _clic_droit_appareil(self, event, canvas: tk.Canvas):
        """Menu contextuel : mapper, couleur (pads), effacer."""
        ctrl = self._controle_sous(event, canvas)
        if not ctrl:
            return
        identifiant_ctrl = ctrl.get("id")
        genre = str(ctrl.get("kind", ""))
        self.controle_actif = identifiant_ctrl
        entry = self._entry_vue(identifiant_ctrl) or {}
        couleur_perso = (self.deck.get("appareils", {}).get(self.identifiant, {}) or {}).get("couleurs", {}).get(identifiant_ctrl)

        menu = tk.Menu(self.root, tearoff=0, font=("Segoe UI", 9))
        menu.add_command(label="Mapper ce contrôle…", command=lambda: self._selectionner_controle(canvas, identifiant_ctrl))
        if genre == "pad":
            menu.add_command(label="Changer la couleur…", command=self._choisir_couleur)
            if couleur_perso:
                menu.add_command(label="Retirer la couleur", command=self._retirer_couleur)
        if entry:
            menu.add_command(label="Effacer le mapping", command=self._effacer)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _editeur(self, parent):
        panneau = RoundedPanel(parent)
        self.panneau_editeur = panneau
        panneau.pack(fill="x", padx=18, pady=8)
        c = panneau.content
        ligne_titre = tk.Frame(c, bg=PANEL)
        ligne_titre.pack(anchor="w", fill="x")
        tk.Label(ligne_titre, text="Action du contrôle", bg=PANEL, fg=TEXT,
                 font=("Segoe UI Semibold", 11)).pack(side="left")
        self.label_vue = tk.Label(ligne_titre, text="", bg=PANEL, fg=MUTED, font=("Segoe UI", 9))
        self.label_vue.pack(side="right")

        ligne_vue = tk.Frame(c, bg=PANEL)
        ligne_vue.pack(fill="x", pady=(4, 2))
        tk.Label(ligne_vue, text="Mappings affichés :", bg=PANEL, fg=TEXT,
                 font=("Segoe UI Semibold", 9)).pack(anchor="w", pady=(0, 2))
        self.vue_var = tk.StringVar()
        self.combo_vue = ttk.Combobox(ligne_vue, textvariable=self.vue_var, state="readonly", width=12)
        self.combo_vue.pack(fill="x", expand=True)
        self.combo_vue.bind("<<ComboboxSelected>>", lambda _e: self._maj_tout())
        note_vues = tk.Label(c, text="Les mappings du contrôleur restent actifs ; un profil ne joue que lorsque l'application correspondante est au premier plan.",
                             bg=PANEL, fg=MUTED, font=("Segoe UI", 8))
        note_vues.pack(anchor="w")
        interface.texte_fluide(note_vues)

        grille = tk.Frame(c, bg=PANEL)
        grille.pack(fill="x", pady=(8, 0))
        grille.columnconfigure(1, weight=1)

        tk.Label(grille, text="Action", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).grid(row=0, column=0, sticky="w", pady=2)
        self.action_var = tk.StringVar()
        self.combo_action = ttk.Combobox(grille, textvariable=self.action_var, state="readonly", width=12,
                                         values=[libelle for libelle, _t, _c in ACTIONS_VOLET])
        self.action_var.set(ACTIONS_VOLET[-1][0])
        self.combo_action.grid(row=0, column=1, sticky="we", padx=8, pady=2)
        self.combo_action.bind("<<ComboboxSelected>>", lambda _e: self._maj_champs_type())

        # Quoi ? — la précision, avec un libellé et un bouton adaptés à l'action.
        self.label_cible = tk.Label(grille, text="Quoi ?", bg=PANEL, fg=MUTED, font=("Segoe UI", 9))
        self.label_cible.grid(row=1, column=0, sticky="w", pady=2)
        ligne_cible = tk.Frame(grille, bg=PANEL)
        ligne_cible.grid(row=1, column=1, sticky="we", padx=8, pady=2)
        ligne_cible.columnconfigure(0, weight=1)
        self.champ_cible = ttk.Entry(ligne_cible, width=12)
        self.champ_cible.grid(row=0, column=0, sticky="we")
        self.champ_cible.bind("<FocusIn>", lambda _e: self._retire_placeholder(self.champ_cible))
        # Liste en direct (scènes / sources OBS) : même emplacement que le
        # champ texte, l'un ou l'autre visible selon l'action. Editable :
        # on peut aussi taper le nom à la main si OBS est fermé.
        self.champ_cible_liste = ttk.Combobox(ligne_cible, width=12)
        self.champ_cible_liste.grid(row=0, column=0, sticky="we")
        self.champ_cible_liste.grid_remove()
        self.bouton_rafraichir = PillButton(ligne_cible, "↻", self._rafraichir_liste, "quiet",
                                            height=30, width=34)
        self.bouton_rafraichir.grid(row=0, column=1, padx=(6, 0))
        self.bouton_rafraichir.grid_remove()
        self.bouton_choisir_cible = PillButton(ligne_cible, "Choisir…", self._choisir_cible, "quiet", height=30)
        self.bouton_choisir_cible.grid(row=0, column=2, padx=(6, 0))

        # Lampes — visible uniquement pour les actions « Lumière ». Le champ
        # est en lecture seule : le choix multiple se fait dans une petite
        # fenêtre, comme pour les faders Voicemeter.
        self.label_lampes = tk.Label(grille, text="Lampes", bg=PANEL, fg=MUTED, font=("Segoe UI", 9))
        self.label_lampes.grid(row=2, column=0, sticky="w", pady=2)
        ligne_lampes = tk.Frame(grille, bg=PANEL)
        ligne_lampes.grid(row=2, column=1, sticky="we", padx=8, pady=2)
        ligne_lampes.columnconfigure(0, weight=1)
        self.lampes_var = tk.StringVar(value="Toutes les lampes")
        self.champ_lampes = ttk.Entry(ligne_lampes, textvariable=self.lampes_var, state="readonly", width=12)
        self.champ_lampes.grid(row=0, column=0, sticky="we")
        self.bouton_choisir_lampes = PillButton(ligne_lampes, "Choisir…", self._choisir_lampes,
                                                "quiet", height=30)
        self.bouton_choisir_lampes.grid(row=0, column=1, padx=(6, 0))
        self.bouton_toutes_lampes = PillButton(ligne_lampes, "Toutes", self._toutes_lampes,
                                               "quiet", height=30)
        self.bouton_toutes_lampes.grid(row=0, column=2, padx=(6, 0))

        # Détail — options/comportement, libellé adapté au type.
        self.label_detail = tk.Label(grille, text="Détail", bg=PANEL, fg=MUTED, font=("Segoe UI", 9))
        self.label_detail.grid(row=3, column=0, sticky="w", pady=2)
        ligne_detail = tk.Frame(grille, bg=PANEL)
        ligne_detail.grid(row=3, column=1, sticky="we", padx=8, pady=2)
        ligne_detail.columnconfigure(0, weight=1)
        self.champ_args = ttk.Entry(ligne_detail, width=12)
        self.champ_args.grid(row=0, column=0, sticky="we")
        self.champ_args.bind("<FocusIn>", lambda _e: self._retire_placeholder(self.champ_args))
        self.bouton_suggestions = PillButton(ligne_detail, "Suggestions…", self._choisir_suggestions, "quiet", height=30)
        self.bouton_suggestions.grid(row=0, column=1, padx=(6, 0))

        self.aide_type = tk.Label(c, text="", bg=PANEL, fg=MUTED, font=("Segoe UI", 8), justify="left")
        self.aide_type.pack(anchor="w", pady=(6, 2))
        interface.texte_fluide(self.aide_type, marge=40)

        # --- options avancées, repliées par défaut ------------------------
        self.bascule_options = tk.Label(c, text="▸  Plus d'options", bg=PANEL, fg=TEXT,
                                        font=("Segoe UI Semibold", 9), cursor="hand2")
        self.bascule_options.pack(anchor="w", pady=(2, 0))
        self.bascule_options.bind("<Button-1>", lambda _e: self._bascule_options())
        options = tk.Frame(c, bg=PANEL)
        options.columnconfigure(1, weight=1)
        self.cadre_options = options

        tk.Label(options, text="Nom affiché", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).grid(row=0, column=0, sticky="w", pady=2)
        self.champ_titre = ttk.Entry(options)
        self.champ_titre.grid(row=0, column=1, sticky="we", padx=8, pady=2)
        self.champ_titre.bind("<FocusIn>", lambda _e: self._retire_placeholder(self.champ_titre))
        self._pose_placeholder(self.champ_titre, "(vide = nom automatique)")

        tk.Label(options, text="Badge du panneau", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).grid(row=1, column=0, sticky="w", pady=2)
        self.champ_badge = ttk.Entry(options)
        self.champ_badge.grid(row=1, column=1, sticky="we", padx=8, pady=2)
        self.champ_badge.bind("<FocusIn>", lambda _e: self._retire_placeholder(self.champ_badge))
        self._pose_placeholder(self.champ_badge, "(vide = même nom que le contrôle)")

        tk.Label(options, text="Couleur du contrôle", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).grid(row=2, column=0, sticky="w", pady=2)
        ligne_couleur = tk.Frame(options, bg=PANEL)
        ligne_couleur.grid(row=2, column=1, sticky="we", padx=8, pady=2)
        ajouter_couleur = _rangee_repliable(ligne_couleur)
        self.apercu_couleur = tk.Label(ligne_couleur, text="       ", bg="#cdd3e3", relief="groove", bd=1)
        ajouter_couleur(self.apercu_couleur)
        ajouter_couleur(PillButton(ligne_couleur, "Choisir...", self._choisir_couleur, "quiet", height=30))
        ajouter_couleur(PillButton(ligne_couleur, "Retirer", self._retirer_couleur, "quiet", height=30))

        self.var_mappe = tk.BooleanVar(value=True)
        ttk.Checkbutton(options, text="Action active (mappée)",
                        variable=self.var_mappe).grid(row=3, column=1, sticky="w", pady=(2, 0))

        tk.Label(options, text="Mode MIDI / HA", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).grid(row=6, column=0, sticky="w", pady=2)
        self.mode_ha_var = tk.StringVar(value=midi_ha_bridge.mode_courant())
        self.combo_mode_ha = ttk.Combobox(
            options, textvariable=self.mode_ha_var, state="readonly", width=12,
            values=list(midi_ha_bridge.MODES))
        self.combo_mode_ha.grid(row=6, column=1, sticky="we", padx=8, pady=2)
        self.combo_mode_ha.bind("<<ComboboxSelected>>", self._changer_mode_ha)

        self.var_mirror = tk.BooleanVar(value=False)
        self.check_mirror = ttk.Checkbutton(
            options, text="Mirror legacy + HA (avancé)",
            variable=self.var_mirror)
        self.check_mirror.grid(row=7, column=1, sticky="w", pady=(2, 0))

        tk.Label(options, text="Pastille", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).grid(row=5, column=0, sticky="w", pady=2)
        ligne_pastille = tk.Frame(options, bg=PANEL)
        ligne_pastille.grid(row=5, column=1, sticky="we", padx=8, pady=2)
        ajouter_pastille = _rangee_repliable(ligne_pastille)
        self.picto_var = tk.StringVar(value=CHOIX_PASTILLE[0][0])
        self.combo_pastille = ttk.Combobox(ligne_pastille, textvariable=self.picto_var,
                                           state="readonly", width=12,
                                           values=[lib for lib, _e in CHOIX_PASTILLE])
        ajouter_pastille(self.combo_pastille)
        ajouter_pastille(tk.Label(ligne_pastille, text="icône de la vignette affichée à l'écran",
                                  bg=PANEL, fg=MUTED, font=("Segoe UI", 8)))

        tk.Label(options, text="Connexion OBS", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).grid(row=4, column=0, sticky="w", pady=2)
        ligne_obs = tk.Frame(options, bg=PANEL)
        ligne_obs.grid(row=4, column=1, sticky="we", padx=8, pady=2)
        ajouter_obs = _rangee_repliable(ligne_obs)
        ajouter_obs(tk.Label(ligne_obs, text="Serveur", bg=PANEL, fg=MUTED, font=("Segoe UI", 8)))
        self.champ_obs_serveur = ttk.Entry(ligne_obs, width=12)
        self.champ_obs_serveur.insert(0, "127.0.0.1:4455")
        ajouter_obs(self.champ_obs_serveur)
        ajouter_obs(tk.Label(ligne_obs, text="Mot de passe", bg=PANEL, fg=MUTED, font=("Segoe UI", 8)))
        self.champ_obs_mdp = ttk.Entry(ligne_obs, width=10, show="•")
        ajouter_obs(self.champ_obs_mdp)
        ajouter_obs(PillButton(ligne_obs, "Tester OBS", self._tester_obs, "quiet", height=28))
        self.widgets_obs = [options.grid_slaves(row=4, column=0)[0], ligne_obs]
        cfg_obs = midi_nexus.obs_config()
        self.champ_obs_serveur.delete(0, "end")
        self.champ_obs_serveur.insert(0, f"{cfg_obs['hote']}:{cfg_obs['port']}")
        if cfg_obs.get("mot_de_passe"):
            self.champ_obs_mdp.insert(0, str(cfg_obs["mot_de_passe"]))
        for widget in self.widgets_obs:
            widget.grid_remove()

        boutons = tk.Frame(c, bg=PANEL)
        boutons.pack(fill="x", pady=(4, 0))
        self.cadre_boutons = boutons
        ajouter_boutons = _rangee_repliable(boutons)
        ajouter_boutons(PillButton(boutons, "Tester", self._tester, "accent"))
        ajouter_boutons(PillButton(boutons, "Enregistrer", self._enregistrer, "vert"))
        ajouter_boutons(PillButton(boutons, "Effacer le mapping", self._effacer, "danger"))
        self.options_visibles = False
        self._maj_champs_type()

    def _bascule_options(self):
        self.options_visibles = not self.options_visibles
        if self.options_visibles:
            self.cadre_options.pack(fill="x", padx=(14, 0), before=self.cadre_boutons)
            self.bascule_options.config(text="▾  Moins d'options")
        else:
            self.cadre_options.pack_forget()
            self.bascule_options.config(text="▸  Plus d'options")

    def _journal_panel(self, parent):
        panneau = RoundedPanel(parent)
        panneau.pack(fill="x", padx=18, pady=(8, 18))
        c = panneau.content
        tk.Label(c, text="Journal en direct", bg=PANEL, fg=TEXT,
                 font=("Segoe UI Semibold", 11)).pack(anchor="w")
        self.zone_journal = tk.Text(c, width=1, height=7, bg="#f6f8fc", fg=TEXT, relief="flat",
                                    font=("Consolas", 8), state="disabled", wrap="word")
        self.zone_journal.pack(fill="x", pady=(6, 0))

    # ------------------------------------------------------------------
    # Logique
    # ------------------------------------------------------------------

    def _vues_disponibles(self) -> list:
        # Les banques restent dans le deck, mais ne sont plus exposées dans
        # Paramètres : l'entrée par défaut édite les mappings du contrôleur.
        vues = [VUE_CONTROLEUR]
        for identifiant in self.layouts:
            for profil in sorted(self.deck["appareils"].get(identifiant, {}).get("profils", {})):
                if f"Profil · {profil}" not in vues:
                    vues.append(f"Profil · {profil}")
        return vues

    def _vue_courante(self):
        vue = self.vue_var.get() if getattr(self, "vue_var", None) else ""
        if vue.startswith("Profil · "):
            return ("profil", vue[9:])
        # Toute valeur non-profil, y compris une ancienne valeur « Banque X »,
        # revient aux mappings du contrôleur sans exposer les banques.
        return ("banque", self.deck.get("banque", "A"))

    def _entry_vue(self, control_id, appareil_id=None):
        genre, valeur = self._vue_courante()
        appareil = self.deck["appareils"].setdefault(
            appareil_id or self.identifiant, {"banques": {}, "profils": {}})
        if genre == "profil":
            return appareil.get("profils", {}).get(valeur, {}).get(control_id)
        return appareil.get("banques", {}).get(valeur, {}).get(control_id)

    def _ecrire_vue(self, control_id, entry):
        genre, valeur = self._vue_courante()
        appareil = self.deck["appareils"].setdefault(
            self.identifiant, {"banques": {b: {} for b in midi_nexus.BANQUES}, "profils": {}})
        if genre == "profil":
            appareil.setdefault("profils", {}).setdefault(valeur, {})[control_id] = entry
        else:
            banques = appareil.setdefault("banques", {})
            for b in midi_nexus.BANQUES:
                banques.setdefault(b, {})
            banques[valeur][control_id] = entry

    def _choisir_banque(self, banque):
        self.deck["banque"] = banque
        midi_nexus.enregistrer_deck(self.deck)
        self._maj_tout()

    def _choisir_sortie(self, _event=None):
        choix = self.combo_sortie.get()
        self.deck["port_sortie"] = "" if choix.startswith("(") else choix
        self.deck["port_sortie_manuel"] = True
        try:
            midi_nexus.enregistrer_deck(self.deck)
        except Exception as exc:
            erreurs.afficher(self.root, "MIDI", exc, "l'enregistrement de la sortie MIDI")
            return
        self.statut.config(
            text=(f"Retransmission active vers : {self.deck['port_sortie']} — FL Studio reçoit tout."
                  if self.deck["port_sortie"]
                  else "Retransmission désactivée : les contrôleurs ne parlent qu'à Ziskbit."),
            fg=TEAL)

    def _maj_sortie(self):
        sorties = ["(aucune — pas de retransmission)"] + (self.dernier_etat.get("sorties") or [])
        self.combo_sortie["values"] = sorties
        actuelle = self.deck.get("port_sortie") or ""
        if not actuelle and not self.deck.get("port_sortie_manuel"):
            # Aucun choix de l'utilisateur : on prend tout seul le port loopMIDI
            # dès qu'il existe, pour une retransmission sans réglage.
            auto = next((s for s in sorties if "loopmidi" in s.lower()), "")
            if auto:
                self.deck["port_sortie"] = auto
                try:
                    midi_nexus.enregistrer_deck(self.deck)
                except Exception:
                    pass
                actuelle = auto
                self.statut.config(
                    text=(f"Retransmission active vers : {auto} (port loopMIDI choisi "
                          f"automatiquement) — FL Studio reçoit tout."),
                    fg=TEAL)
        cible = actuelle if actuelle in sorties else sorties[0]
        if self.combo_sortie.get() != cible:
            self.combo_sortie.set(cible)

    def _actualiser_materiel(self):
        """Force le service à rescanner les ports MIDI (branche/débranche)."""
        try:
            with urllib.request.urlopen(URL_ETAT.rsplit("/", 1)[0] + "/actualiser", timeout=3) as reponse:
                etat = json.loads(reponse.read().decode("utf-8"))
            if isinstance(etat, dict):
                self.dernier_etat = etat
        except Exception as exc:
            erreurs.afficher(self.root, "MIDI", exc, "l'actualisation du matériel MIDI")
            return
        self._rafraichir_apres_poll()
        self.statut.config(text=f"Matériel actualisé — {len(self.dernier_etat.get('ports') or [])} port(s) ouvert(s).", fg=TEAL)

    def _fenetre_gigue(self):
        """Fiabilité des knobs usés : zone morte, réveil, anti-retour."""
        cfg = midi_nexus.gigue_config()
        fenetre = tk.Toplevel(self.root)
        fenetre.title("Knobs — fiabilité")
        fenetre.configure(bg=PANEL)
        fenetre.transient(self.root)
        self.partage.geometry_volets(
            fenetre, f"gigue:{self.identifiant}", 560, 560, minsize=(360, 360))
        parent = interface.volet_defilant(fenetre, fond=PANEL)

        tk.Label(parent, text="Encodeurs qui se déclenchent tout seuls",
                 bg=PANEL, fg=TEXT, font=("Segoe UI Semibold", 12)).pack(
            anchor="w", padx=16, pady=(14, 2))
        note = tk.Label(parent, text="Un knob usé envoie des valeurs parasites sans être touché. "
                                      "Des seuils plus raides = moins de déclenchements intempestifs, "
                                      "mais il faut tourner un peu plus franchement. Appliqué en ~1 s, "
                                      "sans redémarrage.",
                        bg=PANEL, fg=MUTED, font=("Segoe UI", 8), justify="left")
        note.pack(anchor="w", padx=16)
        interface.texte_fluide(note, marge=32)

        def rangee_curseur(texte, cle, de, a, fmt):
            rangee = tk.Frame(parent, bg=PANEL)
            rangee.pack(fill="x", padx=16, pady=(8, 0))
            rangee.columnconfigure(0, weight=1)
            tk.Label(rangee, text=texte, bg=PANEL, fg=TEXT,
                     font=("Segoe UI Semibold", 9), anchor="w").grid(
                row=0, column=0, columnspan=2, sticky="we")
            var = tk.IntVar(value=int(cfg.get(cle, 10)))
            etiquette = tk.Label(rangee, text=fmt(var.get()), bg=PANEL, fg=TEXT,
                                 font=("Segoe UI", 9), width=5)
            curseur = ttk.Scale(rangee, from_=de, to=a, variable=var, length=120,
                                command=lambda _v: etiquette.config(text=fmt(var.get())))
            curseur.grid(row=1, column=0, sticky="we", pady=(4, 0))
            etiquette.grid(row=1, column=1, sticky="e", padx=(8, 0), pady=(4, 0))
            return var

        var_seuil = rangee_curseur("Zone morte (gigue)", "seuil", 2, 30,
                                   lambda v: str(int(float(v))))
        note = tk.Label(parent, text="Écart minimal accepté quand le knob est manipulé (10 = normal).",
                        bg=PANEL, fg=MUTED, font=("Segoe UI", 8), justify="left")
        note.pack(anchor="w", padx=16)
        interface.texte_fluide(note, marge=32)
        var_reveil = rangee_curseur("Réveil (knob au repos)", "reveil", 8, 60,
                                    lambda v: str(int(float(v))))
        note = tk.Label(parent, text="Écart minimal après 4 s sans mouvement (24 = normal). "
                                      "Un parasite isolé est de toute façon ignoré.",
                        bg=PANEL, fg=MUTED, font=("Segoe UI", 8), justify="left")
        note.pack(anchor="w", padx=16)
        interface.texte_fluide(note, marge=32)

        var_antiretour = tk.BooleanVar(value=bool(cfg.get("antiretour", True)))
        ttk.Checkbutton(parent, text="Anti-retour (un aller-retour instantané A→B→A est ignoré)",
                        variable=var_antiretour).pack(fill="x", padx=16, pady=(10, 0))

        def enregistrer():
            try:
                midi_nexus.gigue_config_ecrire({
                    "seuil": int(float(var_seuil.get())),
                    "reveil": int(float(var_reveil.get())),
                    "antiretour": bool(var_antiretour.get()),
                })
            except Exception as exc:
                erreurs.afficher(self.root, "MIDI", exc, "l'enregistrement de la fiabilité")
                return
            self.statut.config(text="Fiabilité des knobs enregistrée — appliqué en ~1 s.", fg=TEAL)
            fenetre.destroy()

        boutons = tk.Frame(parent, bg=PANEL)
        boutons.pack(fill="x", padx=16, pady=(14, 16))
        ajouter_bouton = _rangee_repliable(boutons)
        ajouter_bouton(PillButton(boutons, "Enregistrer", enregistrer, "vert"))

    def _fenetre_pastilles(self):
        """Réglages des pastilles (surcouche) : activation, thème, échelle."""
        cfg = midi_nexus.surcouche_config()
        themes = midi_nexus.surcouche_themes()
        couleurs = midi_nexus.surcouche_themes_couleurs()
        fenetre = tk.Toplevel(self.root)
        fenetre.title("Pastilles — réglages")
        fenetre.configure(bg=PANEL)
        fenetre.transient(self.root)
        self.partage.geometry_volets(
            fenetre, f"pastilles:{self.identifiant}", 560, 520, minsize=(360, 360))
        parent = interface.volet_defilant(fenetre, fond=PANEL)

        tk.Label(parent, text="Pastilles d'action", bg=PANEL, fg=TEXT,
                 font=("Segoe UI Semibold", 12)).pack(anchor="w", padx=16, pady=(14, 2))
        note = tk.Label(parent, text="La pastille apparaît brièvement en bas de l'écran quand un "
                                      "contrôle mappé agit : picto, nom, et pourcentage animé.",
                        bg=PANEL, fg=MUTED, font=("Segoe UI", 8), justify="left")
        note.pack(anchor="w", padx=16)
        interface.texte_fluide(note, marge=32)

        var_actif = tk.BooleanVar(value=bool(cfg.get("actif", True)))
        ttk.Checkbutton(parent, text="Afficher les pastilles",
                        variable=var_actif).pack(fill="x", padx=16, pady=(8, 4))

        tk.Label(parent, text="Thème", bg=PANEL, fg=TEXT,
                 font=("Segoe UI Semibold", 9)).pack(anchor="w", padx=16, pady=(6, 0))
        var_theme = tk.StringVar(value=cfg.get("theme", "Nuit") if cfg.get("theme") in themes
                                 else (themes[0] if themes else "Nuit"))
        rangee_theme = tk.Frame(parent, bg=PANEL)
        rangee_theme.pack(fill="x", padx=16, pady=(2, 0))
        ajouter_theme = _rangee_repliable(rangee_theme)
        apercu = tk.Frame(rangee_theme, bg=PANEL)

        def maj_apercu(_e=None):
            for enfant in apercu.winfo_children():
                enfant.destroy()
            couleurs_theme = couleurs.get(var_theme.get(), {})
            ordre = [("fond", "fond"), ("contour", "contour"),
                     ("accent", "accent"), ("texte", "texte")]
            for cle, _nom in ordre:
                tk.Label(apercu, text="  ", bg=couleurs_theme.get(cle, "#888888"),
                         relief="groove", bd=1).pack(side="left", padx=(6 if cle != "fond" else 0, 0),
                                                     ipadx=10, ipady=8)
            exemple = tk.Label(apercu, text="  🎚️  Volume  ", bg=couleurs_theme.get("fond", "#14181f"),
                               fg=couleurs_theme.get("texte", "#e8ecf4"), font=("Segoe UI", 9))
            exemple.pack(side="left", padx=(10, 0), ipadx=6, ipady=4)

        combo_theme = ttk.Combobox(rangee_theme, textvariable=var_theme,
                                   state="readonly", values=themes, width=12)
        combo_theme.bind("<<ComboboxSelected>>", maj_apercu)
        ajouter_theme(combo_theme)
        ajouter_theme(apercu)
        maj_apercu()

        tk.Label(parent, text="Taille", bg=PANEL, fg=TEXT,
                 font=("Segoe UI Semibold", 9)).pack(anchor="w", padx=16, pady=(10, 0))
        rangee_echelle = tk.Frame(parent, bg=PANEL)
        rangee_echelle.pack(fill="x", padx=16, pady=(2, 0))
        ajouter_echelle = _rangee_repliable(rangee_echelle)
        var_echelle = tk.DoubleVar(value=float(cfg.get("echelle", 1.0)))
        etiquette_echelle = tk.Label(rangee_echelle, text="%d %%" % round(var_echelle.get() * 100),
                                     bg=PANEL, fg=TEXT, font=("Segoe UI", 9), width=6)
        curseur = ttk.Scale(rangee_echelle, from_=0.5, to=2.0, variable=var_echelle, length=160)
        ajouter_echelle(curseur)
        ajouter_echelle(etiquette_echelle)

        def maj_etiquette(_e=None):
            etiquette_echelle.config(text="%d %%" % round(var_echelle.get() * 100))
        curseur.config(command=maj_etiquette)

        def enregistrer():
            try:
                midi_nexus.surcouche_config_ecrire({
                    "actif": bool(var_actif.get()),
                    "theme": var_theme.get(),
                    "echelle": round(float(var_echelle.get()), 2),
                })
            except Exception as exc:
                erreurs.afficher(self.root, "MIDI", exc, "l'enregistrement des pastilles")
                return
            self.statut.config(text="Pastilles enregistrées — appliqué en ~1 s, sans redémarrage.", fg=TEAL)
            fenetre.destroy()

        boutons = tk.Frame(parent, bg=PANEL)
        boutons.pack(fill="x", padx=16, pady=(14, 16))
        ajouter_bouton = _rangee_repliable(boutons)
        ajouter_bouton(PillButton(boutons, "Tester", midi_nexus.surcouche_tester, "quiet"))
        ajouter_bouton(PillButton(boutons, "Enregistrer", enregistrer, "vert"))

    def _ouvrir_guide(self):
        """Ouvre la notice d'utilisation (GUIDE-VOLET-MIDI) dans le navigateur."""
        candidats = [
            DOSSIER.parent / "docs" / "GUIDE-VOLET-MIDI.md",
            DOSSIER / "docs" / "GUIDE-VOLET-MIDI.md",
            DOSSIER.parent.parent / "docs" / "GUIDE-VOLET-MIDI.md",
        ]
        chemin = next((c for c in candidats if c.is_file()), None)
        if chemin is None:
            erreurs.afficher(self.root, "MIDI", FileNotFoundError("GUIDE-VOLET-MIDI.md introuvable"),
                             "l'ouverture du guide")
            return
        try:
            html_chemin = chemin.with_suffix(".html")
            html_chemin.write_text(self._markdown_vers_html(chemin), encoding="utf-8")
            os.startfile(str(html_chemin))
        except Exception:
            try:
                os.startfile(str(chemin))  # repli : ouvrir le markdown brut
            except Exception as exc:
                erreurs.afficher(self.root, "MIDI", exc, "l'ouverture du guide")

    @staticmethod
    def _markdown_vers_html(chemin_md):
        """Convertisseur markdown minimal (titres, tables, listes, images,
        gras, code, citations) suffisant pour la notice du volet."""
        import html as module_html
        import re as module_re
        lignes = chemin_md.read_text(encoding="utf-8-sig").splitlines()
        base = chemin_md.parent.resolve()

        def en_ligne(t):
            t = module_html.escape(t, quote=False)
            t = module_re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
            t = module_re.sub(r"`([^`]+)`", r"<code>\1</code>", t)
            t = module_re.sub(r"!\[([^\]]*)\]\(([^)]+)\)",
                              lambda m: f'<img src="{m.group(2)}" alt="{m.group(1)}" style="max-width:96%">', t)
            t = module_re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', t)
            return t

        def chemin_image(t):
            # rend les chemins d'images absolus pour le navigateur
            def remplacer(m):
                src = (base / m.group(2)).as_uri()
                return f'<img src="{src}" alt="{m.group(1)}" style="max-width:96%">'
            return module_re.sub(r'(<img src=")([^"]+)(")', remplacer, t)

        hors = []
        i = 0
        while i < len(lignes):
            l = lignes[i]
            nu = l.strip()
            if not nu:
                i += 1
                continue
            if nu.startswith("|"):
                rangées = []
                while i < len(lignes) and lignes[i].strip().startswith("|"):
                    cellules = [c.strip() for c in lignes[i].strip().strip("|").split("|")]
                    if not all(module_re.fullmatch(r":?-{3,}:?", c) for c in cellules):
                        rangées.append(cellules)
                    i += 1
                if rangées:
                    t = ["<table>"]
                    for j, r in enumerate(rangées):
                        bal = "th" if j == 0 else "td"
                        t.append("<tr>" + "".join(f"<{bal}>{en_ligne(c)}</{bal}>" for c in r) + "</tr>")
                    t.append("</table>")
                    hors.append("".join(t))
                continue
            if nu.startswith("#"):
                niveau = min(3, len(nu) - len(nu.lstrip("#")))
                hors.append(f"<h{niveau}>{en_ligne(nu.lstrip('#').strip())}</h{niveau}>")
                i += 1
                continue
            if module_re.fullmatch(r"-{3,}", nu):
                hors.append("<hr>")
                i += 1
                continue
            if nu.startswith(">"):
                bloc = []
                while i < len(lignes) and lignes[i].strip().startswith(">"):
                    bloc.append(en_ligne(lignes[i].strip().lstrip(">").strip()))
                    i += 1
                hors.append("<blockquote><p>" + "<br>".join(bloc) + "</p></blockquote>")
                continue
            if module_re.match(r"[-*]\s", nu):
                items = []
                while i < len(lignes) and module_re.match(r"[-*]\s", lignes[i].strip()):
                    items.append("<li>" + en_ligne(lignes[i].strip()[2:]) + "</li>")
                    i += 1
                hors.append("<ul>" + "".join(items) + "</ul>")
                continue
            if module_re.match(r"\d+\.\s", nu):
                items = []
                while i < len(lignes) and module_re.match(r"\d+\.\s", lignes[i].strip()):
                    items.append("<li>" + en_ligne(module_re.sub(r"^\d+\.\s", "", lignes[i].strip())) + "</li>")
                    i += 1
                hors.append("<ol>" + "".join(items) + "</ol>")
                continue
            paragraphe = []
            while i < len(lignes) and lignes[i].strip() and not module_re.match(
                    r"(#|\||>|\d+\.\s|[-*]\s|-{3,}$)", lignes[i].strip()):
                paragraphe.append(en_ligne(lignes[i].strip()))
                i += 1
            hors.append("<p>" + "<br>".join(paragraphe) + "</p>")
        corps = "\n".join(chemin_image(h) for h in hors)
        return ("<!DOCTYPE html><html lang='fr'><head><meta charset='utf-8'>"
                "<title>Guide du volet MIDI — Ziskbit</title><style>"
                "body{font-family:'Segoe UI',sans-serif;max-width:960px;margin:24px auto;"
                "padding:0 16px;color:#1c1f26;line-height:1.55;background:#fbfbfa}"
                "h1{color:#0e5f58}h2{color:#0e5f58;border-bottom:2px solid #6ef0dd;padding-bottom:4px}"
                "code{background:#eef1f4;border-radius:4px;padding:1px 5px;font-family:Consolas,monospace}"
                "table{border-collapse:collapse;width:100%;margin:12px 0}"
                "th,td{border:1px solid #d8dce2;padding:6px 10px;text-align:left;vertical-align:top}"
                "th{background:#eef4f3}blockquote{border-left:4px solid #6ef0dd;background:#f0f7f6;"
                "margin:12px 0;padding:8px 14px;border-radius:0 8px 8px 0}"
                "img{border-radius:8px;border:1px solid #d8dce2;margin:8px 0}"
                "a{color:#0e5f58}</style></head><body>" + corps + "</body></html>")

    def _choisir_port_appareil(self, _event=None):
        """Affectation manuelle : ce port d'entrée appartient à CE contrôleur."""
        choix = self.combo_port.get()
        manuels = self.deck.setdefault("ports_appareils", {})
        if choix.startswith("("):
            manuels.pop(self.identifiant, None)
        else:
            manuels[self.identifiant] = choix
        try:
            midi_nexus.enregistrer_deck(self.deck)
        except Exception as exc:
            erreurs.afficher(self.root, "MIDI", exc, "l'enregistrement de l'affectation du port")
            return
        self._actualiser_materiel()

    def _basculer_service(self):
        if self.dernier_etat.get("actif"):
            try:
                urllib.request.urlopen("http://127.0.0.1:8416/arreter", timeout=3).read()
            except Exception as exc:
                erreurs.afficher(self.root, "MIDI", exc, "l'arrêt du service")
            self.service_proc = None
            self.bouton_service.set_text("Démarrer le service")
        else:
            self.demarrer_service()

    def demarrer_service(self, silencieux=False):
        try:
            urllib.request.urlopen(URL_ETAT, timeout=1.2).read()
            if not silencieux:
                self.statut.config(text="Le service MIDI tourne déjà.", fg=TEAL)
            return
        except Exception:
            pass
        try:
            # Processus fusionné : transmet au superviseur s'il tourne déjà.
            self.service_proc = subprocess.Popen(
                [sys.executable, str(DOSSIER / "ziskbit-services.py"), "midi"],
                cwd=str(DOSSIER),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except Exception as exc:
            if not silencieux:
                erreurs.afficher(self.root, "MIDI", exc, "le démarrage du service")
            return
        if not silencieux:
            self.statut.config(text="Service démarré — connexion aux contrôleurs...", fg=TEAL)

    def _basculer_learn(self):
        if self.apprentissage:
            self._stop_learn()
            return
        try:
            FICHIER_LEARN.write_text(json.dumps({"active": True}, indent=2), encoding="utf-8")
        except OSError as exc:
            erreurs.afficher(self.root, "MIDI", exc, "l'activation du MIDI Learn")
            return
        self.apprentissage = True
        self.partage.maj_boutons_learn()
        self._maj_statut()

    def _stop_learn(self):
        try:
            FICHIER_LEARN.unlink(missing_ok=True)
        except OSError:
            pass
        self.apprentissage = False
        self.partage.maj_boutons_learn()

    def _sur_apprentissage(self, signature: str, port: str):
        identifiant = appareil_du_port(port)
        cible = None
        for id_app, table in midi_nexus.signatures_par_appareil(self.layouts).items():
            if identifiant and id_app != identifiant:
                continue
            if signature in table:
                cible = (id_app, table[signature])
                break
        self._stop_learn()
        if not cible:
            self.partage.statut(f"Message capté ({signature}) : aucun contrôle connu ne correspond.", DANGER)
            return
        # Route vers la fenêtre du contrôleur concerné.
        fen = next((f for f in self.partage.fenetres if f.identifiant == cible[0]), None)
        if fen is None:
            return
        fen.controle_actif = cible[1]
        fen.partage.redessiner()
        fen._charger_editeur()
        fen._maj_statut()
        fen.statut.config(text=f"Contrôle capté ({signature}) — choisis son action ci-dessous.", fg=TEAL)
        try:
            fen.root.deiconify()
            fen.root.lift()
            fen.root.focus_force()
        except Exception:
            pass

    # --- éditeur ----------------------------------------------------------

    # --- placeholders : texte gris indicatif dans les champs --------------
    # Jamais enregistré : _valeur_champ() le traite comme vide.

    def _pose_placeholder(self, entry, texte):
        actuel = getattr(entry, "_placeholder", "")
        if (actuel and entry.get() == actuel) or not entry.get().strip():
            entry.delete(0, "end")
            entry.insert(0, texte)
            entry.config(foreground=MUTED)
        entry._placeholder = texte

    def _retire_placeholder(self, entry):
        actuel = getattr(entry, "_placeholder", "")
        if actuel and entry.get() == actuel:
            entry.delete(0, "end")
        entry.config(foreground=TEXT)

    def _valeur_champ(self, entry) -> str:
        actuel = getattr(entry, "_placeholder", "")
        return "" if actuel and entry.get() == actuel else entry.get().strip()

    def _remplit(self, entry, valeur):
        entry.delete(0, "end")
        entry.config(foreground=TEXT)
        if valeur:
            entry.insert(0, str(valeur))

    def _charger_editeur(self):
        if not self.controle_actif:
            self.label_vue.config(text="Choisis d'abord un contrôle (clic ou clic droit sur l'image).")
            return
        entry = self._entry_vue(self.controle_actif) or {}
        self._remplit(self.champ_titre, entry.get("titre") or "")
        self._fixer_action(str(entry.get("type") or "none"), str(entry.get("cible") or ""))
        type_action = self._type_courant()
        self.lampes_selectionnees = (midi_nexus.lampes_selection(entry)
                                     if type_action == "lampe" else [])
        # La précision vit soit dans champ_cible (types à cible libre),
        # soit dans champ_cible_liste (OBS : c'est le nom de scène/source,
        # stocké en Arguments), soit nulle part (lampe : cible = réglage).
        if type_action == "obs":
            self._remplit(self.champ_cible_liste, entry.get("args") or "")
            self._remplit(self.champ_cible, "")
        elif type_action == "lampe":
            self._remplit(self.champ_cible, "")
        else:
            self._remplit(self.champ_cible, entry.get("cible") or "")
        self._remplit(self.champ_args, "" if type_action == "obs" else (entry.get("args") or ""))
        self._remplit(self.champ_badge, entry.get("badge") or "")
        if not entry.get("titre"):
            self._pose_placeholder(self.champ_titre, "(vide = nom automatique)")
        if not entry.get("badge"):
            self._pose_placeholder(self.champ_badge, "(vide = même nom que le contrôle)")
        self.var_mappe.set(bool(entry.get("mapped", False)))
        self.var_mirror.set(entry.get("mirror") is True)
        picto = str(entry.get("picto") or "")
        self.picto_var.set(next((lib for lib, e in CHOIX_PASTILLE if e == picto),
                                CHOIX_PASTILLE[0][0]))
        self._maj_champs_type()
        self._maj_vues()

    def _maj_vues(self):
        valeurs = self._vues_disponibles()
        self.combo_vue["values"] = valeurs
        genre, valeur = self._vue_courante()
        cible = f"Profil · {valeur}" if genre == "profil" else VUE_CONTROLEUR
        if cible not in valeurs:
            cible = valeurs[0]
        self.combo_vue.set(cible)
        nom_controle = self.controle_actif or "—"
        nom_appareil = self.layouts.get(self.identifiant, {}).get("name", self.identifiant)
        self.label_vue.config(text=f"{nom_appareil} · {nom_controle}")

    def _type_courant(self) -> str:
        return self._choix_action_courant()[0]

    def _choix_action_courant(self):
        """(type, cible) déduits de l'action choisie dans la liste."""
        libelle = self.action_var.get()
        for texte, t, c in ACTIONS_VOLET:
            if texte == libelle:
                return t, c
        return "none", None

    def _fixer_action(self, type_action: str, cible: str = ""):
        """Sélectionne dans la liste l'action correspondant à (type, cible)."""
        cible = (cible or "").strip().lower()
        for texte, t, c in ACTIONS_VOLET:
            if t == type_action and (c is None or c == cible):
                self.action_var.set(texte)
                return
        for texte, t, _c in ACTIONS_VOLET:  # repli : première action du type
            if t == type_action:
                self.action_var.set(texte)
                return
        self.action_var.set(ACTIONS_VOLET[-1][0])

    def _rafraichir_liste(self):
        """Bouton ↻ : force une nouvelle lecture en direct depuis OBS."""
        self._liste_obs_memo = ("", ())
        self._maj_champs_type()

    def _lister_obs(self, cible: str):
        """Scènes ou sources OBS en direct ; [] si OBS ne répond pas.

        Résultat gardé en mémoire : la liste n'est relue que si la commande
        change ou si elle était vide — pas à chaque clic sur un contrôle.
        """
        memo = getattr(self, "_liste_obs_memo", ("", ()))
        if memo[0] == cible and memo[1]:
            return list(memo[1])
        try:
            if cible == "scene":
                valeurs = midi_nexus.obs_liste("GetSceneList", "scenes", "sceneName")
            elif cible in ("mute", "volume"):
                valeurs = midi_nexus.obs_liste("GetInputList", "inputs", "inputName")
            else:
                valeurs = []
        except Exception:
            valeurs = []
        self._liste_obs_memo = (cible, tuple(valeurs))
        return valeurs

    def _maj_champs_type(self):
        type_action, cible_fixe = self._choix_action_courant()

        def montrer(widget, visible):
            if visible and not widget.grid_info():
                widget.grid()  # grid_remove a mémorisé les options d'origine
            elif not visible and widget.grid_info():
                widget.grid_remove()

        # --- rangée « Précision » -----------------------------------------
        # (libellé, liste déroulante en direct ?, écrit dans les Arguments ?,
        #  bouton « Choisir/Parcourir », texte du bouton)
        # None = rangée masquée.
        precision_par_type = {
            "launch_exe": ("Programme", False, False, True, "Parcourir…"),
            "disquette": ("Fichier .cfg", False, False, True, "Parcourir…"),
            "audio": ("Fichier audio", False, False, True, "Choisir…"),
            "voicemeeter": ("Réglages", False, False, True, "Choisir des faders…"),
            "url": ("Adresse", False, False, False, ""),
            "hotkey": ("Touches", False, False, False, ""),
            "commande": ("Commande", False, False, False, ""),
            "home_assistant_scene": ("Entité scène", False, False, False, ""),
            "home_assistant_script": ("Entité script", False, False, False, ""),
            "home_assistant_service": ("Service domaine.service", False, False, False, ""),
        }
        precision_par_obs = {
            "scene": ("Scène", True, True, False, ""),
            "mute": ("Source audio", True, True, False, ""),
            "volume": ("Source audio", True, True, False, ""),
            # record / stream / replay : rien à préciser → rangée masquée
        }
        precision = (precision_par_obs.get(cible_fixe) if type_action == "obs"
                     else precision_par_type.get(type_action))

        visible = precision is not None
        libelle_prec, avec_liste, vers_args, avec_bouton, texte_bouton = \
            precision if precision else ("", False, False, False, "")
        for widget in (self.label_cible, self.champ_cible.master,
                       self.bouton_rafraichir, self.bouton_choisir_cible):
            montrer(widget, visible)
        if visible:
            self.label_cible.config(text=libelle_prec)
            montrer(self.champ_cible, not avec_liste)
            montrer(self.champ_cible_liste, avec_liste)
            montrer(self.bouton_rafraichir, avec_liste)
            montrer(self.bouton_choisir_cible, avec_bouton)
            if avec_bouton and texte_bouton:
                self.bouton_choisir_cible.set_text(texte_bouton)
            if avec_liste:
                valeurs = self._lister_obs(cible_fixe)
                self.champ_cible_liste["values"] = tuple(valeurs)
                self.aide_obs_liste = (
                    "Liste remplie en direct depuis OBS" if valeurs else
                    "OBS ne répond pas : tape le nom exact (OBS lancé ? serveur activé ?) ou "
                    "relance « Tester OBS » dans Plus d'options, puis ↻.")

        # --- rangée « Lampes » : choix un ou plusieurs appareils -----------
        est_lampe = type_action == "lampe"
        montrer(self.label_lampes, est_lampe)
        montrer(self.champ_lampes.master, est_lampe)
        if est_lampe:
            self._maj_resume_lampes()
        montrer(self.check_mirror, est_lampe)

        # --- rangée « Détail » (options / comportement) --------------------
        detail = {
            "launch_exe": "Options",
            "commande": "Arguments",
            "voicemeeter": "Comportement",
            "lampe": "Comportement",
            "home_assistant_scene": "Options JSON",
            "home_assistant_script": "Variables JSON",
            "home_assistant_service": "Données JSON",
        }.get(type_action)
        for widget in (self.label_detail, self.champ_args.master, self.bouton_suggestions):
            montrer(widget, bool(detail))
        if detail:
            self.label_detail.config(text=detail)
        montrer(self.bouton_suggestions, type_action in ("launch_exe", "commande", "voicemeeter", "lampe"))

        placeholders_cible = {
            "launch_exe": "Clique « Parcourir… » — chemin du programme",
            "disquette": "Clique « Parcourir… » — fichier .cfg",
            "audio": "Clique « Choisir… » — fichier .wav ou .mp3",
            "url": "https://exemple.com",
            "hotkey": "ex : ctrl shift f1",
            "commande": "ex : notepad.exe C:\\notes.txt",
            "voicemeeter": "Clique « Choisir des faders… »",
            "home_assistant_scene": "ex : scene.repos",
            "home_assistant_script": "ex : script.fermer",
            "home_assistant_service": "ex : light.turn_on",
        }
        placeholders_args = {
            "launch_exe": "vide = aucune option (le plus courant)",
            "commande": "vide = aucune option",
            "voicemeeter": "vide = volume au fader/knob · toggle = on/off à chaque appui · ou valeur fixe (ex : 1)",
            "lampe": "vide = réglage au knob/fader · toggle = on/off à chaque appui · ou valeur fixe (ex : 40)",
            "home_assistant_scene": "vide = aucune option · JSON ex : {\"transition\": 2}",
            "home_assistant_script": "variables JSON ex : {\"delai\": 2}",
            "home_assistant_service": "données JSON ex : {\"entity_id\": \"light.salon\"}",
        }
        self._ph_cible = placeholders_cible.get(type_action, "")
        self._ph_args = placeholders_args.get(type_action, "")
        if visible and not avec_liste and self._ph_cible:
            self._pose_placeholder(self.champ_cible, self._ph_cible)
        elif not avec_liste:
            self._retire_placeholder(self.champ_cible)
        if detail and self._ph_args:
            self._pose_placeholder(self.champ_args, self._ph_args)
        else:
            self._retire_placeholder(self.champ_args)

        # --- aide -----------------------------------------------------------
        aides = {
            "obs_scene": "Choisis la scène dans la liste (remplie en direct depuis OBS).",
            "obs_mute": "Choisis la source dans la liste : chaque appui coupe/rétablit ce son.",
            "obs_volume": "Choisis la source : le fader/knob règle son volume (0-127).",
            "obs_record": "Aucune précision : chaque appui démarre ou arrête l'enregistrement.",
            "obs_stream": "Aucune précision : chaque appui démarre ou arrête le stream.",
            "obs_replay": "Aucune précision : chaque appui sauve les dernières secondes (replay).",
            "launch_exe": "Clique « Parcourir… » : le chemin et le nom s'écrivent tout seuls. "
                          "Laisse les options VIDE la plupart du temps (« Suggestions… » pour les rares cas, ex : démarrer réduit).",
            "disquette": "Choisis un fichier .cfg créé par le volet Ziskbit (jeu, site, application…).",
            "audio": "Choisis un fichier .wav ou .mp3. Anti-rebond de 2 s par fichier : les mouvements fantômes des knobs ne relancent pas le son.",
            "url": "Adresse complète, ex : https://youtube.com/tv",
            "hotkey": "Touches séparées par des espaces, ex : ctrl shift f1 — envoyées à la fenêtre active (OBS, FL Studio…).",
            "commande": "Commande Windows complète, ex : notepad.exe C:\\notes.txt — ou un script .bat / .ps1 suivi de ses arguments.",
            "voicemeeter": "« Choisir des faders… » : coche un ou PLUSIEURS réglages (ils bougent ensemble). "
                           "Comportement : VIDE = volume au fader/knob (0-127 → -60/0 dB) · « toggle » = on/off à chaque appui · ou une valeur fixe (ex : 1). Nécessite Voicemeter lancé.",
            "lampe": "Lampes : « Choisir… » permet de cibler une ou plusieurs lampes ; « Toutes » rétablit le comportement global. "
                     "Sans choix, tous les appareils du volet Éclairage sont commandés (compatibilité avec les anciens mappings). "
                     "Comportement : VIDE = réglage au knob/fader · « toggle » = on/off à chaque appui · ou une valeur fixe (ex : 40 = scène tamisée).",
            "home_assistant_scene": "Cible : entity_id de la scène HA. Options JSON facultatives, ex : {\"transition\": 2}. Les actions HA sont discrètes.",
            "home_assistant_script": "Cible : entity_id du script HA. Les arguments sont des variables JSON, ex : {\"delai\": 2}.",
            "home_assistant_service": "Cible : service HA au format domaine.service. Les données JSON sont envoyées au service.",
            "none": "Contrôle libre : il ne déclenche rien mais reste visible et assignable plus tard.",
        }
        cle_aide = (f"obs_{cible_fixe}" if type_action == "obs" else type_action)
        texte_aide = aides.get(cle_aide, "")
        if getattr(self, "aide_obs_liste", "") and type_action == "obs" and cible_fixe in ("scene", "mute", "volume"):
            texte_aide = f"{self.aide_obs_liste}."
        self.aide_type.config(text=texte_aide)

        # --- connexion OBS : visible pour toute action OBS ------------------
        if type_action == "obs":
            cfg_obs = midi_nexus.obs_config()
            if self.champ_obs_serveur.get().strip() in ("", "127.0.0.1:4455"):
                self.champ_obs_serveur.delete(0, "end")
                self.champ_obs_serveur.insert(0, f"{cfg_obs['hote']}:{cfg_obs['port']}")
            if not self.champ_obs_mdp.get() and cfg_obs.get("mot_de_passe"):
                self.champ_obs_mdp.insert(0, str(cfg_obs["mot_de_passe"]))
            for widget in self.widgets_obs:
                widget.grid()
        else:
            for widget in self.widgets_obs:
                widget.grid_remove()

    def _choisir_cible(self):
        """Bouton « Choisir… » : délègue selon le type d'action.

        Les actions OBS n'y passent plus : la liste en direct les remplace.
        """
        type_action = self._type_courant()
        if type_action in ("launch_exe", "disquette", "audio"):
            self._parcourir()
        elif type_action == "voicemeeter":
            self._choisir_vm()

    def _choisir_suggestions(self):
        """Bouton « Suggestions… » : choix prêts à l'emploi selon le type."""
        type_action = self._type_courant()
        if type_action in ("launch_exe", "commande"):
            self._choisir_arguments()
            return
        if type_action not in ("voicemeeter", "lampe"):
            return
        menu = tk.Menu(self.root, tearoff=0, font=("Segoe UI", 9))
        menu.add_command(label="Réglage au fader/knob — laisser VIDE (recommandé)",
                         command=lambda: self._fixer_args(""))
        menu.add_command(label="On/Off à chaque appui (bouton) — écrit « toggle »",
                         command=lambda: self._fixer_args("toggle"))
        menu.add_command(label="Valeur fixe — ex : 1",
                         command=lambda: self._fixer_args("1"))
        bouton = self.bouton_suggestions
        menu.tk_popup(bouton.winfo_rootx(), bouton.winfo_rooty() + bouton.winfo_height())

    def _parcourir(self):
        type_action = self._type_courant()
        from tkinter import filedialog
        if type_action == "launch_exe":
            chemin = filedialog.askopenfilename(title="Programme à lancer",
                                                filetypes=[("Programmes", "*.exe"), ("Tous", "*.*")])
        elif type_action == "audio":
            chemin = filedialog.askopenfilename(
                title="Fichier audio à lancer",
                filetypes=[("Fichiers audio", "*.wav *.mp3"),
                           ("WAV", "*.wav"), ("MP3", "*.mp3")])
        else:
            chemin = filedialog.askopenfilename(title="Disquette (fichier .cfg)",
                                                filetypes=[("Configurations", "*.cfg"), ("Tous", "*.*")])
        if chemin:
            self._fixer_cible(chemin)
            # Nom affiché pré-rempli : le nom du programme ou du son suffit.
            if type_action in ("launch_exe", "audio") and self._valeur_champ(self.champ_titre) == "":
                self._retire_placeholder(self.champ_titre)
                base = os.path.splitext(os.path.basename(chemin))[0].strip()
                if base:
                    self.champ_titre.insert(0, base)

    def _choisir_arguments(self):
        """Menu d'arguments courants : dans 99 % des cas, vide suffit."""
        menu = tk.Menu(self.root, tearoff=0, font=("Segoe UI", 9))
        menu.add_command(label="Vide — le plus courant, aucune option (recommandé)",
                         command=lambda: (self.champ_args.delete(0, "end")))
        menu.add_separator()
        menu.add_command(label="--minimized — démarre réduit dans la zone de notification (OBS…)",
                         command=lambda: self._fixer_args("--minimized"))
        menu.add_command(label="--fullscreen — demande le plein écran (si le jeu/programme le gère)",
                         command=lambda: self._fixer_args("--fullscreen"))
        menu.add_command(label="Exemple personnalisé : \"C:\\chemin avec espaces\\fichier\" --option",
                         command=lambda: self._fixer_args('"C:\\chemin avec espaces\\fichier" --option'))
        bouton = self.bouton_suggestions
        menu.tk_popup(bouton.winfo_rootx(), bouton.winfo_rooty() + bouton.winfo_height())

    def _fixer_args(self, valeur):
        self._retire_placeholder(self.champ_args)
        self.champ_args.delete(0, "end")
        if valeur:
            self.champ_args.insert(0, valeur)
        elif getattr(self, "_ph_args", ""):
            self._pose_placeholder(self.champ_args, self._ph_args)

    def _fenetre_liste(self, titre, items, extraits, appliquer,
                       multiple=False, selection_init=None, retour_liste=False):
        """Petite fenêtre de choix : liste d'éléments fournis.

        multiple=True : sélection multiple (clic = coche/décoche), Valider
        renvoie les éléments choisis joints par « | » (cibles multi-cibles).
        retour_liste=True renvoie plutôt une liste Python, utile lorsque les
        noms peuvent eux-mêmes contenir le séparateur « | ».
        """
        fenetre = tk.Toplevel(self.root)
        fenetre.title(f"Ziskbit · {titre}")
        _iconer(fenetre, "ziskbit-midi.ico", "Ziskbit.MIDI")
        fenetre.transient(self.root)
        fenetre.grab_set()
        # La liste occupe toute la fenêtre : pas de largeur fixe qui déborde
        # sur un petit écran ou lorsque deux volets MIDI sont côte à côte.
        largeur = max(240, min(760, self.root.winfo_screenwidth() - 48))
        hauteur = max(200, min(600, self.root.winfo_screenheight() - 120))
        self.partage.geometry_volets(
            fenetre, f"liste:{titre}", largeur, hauteur, minsize=(240, 200))
        consigne = ("Sélectionne un ou plusieurs éléments (clic = coche/décoche), puis Valider :"
                    if multiple else
                    "Double-clic sur l'élément à assigner :")
        etiquette_consigne = tk.Label(fenetre, text=consigne,
                                      bg=PANEL, fg=TEXT, font=("Segoe UI", 9), justify="left")
        etiquette_consigne.pack(fill="x", padx=12, pady=(10, 4))
        interface.texte_fluide(etiquette_consigne, marge=24)
        liste = tk.Listbox(fenetre, width=20, height=min(20, max(6, len(items))),
                           activestyle="dotbox", font=("Segoe UI", 9),
                           selectmode="multiple" if multiple else "browse",
                           exportselection=False)
        for extrait in extraits:
            liste.insert("end", extrait)
        for i, item in enumerate(items):
            if selection_init and item in selection_init:
                liste.selection_set(i)
        liste.pack(fill="both", expand=True, padx=12, pady=(0, 4))
        if not multiple:
            liste.selection_set(0)
            liste.activate(0)
        liste.focus_set()

        def valider(_e=None):
            if multiple:
                choisis = [items[i] for i in liste.curselection()]
                if retour_liste:
                    appliquer(choisis)
                elif choisis:
                    appliquer("|".join(choisis))
            else:
                selection = liste.curselection()
                if selection:
                    appliquer(items[selection[0]])
            fenetre.destroy()

        if multiple:
            boutons = tk.Frame(fenetre, bg=PANEL)
            boutons.pack(fill="x", padx=12, pady=(0, 10))
            ajouter_bouton = _rangee_repliable(boutons)
            ajouter_bouton(PillButton(boutons, "Valider", valider, "vert"))
            ajouter_bouton(PillButton(boutons, "Annuler", fenetre.destroy, "quiet"))
        liste.bind("<Double-Button-1>", valider)
        liste.bind("<Return>", valider)

    def _charger_lampes_disponibles(self, avec_erreur=False):
        """Lit les lampes configurées et mémorise leurs noms affichables."""
        try:
            disponibles = midi_nexus.lampes_disponibles()
        except Exception as exc:
            if avec_erreur:
                erreurs.afficher(self.root, "MIDI", exc, "la lecture des lampes configurées")
            return []
        self._lampes_labels = {row["id"]: row["label"] for row in disponibles}
        return disponibles

    def _maj_resume_lampes(self):
        if not hasattr(self, "lampes_var"):
            return
        selection = getattr(self, "lampes_selectionnees", [])
        if not selection:
            self.lampes_var.set("Toutes les lampes")
            return
        if not self._lampes_labels:
            self._charger_lampes_disponibles()
        labels = [self._lampes_labels.get(nom, nom) for nom in selection]
        if len(labels) == 1:
            texte = labels[0]
        else:
            texte = "{} lampes : {}".format(len(labels), ", ".join(labels))
        self.lampes_var.set(texte)

    def _fixer_lampes(self, valeurs):
        if isinstance(valeurs, str):
            valeurs = valeurs.split("|") if valeurs.strip() else []
        self.lampes_selectionnees = list(dict.fromkeys(
            str(nom).strip() for nom in (valeurs or []) if str(nom).strip()))
        self._maj_resume_lampes()

    def _toutes_lampes(self):
        self.lampes_selectionnees = []
        self._maj_resume_lampes()
        if hasattr(self, "statut"):
            self.statut.config(text="Action appliquée à toutes les lampes du volet Éclairage.", fg=TEAL)

    def _choisir_lampes(self):
        disponibles = self._charger_lampes_disponibles(avec_erreur=True)
        if not disponibles:
            if hasattr(self, "statut"):
                self.statut.config(text="Aucune lampe configurée dans le volet Éclairage.", fg=DANGER)
            return
        self._fenetre_liste(
            "Lampes MIDI (choix multiple possible)",
            [row["id"] for row in disponibles],
            [row["label"] for row in disponibles],
            self._fixer_lampes,
            multiple=True,
            selection_init=self.lampes_selectionnees,
            retour_liste=True,
        )

    def _choisir_vm(self):
        try:
            parametres = midi_nexus.voicemeeter_parametres()
        except Exception as exc:
            erreurs.afficher(self.root, "MIDI", exc, "la lecture des paramètres Voicemeter")
            return
        # La cible mémorise les LIBELLÉS lisibles (« Fader 1 — Entrée
        # matérielle 1 — Volume (fader/knob) ») ; le service les traduit en
        # paramètres techniques. Les anciennes cibles Strip[]/Bus[] restent
        # acceptées et reconnues à la réouverture.
        deja = [p.strip() for p in (self.champ_cible.get().split("|") if self.champ_cible.get() else [])]
        # une ancienne cible technique (Strip[0].Gain) est traduite en son
        # libellé pour pré-cocher la bonne ligne
        deja_libelles = [next((p["label"] for p in parametres if p["param"] == d), d)
                         for d in deja if d]
        self._fenetre_liste(
            "Paramètres Voicemeter (choix multiple possible)",
            [p["label"] for p in parametres],
            [f"{p['label']}" for p in parametres],
            self._fixer_cible,
            multiple=True,
            selection_init=deja_libelles,
        )

    def _titre_automatique(self, type_action, cible, args) -> str:
        """Nom affiché par défaut, lisible, quand le champ est laissé vide."""
        try:
            if type_action in ("launch_exe", "disquette", "audio"):
                return os.path.splitext(os.path.basename(cible))[0].strip() or (
                    "Son" if type_action == "audio" else "Programme")
            if type_action == "url":
                return cible.split("//")[-1].split("/")[0].strip() or "Site web"
            if type_action == "hotkey":
                return "Raccourci clavier"
            if type_action == "commande":
                morceaux = cible.split()
                return os.path.basename(morceaux[0]) if morceaux else "Commande"
            if type_action == "voicemeeter":
                premier = (cible.split("|")[0] or "").split(" — ")[0].strip()
                return premier or "Son Voicemeter"
            if type_action == "obs":
                noms = {"scene": "Scène OBS", "record": "Enregistrer", "stream": "Streamer",
                        "mute": "Mute", "volume": "Volume", "replay": "Replay"}
                base = noms.get(cible.strip().lower(), "OBS")
                return f"{base} {args}".strip() if args else base
            if type_action == "home_assistant_scene":
                return ("Scène HA " + cible).strip()
            if type_action == "home_assistant_script":
                return ("Script HA " + cible).strip()
            if type_action == "home_assistant_service":
                return ("Service HA " + cible).strip()
            if type_action == "lampe":
                noms = {"onoff": "Lumière on/off", "luminosite": "Luminosité",
                        "temperature": "Température", "couleur": "Couleur",
                        "saturation": "Saturation"}
                return noms.get(cible.strip().lower(), "Lumière")
        except Exception:
            pass
        return ""

    def _entry_depuis_formulaire(self) -> dict:
        type_action, cible_fixe = self._choix_action_courant()
        titre = self._valeur_champ(self.champ_titre)
        # La précision vit dans champ_cible (cible libre) ou, pour OBS,
        # dans champ_cible_liste → stockée en Arguments (nom de scène/source).
        if type_action == "obs":
            cible = cible_fixe or ""
            args = self.champ_cible_liste.get().strip()
        elif type_action == "lampe":
            cible = cible_fixe or ""
            args = self._valeur_champ(self.champ_args)
        else:
            cible = self._valeur_champ(self.champ_cible)
            args = self._valeur_champ(self.champ_args)
        if not titre:
            titre = self._titre_automatique(type_action, cible, args)
        # Badge automatique du panneau : même nom que le contrôle si le champ
        # est laissé vide (le service faisait déjà ce repli, on l'explicite).
        badge = self._valeur_champ(self.champ_badge) or titre
        # Pastille : emoji choisi, ou rien (= pictogramme automatique).
        picto = next((e for lib, e in CHOIX_PASTILLE
                      if lib == self.picto_var.get() and e), "")
        entry = {
            "mapped": bool(self.var_mappe.get()) and type_action != "none",
            "titre": titre,
            "badge": badge,
            "type": type_action,
            "cible": cible,
            "args": args,
            "picto": picto,
        }
        if type_action == "lampe":
            entry["lampes"] = list(self.lampes_selectionnees)
            if self.var_mirror.get():
                entry["mirror"] = True
        return entry

    def _obs_cfg_formulaire(self) -> dict:
        serveur = self.champ_obs_serveur.get().strip() or "127.0.0.1:4455"
        hote, _, port = serveur.partition(":")
        try:
            port = int(port or 4455)
        except ValueError:
            raise RuntimeError(
                f"Port OBS invalide : « {serveur} » — utilise la forme host:port, ex : 127.0.0.1:4455."
            )
        return {"hote": hote.strip() or "127.0.0.1", "port": port,
                "mot_de_passe": self.champ_obs_mdp.get()}

    def _changer_mode_ha(self, _event=None):
        try:
            mode = self.mode_ha_var.get()
            midi_ha_bridge.definir_mode(mode)
        except Exception as exc:
            erreurs.afficher(self.root, "MIDI", exc, "le changement de mode Home Assistant")
            self.statut.config(text="Mode Home Assistant non enregistré.", fg=DANGER)
            return
        self.statut.config(
            text=f"Mode MIDI / HA : {mode} — appliqué sans modifier les mappings.", fg=TEAL)

    def _tester_obs(self):
        try:
            cfg = self._obs_cfg_formulaire()
            version = midi_nexus.obs_tester(cfg)
            midi_nexus.obs_enregistrer_config(cfg)
        except Exception as exc:
            erreurs.afficher(self.root, "MIDI", exc, "la connexion à OBS")
            self.statut.config(text="Connexion OBS impossible — détail dans la fenêtre d'erreur.", fg=DANGER)
            return
        self.statut.config(
            text=f"OBS connecté (obs-websocket {version}) — connexion enregistrée.", fg=TEAL)

    def _tester(self):
        if not self.controle_actif:
            self.statut.config(text="Choisis d'abord un contrôle à tester.", fg=DANGER)
            return
        entry = self._entry_depuis_formulaire()
        resultat = midi_nexus.executer_action(
            entry, self.identifiant, self.controle_actif, {})
        if resultat is None:
            self.statut.config(
                text="Déclenchement ignoré : anti-rebond audio de 2 s.",
                fg=MUTED)
        else:
            self.statut.config(
                text=("Action lancée : vérifie le résultat à l'écran." if resultat
                      else "Rien à lancer : choisis un type d'action et une cible valide."),
                fg=TEAL if resultat else DANGER)

    def _enregistrer(self):
        if not self.controle_actif:
            self.statut.config(text="Choisis d'abord un contrôle à enregistrer.", fg=DANGER)
            return
        self._ecrire_vue(self.controle_actif, self._entry_depuis_formulaire())
        if self._type_courant() == "obs":
            try:
                midi_nexus.obs_enregistrer_config(self._obs_cfg_formulaire())
            except Exception as exc:
                erreurs.afficher(self.root, "MIDI", exc, "l'enregistrement de la connexion OBS")
                return
        try:
            midi_nexus.enregistrer_deck(self.deck)
        except Exception as exc:
            erreurs.afficher(self.root, "MIDI", exc, "l'enregistrement du mapping")
            return
        self.partage.redessiner()
        self._maj_vues()
        self.statut.config(text=f"Mapping enregistré ({self.controle_actif}) — actif immédiatement, sans redémarrage.", fg=TEAL)

    def _dict_couleurs(self):
        appareil = self.deck["appareils"].setdefault(
            self.identifiant, {"banques": {b: {} for b in midi_nexus.BANQUES}, "profils": {}})
        return appareil.setdefault("couleurs", {})

    def _choisir_couleur(self):
        if not self.controle_actif:
            self.statut.config(text="Choisis d'abord un contrôle à colorer sur un des deux contrôleurs.", fg=DANGER)
            return
        fenetre = tk.Toplevel(self.root)
        fenetre.title(f"Couleur de {self.controle_actif}")
        fenetre.configure(bg=PANEL)
        fenetre.transient(self.root)
        self.partage.geometry_volets(
            fenetre, f"couleur:{self.identifiant}:{self.controle_actif}",
            420, 360, minsize=(300, 240))
        parent = interface.volet_defilant(fenetre, fond=PANEL)
        tk.Label(parent, text="Couleur du matériel (pads RVB) :", bg=PANEL, fg=TEXT,
                 font=("Segoe UI Semibold", 9)).pack(fill="x", padx=14, pady=(12, 4))
        grille = tk.Frame(parent, bg=PANEL)
        grille.pack(fill="x", padx=14)
        boutons_couleurs = []
        for couleur in PALETTE_MATERIEL:
            bouton = tk.Button(grille, bg=couleur, width=4, relief="groove", bd=1,
                               cursor="hand2", activebackground=couleur,
                               command=lambda c=couleur: (self._appliquer_couleur(c), fenetre.destroy()))
            boutons_couleurs.append(bouton)

        def adapter_grille(_event=None):
            largeur = grille.winfo_width()
            colonnes = 6 if largeur >= 420 else (4 if largeur >= 300 else 3)
            for indice, bouton in enumerate(boutons_couleurs):
                bouton.grid(row=indice // colonnes, column=indice % colonnes,
                            sticky="we", padx=3, pady=3)
            for colonne in range(6):
                grille.columnconfigure(colonne, weight=1 if colonne < colonnes else 0)

        grille.bind("<Configure>", adapter_grille)
        adapter_grille()

        def personnalisee():
            from tkinter import colorchooser
            actuelle = self._dict_couleurs().get(self.controle_actif, "#d84343")
            choix = colorchooser.askcolor(color=actuelle, parent=fenetre,
                                          title=f"Couleur de {self.controle_actif}")
            if choix and choix[1]:
                self._appliquer_couleur(choix[1])
            fenetre.destroy()

        ligne_boutons = tk.Frame(parent, bg=PANEL)
        ligne_boutons.pack(fill="x", padx=14, pady=(6, 12))
        ajouter_bouton = _rangee_repliable(ligne_boutons)
        ajouter_bouton(PillButton(ligne_boutons, "Personnalisée...", personnalisee, "quiet", height=30))
        ajouter_bouton(PillButton(ligne_boutons, "Annuler", fenetre.destroy, "quiet", height=30))

    def _appliquer_couleur(self, couleur: str):
        self._dict_couleurs()[self.controle_actif] = couleur
        try:
            midi_nexus.enregistrer_deck(self.deck)
        except Exception as exc:
            erreurs.afficher(self.root, "MIDI", exc, "l'enregistrement de la couleur")
            return
        self.partage.redessiner()
        self.statut.config(text=f"Couleur appliquée à {self.controle_actif} — reproduis la couleur du pad côté matériel.", fg=TEAL)

    def _retirer_couleur(self):
        if not self.controle_actif:
            return
        self._dict_couleurs().pop(self.controle_actif, None)
        try:
            midi_nexus.enregistrer_deck(self.deck)
        except Exception:
            pass
        self.partage.redessiner()

    def _effacer(self):
        if not self.controle_actif:
            return
        self._ecrire_vue(self.controle_actif, {"mapped": False, "titre": "", "badge": "",
                                               "type": "none", "cible": "", "args": ""})
        try:
            midi_nexus.enregistrer_deck(self.deck)
        except Exception as exc:
            erreurs.afficher(self.root, "MIDI", exc, "l'effacement du mapping")
            return
        self.partage.redessiner()
        self._charger_editeur()
        self.statut.config(text=f"Mapping effacé ({self.controle_actif}).", fg=TEAL)

    # --- rafraîchissement ---------------------------------------------------

    def _maj_combo_port(self):
        """Liste des ports d'entrée disponibles + affectation manuelle courante."""
        if not getattr(self, "combo_port", None):
            return
        valeurs = ["(automatique — reconnaissance par le nom)"] + (self.dernier_etat.get("entrees") or [])
        if self.combo_port["values"] != tuple(valeurs):
            self.combo_port["values"] = valeurs
        manuel = (self.deck.get("ports_appareils") or {}).get(self.identifiant, "")
        cible = manuel if manuel in valeurs else valeurs[0]
        if self.combo_port.get() != cible:
            self.combo_port.set(cible)

    def _maj_statut(self):
        etat = self.dernier_etat
        if not etat.get("actif"):
            self.statut.config(text="Service MIDI arrêté — les contrôleurs sont ignorés.", fg=DANGER)
            return
        if not etat.get("mido"):
            self.statut.config(text="Bibliothèque mido absente : réinstalle Ziskbit avec l'option « Contrôleurs MIDI ».", fg=DANGER)
            ports = ""
        else:
            ports = ", ".join(etat.get("ports") or []) or "aucun contrôleur branché"
        couleur = TEAL if ports and ports != "aucun contrôleur branché" else MUTED
        profil = etat.get("profil") or "global"
        texte = f"Service actif · Profil : {profil} · {ports}"
        # Diagnostic : dernier message MIDI reçu (utile quand un contrôleur
        # arrive par un port inattendu).
        dm = etat.get("dernier_message") or {}
        if dm.get("signature") and dm.get("age", 999) < 5:
            texte += f"  ·  Dernier message : {dm['signature']} ({dm.get('port', '?')})"
        self.statut.config(text=texte, fg=couleur)

    def _poll(self):
        """Boucle unique (fenêtre pilote) : interroge le service et rafraîchit les deux fenêtres.

        La replanification est garantie par finally : une exception dans un
        rafraîchissement ne doit jamais tuer la boucle (la GUI restait alors
        figée jusqu'au prochain clic dans la fenêtre)."""
        try:
            try:
                with urllib.request.urlopen(URL_ETAT, timeout=1.2) as reponse:
                    etat = json.loads(reponse.read().decode("utf-8"))
                self.dernier_etat = etat if isinstance(etat, dict) else {}
            except Exception:
                self.dernier_etat = {"actif": False}
            texte_bouton = "Arrêter le service" if self.dernier_etat.get("actif") else "Démarrer le service"
            for fen in self.partage.fenetres:
                fen.bouton_service.set_text(texte_bouton)

            if self.apprentissage:
                try:
                    donnees = json.loads(FICHIER_LEARN.read_text(encoding="utf-8"))
                    if donnees.get("captured_signature"):
                        self._sur_apprentissage(donnees["captured_signature"], donnees.get("captured_port", ""))
                except FileNotFoundError:
                    pass
                except Exception:
                    pass

            for fen in self.partage.fenetres:
                fen._rafraichir_apres_poll()
        except Exception as exc:
            try:
                print(f"[midi_gui] boucle de rafraîchissement : {exc}", flush=True)
            except Exception:
                pass
        finally:
            try:
                # 40 ms : le retour visuel (lueur/bulle sur le contrôleur)
                # suit le geste. Les redessins restent gardés par empreinte
                # dans _rafraichir_apres_poll, donc un poll rapide ne coûte
                # presque rien quand rien ne bouge.
                # On replanifie sur la racine maître cachée : si le volet
                # qui pilotait le poll est fermé, la boucle continue sur
                # l'autre contrôleur.
                hote = self.partage.maitre or self.root
                hote.after(40, self._poll)
            except Exception:
                pass

    def _rafraichir_apres_poll(self):
        """Rafraîchit les widgets de CETTE fenêtre (statut, journal, dessin)."""
        self._maj_statut()
        self._maj_sortie()
        self._maj_combo_port()
        self._rafraichir_journal()
        activite = (self.dernier_etat.get("activite") or {}).get(self.identifiant) or {}
        # Empreinte sur les VALEURS seulement : le champ « age » du service
        # change en permanence et déclencherait un redessin complet à chaque
        # tour du poll, même sans mouvement.
        empreinte = json.dumps(
            {k: v.get("valeur") for k, v in activite.items()}, sort_keys=True)
        # + l'écran LCD : banque, profil, dernier badge, dernier message récent.
        dm = self.dernier_etat.get("dernier_message") or {}
        empreinte += "|" + json.dumps({
            "b": self.dernier_etat.get("banque"),
            "p": self.dernier_etat.get("profil"),
            "d": (self.dernier_etat.get("dernier") or {}).get("titre"),
            "m": dm.get("signature") if dm.get("age", 99) < 10 else "",
        }, sort_keys=True)
        if empreinte != getattr(self, "_empreinte_activite", None):
            self._empreinte_activite = empreinte
            self.redessiner()
        if activite:
            self._prevoir_expiration_surcouches()

    def _prevoir_expiration_surcouches(self):
        """Les surcouches (lueur, bulle de valeur, halo) doivent disparaître
        ~450 ms après le dernier mouvement : sans redessin planifié, elles
        resteraient figées faute de changement de valeur."""
        if getattr(self, "_expiration_prevue", False):
            return
        self._expiration_prevue = True

        def effacer():
            self._expiration_prevue = False
            try:
                self.redessiner()
            except Exception:
                pass
        self.root.after(500, effacer)

    def _rafraichir_journal(self):
        lignes = (self.dernier_etat or {}).get("journal") or []
        texte = "\n".join(lignes[-40:])
        courant = self.zone_journal.get("1.0", "end").strip()
        if texte.strip() != courant:
            self.zone_journal.config(state="normal")
            self.zone_journal.delete("1.0", "end")
            self.zone_journal.insert("1.0", texte)
            self.zone_journal.see("end")
            self.zone_journal.config(state="disabled")

    def _maj_tout(self):
        self.partage.redessiner()
        self._charger_editeur()

def prioriser_processus():
    """Sous Windows, une GUI passée en arrière-plan peut être écrasée par
    l'étranglement EcoQoS (économie d'énergie) : l'affichage devenait très
    lent dès que l'utilisateur travaillait ailleurs. On monte la priorité
    (au-dessus de la normale, sans affamer le système) et on désactive
    explicitement cet étranglement pour CE processus."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        kernel32.SetPriorityClass(kernel32.GetCurrentProcess(), 0x00008000)  # ABOVE_NORMAL_PRIORITY_CLASS

        class EtatEtranglement(ctypes.Structure):
            _fields_ = [("Version", ctypes.c_ulong),
                        ("ControlMask", ctypes.c_ulong),
                        ("StateMask", ctypes.c_ulong)]
        etat = EtatEtranglement()
        etat.Version = 1
        etat.ControlMask = 1  # PROCESS_POWER_THROTTLING_EXECUTION_SPEED
        etat.StateMask = 0    # 0 = étranglement désactivé
        kernel32.SetProcessInformation(
            kernel32.GetCurrentProcess(), 3, ctypes.byref(etat), ctypes.sizeof(etat))
    except Exception:
        pass


def _placer_volets(root, partage):
    """Dimensionne et place les volets pour TOUT voir au démarrage.

    Chaque volet épouse la forme de son matériel : la largeur est répartie
    au prorata des ratios (aspect_ratio) — le M-Audio (presque carré) devient
    un volet haut, l'Arturia (très large) un volet large — et la photo
    remplit exactement la hauteur restante. Rien ne sort de l'écran.
    """
    ecran_w = root.winfo_screenwidth()
    ecran_h = root.winfo_screenheight()
    dispo_h = ecran_h - 60          # barre de titre + barre des tâches
    ecart = 10
    n = len(partage.fenetres)
    if not n:
        return
    dispo_w = ecran_w - 20 - (n - 1) * ecart

    mesures = []
    root.update()   # mappe les fenêtres (hors écran) pour mesurer la barre de titre
    for fen in partage.fenetres:
        ratio = max(0.5, float(fen.layout.get("aspect_ratio", 3.0)))
        # chrome = barre de titre + bordures (mesuré, dépend du système).
        # Volets sans bandeau : aucun chrome Windows à déduire.
        chrome = max(0, fen.fenetre.winfo_rooty() - fen.fenetre.winfo_y())
        h_hors = fen.hauteur_hors_photo()   # ≈ 0 : le volet EST la photo
        # Largeur maximale : la photo remplit toute la hauteur disponible
        # (les paramètres sont dans la fenêtre séparée, le volet reste
        # dominé par le contrôleur, comme voulu).
        plafond = max(240, (dispo_h - chrome - h_hors - 50) * ratio)
        mesures.append([fen, ratio, h_hors, plafond, 0, chrome])

    # Sur un écran vertical, deux contrôleurs côte à côte deviendraient trop
    # étroits. On les empile alors, en réduisant leur largeur si la hauteur
    # disponible le demande.
    somme_ratios = sum(m[1] for m in mesures) or 1.0
    plus_petite_largeur = min(dispo_w * m[1] / somme_ratios for m in mesures)
    if n > 1 and plus_petite_largeur < 240:
        largeur_verticale = max(240, min(860, ecran_w - 20))
        hauteur_photo_totale = sum(largeur_verticale / m[1] for m in mesures)
        chrome_total = sum(m[5] for m in mesures)
        hauteur_disponible = max(120, dispo_h - (n - 1) * ecart - chrome_total)
        if hauteur_photo_totale > hauteur_disponible:
            facteur = hauteur_disponible / hauteur_photo_totale
            largeur_verticale = max(240, int(largeur_verticale * facteur))
        y = 10
        for m in mesures:
            fen, ratio, _h_hors, _plafond, _largeur, chrome = m
            hauteur = int(min(dispo_h, largeur_verticale / ratio + chrome))
            fen.fenetre.geometry("%dx%d+10+%d" % (largeur_verticale, hauteur, y))
            y += hauteur + ecart
        return

    # Répartition au prorata des ratios, bornée par le plafond de chacun ;
    # le surplus non consommé est redistribué (2 passes suffisent).
    somme_ratios = sum(m[1] for m in mesures) or 1.0
    for m in mesures:
        m[4] = min(m[3], dispo_w * m[1] / somme_ratios)
    for _passe in range(2):
        reste = dispo_w - sum(m[4] for m in mesures)
        ouverts = [m for m in mesures if m[4] < m[3] - 1]
        if reste <= 1 or not ouverts:
            break
        somme = sum(m[1] for m in ouverts) or 1.0
        for m in ouverts:
            m[4] = min(m[3], m[4] + max(0.0, reste) * m[1] / somme)

    # Stabilisation : poser les géométries, RE-mesurer (la largeur finale
    # change les retours à la ligne des textes, donc la hauteur du contenu)
    # et réajuster largeurs/hauteurs jusqu'à convergence (3 passes).
    for _passe in range(3):
        x_prov = 10
        for m in mesures:
            # hors écran : mesure sans clignotement à l'écran
            m[0].fenetre.geometry("%dx%d+%d+3000" % (int(m[4]), dispo_h, x_prov))
            x_prov += int(m[4]) + ecart
        root.update_idletasks()
        for m in mesures:
            m[2] = m[0].hauteur_hors_photo()
            m[3] = max(240, (dispo_h - m[5] - m[2] - 50) * m[1])
            if m[4] > m[3]:
                surplus = m[4] - m[3]
                m[4] = m[3]
                ouverts = [o for o in mesures if o[4] < o[3] - 1]
                if ouverts:
                    somme = sum(o[1] for o in ouverts) or 1.0
                    for o in ouverts:
                        o[4] = min(o[3], o[4] + surplus * o[1] / somme)

    x = 10
    for m in mesures:
        fen, ratio, h_hors, _plafond, largeur, chrome = m
        largeur = int(max(240, largeur))
        # La fenêtre = la photo (largeur / ratio) + barre de titre, sans
        # marge : la photo touche le bord bas de la fenêtre.
        hauteur = int(min(dispo_h, largeur / ratio + chrome))
        x = max(5, min(x, ecran_w - largeur - 5))
        fen.fenetre.geometry("%dx%d+%d+10" % (largeur, hauteur, x))
        x += largeur + ecart


def main():
    prioriser_processus()
    # Racine maître CACHÉE : chaque contrôleur est un Toplevel indépendant.
    # Fermer l'un ne ferme pas l'autre ; la maître ne s'efface que quand
    # le dernier volet est fermé (EtatPartage.fermer_volet).
    maitre = tk.Tk()
    maitre.withdraw()
    partage = EtatPartage()
    partage.maitre = maitre
    # 1) fenêtres provisoires, hors écran : on mesure la mise en page réelle ;
    # 2) géométrie finale : chaque volet épouse la forme de son matériel.
    for identifiant in partage.deck_layouts():
        fenetre = tk.Toplevel(maitre)
        fenetre.geometry("980x900+3000+3000")
        fen = VoletMidi(fenetre, identifiant, partage)
        partage.fenetres.append(fen)
        fenetre.protocol("WM_DELETE_WINDOW",
                         lambda f=fen: partage.fermer_volet(f))
    maitre.update_idletasks()
    _placer_volets(maitre, partage)
    # Retrouver la position et la taille mémorisées à la dernière fermeture
    # de chaque volet (la disposition automatique ne s'applique qu'aux
    # contrôleurs jamais fermés).
    geometries = partage.geometries_sauvegardees()
    for fen in partage.fenetres:
        geo = geometries.get(fen.identifiant)
        if not geo:
            continue
        fen._geo_restaure = True
        try:
            fen.fenetre.geometry(partage.geometrie_adaptee(
                fen.fenetre, geo, (240, 120)))
        except Exception:
            fen._geo_restaure = False
            continue
        def _recaler(fen=fen):
            # Les redimensionnements sont traités : la largeur restaurée est
            # effective. On rouvre le verrou de ratio, qui recale la hauteur
            # sur cette largeur (et non sur une largeur périmée).
            fen._geo_restaure = False
            try:
                fen._ajuster_hauteur_fenetre()
            except Exception:
                pass
        fen.fenetre.after_idle(_recaler)
    # Au lancement : réaffirmer l'overrideredirect une fois les fenêtres
    # mappées (sinon le bandeau Windows peut réapparaître) et forcer le
    # premier dessin de chaque canvas (sinon les volets restent blancs
    # jusqu'au premier redimensionnement).
    maitre.update_idletasks()
    for fen in partage.fenetres:
        try:
            fen.fenetre.overrideredirect(True)
        except Exception:
            pass
    partage.redessiner()
    # La première fenêtre pilote le service et la boucle de rafraîchissement
    # (replanifiée sur la maître, voir _poll).
    premier = partage.fenetres[0]
    premier.demarrer_service(silencieux=True)
    premier._poll()
    maitre.mainloop()


if __name__ == "__main__":
    main()
