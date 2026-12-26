# -*- coding: utf-8 -*-
"""Ziskbit Panel — widget d'en-tête posé au fond du bureau (jalon 2).

Panneau tkinter autonome (largeur logique de 760 px, échelle adaptative), même palette que les volets
tkinter, posé au fond du bureau (HWND_BOTTOM, sous toutes les fenêtres),
cliquable, sans barre des tâches ni alt-tab.

Contenu :
  - horloge + date ;
  - météo locale animée (icônes embarquées apps/meteo, service 8415) ;
  - trois jauges CPU / RAM / GPU (psutil + 8415/systeme) avec températures ;
  - les 5 pastilles d'état des services (8420/sante) ;
  - cartes : Éclairage, Climat, Caméra, Lanceur, C411 (vitesse live), MIDI
    (banque/profil, badges M-Audio et Arturia, 4 faders, 4 knobs) ;
  - Gestion réseau : 4 disques (8415/stockage, cliquables) + débit réseau ;
  - Études de Psychologie (fiche_gui.py, interface Flet, icône psi animée) ;
  - Minuteur de l'écran LCD du boîtier (lcd-soeyi.json + 8417/lcd).
  Les actions passent par apps/launch.py (dispatcher) via lance-silencieux.exe.

Journal : %TEMP%\\ziskbit-panel.log. Réglages (position) :
%LOCALAPPDATA%\\Ziskbit\\ziskbit-panel.json.
"""

import ctypes
import json
import math
import os
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
from datetime import datetime
from pathlib import Path

import psutil
import tkinter as tk
from PIL import Image, ImageChops, ImageColor, ImageDraw, ImageEnhance, ImageFilter, ImageOps, ImageTk

sys.path.insert(0, str(Path(__file__).parent))

import c411_control
import erreurs
import ram_globale


# Le panneau est dessiné dans un repère logique de 760 px de large. Cette
# couche le convertit en pixels affichés sans casser les coordonnées utilisées
# par les animations et les interactions MIDI.
ECHELLE_DEFAUT = 1.08


def _photo_image(img, taille_logique=None, deja_redimensionne=False):
    """Crée une PhotoImage en conservant une source PIL haute résolution.

    ``taille_logique`` permet d'afficher une source 2× à 40 px par exemple :
    le rendu reste net quand ``_CanvasEchelle`` agrandit le panneau.
    """
    source = img.convert("RGBA") if img.mode != "RGBA" else img
    if taille_logique is None:
        logique = source.size
        affiche = source
    else:
        logique = tuple(max(1, int(round(v))) for v in taille_logique)
        affiche = source if deja_redimensionne or source.size == logique else source.resize(
            logique, Image.LANCZOS)
    photo = ImageTk.PhotoImage(affiche)
    photo._ziskbit_pil = source
    photo._ziskbit_taille_logique = logique
    return photo


def _source_pil(image):
    """Retrouve la source PIL, y compris pour une PhotoImage Tk de repli."""
    img = getattr(image, "_ziskbit_pil", None)
    if img is not None or not isinstance(image, tk.PhotoImage):
        return img
    try:
        largeur, hauteur = image.width(), image.height()
        pixels = []
        for y in range(hauteur):
            for x in range(largeur):
                couleur = image.get(x, y)[:3]
                alpha = 0 if image.transparency_get(x, y) else 255
                pixels.append(couleur + (alpha,))
        img = Image.new("RGBA", (largeur, hauteur))
        img.putdata(pixels)
        image._ziskbit_pil = img
    except (tk.TclError, TypeError, ValueError):
        return None
    return img


def _police_a_echelle(police, echelle):
    """Agrandit la taille d'une police Tk sans changer sa famille."""
    if not isinstance(police, (tuple, list)) or len(police) < 2:
        return police
    try:
        taille = float(police[1])
    except (TypeError, ValueError):
        return police
    resultat = list(police)
    resultat[1] = max(1, int(round(taille * echelle)))
    return tuple(resultat)


class _CanvasEchelle:
    """Canvas Tk qui conserve un repère logique et applique une échelle unique.

    Tk ne redimensionne ni les images ni les polices avec ``Canvas.scale``.
    Cette couche les convertit donc explicitement, tout en déléguant les tags,
    les événements et les mises à jour normales du canvas.
    """

    def __init__(self, canvas, echelle):
        self._canvas = canvas
        self.echelle = float(echelle)
        self._images = {}       # item -> PhotoImage agrandie (anti-GC)

    def __getattr__(self, nom):
        attribut = getattr(self._canvas, nom)
        if nom.startswith("create_"):
            return lambda *args, **kw: self._creer(
                attribut, nom, args, kw)
        return attribut

    def _coordonnees(self, args):
        return tuple(
            valeur * self.echelle
            if isinstance(valeur, (int, float)) and not isinstance(valeur, bool)
            else valeur
            for valeur in args
        )

    def _options(self, options):
        options = dict(options)
        if "font" in options:
            options["font"] = _police_a_echelle(
                options["font"], self.echelle)
        if "width" in options and isinstance(
                options["width"], (int, float)):
            options["width"] = max(
                0.1, options["width"] * self.echelle)
        return options

    def _image_a_echelle(self, image):
        if not image or abs(self.echelle - 1.0) < 0.001:
            return image
        img = _source_pil(image)
        if img is None:
            return image
        logique = getattr(image, "_ziskbit_taille_logique", img.size)
        taille = (max(1, int(round(logique[0] * self.echelle))),
                  max(1, int(round(logique[1] * self.echelle))))
        return _photo_image(img.resize(taille, Image.LANCZOS),
                            taille_logique=logique, deja_redimensionne=True)

    def _creer(self, methode, nom, args, kw):
        args = self._coordonnees(args)
        kw = self._options(kw)
        if nom == "create_image" and "image" in kw:
            kw["image"] = self._image_a_echelle(kw["image"])
        identifiant = methode(*args, **kw)
        if nom == "create_image" and isinstance(identifiant, int):
            self._images[identifiant] = kw.get("image", "")
        return identifiant

    def itemconfigure(self, tagOrId, cnf=None, **kw):
        if cnf is not None and not isinstance(cnf, dict):
            return self._canvas.itemconfigure(tagOrId, cnf, **kw)
        options = dict(cnf or {})
        options.update(kw)
        options = self._options(options)
        if "image" in options:
            options["image"] = self._image_a_echelle(options["image"])
            if isinstance(tagOrId, int):
                self._images[tagOrId] = options["image"]
        return self._canvas.itemconfigure(tagOrId, options)

    itemconfig = itemconfigure

    def configure(self, cnf=None, **kw):
        if cnf is not None and not isinstance(cnf, dict):
            return self._canvas.configure(cnf, **kw)
        options = dict(cnf or {})
        options.update(kw)
        for cle in ("width", "height"):
            if cle in options and isinstance(options[cle], (int, float)):
                options[cle] = max(1, int(round(
                    options[cle] * self.echelle)))
        return self._canvas.configure(options)

    config = configure

    def coords(self, tagOrId, *args):
        if not args:
            return self._canvas.coords(tagOrId)
        if len(args) == 1 and isinstance(args[0], (tuple, list)):
            args = tuple(args[0])
        return self._canvas.coords(
            tagOrId, *self._coordonnees(args))

    def move(self, tagOrId, dx, dy):
        return self._canvas.move(
            tagOrId, dx * self.echelle, dy * self.echelle)

    def delete(self, tagOrId):
        if isinstance(tagOrId, int):
            identifiants = [tagOrId]
        else:
            try:
                identifiants = self._canvas.find_withtag(tagOrId)
            except tk.TclError:
                identifiants = []
        resultat = self._canvas.delete(tagOrId)
        for identifiant in identifiants:
            self._images.pop(identifiant, None)
        return resultat


# --- Palette : identique aux volets (configuration_gui.py) --------------
BG = "#eff1f7"
PANEL = "#ffffff"
TEXT = "#202943"
MUTED = "#78829a"
ACCENT = "#5868f5"
DANGER = "#d65e7c"
LINE = "#e1e5ef"
VERT = "#2e9e6b"

# Couleur-clé : rendue totalement transparente et cliquable à travers.
TRANSPARENCE = "#010203"
# Translucide globale du panneau (0-255) : combinée à la couleur-clé via
# SetLayeredWindowAttributes(LWA_COLORKEY | LWA_ALPHA).
ALPHA_PANNEAU = 252       # Glass lisible : le bureau ne trouble pas le texte

# --- Thèmes jour / nuit ---------------------------------------------------
THEMES = {
    "jour": {
        "BG": "#f3f6fb", "PANEL": "#ffffff", "TEXT": "#172033",
        "MUTED": "#64748b", "ACCENT": "#0f9f8f", "DANGER": "#e11d48",
        "LINE": "#d9e2ec", "VERT": "#16a34a",
        "OMBRE1": "#dbe3ee", "OMBRE2": "#e8eef5",
        "INTER_RUE": "#cbd5e1", "INTER_BOUTON": "#ffffff",
        "FOND_HAUT": "#e8f0ff", "FOND_MIL": "#f3efff", "FOND_BAS": "#e6f7f2",
    },
    "nuit": {
        "BG": "#141a29", "PANEL": "#202a3d", "TEXT": "#f1f5fb",
        "MUTED": "#a5b0c3", "ACCENT": "#35c8b4", "DANGER": "#fb7185",
        "LINE": "#35445c", "VERT": "#4ade80",
        "OMBRE1": "#0b1020", "OMBRE2": "#111827",
        "INTER_RUE": "#3b4a63", "INTER_BOUTON": "#e8eaf2",
        "FOND_HAUT": "#090e1d", "FOND_MIL": "#191a38", "FOND_BAS": "#0b2427",
    },
}


def _appliquer_theme(nom):
    """Applique la palette du thème aux couleurs globales du panneau."""
    p = THEMES.get(nom, THEMES["nuit"])
    global BG, PANEL, TEXT, MUTED, ACCENT, DANGER, LINE, VERT
    global OMBRE1, OMBRE2, INTER_RUE, INTER_BOUTON
    global FOND_HAUT, FOND_MIL, FOND_BAS
    BG, PANEL, TEXT, MUTED = p["BG"], p["PANEL"], p["TEXT"], p["MUTED"]
    ACCENT, DANGER, LINE, VERT = p["ACCENT"], p["DANGER"], p["LINE"], p["VERT"]
    OMBRE1, OMBRE2 = p["OMBRE1"], p["OMBRE2"]
    INTER_RUE, INTER_BOUTON = p["INTER_RUE"], p["INTER_BOUTON"]
    FOND_HAUT, FOND_MIL, FOND_BAS = p["FOND_HAUT"], p["FOND_MIL"], p["FOND_BAS"]


def _texte_sur_couleur(couleur):
    """Choisit un texte lisible sur une pastille claire ou foncée."""
    try:
        r, g, b = ImageColor.getrgb(couleur)[:3]
        luminance = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255
    except (ValueError, TypeError):
        return "#ffffff"
    return "#08201d" if luminance > 0.58 else "#ffffff"


LARGEUR = 760
HAUTEUR = 1278
METEO_TAILLE = 64

DOSSIER_CONFIG = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Ziskbit"
FICHIER_CONFIG = DOSSIER_CONFIG / "ziskbit-panel.json"
# Minuteur de l'écran LCD du boîtier (lu en direct par lcd-soeyi.py).
FICHIER_MINUTEUR = DOSSIER_CONFIG / "lcd-soeyi.json"
FICHIER_LOG = Path(os.environ.get("TEMP", str(DOSSIER_CONFIG))) / "ziskbit-panel.log"
def _trouver_icones():
    """Dossier d'icônes météo embarqué à côté de l'application."""
    return Path(__file__).resolve().parent / "meteo"


DOSSIER_ICONES = _trouver_icones()

URL_SYSTEME = "http://127.0.0.1:8415/systeme"
URL_SANTE = "http://127.0.0.1:8420/sante"
URL_ETAT = "http://127.0.0.1:8420/etat"
# Bandeau : (clé, nom affiché, service supervisé ou None, carte associée ou None).
# Les cartes sans service ont une bascule d'affichage ; les cartes de service
# suivent aussi l'état du service. NFC et Téléphone restent des services seuls.
ITEMS_BANDEAU = (
    ("lanceur", "Lanceur", None, "lanceur"),
    ("reseau", "Réseau", "stockage", "stockage"),
    ("midi", "MIDI", "midi", "midi"),
    ("nfc", "NFC", "nfc", None),
    ("c411", "C411", None, "c411"),
    ("camera", "Caméra", None, "camera"),
    ("telephone", "Téléphone", "telephone", None),
    ("eclairage", "Éclairage", None, "eclairage"),
    ("climat", "Climat", None, "climat"),
    ("fiches", "Fiches", None, "fiches"),
    ("minuteur", "Minuteur", None, "minuteur"),
    ("monitoring_lcd", "Surveillance LCD", "monitoring_lcd", None),
)
URL_METEO = "http://127.0.0.1:8415/meteo"
URL_STOCKAGE = "http://127.0.0.1:8415/stockage"
URL_C411 = "http://127.0.0.1:8412/panneau"
URL_MIDI = "http://127.0.0.1:8416/panneau"
URL_LCD = "http://127.0.0.1:8417/lcd"

# Actions des cartes : dispatcher apps/launch.py via lance-silencieux.exe.
LANCEUR = r"C:\Ziskbit\lanceur\lance-silencieux.exe"
DOSSIER_APPS = Path(__file__).resolve().parent
CHEMIN_LAUNCH = DOSSIER_APPS / "launch.py"
CHEMIN_MIDI_PS1 = DOSSIER_APPS / "midi-appareil.ps1"
FICHES_REVISION = Path.home() / "fiches-revision"

TEAL = "#219991"
VIOLET = "#9b59b6"
OR = "#a07637"
BARRE_FOND = "#e9eef8"

DETACHE = 0x00000008          # DETACHED_PROCESS : ne bloque pas le panneau

JOURS_FR = ("lundi", "mardi", "mercredi", "jeudi", "vendredi",
            "samedi", "dimanche")
MOIS_FR = ("janvier", "fevrier", "mars", "avril", "mai", "juin",
           "juillet", "aout", "septembre", "octobre", "novembre", "decembre")

PASTILLES = ("lanceur", "reseau", "midi", "nfc", "c411")
NOMS_PASTILLES = {"lanceur": "Lanceur", "reseau": "Réseau", "midi": "MIDI",
                  "nfc": "NFC", "c411": "C411"}


def journaliser(message):
    try:
        with open(FICHIER_LOG, "a", encoding="utf-8") as flux:
            flux.write(time.strftime("%d/%m/%Y %H:%M:%S  ") + str(message) + "\n")
    except OSError:
        pass


def _ram_app_mo():
    """RAM globale de l'application, avec repli sur le calcul local."""
    valeur = ram_globale.lire_mesure()
    if valeur is not None:
        return valeur
    return ram_globale.ram_totale_mo()


# --- Bascule vers une fenêtre déjà ouverte -----------------------------
# Chaque volet lancé depuis le panel a un titre de fenêtre
# caractéristique. Si une fenêtre visible correspond déjà, on la
# restaure au premier plan au lieu de relancer une seconde instance
# (configuration et vidéosurveillance partagent le même volet).
CIBLES_FENETRE = {
    "lighting": ("Ziskbit · Éclairage",),
    "climate": ("Ziskbit · Climat",),
    "generateur": ("Générateur de lancements - Ziskbit",),
    "nfc": ("Ziskbit · Tags NFC",),
    "c411-gui": ("Ziskbit · Surveillance C411",),
    "stockage": ("Ziskbit · Gestion réseau",),
    "configuration": ("Ziskbit · Paramètres",),
    "videosurveillance": ("Ziskbit · Paramètres",),
    "telephone-assistant": ("Ziskbit · Assistant téléphone",),
    "midi": ("Ziskbit · MIDI",),
    "ecran-boitier": ("Ziskbit · Écran du boîtier",),
    "captures": ("CAMIP",),          # Explorateur du dossier captures
}

_ENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p,
                               ctypes.c_void_p)


def _fenetre_ouverte(signatures):
    """HWND d'une fenêtre visible dont le titre contient une signature,
    ou None si aucune ne correspond."""
    user32 = ctypes.windll.user32
    trouvees = []
    signatures_base = tuple(s.lower() for s in signatures)

    @_ENUMPROC
    def _enum(hwnd, _lparam):
        if user32.IsWindowVisible(hwnd):
            longueur = user32.GetWindowTextLengthW(hwnd)
            if longueur > 0:
                tampon = ctypes.create_unicode_buffer(longueur + 1)
                user32.GetWindowTextW(hwnd, tampon, longueur + 1)
                if any(s in tampon.value.lower()
                       for s in signatures_base):
                    trouvees.append(hwnd)
        return True

    user32.EnumWindows(_enum, 0)
    return trouvees[0] if trouvees else None


def _basculer_fenetre(hwnd):
    """Ramène une fenêtre au premier plan (restaurée si réduite)."""
    user32 = ctypes.windll.user32
    user32.ShowWindow(hwnd, 9)               # SW_RESTORE
    if not user32.SetForegroundWindow(hwnd):
        user32.FlashWindow(hwnd, True)


def _get_json(url, timeout=2):
    with urllib.request.urlopen(url, timeout=timeout) as reponse:
        return json.loads(reponse.read().decode("utf-8"))


def _get_texte(url, timeout=2):
    with urllib.request.urlopen(url, timeout=timeout) as reponse:
        donnees = reponse.read()
    try:
        return donnees.decode("utf-8")
    except UnicodeDecodeError:
        # Certains services (C411) renvoient du cp1252 : « — », « é »...
        return donnees.decode("cp1252", errors="replace")


class _PointWindows(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _RectWindows(ctypes.Structure):
    _fields_ = [(nom, ctypes.c_long) for nom in
                ("left", "top", "right", "bottom")]


class _MonitorInfoWindows(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_ulong),
                ("rcMonitor", _RectWindows),
                ("rcWork", _RectWindows),
                ("dwFlags", ctypes.c_ulong)]


def _zone_ecran(x, y, racine=None):
    """Zone utile du moniteur courant, barre des tâches exclue."""
    try:
        user32 = ctypes.windll.user32
        user32.MonitorFromPoint.argtypes = [_PointWindows, ctypes.c_ulong]
        user32.MonitorFromPoint.restype = ctypes.c_void_p
        user32.GetMonitorInfoW.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(_MonitorInfoWindows)]
        user32.GetMonitorInfoW.restype = ctypes.c_int
        moniteur = user32.MonitorFromPoint(_PointWindows(x, y), 2)
        info = _MonitorInfoWindows()
        info.cbSize = ctypes.sizeof(info)
        if not moniteur or not user32.GetMonitorInfoW(
                moniteur, ctypes.byref(info)):
            raise OSError("moniteur introuvable")
        zone = info.rcWork
        return zone.left, zone.top, zone.right, zone.bottom
    except Exception:
        if racine is not None:
            try:
                return (0, 0, racine.winfo_screenwidth(),
                        racine.winfo_screenheight())
            except tk.TclError:
                pass
        return None


_MONITORENUMPROC = ctypes.WINFUNCTYPE(
    ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p,
    ctypes.c_void_p, ctypes.c_void_p)


def _moniteurs_windows():
    """Enumère les moniteurs avec leurs zones pleine et de travail."""
    try:
        user32 = ctypes.windll.user32
        user32.GetMonitorInfoW.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(_MonitorInfoWindows)]
        user32.GetMonitorInfoW.restype = ctypes.c_int
        trouves = []

        @_MONITORENUMPROC
        def _enum(handle, _hdc, _rect, _lparam):
            info = _MonitorInfoWindows()
            info.cbSize = ctypes.sizeof(info)
            if user32.GetMonitorInfoW(handle, ctypes.byref(info)):
                zone, travail = info.rcMonitor, info.rcWork
                trouves.append({
                    "zone": (zone.left, zone.top, zone.right, zone.bottom),
                    "work": (travail.left, travail.top,
                             travail.right, travail.bottom),
                    "primaire": bool(info.dwFlags & 1),
                })
            return True

        user32.EnumDisplayMonitors(None, None, _enum, 0)
        return trouves
    except Exception:
        return []


def _zone_verticale():
    """Zone de travail du premier moniteur physique en orientation verticale."""
    verticaux = []
    for moniteur in _moniteurs_windows():
        gauche, haut, droite, bas = moniteur["zone"]
        if droite - gauche < bas - haut:
            verticaux.append(moniteur)
    if not verticaux:
        return None
    verticaux.sort(key=lambda item: item["zone"][0])
    return verticaux[0]["work"] or verticaux[0]["zone"]


# --- État partagé (thread de mesures -> interface) ----------------------
class Etat:
    def __init__(self):
        self.verrou = threading.Lock()
        self.cpu = 0.0
        self.ram = 0
        self.gpu = None          # None = indisponible
        self.temp_cpu = None
        self.temp_gpu = None
        self.sante = {}          # nom -> bool
        self.services = {}       # service supervisé -> bool (interrupteurs)
        # Dernière réponse valide du superviseur, conservée pour la grille
        # même si une mesure ultérieure échoue : une coupure réseau ne doit
        # pas faire réapparaître les cartes des services arrêtés.
        self.services_cartes = {}
        self.services_cartes_valides = False
        self.ram_app = None  # RAM globale de tous les processus Ziskbit (Mo)
        self.ram_app_t = 0.0
        self.meteo_txt = None
        self.meteo_cond = None
        self.disques = []        # jalon 3 : [{nom, txt, calc, rouge, chemin}]
        self.c411_txt = None     # vitesse qBittorrent (8412)
        self.c411_state = None   # état du moteur C411 (8412/status)
        self.c411_message = None # retour court d'une action On/Off
        self.c411_message_t = 0.0
        self.midi = {}           # banque, profil, maudio, arturia, f1t..k4v
        self.net_txt = None      # "↓ … ↑ …" (psutil, delta entre passages)
        self.net_prev = None     # (bytes_recv, bytes_sent) du passage précédent
        self.net_prev_t = 0.0
        self.minuteur = None     # « minuteur » de 8417/lcd : actif/reste/duree


ETAT = Etat()


def _fmt_debit(octets_par_s):
    """Débit lisible, bascule Ko/s -> Mo/s comme le skin (à 5000 Ko/s)."""
    ko = octets_par_s / 1024.0
    if ko >= 5000:
        return ("%.1f Mo/s" % (ko / 1024.0)).replace(".", ",")
    if ko >= 10:
        return "%d Ko/s" % round(ko)
    if ko >= 1:
        return ("%.1f Ko/s" % ko).replace(".", ",")
    return "%d o/s" % round(octets_par_s)


def boucle_mesures():
    """Rafraîchit l'état partagé ; ne touche jamais à tkinter."""
    psutil.cpu_percent(interval=None)          # amorçage
    while True:
        with ETAT.verrou:
            ETAT.cpu = psutil.cpu_percent(interval=None)
            ETAT.ram = psutil.virtual_memory().percent
        # Débit réseau : delta entre deux passages (2 s).
        try:
            compteurs = psutil.net_io_counters()
            maintenant = time.time()
            with ETAT.verrou:
                precedent, t0 = ETAT.net_prev, ETAT.net_prev_t
            if precedent is not None and maintenant - t0 >= 1.0:
                dt = maintenant - t0
                texte = "↓ %s   ↑ %s" % (
                    _fmt_debit((compteurs.bytes_recv - precedent[0]) / dt),
                    _fmt_debit((compteurs.bytes_sent - precedent[1]) / dt))
            else:
                texte = None
            with ETAT.verrou:
                ETAT.net_prev = (compteurs.bytes_recv, compteurs.bytes_sent)
                ETAT.net_prev_t = maintenant
                ETAT.net_txt = texte
        except (OSError, ValueError):
            pass
        try:
            champs = dict(p.split("=", 1)
                          for p in _get_texte(URL_SYSTEME).strip().split(";") if "=" in p)
            with ETAT.verrou:
                ETAT.gpu = int(champs.get("gpu_util", -1))
                ETAT.gpu = None if ETAT.gpu < 0 else ETAT.gpu
                ETAT.temp_cpu = int(champs.get("cpu_temp", -1))
                ETAT.temp_cpu = None if ETAT.temp_cpu <= 0 else ETAT.temp_cpu
                ETAT.temp_gpu = int(champs.get("gpu_temp", -1))
                ETAT.temp_gpu = None if ETAT.temp_gpu <= 0 else ETAT.temp_gpu
        except (OSError, ValueError):
            with ETAT.verrou:
                ETAT.gpu = ETAT.temp_cpu = ETAT.temp_gpu = None
        try:
            texte = _get_texte(URL_SANTE)
            avec = dict(p.split("=", 1) for p in texte.strip().split(";") if "=" in p)
            with ETAT.verrou:
                ETAT.sante = {nom: avec.get(nom) == "1" for nom in PASTILLES}
        except (OSError, ValueError):
            with ETAT.verrou:
                ETAT.sante = {}
        try:
            etat = json.loads(_get_texte(URL_ETAT, timeout=2))
            with ETAT.verrou:
                services = ({
                    nom: bool(v.get("supervise"))
                    for nom, v in etat.items() if isinstance(v, dict)
                } if isinstance(etat, dict) else {})
                ETAT.services = services
                if isinstance(etat, dict):
                    ETAT.services_cartes = dict(services)
                    ETAT.services_cartes_valides = True
        except (OSError, ValueError):
            with ETAT.verrou:
                ETAT.services = {}
        try:
            champs = dict(p.split("=", 1)
                          for p in _get_texte(URL_METEO).strip().split(";") if "=" in p)
            with ETAT.verrou:
                ETAT.meteo_txt = champs.get("txt") or None
                cond = champs.get("cond") or None
                ETAT.meteo_cond = cond if cond in ("clear", "cloud", "rain",
                                                   "snow", "storm", "fog") else None
        except (OSError, ValueError):
            with ETAT.verrou:
                ETAT.meteo_txt = ETAT.meteo_cond = None
        try:
            champs = dict(p.split("=", 1)
                          for p in _get_texte(URL_STOCKAGE, timeout=4).strip().split(";")
                          if "=" in p)
            nombre = int(champs.get("n", "0") or "0")
            disques = []
            for i in range(1, nombre + 1):
                try:
                    calc = int(champs.get("d%dcalc" % i, "0") or "0")
                except ValueError:
                    calc = 0
                disques.append({
                    "nom": champs.get("d%dnom" % i, ""),
                    "txt": champs.get("d%dtxt" % i, ""),
                    "calc": max(0, min(100, calc)),
                    "rouge": champs.get("d%drouge" % i) == "1",
                    "chemin": champs.get("d%dchemin" % i, "")})
            with ETAT.verrou:
                ETAT.disques = disques
        except (OSError, ValueError):
            pass          # on garde les dernières valeurs connues
        try:
            champs = dict(p.split("=", 1)
                          for p in _get_texte(URL_C411, timeout=4).strip().split(";")
                          if "=" in p)
            with ETAT.verrou:
                ETAT.c411_txt = champs.get("vitetxt") or None
                ETAT.c411_state = champs.get("state") or None
        except (OSError, ValueError):
            pass          # on garde les dernières valeurs connues
        time.sleep(2.0)


def boucle_midi():
    """MIDI temps réel : interroge midi-nexus (8416) toutes les 250 ms,
    la fréquence de référence du panneau — les faders et knobs du
    panneau suivent le contrôleur quasi instantanément."""
    while True:
        try:
            champs = dict(p.split("=", 1)
                          for p in _get_texte(URL_MIDI, timeout=1).strip().split(";")
                          if "=" in p)
            with ETAT.verrou:
                ETAT.midi = champs
        except (OSError, ValueError):
            pass          # on garde le dernier état MIDI connu
        time.sleep(0.25)


def boucle_minuteur():
    """Minuteur de l'écran LCD : lit 8417/lcd chaque seconde (état partagé,
    sans toucher à tkinter)."""
    while True:
        try:
            etat = _get_json(URL_LCD, timeout=1)
            with ETAT.verrou:
                ETAT.minuteur = (etat.get("minuteur")
                                 if isinstance(etat, dict) else None)
        except (OSError, ValueError):
            pass          # service arrêté : on garde le dernier état connu
        time.sleep(1.0)


def attendre_affichage(h_event, courant):
    """Attend le signal du menu tray du lanceur et demande à la fenêtre
    COURANTE de venir au premier plan (reconstruite à chaque changement
    de thème)."""
    kernel32 = ctypes.windll.kernel32
    while True:
        kernel32.WaitForSingleObject(h_event, 0xFFFFFFFF)  # INFINITE
        racine = courant.get("racine")
        panneau = courant.get("panneau")
        if racine is not None and panneau is not None:
            racine.after(0, panneau.afficher_au_premier_plan)


# --- Dessin -------------------------------------------------------------
def arrondi(canvas, x1, y1, x2, y2, rayon, **kwargs):
    """Rectangle a coins DROITS sur un Canvas. Polygone non lisse
    (compatible avec canvas.coords pour le redimensionnement des
    faders MIDI) ; le rayon est force a zero."""
    kwargs["smooth"] = False
    return canvas.create_polygon(
        *_points_arrondi(x1, y1, x2, y2, 0), **kwargs)


def _points_arrondi(x1, y1, x2, y2, rayon):
    """Points du polygone arrondi — séparé pour pouvoir déplacer un
    polygone existant avec canvas.coords sans le recréer (faders MIDI)."""
    rayon = 0          # coins droits : le rayon est ignore
    return (x1 + rayon, y1, x2 - rayon, y1, x2, y1, x2, y1 + rayon,
            x2, y2 - rayon, x2, y2, x2 - rayon, y2, x1 + rayon, y2,
            x1, y2, x1, y2 - rayon, x1, y1 + rayon, x1, y1)


class Jauge:
    """Arc de progression 270°, rendu PIL antialiasé (le Canvas tkinter
    pixelise), anneau et texte parfaitement concentriques."""

    LARGEUR_TRAIT = 9
    RAYON = 38
    SUR_ECHANTILLONNAGE = 4
    ANGLE_DEBUT = 130            # ouverture symétrique vers le bas
    AMPLITUDE = 280

    def __init__(self, canvas, cx, cy, titre):
        self.canvas = canvas
        self.cx, self.cy = cx, cy
        self.titre = titre
        self.derniere_valeur = None
        self.derniere_image = None      # référence PhotoImage (anti-GC)
        cote = 2 * (self.RAYON + self.LARGEUR_TRAIT // 2 + 2)
        self.cote = cote
        # L'ouverture de l'anneau est centrée en bas : l'encre s'arrête au
        # niveau sin(angle de fin), donc le centre VISUEL remonte de
        # RAYON * (1 - sin) / 2. On descend l'image d'autant pour que
        # l'anneau paraisse centré autour du texte de valeur.
        fin = math.radians((self.ANGLE_DEBUT + self.AMPLITUDE) % 360)
        self.decalage = self.RAYON * (1 - math.sin(fin)) / 2
        self.id_anneau = canvas.create_image(cx, cy + self.decalage,
                                             image="")
        self.id_texte = canvas.create_text(
            cx, cy, text="—", font=("Segoe UI Semibold", 15), fill=TEXT)
        self.id_titre = canvas.create_text(
            cx, cy + self.RAYON + 16, text=titre,
            font=("Segoe UI", 11), fill=MUTED)

    def _rendre(self, valeur, couleur):
        """Anneau en dégradé avec lueur douce, rendu PIL 4x antialiasé."""
        ech = self.SUR_ECHANTILLONNAGE
        cote = self.cote * ech
        img = Image.new("RGBA", (cote, cote), (0, 0, 0, 0))
        dessin = ImageDraw.Draw(img)
        marge = (self.LARGEUR_TRAIT // 2 + 2) * ech
        boite = (marge, marge, cote - marge, cote - marge)
        fin = self.ANGLE_DEBUT + self.AMPLITUDE
        dessin.arc(boite, self.ANGLE_DEBUT, fin,
                   fill=LINE, width=self.LARGEUR_TRAIT * ech)
        if valeur > 0:
            c1 = ImageColor.getrgb(couleur)
            c2 = (154, 107, 255) if couleur == ACCENT else (240, 147, 127)
            angle_fin = self.ANGLE_DEBUT + max(
                1.0, self.AMPLITUDE * valeur / 100.0)
            # lueur : arc large et translucide sous le trait
            dessin.arc(boite, self.ANGLE_DEBUT, angle_fin,
                       fill=c1 + (46,), width=(self.LARGEUR_TRAIT + 5) * ech)
            # trait en dégradé, segment par segment
            segments = 48
            for i in range(segments):
                a0 = self.ANGLE_DEBUT + (angle_fin - self.ANGLE_DEBUT) * i / segments
                a1 = self.ANGLE_DEBUT + (angle_fin - self.ANGLE_DEBUT) * (i + 1) / segments + 0.6
                t = i / max(1, segments - 1)
                c = tuple(int(c1[k] * (1 - t) + c2[k] * t) for k in range(3))
                dessin.arc(boite, a0, a1, fill=c + (255,),
                           width=self.LARGEUR_TRAIT * ech)
        img = img.resize((self.cote, self.cote), Image.LANCZOS)
        self.derniere_image = _photo_image(img)
        self.canvas.itemconfigure(self.id_anneau, image=self.derniere_image)

    def mettre(self, valeur, sous_texte=None):
        if valeur is None:
            if self.derniere_valeur is not None:
                self._rendre(0, LINE)
                self.derniere_valeur = None
            self.canvas.itemconfigure(self.id_texte, text="—", fill=MUTED)
        else:
            if (self.derniere_valeur is None
                    or abs(valeur - self.derniere_valeur) >= 1.0):
                couleur = ACCENT if valeur < 85 else DANGER
                self._rendre(valeur, couleur)
                self.derniere_valeur = valeur
            self.canvas.itemconfigure(self.id_texte,
                                      text="%d%%" % round(valeur), fill=TEXT)
        if sous_texte is not None:
            self.canvas.itemconfigure(self.id_titre,
                                      text="%s  %s" % (self.titre, sous_texte))


class MeteoAnimee:
    """Pictogrammes météo cinématiques (PIL) : sprites doux précalculés,
    dégradés radiaux, lueurs et ombres portées, le tout atténué par un
    vignetage radial et une opacité globale pour se fondre dans le widget.
    72 frames par condition, générées en tâche de fond."""

    TAILLE = 80
    SS = 6
    IMAGES = 72
    OPACITE = 0.92

    OR = (240, 178, 58)
    OR_CLAIR = (250, 214, 130)
    BLANC = (255, 255, 255)
    GOUTTE = (88, 104, 245)
    FLOCON = (150, 178, 224)
    BRUME = (150, 162, 190)

    def __init__(self):
        self._condition = None
        self._images = ()
        try:
            r, g, b = ImageColor.getrgb(BG)[:3]
            luminance = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255
            self.clair = luminance > 0.65
        except (ValueError, TypeError):
            self.clair = False

    def images(self, cond):
        if cond != self._condition:
            methode = getattr(self, "_" + cond, None)
            if methode is None:
                raise ValueError("condition inconnue : %s" % cond)
            self._images = methode()
            self._condition = cond
        return self._images

    # --- outils de rendu -------------------------------------------------
    @staticmethod
    def _onde(t, tours=1.0):
        return math.sin(2 * math.pi * tours * t)

    def _vide(self, s):
        return Image.new("RGBA", (s, s), (0, 0, 0, 0))

    def _radial(self, s, cx, cy, r, couleur, a_centre, a_bord, gamma=1.0):
        """Disque à dégradé radial (cx, cy, r en pixels du canevas)."""
        n = 44
        petit = Image.new("RGBA", (n, n), (0, 0, 0, 0))
        px = petit.load()
        for j in range(n):
            for i in range(n):
                dist = (math.hypot((i + .5) / n - cx / s,
                                   (j + .5) / n - cy / s) * s / r)
                if dist < 1.0:
                    a = int(a_centre + (a_bord - a_centre) * dist ** gamma)
                    px[i, j] = couleur + (max(0, min(255, a)),)
        return petit.resize((s, s), Image.BICUBIC)

    def _vignette(self, s):
        """Masque L : plein au centre, nul aux coins (lissé)."""
        n = 44
        petit = Image.new("L", (n, n), 0)
        px = petit.load()
        c = n / 2
        for j in range(n):
            for i in range(n):
                dist = math.hypot((i + .5 - c) / c, (j + .5 - c) / c)
                f = max(0.0, min(1.0, (1.28 - dist) / 0.42))
                px[i, j] = int(255 * f * f * (3 - 2 * f))
        return petit.resize((s, s), Image.BICUBIC)

    def _finir(self, frames):
        """Vignetage radial + opacité globale + réduction LANCZOS."""
        s = self.TAILLE * self.SS
        vignette = self._vignette(s)
        opacite = self.OPACITE
        final = []
        for img in frames:
            r, g, b, a = img.split()
            a = ImageChops.multiply(a, vignette)
            a = a.point(lambda v: int(v * opacite))
            final.append(Image.merge("RGBA", (r, g, b, a)).resize(
                (self.TAILLE, self.TAILLE), Image.LANCZOS))
        return tuple(final)

    def _attenuer(self, img, facteur):
        """Copie de l'image avec l'alpha multiplié (0-1)."""
        if facteur >= 0.999:
            return img
        copie = img.copy()
        copie.putalpha(copie.getchannel("A").point(
            lambda v: int(v * facteur)))
        return copie

    def _nuage_couche(self, s, u, sombre=False, opacite=1.0, dy=0.0):
        """Nuage en dégradé vertical + ombre portée douce (statique)."""
        couche = self._vide(s)
        masque = Image.new("L", (s, s), 0)
        md = ImageDraw.Draw(masque)
        for (x0, y0, x1, y1) in ((12, 20, 42, 42), (26, 11, 54, 36),
                                 (8, 28, 52, 40), (16, 13, 35, 33)):
            md.ellipse([x0 * u, (y0 + dy) * u, x1 * u, (y1 + dy) * u],
                       fill=255)
        if self.clair:
            haut = (157, 181, 211) if not sombre else (112, 137, 174)
            bas = (105, 139, 181) if not sombre else (100, 120, 155)
        else:
            haut = (255, 255, 255) if not sombre else (168, 178, 205)
            bas = (203, 212, 234) if not sombre else (114, 126, 158)
        grad = Image.new("RGB", (1, s))
        for y in range(s):
            f = y / s
            grad.putpixel((0, y), tuple(
                int(haut[k] + (bas[k] - haut[k]) * f) for k in range(3)))
        if opacite < 1.0:
            masque = masque.point(lambda v: int(v * opacite))
        couche.paste(grad.resize((s, s)), (0, 0), masque)
        ombre = self._vide(s)
        ImageDraw.Draw(ombre).ellipse([12 * u, (36 + dy) * u,
                                       56 * u, (46 + dy) * u],
                                      fill=(32, 41, 67, 60))
        ombre = ombre.filter(ImageFilter.GaussianBlur(3 * u))
        scene = self._vide(s)
        scene.alpha_composite(ombre)
        scene.alpha_composite(couche)
        return scene

    def _petit_nuage(self, s, u, opacite=0.6):
        """Nuage lointain translucide (décor qui traverse)."""
        masque = Image.new("L", (s, s), 0)
        md = ImageDraw.Draw(masque)
        for (x0, y0, x1, y1) in ((28, 8, 50, 22), (40, 4, 62, 18),
                                 (24, 14, 60, 22)):
            md.ellipse([x0 * u, y0 * u, x1 * u, y1 * u], fill=255)
        masque = masque.filter(ImageFilter.GaussianBlur(2 * u))
        masque = masque.point(lambda v: int(v * opacite))
        couche = self._vide(s)
        couche.paste(Image.new("RGB", (s, s), (226, 232, 244)), (0, 0),
                     masque)
        return couche

    def _goutte_sprite(self, longueur, largeur):
        """Goutte effilée, bords doux."""
        img = Image.new("RGBA", (largeur * 4, longueur + largeur * 2),
                        (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        cx = img.width // 2
        d.polygon([(cx - largeur, largeur), (cx + largeur, largeur),
                   (cx, img.height - largeur)],
                  fill=self.GOUTTE + (200,))
        d.ellipse([cx - largeur, 0, cx + largeur, largeur * 2],
                  fill=self.GOUTTE + (200,))
        return img.filter(ImageFilter.GaussianBlur(max(1, largeur // 3)))

    def _flocon_sprite(self, r_px):
        """Flocon : cristal 6 branches + halo doux."""
        taille = int(r_px * 4)
        img = Image.new("RGBA", (taille, taille), (0, 0, 0, 0))
        c = taille / 2
        for i in range(3):
            rr = r_px * (1.15 + 0.45 * i)
            a = 55 - 16 * i
            ImageDraw.Draw(img).ellipse([c - rr, c - rr, c + rr, c + rr],
                                        fill=self.FLOCON + (a,))
        d = ImageDraw.Draw(img)
        for i in range(3):
            a = math.radians(60 * i)
            dx, dy = r_px * math.cos(a), r_px * math.sin(a)
            d.line([c - dx, c - dy, c + dx, c + dy],
                   fill=self.FLOCON + (235,), width=max(2, int(r_px / 2.2)))
        return img

    def _eclair_couche(self, s, u):
        """Éclair avec lueur (halo flou + cœur clair)."""
        pts = ((34, 38), (29, 48), (33, 48), (27, 60),
               (37, 46), (32, 46), (37, 38))
        coeur = self._vide(s)
        ImageDraw.Draw(coeur).polygon([(x * u, y * u) for x, y in pts],
                                      fill=(255, 224, 130, 255))
        lueur = coeur.filter(ImageFilter.GaussianBlur(3.5 * u))
        scene = self._vide(s)
        scene.alpha_composite(lueur)
        scene.alpha_composite(lueur)      # double la lueur
        scene.alpha_composite(coeur)
        return scene

    # --- conditions -------------------------------------------------------
    def _clear(self):
        s = self.TAILLE * self.SS
        u = s / 64.0
        c = 32 * u
        base = self._vide(s)
        base.alpha_composite(self._radial(s, c, c, 30 * u, self.OR, 60, 0,
                                          gamma=1.6))
        base.alpha_composite(self._radial(s, c, c, 14 * u, self.OR, 255, 150,
                                          gamma=0.8))
        base.alpha_composite(self._radial(s, c - 4.5 * u, c - 5.5 * u,
                                          6.5 * u, (255, 240, 200), 240, 0))
        frames = []
        for i in range(self.IMAGES):
            t = i / self.IMAGES
            img = base.copy()
            d = ImageDraw.Draw(img)
            r0, r1 = 21 * u, 27 * u
            for k in range(12):
                a = 2 * math.pi * k / 12 + 2 * math.pi * t
                x0, y0 = c + r0 * math.cos(a), c + r0 * math.sin(a)
                x1, y1 = c + r1 * math.cos(a), c + r1 * math.sin(a)
                d.line([x0, y0, x1, y1], fill=self.OR + (235,),
                       width=max(2, int(2.2 * u)))
                rr = 1.8 * u
                d.ellipse([x1 - rr, y1 - rr, x1 + rr, y1 + rr],
                          fill=self.OR + (235,))
            frames.append(img)
        return self._finir(frames)

    def _cloud(self):
        s = self.TAILLE * self.SS
        u = s / 64.0
        principal = self._nuage_couche(s, u)
        lointain = self._petit_nuage(s, u)
        halo = self._radial(s, 32 * u, 34 * u, 30 * u,
                            (120, 180, 255), 38, 0, gamma=1.4)
        frames = []
        for i in range(self.IMAGES):
            t = i / self.IMAGES
            img = self._vide(s)
            img.alpha_composite(halo)
            x = int(-26 * u + 118 * u * t)
            if x < s:
                img.alpha_composite(lointain, (max(0, x), int(4 * u)))
            # Léger flottement du nuage principal, visible sans surcharge.
            dx = int(2.5 * u * math.cos(2 * math.pi * t))
            dy = int(2.0 * u * math.sin(2 * math.pi * t))
            img.alpha_composite(principal, (dx, dy))
            frames.append(img)
        return self._finir(frames)

    def _rain(self):
        s = self.TAILLE * self.SS
        u = s / 64.0
        nuage = self._nuage_couche(s, u, dy=-3)
        halo = self._radial(s, 32 * u, 34 * u, 30 * u,
                            (88, 140, 245), 32, 0, gamma=1.4)
        goutte = self._goutte_sprite(int(8 * u), int(1.7 * u))
        niveaux = tuple(self._attenuer(goutte, f) for f in
                        (1.0, 0.75, 0.5, 0.25, 0.0))
        frames = []
        for i in range(self.IMAGES):
            t = i / self.IMAGES
            img = self._vide(s)
            img.alpha_composite(halo)
            img.alpha_composite(nuage)
            for k in range(6):
                phase = (t + k / 6) % 1
                x = 20 * u + 5 * u * k + 1.5 * u * self._onde(phase, 2)
                y = 40 * u + 20 * u * phase
                if phase > 0.92:
                    continue
                a = 1.0 if phase < 0.72 else (0.92 - phase) / 0.2
                niv = niveaux[min(4, max(0, int((1 - a) * 4)))]
                img.alpha_composite(niv, (int(x - niv.width / 2),
                                          int(y - niv.height / 2)))
            frames.append(img)
        return self._finir(frames)

    def _snow(self):
        s = self.TAILLE * self.SS
        u = s / 64.0
        nuage = self._nuage_couche(s, u, dy=-3)
        halo = self._radial(s, 32 * u, 34 * u, 30 * u,
                            (150, 178, 224), 32, 0, gamma=1.4)
        flocons = tuple(self._flocon_sprite(int((1.5 + 0.45 * v) * u))
                        for v in range(3))
        frames = []
        for i in range(self.IMAGES):
            t = i / self.IMAGES
            img = self._vide(s)
            img.alpha_composite(halo)
            img.alpha_composite(nuage)
            for k in range(7):
                phase = (t + k / 7) % 1
                if phase > 0.95:
                    continue
                x = 17 * u + 4.8 * u * k + 3.2 * u * self._onde(phase, 2)
                y = 38 * u + 22 * u * phase
                a = 1.0 if phase < 0.75 else (0.95 - phase) / 0.2
                flocon = flocons[k % 3]
                if a < 1.0:
                    flocon = self._attenuer(flocon, a)
                img.alpha_composite(flocon,
                                    (int(x - flocon.width / 2),
                                     int(y - flocon.height / 2)))
            frames.append(img)
        return self._finir(frames)

    def _storm(self):
        s = self.TAILLE * self.SS
        u = s / 64.0
        nuage = self._nuage_couche(s, u, sombre=True, dy=-3)
        halo = self._radial(s, 32 * u, 34 * u, 30 * u,
                            (124, 139, 255), 34, 0, gamma=1.4)
        goutte = self._attenuer(self._goutte_sprite(int(7 * u),
                                                    int(1.5 * u)), 0.7)
        eclair = self._eclair_couche(s, u)
        frames = []
        for i in range(self.IMAGES):
            t = i / self.IMAGES
            img = self._vide(s)
            img.alpha_composite(halo)
            img.alpha_composite(nuage)
            for k in range(4):
                phase = (t + k / 4) % 1
                if phase > 0.85:
                    continue
                x = 18 * u + 4.5 * u * k
                y = 40 * u + 16 * u * phase
                img.alpha_composite(goutte, (int(x - goutte.width / 2),
                                             int(y - goutte.height / 2)))
            # deux flashs rapides par cycle
            flash = (math.exp(-((t - 0.18) / 0.025) ** 2)
                     + 0.55 * math.exp(-((t - 0.25) / 0.035) ** 2))
            if flash > 0.03:
                img.alpha_composite(self._attenuer(eclair,
                                                   min(1.0, flash)))
            frames.append(img)
        return self._finir(frames)

    def _fog(self):
        s = self.TAILLE * self.SS
        u = s / 64.0
        principal = self._nuage_couche(s, u, opacite=0.5, dy=-4)
        bandes = []
        for k in range(3):
            b = self._vide(s)
            ImageDraw.Draw(b).rounded_rectangle(
                [10 * u, 0, 54 * u, 4.2 * u], radius=2.1 * u,
                fill=self.BRUME + (135 - 25 * k,))
            bandes.append(b.filter(ImageFilter.GaussianBlur(1.2 * u)))
        frames = []
        for i in range(self.IMAGES):
            t = i / self.IMAGES
            img = self._vide(s)
            img.alpha_composite(principal)
            for k in range(3):
                dec = 5 * u * self._onde(t + k / 3)
                y = (39 + 8.5 * k) * u
                img.alpha_composite(bandes[k], (int(dec), int(y)))
            frames.append(img)
        return self._finir(frames)


# --- Panneau ------------------------------------------------------------

class PictosVifs:
    """Pictos de cartes photoréalistes et animés (PIL) : tuiles en
    dégradé avec bevel et reflet, objets sphériques ombrés, lueurs
    pulsées, reflets balayants. 48 frames (2,4 s à 20 i/s) par picto,
    générées en tâche de fond puis lues en boucle sobre."""

    TAILLE = 40
    TAILLE_HD = 80       # source 2× pour les pictogrammes animés des cartes
    SS = 6
    IMAGES = 48

    def __init__(self):
        self._cache = {}
        self._cache_statique = {}

    def frames(self, nom):
        if nom not in self._cache:
            methode = getattr(self, "px_" + nom, None)
            if methode is None:
                raise ValueError("picto inconnu : %s" % nom)
            brut = [methode(i / self.IMAGES) for i in range(self.IMAGES)]
            self._cache[nom] = tuple(
                b.resize((self.TAILLE_HD, self.TAILLE_HD), Image.LANCZOS)
                for b in brut)
        return self._cache[nom]

    # --- outils de rendu --------------------------------------------------
    def _vide(self, s):
        return Image.new("RGBA", (s, s), (0, 0, 0, 0))

    def _couleur_tuile(self, fond):
        if isinstance(fond, str):
            return tuple(int(fond[i:i + 2], 16) for i in (1, 3, 5)) + (255,)
        return fond

    def _tuile(self, s, fond, coin=.32):
        """Tuile arrondie : dégradé vertical (haut plus clair) + bevel."""
        haut = tuple(min(255, c + 14) for c in fond[:3])
        bas = tuple(max(0, c - 16) for c in fond[:3])
        grad = Image.new("RGB", (1, s))
        for y in range(s):
            f = y / s
            grad.putpixel((0, y), tuple(
                int(haut[k] + (bas[k] - haut[k]) * f) for k in range(3)))
        img = self._vide(s)
        masque = Image.new("L", (s, s), 0)
        ImageDraw.Draw(masque).rounded_rectangle(
            (0, 0, s - 1, s - 1), int(s * coin), fill=255)
        img.paste(grad.resize((s, s)), (0, 0), masque)
        bev = self._vide(s)
        ImageDraw.Draw(bev).rounded_rectangle(
            (0, 0, s - 1, s - 1), int(s * coin),
            outline=(255, 255, 255, 80), width=max(2, s // 90))
        img.alpha_composite(bev)
        return img, masque

    def _reflet(self, img, s, masque, alpha=46):
        """Gloss : voûte claire en haut de tuile (plastique lisse)."""
        reflet = self._vide(s)
        ImageDraw.Draw(reflet).ellipse(
            (-s * .1, -s * .38, s * 1.1, s * .40),
            fill=(255, 255, 255, alpha))
        reflet = reflet.filter(ImageFilter.GaussianBlur(s * .05))
        reflet.putalpha(ImageChops.multiply(reflet.getchannel("A"), masque))
        img.alpha_composite(reflet)

    def _lueur(self, img, s, centre, r, couleur, alpha):
        lueur = self._vide(s)
        ImageDraw.Draw(lueur).ellipse(
            (centre[0] - r, centre[1] - r, centre[0] + r, centre[1] + r),
            fill=couleur + (alpha,))
        img.alpha_composite(lueur.filter(ImageFilter.GaussianBlur(r * .45)))

    def _sphere(self, s, cx, cy, r, c1, c2, a1=255, a2=255, dec=.35):
        """Disque à dégradé radial décentré (éclairage sphérique)."""
        n = 40
        petit = Image.new("RGBA", (n, n), (0, 0, 0, 0))
        px = petit.load()
        ox, oy = cx - r * dec, cy - r * dec
        for j in range(n):
            for i in range(n):
                x = (i + .5) / n * s
                y = (j + .5) / n * s
                dist = math.hypot(x - ox, y - oy) / (r * (1 + dec))
                if dist < 1.0:
                    f = dist ** 1.15
                    px[i, j] = tuple(
                        int(c1[k] + (c2[k] - c1[k]) * f) for k in range(3)) +                         (int(a1 + (a2 - a1) * f),)
        return petit.resize((s, s), Image.BICUBIC)

    def _grad_vertical(self, s, masque, haut, bas):
        couche = self._vide(s)
        grad = Image.new("RGB", (1, s))
        for y in range(s):
            f = y / s
            grad.putpixel((0, y), tuple(
                int(haut[k] + (bas[k] - haut[k]) * f) for k in range(3)))
        couche.paste(grad.resize((s, s)), (0, 0), masque)
        return couche

    def _balayage(self, img, s, masque, t, alpha=56, vitesse=1.4, ep=None):
        """Bande de lumière diagonale qui traverse la tuile."""
        if ep is None:
            ep = s * .16
        bal = ((t * vitesse) % 1.4) - .2
        balayage = self._vide(s)
        ImageDraw.Draw(balayage).polygon(
            ((s * bal - ep, 0), (s * bal, 0),
             (s * bal + ep, s), (s * bal + ep * 0, s)),
            fill=(255, 255, 255, alpha))
        balayage.putalpha(ImageChops.multiply(
            balayage.getchannel("A"), masque))
        img.alpha_composite(balayage.filter(ImageFilter.GaussianBlur(s * .02)))


    def _grad_radial(self, s, cx, cy, rx, ry, arrets):
        """Disque à dégradé radial multi-arrêts [(pos, (r,g,b,a)), ...]."""
        n = 64
        petit = Image.new("RGBA", (n, n), (0, 0, 0, 0))
        px = petit.load()
        for j in range(n):
            for i in range(n):
                x = (i + .5) / n
                y = (j + .5) / n
                dist = math.hypot((x - cx / s) * s / rx,
                                  (y - cy / s) * s / ry)
                if dist >= 1.0:
                    px[i, j] = (0, 0, 0, 0)
                    continue
                dist = min(1.0, dist)
                for k in range(len(arrets) - 1):
                    p0, c0 = arrets[k]
                    p1, c1 = arrets[k + 1]
                    if dist <= p1 or k == len(arrets) - 2:
                        f = 0 if p1 == p0 else (dist - p0) / (p1 - p0)
                        f = max(0.0, min(1.0, f))
                        px[i, j] = tuple(
                            int(c0[m] + (c1[m] - c0[m]) * f) for m in range(4))
                        break
        return petit.resize((s, s), Image.BICUBIC)

    def _grad_vertical_masque(self, s, masque, arrets):
        """Dégradé vertical multi-arrêts [(pos, (r,g,b,a)),...] sous masque."""
        h = s
        col = Image.new("RGBA", (1, h))
        px = col.load()
        for y in range(h):
            f = y / h
            for k in range(len(arrets) - 1):
                p0, c0 = arrets[k]
                p1, c1 = arrets[k + 1]
                if f <= p1 or k == len(arrets) - 2:
                    g = 0 if p1 == p0 else (f - p0) / (p1 - p0)
                    g = max(0.0, min(1.0, g))
                    px[0, y] = tuple(int(c0[m] + (c1[m] - c0[m]) * g)
                                     for m in range(4))
                    break
        couche = self._vide(s)
        couche.paste(col.resize((s, s)), (0, 0), masque)
        return couche

    def _flamme(self, img, s, cx, cy, rb, t, phase=0.0):
        """Flamme photoréaliste : 3 couches dégradé radial + vacillement."""
        vac = math.sin(2 * math.pi * (1.7 * t + phase))
        vac2 = math.sin(2 * math.pi * (2.9 * t + phase + .4))
        penche = .07 * vac
        haut = cy - rb * (1.85 + .10 * vac2)

        def bez(p0, c, p1, n=16):
            return [((1 - tt) ** 2 * p0[0] + 2 * (1 - tt) * tt * c[0]
                     + tt ** 2 * p1[0],
                     (1 - tt) ** 2 * p0[1] + 2 * (1 - tt) * tt * c[1]
                     + tt ** 2 * p1[1]) for tt in (i / n for i in range(n + 1))]

        gauche = (cx - .92 * rb, cy + .30 * rb)
        droite = (cx + .92 * rb, cy + .30 * rb)
        pointe = (cx + penche * rb, haut)
        bas = [(cx + rb * .92 * math.cos(math.pi + math.pi * i / 16),
                cy + .55 * rb * math.sin(math.pi + math.pi * i / 16)
                + .30 * rb) for i in range(1, 16)]
        poly = bez(pointe, (cx - .10 * rb, cy - .75 * rb), gauche) \
            + bas + bez(droite, (cx + .30 * rb, cy - .68 * rb), pointe)
        masque = Image.new("L", (s, s), 0)
        ImageDraw.Draw(masque).polygon(poly, fill=255)
        bx0, by0, bx1, by1 = masque.getbbox()
        # couche externe orange diffuse
        ext = self._grad_radial(
            s, cx, cy - rb * .45, rb * 1.35, rb * 1.75,
            [(0.0, (255, 190, 90, 235)), (0.55, (255, 140, 50, 210)),
             (1.0, (200, 70, 20, 0))])
        ext.putalpha(ImageChops.multiply(ext.getchannel("A"), masque))
        ext = ext.filter(ImageFilter.GaussianBlur(rb * .10))
        img.alpha_composite(ext)
        # couche médiane jaune
        mid = self._grad_radial(
            s, cx, cy - rb * .30, rb * .85, rb * 1.15,
            [(0.0, (255, 244, 190, 255)), (0.6, (255, 210, 100, 230)),
             (1.0, (255, 150, 60, 0))])
        mid.putalpha(ImageChops.multiply(mid.getchannel("A"), masque))
        mid = mid.filter(ImageFilter.GaussianBlur(rb * .06))
        img.alpha_composite(mid)
        # cœur blanc-bleuté
        coeur = self._grad_radial(
            s, cx - rb * .05, cy + rb * .18, rb * .34, rb * .42,
            [(0.0, (255, 255, 250, 245)), (0.6, (255, 250, 225, 200)),
             (1.0, (255, 235, 180, 0))])
        coeur = coeur.filter(ImageFilter.GaussianBlur(rb * .05))
        img.alpha_composite(coeur)
        return masque

    PHOTOS_APPAREIL = {
        "tfp": ("materiel/trigger-finger-pro.png", None),
        "arturia": ("materiel/keylab-essential-49.png", None),
    }

    def photo_appareil(self, nom, actif):
        """Badge appareil découpé dans la vraie photo produit :
        voile violet quand l'appareil est actif, rendu éteint sinon."""
        cle = (nom, actif)
        if not hasattr(self, "_cache_photos_appareil"):
            self._cache_photos_appareil = {}
        if cle in self._cache_photos_appareil:
            return self._cache_photos_appareil[cle]
        s = self.TAILLE
        chemin, cadrage = self.PHOTOS_APPAREIL[nom]
        chemin = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              chemin)
        img = Image.open(chemin).convert("RGBA")
        if cadrage is None:
            # appareil en entier : la photo est adaptée au carré (letterbox)
            w, h = img.size
            marge = int(s * .06)
            echelle = min((s - 2 * marge) / w, (s - 2 * marge) / h)
            nw, nh = max(1, int(w * echelle)), max(1, int(h * echelle))
            img = img.resize((nw, nh), Image.LANCZOS)
            canvas = Image.new("RGBA", (s, s), (0, 0, 0, 0))
            canvas.alpha_composite(img, ((s - nw) // 2, (s - nh) // 2))
            img = canvas
        else:
            W, H = img.size
            x0, y0, x1, y1 = cadrage
            img = img.crop((int(x0 * W), int(y0 * H), int(x1 * W), int(y1 * H)))
            w, h = img.size
            cote = min(w, h)
            img = img.crop(((w - cote) // 2, (h - cote) // 2,
                            (w + cote) // 2, (h + cote) // 2))
            img = img.resize((s, s), Image.LANCZOS)
        masque = Image.new("L", (s, s), 0)
        ImageDraw.Draw(masque).rounded_rectangle(
            (0, 0, s - 1, s - 1), int(s * .32), fill=255)
        if actif:
            img = ImageEnhance.Brightness(img).enhance(1.08)
            voile = Image.new("RGBA", (s, s), (155, 89, 182, 62))
            voile.putalpha(ImageChops.multiply(
                voile.getchannel("A"),
                ImageChops.multiply(masque, img.getchannel("A"))))
            img.alpha_composite(voile)
        else:
            # appareil désactivé : photo passée en niveaux de gris, atténuée
            alpha = img.getchannel("A")
            img = ImageOps.grayscale(img).convert("RGBA")
            img.putalpha(alpha)
            img = ImageEnhance.Brightness(img).enhance(.82)
        img.putalpha(masque)
        ref = self._vide(s)
        ImageDraw.Draw(ref).ellipse(
            (-s * .1, -s * .40, s * 1.1, s * .38),
            fill=(255, 255, 255, 70))
        ref = ref.filter(ImageFilter.GaussianBlur(s * .05))
        ref.putalpha(ImageChops.multiply(ref.getchannel("A"), masque))
        img.alpha_composite(ref)
        ImageDraw.Draw(img).rounded_rectangle(
            (0, 0, s - 1, s - 1), int(s * .32),
            outline=(255, 255, 255, 110), width=1)
        img = img.resize((self.TAILLE, self.TAILLE), Image.LANCZOS)
        self._cache_photos_appareil[cle] = img
        return img

    def fond_appareil(self, actif=False):
        """Panneau M-Audio photoréaliste (4 knobs, 4 faders, 4 boutons) au
        fond de la carte MIDI : cadran argenté opaque, coins arrondis.
        Les 4 boutons s'allument en violet quand l'appareil est actif,
        s'éteignent en gris sombre sinon."""
        cache = getattr(self, "_cache_fond_appareil", None)
        if cache is None:
            cache = self._cache_fond_appareil = {}
        cle = ("tfp", actif)
        if cle in cache:
            return cache[cle]
        chemin = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "materiel/trigger-finger-pro.png")
        try:
            src = Image.open(chemin).convert("RGB")
        except Exception:
            return None
        w, h = src.size
        # cadre argenté des 4 colonnes (knobs, faders, boutons), recadré
        # symétrique : cadre entier, écran du haut et textes du bas exclus
        src = src.crop((int(.061 * w), int(.1867 * h),
                        int(.4254 * w), int(.595 * h)))
        BW, BH = 570, 526            # 2x de la zone affichée (285x263)
        echelle = min(BW / src.width, (BH - 26) / src.height)
        nw, nh = int(src.width * echelle), int(src.height * echelle)
        src = src.resize((nw, nh), Image.LANCZOS)
        # masque couleur : boutons bleus, cadre de sélection vert (à neutraliser)
        r, g, b = src.split()
        bleus = ImageChops.subtract(
            b, ImageChops.lighter(r, g)).point(
                lambda v: 255 if v > 22 else 0)
        verts = ImageChops.subtract(
            g, ImageChops.lighter(r, b)).point(
                lambda v: 255 if v > 18 else 0)
        gris_gr = ImageOps.grayscale(src).point(lambda v: int(v * .9 + 24))
        src = Image.composite(
            Image.merge("RGB", (gris_gr, gris_gr, gris_gr)), src, verts)
        ox, oy = (BW - nw) // 2, (BH - nh) // 2
        toile = Image.new("RGB", (BW, BH), (236, 237, 240))
        toile.paste(src, (ox, oy))
        bleus_t = Image.new("L", (BW, BH), 0)
        bleus_t.paste(bleus, (ox, oy))
        # fentes : cap des faders effacé -> fente sombre propre sur le cadran ;
        # étendue mesurée par colonne (les caps sont à des hauteurs différentes)
        dessin = ImageDraw.Draw(toile)
        gres = toile.convert("L")
        pgr = gres.load()
        for fx in (0.1542, 0.3861, 0.6184, 0.8521):
            xc = ox + int(fx * nw)
            ys = [yy for yy in range(oy + int(.28 * nh), oy + int(.84 * nh))
                  if pgr[xc, yy] < 80]
            if not ys:
                continue
            y0f, y1f = min(ys) - 4, max(ys) + 4
            dessin.rectangle((xc - 20, y0f, xc + 20, y1f),
                             fill=(203, 204, 206))
            dessin.rectangle((xc - 9, y0f, xc + 9, y1f), fill=(54, 54, 58))
            dessin.rectangle((xc - 4, y0f, xc + 4, y1f), fill=(26, 26, 28))
        violet = (155, 89, 182)
        toile = toile.convert("RGBA")
        if actif:
            # boutons allumés en violet + léger halo
            voile_b = Image.new("RGBA", (BW, BH), violet + (0,))
            voile_b.putalpha(bleus_t.point(lambda v: int(v * .8)))
            toile.alpha_composite(voile_b)
            halo = bleus_t.filter(
                ImageFilter.GaussianBlur(4)).point(lambda v: int(v * .25))
            voile_h = Image.new("RGBA", (BW, BH), violet + (0,))
            voile_h.putalpha(halo)
            toile.alpha_composite(voile_h)
        else:
            # boutons éteints : gris sombre à la place du bleu
            eteint = Image.new("RGBA", (BW, BH), (98, 100, 110, 255))
            toile = Image.composite(
                eteint, toile, bleus_t.point(lambda v: 255 if v > 60 else 0))
        # le cadre flotte centré sur la carte : tout ce qui est hors du
        # cadre argenté (fond de la photo) devient transparent
        # boutons redessinés : pilules grises nettes (les boutons bleus
        # de la photo sont crénelés) — l'allumage se fait par-dessus
        dessin_b = ImageDraw.Draw(toile)
        # bande au-dessus des knobs remise au silver (la ligne intérieure
        # du cadre, canvas y 12-14, reste visible) puis encoches moulées
        # au-dessus de chaque knob effacées
        dessin_b.rectangle((24, 3, 262, 11), fill=(216, 216, 219, 255))
        for bx in (116, 228, 342, 456):
            dessin_b.rectangle(
                (bx - 5, 15, bx + 5, 36), fill=(216, 216, 219, 255))
            dessin_b.rounded_rectangle(
                (bx - 23, 452, bx + 23, 490), 9, fill=(114, 116, 124, 255))
        bx0 = ox + (52 - 46) * echelle - 4
        bx1 = ox + (316 - 46) * echelle + 4
        by0 = max(0, oy - 4)
        by1 = oy + (403 - 129) * echelle + 4
        masque = Image.new("L", (BW, BH), 0)
        ImageDraw.Draw(masque).rounded_rectangle(
            (bx0, by0, bx1, by1), 12, fill=255)
        toile.putalpha(masque)
        img = toile.resize((BW // 2, BH // 2), Image.LANCZOS)
        cache[cle] = img
        return img

    def _masque_rect(self, s, x0, y0, x1, y1, coin):
        m = Image.new("L", (s, s), 0)
        ImageDraw.Draw(m).rounded_rectangle(
            (int(x0 * s), int(y0 * s), int(x1 * s), int(y1 * s)),
            max(1, int(coin * s)), fill=255)
        return m

    # ---------------- petites icônes ----------------

    def statique(self, nom, encre, fond):
        """Petite icône glossy (sans animation) : tuile + picto dessiné."""
        cle = (nom, str(encre), str(fond))
        if cle not in self._cache_statique:
            s = self.TAILLE * self.SS
            img, masque = self._tuile(s, self._couleur_tuile(fond))
            encre_t = self._couleur_tuile(encre)[:3]
            fond_t = self._couleur_tuile(fond)[:3]
            getattr(self, "sp_" + nom)(img, s, ImageDraw.Draw(img),
                                       encre_t, fond_t)
            self._reflet(img, s, masque, alpha=34)
            self._cache_statique[cle] = img.resize(
                (self.TAILLE, self.TAILLE), Image.LANCZOS)
        return self._cache_statique[cle]

    def _sp_deco(self, img, s, tracer, encre):
        """Forme moulée photoréaliste : ombre portée, corps en dégradé
        profond, arête claire en haut, liseré sombre en bas."""
        couche = Image.new("L", (s, s), 0)
        tracer(ImageDraw.Draw(couche), 255)
        # ombre portée douce et décalée
        om = couche.filter(ImageFilter.GaussianBlur(s * .022))
        ombre = Image.new("RGBA", (s, s), (30, 34, 52, 255))
        ombre.putalpha(ImageChops.multiply(om, Image.new("L", (s, s), 115)))
        img.alpha_composite(ombre, (int(s * .012), int(s * .030)))
        # corps : dégradé vertical marqué (lumière du haut)
        corps = self._grad_vertical_masque(
            s, couche,
            [(0.0, tuple(min(255, c + 52) for c in encre) + (255,)),
             (0.42, encre + (255,)),
             (1.0, tuple(max(0, c - 52) for c in encre) + (255,))])
        img.alpha_composite(corps)
        # arête claire en haut (lumière rasante)
        arete = ImageChops.subtract(
            couche, ImageChops.offset(couche, 0, max(2, s // 26)))
        blanc = Image.new("RGBA", (s, s), (255, 255, 255, 255))
        blanc.putalpha(arete.point(lambda v: int(v * .62)))
        img.alpha_composite(blanc)
        # liseré sombre en bas (ancrage)
        bas = ImageChops.subtract(
            couche, ImageChops.offset(couche, 0, -max(2, s // 26)))
        sombre = Image.new("RGBA", (s, s), (0, 0, 20, 255))
        sombre.putalpha(bas.point(lambda v: int(v * .40)))
        img.alpha_composite(sombre)

    def sp_lecture(self, img, s, d, encre, fond):
        def tracer(dr, coul):
            dr.polygon([(s * .36, s * .30), (s * .36, s * .70),
                        (s * .72, s * .50)], fill=coul)
        self._sp_deco(img, s, tracer, encre)

    def sp_ondes(self, img, s, d, encre, fond):
        w = max(2, s // 18)
        for k, rr in enumerate((s * .11, s * .185, s * .26)):
            d.arc((s * .50 - rr, s * .50 - rr, s * .50 + rr, s * .50 + rr),
                  -52, 52, fill=encre + (255,), width=w)
        d.ellipse((s * .455, s * .455, s * .545, s * .545),
                  fill=encre + (255,))

    def sp_fenetre(self, img, s, d, encre, fond):
        def tracer(dr, coul):
            dr.rounded_rectangle((s * .24, s * .28, s * .76, s * .72),
                                 s * .05, fill=coul)
        self._sp_deco(img2 := img, s, tracer, encre) if False else             self._sp_deco(img, s, tracer, encre)
        d.rounded_rectangle((s * .27, s * .315, s * .73, s * .385), s * .02,
                            fill=fond + (255,))
        d.ellipse((s * .295, s * .335, s * .325, s * .365),
                  fill=encre + (255,))
        d.rounded_rectangle((s * .29, s * .435, s * .71, s * .475), s * .015,
                            fill=fond + (255,))
        d.rounded_rectangle((s * .29, s * .535, s * .60, s * .575), s * .015,
                            fill=fond + (255,))

    def sp_journal(self, img, s, d, encre, fond):
        def tracer(dr, coul):
            dr.rounded_rectangle((s * .30, s * .24, s * .70, s * .76),
                                 s * .04, fill=coul)
        self._sp_deco(img, s, tracer, encre)
        for k in range(3):
            yy = s * (.36 + .12 * k)
            d.rounded_rectangle((s * .37, yy, s * .63, yy + s * .035),
                                s * .012, fill=fond + (255,))

    def sp_photo(self, img, s, d, encre, fond):
        def tracer(dr, coul):
            dr.rounded_rectangle((s * .22, s * .30, s * .78, s * .70),
                                 s * .05, fill=coul)
        self._sp_deco(img, s, tracer, encre)
        d.rounded_rectangle((s * .26, s * .34, s * .74, s * .66), s * .03,
                            fill=fond + (255,))
        d.ellipse((s * .315, s * .375, s * .385, s * .445),
                  fill=encre + (255,))
        d.polygon([(s * .28, s * .64), (s * .46, s * .44),
                   (s * .58, s * .64)], fill=encre + (255,))
        d.polygon([(s * .50, s * .64), (s * .62, s * .50),
                   (s * .73, s * .64)], fill=encre + (255,))

    def sp_engrenage(self, img, s, d, encre, fond):
        cx, cy, r = s * .5, s * .5, s * .155
        for k in range(8):
            a = math.radians(45 * k)
            dd = math.radians(11)
            pts = [(cx + rr * math.cos(a + sg * dd),
                    cy + rr * math.sin(a + sg * dd))
                   for rr in (r * .78, r * 1.08) for sg in (-1, 1)]
            d.polygon(pts, fill=encre + (255,))
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=encre + (255,))
        r2 = r * .42
        d.ellipse((cx - r2, cy - r2, cx + r2, cy + r2), fill=fond + (255,))

    def sp_crayon(self, img, s, d, encre, fond):
        def tracer(dr, coul):
            dr.line((s * .32, s * .66, s * .62, s * .36), fill=coul,
                    width=max(3, s // 10))
        self._sp_deco(img, s, tracer, encre)
        d.line((s * .34, s * .60, s * .60, s * .34),
               fill=(255, 255, 255, 90), width=max(1, s // 34))
        d.polygon([(s * .62, s * .36), (s * .72, s * .26), (s * .66, s * .30),
                   (s * .64, s * .38)], fill=(238, 202, 152, 255))
        d.polygon([(s * .72, s * .26), (s * .685, s * .295), (s * .70, s * .31)],
                  fill=(52, 56, 68, 255))

    def sp_liste(self, img, s, d, encre, fond):
        for k in range(3):
            yy = s * (.355 + .13 * k)
            d.ellipse((s * .28, yy, s * .34, yy + s * .055),
                      fill=encre + (255,))
            d.rounded_rectangle((s * .40, yy + s * .008, s * .72,
                                 yy + s * .048), s * .015,
                                fill=encre + (255,))

    def sp_smartphone(self, img, s, d, encre, fond):
        def tracer(dr, coul):
            dr.rounded_rectangle((s * .34, s * .20, s * .66, s * .80),
                                 s * .06, fill=coul)
        self._sp_deco(img, s, tracer, encre)
        d.rounded_rectangle((s * .375, s * .26, s * .625, s * .70), s * .02,
                            fill=fond + (255,))
        d.ellipse((s * .47, s * .725, s * .53, s * .775),
                  fill=fond + (255,))

    def sp_appareil(self, img, s, d, encre, fond):
        def tracer(dr, coul):
            dr.rounded_rectangle((s * .20, s * .34, s * .80, s * .74),
                                 s * .05, fill=coul)
        self._sp_deco(img, s, tracer, encre)
        d.rounded_rectangle((s * .36, s * .27, s * .60, s * .37), s * .02,
                            fill=encre + (255,))
        cx, cy = s * .5, s * .54
        d.ellipse((cx - s * .13, cy - s * .13, cx + s * .13, cy + s * .13),
                  fill=fond + (255,))
        d.ellipse((cx - s * .085, cy - s * .085, cx + s * .085, cy + s * .085),
                  fill=encre + (255,))
        d.ellipse((cx - s * .035, cy - s * .035, cx + s * .035, cy + s * .035),
                  fill=fond + (255,))
        d.ellipse((s * .685, s * .385, s * .725, s * .425),
                  fill=fond + (255,))

    # --- pictos -----------------------------------------------------------

    def sp_tfp(self, img, s, d, encre, fond):
        """Trigger Finger Pro : corps gris clair, 4x2 pads XXL."""
        corps = self._masque_rect(s, .14, .26, .86, .78, .06)
        img.alpha_composite(self._grad_vertical_masque(
            s, corps, [(0.0, (188, 192, 204, 255)),
                       (0.5, (130, 134, 150, 255)),
                       (1.0, (72, 76, 92, 255))]))
        ar = self._masque_rect(s, .14, .26, .86, .37, .06)
        img.alpha_composite(self._grad_vertical_masque(
            s, ar, [(0.0, (255, 255, 255, 90)), (1.0, (255, 255, 255, 0))]))
        px0, py0 = s * .22, s * .40
        pw, ph = s * .135, s * .155
        gx, gy = s * .035, s * .045
        for i in range(4):
            for j in range(2):
                x = px0 + i * (pw + gx)
                y = py0 + j * (ph + gy)
                pad = self._masque_rect(s, x / s, y / s, (x + pw) / s,
                                        (y + ph) / s, .028)
                img.alpha_composite(self._grad_vertical_masque(
                    s, pad, [(0.0, tuple(min(255, c + 55) for c in encre)
                              + (255,)), (1.0, encre + (255,))]))
                hl = self._masque_rect(s, (x + pw * .12) / s,
                                       (y + ph * .10) / s,
                                       (x + pw * .88) / s,
                                       (y + ph * .38) / s, .014)
                img.alpha_composite(self._grad_vertical_masque(
                    s, hl, [(0.0, (255, 255, 255, 110)),
                            (1.0, (255, 255, 255, 0))]))
        d.rounded_rectangle((s * .15, s * .40, s * .19, s * .76), s * .010,
                            fill=(112, 74, 42, 255))
        d.rounded_rectangle((s * .81, s * .40, s * .85, s * .76), s * .010,
                            fill=(112, 74, 42, 255))

    def sp_arturia(self, img, s, d, encre, fond):
        """Arturia KeyLab : panneau gris clair, keybed 6 touches XXL."""
        # panneau supérieur gris clair
        pan = self._masque_rect(s, .13, .20, .87, .52, .05)
        img.alpha_composite(self._grad_vertical_masque(
            s, pan, [(0.0, (208, 212, 224, 255)), (1.0, (140, 146, 164, 255))]))
        # écran sombre + 2 molettes argent
        d.rounded_rectangle((s * .17, s * .26, s * .43, s * .44), s * .015,
                            fill=(30, 34, 48, 255))
        d.rounded_rectangle((s * .19, s * .30, s * .38, s * .36), s * .008,
                            fill=tuple(min(255, c + 70) for c in encre)
                            + (255,))
        for k in range(2):
            mx = s * (.58 + .16 * k)
            img.alpha_composite(self._grad_radial(
                s, mx, s * .35, s * .062, s * .062,
                [(0.0, (235, 238, 246, 255)), (0.65, (160, 165, 180, 255)),
                 (1.0, (88, 92, 108, 255))]))
            d.line((mx, s * .35, mx, s * .305),
                   fill=tuple(min(255, c + 80) for c in encre) + (255,),
                   width=max(2, s // 46))
        # bandeau accent bien visible
        d.rounded_rectangle((s * .13, s * .455, s * .87, s * .525), s * .012,
                            fill=encre + (255,))
        # keybed : 6 touches blanches larges
        kb = self._masque_rect(s, .13, .545, .87, .82, .03)
        img.alpha_composite(self._grad_vertical_masque(
            s, kb, [(0.0, (56, 58, 72, 255)), (1.0, (34, 36, 48, 255))]))
        x0, x1, y0, y1 = s * .15, s * .85, s * .575, s * .805
        n = 6
        inter = (x1 - x0) / n
        for i in range(n):
            kx0 = x0 + inter * i + s * .008
            kx1 = x0 + inter * (i + 1) - s * .008
            touche = self._masque_rect(s, kx0 / s, y0 / s, kx1 / s,
                                       y1 / s, s * .014 / s)
            img.alpha_composite(self._grad_vertical_masque(
                s, touche, [(0.0, (255, 255, 255, 255)),
                            (0.8, (238, 238, 244, 255)),
                            (1.0, (212, 212, 224, 255))]))
        for i in range(n - 1):
            if i in (2,):
                continue
            xx = x0 + inter * (i + 1)
            d.rounded_rectangle((xx - s * .024, y0, xx + s * .024,
                                 y0 + s * .14), s * .010,
                                fill=(24, 26, 38, 255))

    def px_eclairage(self, t):
        s = self.TAILLE * self.SS
        img, masque = self._tuile(s, self._couleur_tuile("#c9d1ee"))
        pulse = .5 + .5 * math.sin(2 * math.pi * t)
        cx, cy, R = s * .5, s * .36, s * .225
        self._lueur(img, s, (cx, cy + R * .3), s * .40, (255, 196, 110),
                    int(90 + 50 * pulse))
        omb = self._vide(s)
        ImageDraw.Draw(omb).ellipse(
            (cx - R * 1.05, cy + R * 1.75, cx + R * 1.05, cy + R * 2.15),
            fill=(40, 48, 90, 110))
        img.alpha_composite(omb.filter(ImageFilter.GaussianBlur(R * .30)))
        verre = self._grad_radial(
            s, cx, cy, R, R,
            [(0.0, (255, 236, 190, 235)), (0.55, (255, 220, 150, 220)),
             (0.85, (240, 232, 245, 235)), (1.0, (150, 162, 214, 255))])
        img.alpha_composite(verre)
        col = Image.new("L", (s, s), 0)
        ImageDraw.Draw(col).polygon(
            [(cx - R * .60, cy + R * .60), (cx + R * .60, cy + R * .60),
             (cx + R * .44, cy + R * 1.05), (cx - R * .44, cy + R * 1.05)],
            fill=255)
        img.alpha_composite(self._grad_vertical_masque(
            s, col, [(0.0, (250, 236, 210, 240)),
                     (1.0, (196, 202, 228, 255))]))
        fy = cy + R * .22
        amp = R * .42
        pts = [(cx - amp + 2 * amp * i / 40.0,
                fy - amp * .30 * math.sin(i / 40.0 * 5 * 2 * math.pi))
               for i in range(41)]
        fil = self._vide(s)
        ImageDraw.Draw(fil).line(pts, fill=(255, 70, 0, 255),
                                 width=max(3, s // 30), joint="curve")
        img.alpha_composite(fil.filter(ImageFilter.GaussianBlur(R * .12)))
        fil2 = self._vide(s)
        ImageDraw.Draw(fil2).line(pts, fill=(255, 190, 80, 255),
                                  width=max(2, s // 42), joint="curve")
        img.alpha_composite(fil2.filter(ImageFilter.GaussianBlur(R * .04)))
        ImageDraw.Draw(img).line(pts, fill=(255, 252, 238, 255),
                                 width=max(1, s // 70), joint="curve")
        bril = self._vide(s)
        ImageDraw.Draw(bril).ellipse(
            (cx - R * .68, cy - R * .88, cx - R * .10, cy - R * .26),
            fill=(255, 255, 255, 200))
        img.alpha_composite(bril.filter(ImageFilter.GaussianBlur(R * .06)))
        x0, x1 = int(cx - R * .44), int(cx + R * .44)
        y0, y1 = int(cy + R * 1.00), int(cy + R * 1.72)
        cyl = Image.new("L", (s, s), 0)
        ImageDraw.Draw(cyl).rounded_rectangle((x0, y0, x1, y1), s * .02,
                                              fill=255)
        img.alpha_composite(self._grad_vertical_masque(
            s, cyl, [(0.0, (222, 182, 104, 255)), (0.25, (246, 214, 140, 255)),
                     (0.5, (176, 136, 72, 255)), (0.75, (232, 196, 122, 255)),
                     (1.0, (140, 104, 54, 255))]))
        d = ImageDraw.Draw(img)
        for k in range(3):
            yy = y0 + (y1 - y0) * (.18 + .26 * k)
            d.line((x0 + 2, yy, x1 - 2, yy), fill=(90, 66, 34, 190),
                   width=max(1, s // 80))
        d.rounded_rectangle((cx - R * .15, y1 - 1, cx + R * .15,
                             y1 + s * .034), s * .012,
                            fill=(88, 70, 44, 255))
        self._reflet(img, s, masque, alpha=28)
        return img

    def px_climat(self, t):
        s = self.TAILLE * self.SS
        img, masque = self._tuile(s, self._couleur_tuile("#4a3a30"), coin=.30)
        # fond foyer : mur pierre sombre chaud + halo du feu
        mur = self._grad_vertical_masque(
            s, masque, [(0.0, (74, 56, 44, 255)), (0.55, (58, 42, 32, 255)),
                        (1.0, (40, 28, 20, 255))])
        img.alpha_composite(mur)
        vac = .5 + .5 * math.sin(2 * math.pi * t)
        self._lueur(img, s, (s * .52, s * .60), s * .30, (255, 150, 60),
                    int(50 + 28 * vac))
        # arc de la cheminée (pierre)
        d = ImageDraw.Draw(img)
        pierre = self._vide(s)
        dp = ImageDraw.Draw(pierre)
        dp.arc((s * .10, s * .10, s * .90, s * 1.30), 180, 360,
               fill=(120, 100, 86, 220), width=max(3, s // 22))
        img.alpha_composite(pierre.filter(ImageFilter.GaussianBlur(s * .012)))
        # --- bûches : 2 cylindres horizontaux + faces d'bout annelées ---
        def buche(y, x0, x1, r, base, clair):
            corps = Image.new("L", (s, s), 0)
            ImageDraw.Draw(corps).rounded_rectangle(
                (x0, y - r, x1, y + r), r * .6, fill=255)
            img.alpha_composite(self._grad_vertical_masque(
                s, corps, [(0.0, clair + (255,)), (0.45, base + (255,)),
                           (1.0, tuple(max(0, c - 34) for c in base) + (255,))]))
            # écorce : stries
            dd = ImageDraw.Draw(img)
            for k in range(3):
                yy = y - r * .45 + k * r * .45
                dd.line((x0 + r * .7, yy, x1 - r * .3, yy + r * .08),
                        fill=tuple(max(0, c - 26) for c in base) + (120,),
                        width=max(1, s // 110))
            # face d'bout gauche : anneaux
            dd.ellipse((x0 - r * 1.05, y - r, x0 + r * .35, y + r),
                       fill=tuple(min(255, c + 26) for c in base) + (255,))
            ccx, ccy = x0 - r * .35, y
            for fr in (.72, .5, .28):
                dd.ellipse((ccx - r * fr, ccy - r * fr,
                            ccx + r * fr, ccy + r * fr),
                           outline=tuple(max(0, c - 40) for c in base)
                           + (170,), width=max(1, s // 130))
            # lueur du feu sur le dessus de la bûche
            hl = self._vide(s)
            ImageDraw.Draw(hl).ellipse(
                (x0 + r * .4, y - r * .95, x1, y - r * .25),
                fill=(255, 168, 82, 90))
            img.alpha_composite(hl.filter(ImageFilter.GaussianBlur(r * .35)))
        buche(s * .80, s * .16, s * .88, s * .085, (96, 62, 36), (140, 98, 60))
        buche(s * .93, s * .22, s * .84, s * .075, (82, 52, 30), (120, 82, 50))
        # braises entre les bûches
        br = self._vide(s)
        ImageDraw.Draw(br).ellipse(
            (s * .34, s * .80, s * .72, s * .93), fill=(255, 120, 30, 200))
        img.alpha_composite(br.filter(ImageFilter.GaussianBlur(s * .03)))
        # --- flamme maîtresse ---
        self._flamme(img, s, s * .52, s * .66, s * .155, t)
        # étincelles montantes
        for k in range(3):
            ph = (t * .8 + k * .33) % 1.0
            ex = s * (.44 + .10 * k + .02 * math.sin(6 * t + k))
            ey = s * (.62 - .34 * ph)
            a = int(220 * (1 - ph))
            d.ellipse((ex - s * .008, ey - s * .008, ex + s * .008,
                       ey + s * .008), fill=(255, 190, 90, a))
        # flocon discret en haut à gauche (froid)
        fx, fy, fr = s * .20, s * .19, s * .075
        for i in range(6):
            a = math.radians(60 * i)
            dx, dy = fr * math.cos(a), fr * math.sin(a)
            d.line((fx, fy, fx + dx, fy + dy), fill=(235, 244, 255, 230),
                   width=max(1, s // 60))
            for frr in (.55, .82):
                bx, by = fx + dx * frr, fy + dy * frr
                for sgn in (-1, 1):
                    ba = a + sgn * math.radians(40)
                    bl = fr * .17
                    d.line((bx, by, bx + bl * math.cos(ba),
                            by + bl * math.sin(ba)),
                           fill=(235, 244, 255, 200),
                           width=max(1, s // 80))
        self._reflet(img, s, masque, alpha=22)
        return img

    def px_camera(self, t):
        s = self.TAILLE * self.SS
        img, masque = self._tuile(s, self._couleur_tuile("#e8ecf4"))
        cx, cy = s * .48, s * .54
        omb = self._vide(s)
        ImageDraw.Draw(omb).rounded_rectangle(
            (s * .16, s * .42, s * .86, s * .86), s * .06,
            fill=(40, 46, 70, 100))
        img.alpha_composite(omb.filter(ImageFilter.GaussianBlur(s * .04)))
        corps = Image.new("L", (s, s), 0)
        ImageDraw.Draw(corps).rounded_rectangle(
            (s * .12, s * .34, s * .88, s * .82), s * .06, fill=255)
        img.alpha_composite(self._grad_vertical_masque(
            s, corps, [(0.0, (168, 174, 192, 255)),
                       (0.35, (110, 116, 136, 255)),
                       (1.0, (52, 56, 72, 255))]))
        d = ImageDraw.Draw(img)
        haut = Image.new("L", (s, s), 0)
        ImageDraw.Draw(haut).rounded_rectangle(
            (s * .12, s * .34, s * .88, s * .46), s * .06, fill=255)
        img.alpha_composite(self._grad_vertical_masque(
            s, haut, [(0.0, (222, 226, 238, 255)),
                      (1.0, (140, 146, 166, 255))]))
        d.rounded_rectangle((s * .34, s * .22, s * .66, s * .38), s * .03,
                            fill=(120, 126, 146, 255))
        d.rounded_rectangle((s * .37, s * .25, s * .63, s * .35), s * .02,
                            fill=(66, 70, 88, 255))
        d.ellipse((s * .175, s * .375, s * .245, s * .445),
                  fill=(238, 240, 248, 255))
        d.ellipse((s * .19, s * .39, s * .23, s * .43),
                  fill=(88, 92, 110, 255))
        grip = Image.new("L", (s, s), 0)
        ImageDraw.Draw(grip).rounded_rectangle(
            (s * .70, s * .34, s * .88, s * .82), s * .05, fill=255)
        gtxt = Image.effect_noise((s, s), 42).point(
            lambda v: int(40 + v * .20)).convert("L")
        glay = Image.new("RGBA", (s, s), (44, 46, 58, 255))
        glay.putalpha(ImageChops.multiply(gtxt, grip))
        img.alpha_composite(glay)
        img.alpha_composite(self._grad_radial(
            s, cx, cy, s * .225, s * .225,
            [(0.0, (90, 96, 114, 255)), (0.62, (60, 64, 80, 255)),
             (0.72, (225, 229, 240, 255)), (0.88, (150, 156, 172, 255)),
             (1.0, (70, 74, 90, 255))]))
        d.ellipse((cx - s * .155, cy - s * .155, cx + s * .155,
                   cy + s * .155), fill=(20, 24, 40, 255))
        img.alpha_composite(self._grad_radial(
            s, cx - s * .025, cy - s * .025, s * .135, s * .135,
            [(0.0, (130, 180, 250, 255)), (0.45, (60, 96, 190, 255)),
             (0.8, (18, 30, 80, 255)), (1.0, (6, 10, 30, 255))]))
        ecl = self._vide(s)
        ImageDraw.Draw(ecl).ellipse(
            (cx - s * .095, cy - s * .105, cx - s * .005, cy - s * .02),
            fill=(235, 244, 255, 210))
        img.alpha_composite(ecl.filter(ImageFilter.GaussianBlur(s * .008)))
        arc = self._vide(s)
        ImageDraw.Draw(arc).arc(
            (cx - s * .115, cy - s * .115, cx + s * .115, cy + s * .115),
            360 * t + 40, 360 * t + 120, fill=(200, 150, 255, 130),
            width=max(2, s // 44))
        img.alpha_composite(arc.filter(ImageFilter.GaussianBlur(s * .006)))
        diode = .5 + .5 * math.sin(2 * math.pi * t)
        self._lueur(img, s, (s * .815, s * .415), s * .045, (255, 70, 60),
                    int(50 + 190 * diode ** 2))
        d.ellipse((s * .795, s * .395, s * .832, s * .432),
                  fill=(255, 96, 84, 245))
        self._reflet(img, s, masque, alpha=24)
        return img

    def px_lanceur(self, t):
        """Disquette : corps en dégradé, volet métal, reflet balayant."""
        s = self.TAILLE * self.SS
        img, masque = self._tuile(s, self._couleur_tuile("#f7f1e7"))
        corps = Image.new("L", (s, s), 0)
        ImageDraw.Draw(corps).rounded_rectangle(
            (s * .16, s * .16, s * .84, s * .84), s * .10, fill=255)
        img.alpha_composite(self._grad_vertical(
            s, corps, (60, 78, 112), (34, 44, 68)))
        d = ImageDraw.Draw(img)
        img.alpha_composite(self._grad_vertical(
            s, corps, (60, 78, 112), (34, 44, 68)))
        d.rounded_rectangle((s * .36, s * .16, s * .66, s * .38), 0,
                            fill=(208, 216, 228, 255))
        d.rectangle((s * .56, s * .20, s * .62, s * .34),
                    fill=(40, 50, 72, 255))
        d.rounded_rectangle((s * .24, s * .50, s * .76, s * .84), s * .04,
                            fill=(248, 248, 250, 255))
        d.rounded_rectangle((s * .30, s * .58, s * .70, s * .62), s * .015,
                            fill=(168, 176, 194, 255))
        d.rounded_rectangle((s * .30, s * .66, s * .60, s * .70), s * .015,
                            fill=(192, 199, 214, 255))
        self._balayage(img, s, corps, t, alpha=52)
        self._reflet(img, s, masque, alpha=26)
        return img

    def px_c411(self, t):
        """Cadran : piste, arc de progression, aiguille qui respire,
        moyeu luisant."""
        s = self.TAILLE * self.SS
        img, masque = self._tuile(s, self._couleur_tuile("#e8f4f0"))
        cx, cy = s * .5, s * .52
        d = ImageDraw.Draw(img)
        boite = (cx - s * .30, cy - s * .30, cx + s * .30, cy + s * .30)
        d.arc(boite, 150, 390, fill=(204, 214, 210, 255),
              width=max(3, s // 13))
        d.arc(boite, 150, 150 + 240 * .62, fill=(33, 153, 145, 255),
              width=max(3, s // 13))
        a = math.radians(150 + 240 * (.62 + .07 * math.sin(2 * math.pi * t)))
        d.line((cx, cy, cx + s * .22 * math.cos(a),
                cy + s * .22 * math.sin(a)), fill=(28, 60, 56, 255),
               width=max(2, s // 22))
        self._lueur(img, s, (cx, cy), s * .11, (33, 153, 145),
                    int(46 + 42 * (.5 + .5 * math.sin(2 * math.pi * t))))
        r = s * .055
        d.ellipse((cx - r, cy - r, cx + r, cy + r),
                  fill=(33, 153, 145, 255))
        self._reflet(img, s, masque)
        return img

    def px_reseau(self, t):
        """Nœud central + satellites, ondes ping qui se propagent."""
        s = self.TAILLE * self.SS
        img, masque = self._tuile(s, self._couleur_tuile("#eef0fa"))
        cx, cy = s * .5, s * .46
        satellites = [(cx + s * .27 * math.cos(math.radians(90 + 120 * k)),
                       cy + s * .27 * math.sin(math.radians(90 + 120 * k)))
                      for k in range(3)]
        d = ImageDraw.Draw(img)
        for (sx, sy) in satellites:
            d.line((cx, cy, sx, sy), fill=(148, 156, 190, 255),
                   width=max(2, s // 26))
        for k in range(2):
            phase = (t + k / 2) % 1
            rr = s * (.10 + .24 * phase)
            alpha = int(160 * (1 - phase))
            if alpha > 6:
                d.ellipse((cx - rr, cy - rr, cx + rr, cy + rr),
                          outline=(112, 124, 222, alpha),
                          width=max(2, s // 30))
        img.alpha_composite(self._sphere(
            s, cx, cy, s * .10, (170, 180, 252), (72, 82, 190)))
        for (sx, sy) in satellites:
            img.alpha_composite(self._sphere(
                s, sx, sy, s * .045, (224, 230, 246), (148, 156, 190)))
        self._reflet(img, s, masque)
        return img

    def px_midi(self, t):
        """Clavier : touches laquées, une touche s'enfonce en vague."""
        s = self.TAILLE * self.SS
        img, masque = self._tuile(s, self._couleur_tuile("#f0eefa"))
        d = ImageDraw.Draw(img)
        x0, x1, y0, y1 = s * .14, s * .86, s * .24, s * .76
        d.rounded_rectangle((x0 - s * .03, y0 - s * .03,
                             x1 + s * .03, y1 + s * .03), s * .05,
                            fill=(52, 56, 72, 255))
        n_cles = 7
        marge = s * .022
        inter = (x1 - x0 - 2 * marge) / n_cles
        vagues = t * n_cles
        cle_active = int(vagues) % n_cles
        frac = vagues - int(vagues)
        for i in range(n_cles):
            kx0 = x0 + marge + inter * i + s * .008
            kx1 = x0 + marge + inter * (i + 1) - s * .008
            dy = s * .030 * math.sin(math.pi * frac) if i == cle_active else 0
            teinte = (216, 210, 238) if i == cle_active else (250, 250, 252)
            d.rounded_rectangle((kx0, y0 + marge + dy, kx1, y1 - marge),
                                s * .02, fill=teinte + (255,))
            ombr = self._vide(s)
            ImageDraw.Draw(ombr).rounded_rectangle(
                (kx0, y0 + marge + dy, kx1, y0 + marge + dy + s * .06),
                s * .02, fill=(255, 255, 255, 90))
            img.alpha_composite(ombr)
        for i in range(n_cles - 1):
            if i in (2, 6):
                continue
            xx = x0 + marge + inter * (i + 1)
            d.rounded_rectangle((xx - s * .030, y0 + marge,
                                 xx + s * .030, y0 + s * .30), s * .012,
                                fill=(30, 32, 40, 255))
        self._reflet(img, s, masque, alpha=26)
        return img

    def px_fiches(self, t):
        """Psi de psychologie en relief : pulsation douce et reflet animé."""
        s = self.TAILLE * self.SS
        img, masque = self._tuile(s, self._couleur_tuile("#e4f0ee"))
        cx = cy = s * .5
        pulse = .5 + .5 * math.sin(2 * math.pi * t)
        echelle = 1.0 + .035 * math.sin(2 * math.pi * t)
        self._lueur(img, s, (cx, cy), s * .30, (33, 153, 145),
                    int(22 + 24 * pulse))

        def point(x, y):
            return (cx + (x * s - cx) * echelle,
                    cy + (y * s - cy) * echelle)

        def courbe(p0, p1, p2, p3, n=28):
            pts = []
            for i in range(n + 1):
                u = i / n
                v = 1.0 - u
                pts.append((
                    v ** 3 * p0[0] + 3 * v * v * u * p1[0]
                    + 3 * v * u * u * p2[0] + u ** 3 * p3[0],
                    v ** 3 * p0[1] + 3 * v * v * u * p1[1]
                    + 3 * v * u * u * p2[1] + u ** 3 * p3[1]))
            return pts

        # ψ : deux bras courbes formant le bol et une hampe centrale.
        gauche = courbe((.25, .28), (.25, .52), (.32, .68), (.50, .68))
        droite = courbe((.75, .28), (.75, .52), (.68, .68), (.50, .68))

        def tracer(dr, coul):
            largeur = max(3, int(s * .065 * echelle))

            def trait(points):
                pts = [point(x, y) for x, y in points]
                dr.line(pts, fill=coul, width=largeur, joint="curve")
                rayon = largeur / 2
                for x, y in (pts[0], pts[-1]):
                    dr.ellipse((x - rayon, y - rayon,
                                x + rayon, y + rayon), fill=coul)

            trait(gauche)
            trait(droite)
            trait(((.50, .25), (.50, .82)))

        self._sp_deco(img, s, tracer, (33, 153, 145))
        # Reflet fin sur la hampe pour conserver le relief à petite taille.
        d = ImageDraw.Draw(img)
        d.line([point(.50, .29), point(.50, .60)],
               fill=(130, 224, 207, 170), width=max(1, int(s * .012)))
        self._balayage(img, s, masque, t, alpha=64, vitesse=1.2, ep=s * .13)
        self._reflet(img, s, masque, alpha=20)
        return img

    def px_minuteur(self, t):
        """Sablier animé : le sable coule de la partie haute vers la basse.

        t = 0..1 : le sable du haut diminue, celui du bas augmente,
        un filet coule au goulot. Tuile bleutée assortie au minuteur.
        """
        s = self.TAILLE * self.SS
        img, masque = self._tuile(s, self._couleur_tuile("#dfe6f5"))
        d = ImageDraw.Draw(img)
        cx = s * .5

        # Dimensions du sablier
        larg = s * .24          # demi-largeur maximale
        haut_y = s * .16        # haut
        milieu_y = s * .48      # goulot
        bas_y = s * .80         # bas
        goulot = s * .025       # demi-largeur du goulot
        ep = max(2, s // 90)    # épaisseur du contour

        contour = (70, 90, 140, 255)
        sable = (245, 200, 90, 255)  # sable doré

        def larg_a(y, y_haut, y_bas, l_haut, l_bas):
            if y_bas == y_haut:
                return l_haut
            r = max(0.0, min(1.0, (y - y_haut) / (y_bas - y_haut)))
            return l_haut + (l_bas - l_haut) * r

        # Contour du sablier : deux trapèzes (verre)
        d.polygon([(cx - larg, haut_y), (cx + larg, haut_y),
                   (cx + goulot, milieu_y), (cx - goulot, milieu_y)],
                  outline=contour, width=ep)
        d.polygon([(cx - goulot, milieu_y), (cx + goulot, milieu_y),
                   (cx + larg, bas_y), (cx - larg, bas_y)],
                  outline=contour, width=ep)
        # Plateaux
        d.line([(cx - larg - s*.04, haut_y), (cx + larg + s*.04, haut_y)],
               fill=contour, width=ep)
        d.line([(cx - larg - s*.04, bas_y), (cx + larg + s*.04, bas_y)],
               fill=contour, width=ep)

        # Sable haut : surface qui descend quand t augmente
        if t < 0.98:
            surface = haut_y + ep + (milieu_y - haut_y - 2*ep) * t
            if surface < milieu_y - ep:
                l_surf = larg_a(surface, haut_y+ep, milieu_y-ep, larg-ep, goulot-ep)
                d.polygon([(cx - l_surf, surface), (cx + l_surf, surface),
                           (cx + goulot - ep, milieu_y - ep),
                           (cx - goulot + ep, milieu_y - ep)], fill=sable)

        # Sable bas : surface qui monte quand t augmente
        if t > 0.02:
            surface = bas_y - ep - (bas_y - milieu_y - 2*ep) * t
            if surface > milieu_y + ep:
                l_surf = larg_a(surface, milieu_y+ep, bas_y-ep, goulot-ep, larg-ep)
                d.polygon([(cx - goulot + ep, milieu_y + ep),
                           (cx + goulot - ep, milieu_y + ep),
                           (cx + l_surf, surface), (cx - l_surf, surface)],
                          fill=sable)

        # Filet de sable au goulot (pulse)
        if 0.02 < t < 0.98:
            pulse = 0.5 + 0.5 * math.sin(2 * math.pi * t * 10)
            fw = goulot * 0.5 + pulse * s * .012
            d.rectangle([cx - fw, milieu_y - s*.02,
                         cx + fw, milieu_y + s*.08], fill=sable)

        self._reflet(img, s, masque, alpha=18)
        return img


class Panneau:
    def __init__(self, racine, essai_au_dessus=False):
        self.essai_au_dessus = essai_au_dessus
        self._au_dessus_temporaire = False
        self._edition_minuteur = False   # un champ HH/MM/SS a le focus clavier
        self.redemarrer = False
        self.fermeture = False   # fermeture differee au tick (hors dispatch clic)
        self.racine = racine
        self._photos_glass = []   # references anti-GC des surfaces Glass HD
        self._cache_glass = {}
        try:
            cfg = json.loads(FICHIER_CONFIG.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cfg = {}
        if not isinstance(cfg, dict):
            cfg = {}
        self.theme = cfg.get("theme", "nuit")   # mode nuit par défaut
        self.mode_ecran = cfg.get("mode_ecran", "standard")
        self.cartes_visibles = self._normaliser_cartes(cfg.get("cartes"))
        self.etudes = self._normaliser_etudes(cfg.get("etudes"))
        self.id_sous_fiches = None
        self.echelle = self._calculer_echelle(racine, cfg)
        self.largeur = max(1, int(round(LARGEUR * self.echelle)))
        _appliquer_theme(self.theme)
        racine.overrideredirect(True)
        racine.configure(bg=TRANSPARENCE)
        try:
            racine.attributes("-transparentcolor", TRANSPARENCE)
        except tk.TclError:
            pass
        racine.attributes("-topmost", False)

        self._hauteur_courante = HAUTEUR
        canvas = tk.Canvas(
            racine, width=LARGEUR, height=self._hauteur_courante,
            bg=TRANSPARENCE, highlightthickness=0)
        self.canvas = _CanvasEchelle(canvas, self.echelle)
        self.canvas.configure(width=LARGEUR, height=self._hauteur_courante)
        self.canvas.pack()

        self._fond_degrade()
        self._entete_glass()

        # Horloge + date
        self.id_heure = self.canvas.create_text(
            34, 66, anchor="w", text="--:--",
            font=("Segoe UI Semibold", 40), fill=TEXT)
        self.id_date = self.canvas.create_text(
            36, 116, anchor="w", text="",
            font=("Segoe UI", 12), fill=MUTED)

        # Météo (icône animée + température)
        self.icone_meteo = None
        self.frames_meteo = ()
        self.frame_courant = 0
        self.id_meteo_img = self.canvas.create_image(
            LARGEUR - 120, 60, anchor="center", image="")
        self.id_meteo_txt = self.canvas.create_text(
            LARGEUR - 36, 60, anchor="e", text="",
            font=("Segoe UI Semibold", 20), fill=TEXT)
        self.cond_chargee = None

        # Jauges
        self.jauge_cpu = Jauge(self.canvas, 150, 198, "CPU")
        self.jauge_ram = Jauge(self.canvas, 380, 198, "RAM")
        self.jauge_gpu = Jauge(self.canvas, 610, 198, "GPU")

        # Bandeau : deux rangées de tuiles. Chaque carte a sa bascule ;
        # les services sans carte (NFC, Téléphone) conservent la leur.
        self.bandeau_ids = {}
        self._bascule_en_cours = False
        for i, (cle, nom, service, carte) in enumerate(ITEMS_BANDEAU):
            rangee, colonne = divmod(i, 6)
            # Six tuiles de 96 px avec 6 px d'espace : groupe centré.
            x = (LARGEUR - (6 * 96 + 5 * 6)) // 2 + colonne * 102
            y = 274 + rangee * 60
            ids = {"cle": cle, "service": service, "carte": carte, "x": x}
            ids["fond"] = arrondi(self.canvas, x, y, x + 96, y + 52, 14,
                                  fill=BG, outline=LINE)
            ids["nom"] = self.canvas.create_text(
                x + 48, y + 16, text=nom,
                font=("Segoe UI Semibold", 8 if cle == "monitoring_lcd" else 9), fill=TEXT)
            cibles = [ids["fond"], ids["nom"]]
            if service or carte:
                # Bouton play/stop à la place de l'interrupteur :
                # ▶ démarrer/afficher, ■ arrêter/masquer.
                ids["action"] = self.canvas.create_text(
                    x + 80, y + 36, text="▶", font=("Segoe UI", 9), fill=MUTED)
                cibles.append(ids["action"])
            ids["point"] = self.canvas.create_oval(
                x + 10, y + 33, x + 16, y + 39, fill=MUTED, outline="")
            ids["statut"] = self.canvas.create_text(
                x + 20, y + 36, anchor="w", text="",
                font=("Segoe UI", 8), fill=MUTED)
            cibles.append(ids["statut"])
            self.bandeau_ids[cle] = ids
            if cle == "c411":
                self._cible(cibles, self._basculer_c411)
            elif service:
                self._cible(cibles, lambda s=service: self._basculer_item(s))
            elif carte:
                self._cible(cibles, lambda c=carte: self._basculer_carte(c))

        # Commandes alignées sur une seconde ligne, sans empiéter sur la
        # météo ni sur la carte RAM.
        id_pill = arrondi(self.canvas, LARGEUR - 226, 96, LARGEUR - 108,
                          124, 14, fill=BG, outline=LINE)
        id_pill_txt = self.canvas.create_text(
            LARGEUR - 167, 109, text="⚙  Paramètres",
            font=("Segoe UI Semibold", 9), fill=TEXT)
        self._cible((id_pill, id_pill_txt), self._ouvrir_parametres)

        self.id_theme_fond = arrondi(
            self.canvas, 402, 96, 434, 124, 14, fill=BG, outline=LINE)
        self.id_theme_txt = self.canvas.create_text(
            418, 109, text="☾" if self.theme == "nuit" else "☀",
            font=("Segoe UI Symbol", 15), fill=TEXT)
        self._cible((self.id_theme_fond, self.id_theme_txt),
                    self._basculer_theme)

        vertical = self.mode_ecran == "ecran_vertical"
        self.id_mode_fond = arrondi(
            self.canvas, 442, 96, 526, 124, 14, fill=BG, outline=LINE)
        self.id_mode_txt = self.canvas.create_text(
            484, 109, text="↕  Bureau" if vertical else "↕  Vertical",
            font=("Segoe UI Semibold", 9), fill=TEXT)
        self._cible((self.id_mode_fond, self.id_mode_txt),
                    self._basculer_mode_ecran)

        # RAM globale centrée sur l'axe du panneau ; les deux lignes sont
        # centrées dans la bulle pour garder un alignement net à toutes les
        # largeurs.
        ram_largeur = 200
        ram_x = (LARGEUR - ram_largeur) // 2
        ram_photo = self._glass_carte(ram_largeur, 54, rayon=18, marge=4)
        self.id_ram_carte = self.canvas.create_image(
            ram_x - 4, 28, anchor="nw", image=ram_photo)
        self.id_ram_label = self.canvas.create_text(
            ram_x + ram_largeur // 2, 45, anchor="center", text="RAM APP",
            font=("Segoe UI Semibold", 8), fill=MUTED)
        self.id_ram_services = self.canvas.create_text(
            ram_x + ram_largeur // 2, 67, anchor="center", text="",
            font=("Segoe UI Semibold", 16), fill=ACCENT)
        self._cible((self.id_ram_carte, self.id_ram_label,
                     self.id_ram_services), self._ouvrir_gestionnaire_taches)

        self.pictos_animee = PictosVifs()
        self.pictos_ids = {}        # nom -> item canvas (tuile animée)
        self.pictos_frames = {}     # nom -> tuple PhotoImage (anti-GC)
        self.pictos_i = 0

        self._construire_cartes()

        # Menu contextuel (clic droit)
        self.menu = tk.Menu(racine, tearoff=0)
        self.menu.add_command(label="Rafraîchir", command=self.rafraichir_tout)
        self.menu.add_command(label="Quitter", command=self._quitter)
        self.canvas.bind("<Button-3>", self._menu)
        self.canvas.bind("<Button-1>", self._debut_deplacement)
        self.canvas.bind("<B1-Motion>", self._deplacement)
        self.canvas.bind("<ButtonRelease-1>", self._fin_deplacement)

        self._image_courante = None      # référence PhotoImage (anti-GC)
        self.meteo_animee = MeteoAnimee()
        self._meteo_generation = 0
        self.ancrage = None

        self._place()
        # Si la carte Minuteur est visible, Monitoring LCD est lancé avec
        # elle au démarrage, sans coupler leurs arrêts manuels.
        self.racine.after(1500, self._demarrer_monitoring_lcd_pour_minuteur)
        self.racine.after(400, self._animer_halos)
        self._tick_midi_rapide()          # MIDI temps réel (10 Hz)
        self.racine.after(200, self._tick_pictos)
        if not self.essai_au_dessus:
            self._fond_bureau()
            racine.after(500, self._tick_demi)
        racine.after(1000, self._tick_seconde)

    # --- jalon 3 : cartes -------------------------------------------------
    def _fond_degrade(self):
        """Fond du panneau : dégradé diagonal aux couleurs du thème + halos
        animés. Le pourtour hors coins arrondis est peint avec la couleur-clé
        OPAQUE (TRANSPARENCE) pour être rendu transparent par Windows."""
        w, h = LARGEUR, self._hauteur_courante
        self._w_fond, self._h_fond = w, h
        # dégradé diagonal basse résolution (lissé à l'agrandissement)
        petit = Image.new("RGB", (48, 48))
        px = petit.load()
        c1 = ImageColor.getrgb(FOND_HAUT)
        c2 = ImageColor.getrgb(FOND_MIL)
        c3 = ImageColor.getrgb(FOND_BAS)
        for yy in range(48):
            for xx in range(48):
                t = (xx + yy) / 94.0
                if t < 0.5:
                    u = t * 2
                    c = tuple(int(c1[k] * (1 - u) + c2[k] * u) for k in range(3))
                else:
                    u = (t - 0.5) * 2
                    c = tuple(int(c2[k] * (1 - u) + c3[k] * u) for k in range(3))
                px[xx, yy] = c
        self._halo_base = petit.resize((w // 4, h // 4),
                                       Image.BICUBIC).convert("RGBA")
        # sprites de halo radiaux texturés (nuage), une palette multicolore
        self._sprites_halos = [
            self._sprite_halo((124, 139, 255), 170, 1),   # violet
            self._sprite_halo((76, 201, 240), 190, 2),    # cyan
            self._sprite_halo((240, 114, 182), 160, 3),   # rose
            self._sprite_halo((63, 191, 143), 180, 4),    # turquoise
        ]
        masque = Image.new("L", (w, h), 0)
        # Coins a 90 degres : rectangle plein cadre, aucune zone de
        # couleur-cle résiduelle aux coins du panneau principal.
        ImageDraw.Draw(masque).rectangle((0, 0, w, h), fill=255)
        self._masque_arrondi = masque
        if hasattr(self, "id_image_fond"):
            self.canvas.delete(self.id_image_fond)
        self.id_image_fond = self.canvas.create_image(0, 0, anchor="nw",
                                                      image="")
        # Le fond doit rester sous l'en-tête et les cartes, même lorsqu'il
        # est régénéré après un redimensionnement.
        self.canvas.tag_lower(self.id_image_fond)
        self._composer_halos(time.time())

    def _sprite_halo(self, couleur, diametre, seed=0):
        """Sprite RGBA : halo radial dont l'alpha est modulé par un bruit
        lisse (sommes de sinus) — aspect nuage volumétrique, pas un disque
        parfait. Généré en demi-résolution puis agrandi (léger)."""
        s = max(16, diametre // 2)
        img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        px = img.load()
        r = s / 2
        for y in range(s):
            for x in range(s):
                dx, dy = (x - r) / r, (y - r) / r
                d = math.sqrt(dx * dx + dy * dy)
                if d >= 1:
                    continue
                base = (1 - d) ** 2
                n = (math.sin(dx * 5 + seed) * math.cos(dy * 4 - seed)
                     + math.sin((dx + dy) * 3 + seed * 2)) / 2
                a = int(255 * base * (0.65 + 0.35 * (n * 0.5 + 0.5)))
                px[x, y] = couleur + (max(0, min(255, a)),)
        return img.resize((diametre, diametre), Image.BICUBIC)

    def _composer_halos(self, t):
        """Compose une image de fond avec les halos à leur position animée
        (dérive lente + pulsation douce) et un gradient qui oscille doucement.
        En basse résolution puis agrandi."""
        w, h = self._w_fond, self._h_fond
        # Gradient de base animé : les couleurs oscillent très légèrement
        # avec le temps pour un effet "respiration" subtil.
        oscillation = 0.5 + 0.5 * math.sin(t * 0.32)  # respiration plus perceptible
        c1 = ImageColor.getrgb(FOND_HAUT)
        c2 = ImageColor.getrgb(FOND_MIL)
        c3 = ImageColor.getrgb(FOND_BAS)
        # Légère variation des couleurs (±8 sur chaque canal)
        def varie(c, amt):
            return tuple(max(0, min(255, c[k] + int(amt * oscillation)))
                         for k in range(3))
        c1v, c2v, c3v = varie(c1, 14), varie(c2, -10), varie(c3, 8)
        petit = Image.new("RGB", (48, 48))
        px = petit.load()
        for yy in range(48):
            for xx in range(48):
                tt = (xx + yy) / 94.0
                if tt < 0.5:
                    u = tt * 2
                    col = tuple(int(c1v[k] * (1 - u) + c2v[k] * u) for k in range(3))
                else:
                    u = (tt - 0.5) * 2
                    col = tuple(int(c2v[k] * (1 - u) + c3v[k] * u) for k in range(3))
                px[xx, yy] = col
        img = petit.resize((w // 4, h // 4), Image.BICUBIC).convert("RGBA")
        def pose(sprite, cx, cy, alpha):
            if alpha <= 0:
                return
            s = sprite.copy()
            s.putalpha(s.getchannel("A").point(lambda v: v * alpha // 255))
            img.alpha_composite(
                s, (int(cx - s.width / 2), int(cy - s.height / 2)))
        # 4 nuages multicolores : dérive lente, rotation et pulsation
        # propres à chacun — effet nuage volumétrique discret.
        blobs = [
            (0, 60 + 75 * math.sin(t * 0.22), 40 + 60 * math.cos(t * 0.18),
             125, t * 5.0),
            (1, w - 70 + 80 * math.cos(t * 0.19), 60 + 65 * math.sin(t * 0.21),
             115, -t * 4.5),
            (2, 90 + 65 * math.cos(t * 0.16), h - 80 + 70 * math.sin(t * 0.20),
             110, t * 4.0),
            (3, w - 90 + 75 * math.sin(t * 0.23), h - 70 + 60 * math.cos(t * 0.17),
             115, -t * 5.5),
        ]
        for indice, cx, cy, alpha, rot in blobs:
            sprite = self._sprites_halos[indice]
            if rot:
                sprite = sprite.rotate(rot, resample=Image.BICUBIC)
            pose(sprite, cx / 4, cy / 4,
                 int(alpha * (0.78 + 0.22 * math.sin(t * 0.45 + indice))))
        grand = img.resize((w, h), Image.BICUBIC)
        fond = Image.new("RGBA", (w, h), (1, 2, 3, 255))  # couleur-clé opaque
        fond.paste(grand, (0, 0), self._masque_arrondi)
        self._image_fond = _photo_image(fond)   # référence anti-GC
        self.canvas.itemconfigure(self.id_image_fond, image=self._image_fond)

    def _animer_halos(self):
        self._composer_halos(time.time())
        self.racine.after(150, self._animer_halos)

    def _glass_carte(self, largeur, hauteur, rayon=24, survol=False,
                     marge=14):
        """Surface Glass HD : ombre floue, dégradé, liseré et reflet.

        Le rendu est réalisé en 2× puis conservé avec sa taille logique.
        Les images sont mises en cache : pas de recalcul à chaque frame.
        """
        largeur, hauteur = max(1, int(largeur)), max(1, int(hauteur))
        rayon, marge = max(1, int(rayon)), max(0, int(marge))
        cle = (largeur, hauteur, rayon, survol, marge,
               PANEL, LINE, ACCENT, self.theme)
        if cle in self._cache_glass:
            return self._cache_glass[cle]

        echelle = 2
        w, h = largeur + 2 * marge, hauteur + 2 * marge
        taille = (w * echelle, h * echelle)
        img = Image.new("RGBA", taille, (0, 0, 0, 0))
        x0, y0 = marge * echelle, marge * echelle
        x1 = (marge + largeur) * echelle - 1
        y1 = (marge + hauteur) * echelle - 1

        # Ombre douce, séparée du corps pour ne pas granulariser la carte.
        ombre = Image.new("RGBA", taille, (0, 0, 0, 0))
        od = ImageDraw.Draw(ombre)
        od.rounded_rectangle(
            (x0, y0 + 5 * echelle, x1, y1 + 5 * echelle),
            radius=rayon * echelle,
            fill=(0, 0, 0, 105 if self.theme == "nuit" else 45))
        ombre = ombre.filter(ImageFilter.GaussianBlur(8 * echelle))
        img.alpha_composite(ombre)

        # Dégradé vertical très léger, avec une teinte d'accent en haut.
        base = ImageColor.getrgb(PANEL)[:3]
        accent = ImageColor.getrgb(ACCENT)[:3]
        haut = tuple(min(255, int(base[k] * .94 + accent[k] * .06 + 5))
                     for k in range(3))
        bas = tuple(max(0, int(base[k] * .88)) for k in range(3))
        grad = Image.new("RGBA", (1, h * echelle))
        for y in range(h * echelle):
            t = y / max(1, h * echelle - 1)
            couleur = tuple(int(haut[k] * (1 - t) + bas[k] * t)
                            for k in range(3))
            grad.putpixel((0, y), couleur + (248 if not survol else 252,))
        grad = grad.resize(taille, Image.BICUBIC)
        masque = Image.new("L", taille, 0)
        ImageDraw.Draw(masque).rounded_rectangle(
            (x0, y0, x1, y1), radius=rayon * echelle, fill=255)
        corps = Image.new("RGBA", taille, (0, 0, 0, 0))
        corps.paste(grad, (0, 0), masque)

        # Reflet supérieur diffus, masqué par la forme arrondie.
        reflet = Image.new("RGBA", taille, (0, 0, 0, 0))
        rd = ImageDraw.Draw(reflet)
        rd.ellipse((x0 - largeur * echelle // 5,
                    y0 - hauteur * echelle // 2,
                    x1 + largeur * echelle // 5,
                    y0 + hauteur * echelle // 2),
                   fill=(255, 255, 255, 24))
        reflet = reflet.filter(ImageFilter.GaussianBlur(12 * echelle))
        reflet.putalpha(ImageChops.multiply(reflet.getchannel("A"), masque))
        corps.alpha_composite(reflet)

        # Liseré et petit accent supérieur : signature Glass sans surcharge.
        bd = ImageDraw.Draw(corps)
        bd.rounded_rectangle(
            (x0, y0, x1, y1), radius=rayon * echelle,
            outline=accent + (190 if survol else 145,),
            width=echelle)
        if largeur > 100:
            bd.line((x0 + rayon * echelle, y0 + 1,
                     x0 + int(largeur * .30) * echelle, y0 + 1),
                    fill=accent + (125,), width=echelle)
        img.alpha_composite(corps)
        photo = _photo_image(img, taille_logique=(w, h))
        self._cache_glass[cle] = photo
        self._photos_glass.append(photo)
        return photo

    def _entete_glass(self):
        """Bandeau d'en-tête en verre, sans modifier les contrôles existants."""
        photo = self._glass_carte(LARGEUR - 48, 122, rayon=26, marge=8)
        self.id_entete_glass = self.canvas.create_image(
            16, 12, anchor="nw", image=photo)
        self.canvas.create_text(
            34, 30, anchor="w", text="ZISKBIT  /  DESKTOP",
            font=("Segoe UI Semibold", 9), fill=ACCENT)

    def _carte(self, x1, y1, x2, y2, rayon=24, action=None):
        """Carte Glass HD cliquable, avec survol sans recalcul de frame."""
        marge = 14
        photo = self._glass_carte(x2 - x1, y2 - y1, rayon, marge=marge)
        carte_id = self.canvas.create_image(
            x1 - marge, y1 - marge, anchor="nw", image=photo)
        if action:
            photo_survol = self._glass_carte(
                x2 - x1, y2 - y1, rayon, survol=True, marge=marge)

            def _survol(_e):
                self.canvas.itemconfigure(carte_id, image=photo_survol)
                self.canvas.configure(cursor="hand2")

            def _quitter(_e):
                self.canvas.itemconfigure(carte_id, image=photo)
                self.canvas.configure(cursor="")

            self.canvas.tag_bind(carte_id, "<Enter>", _survol)
            self.canvas.tag_bind(carte_id, "<Leave>", _quitter)
            self.canvas.tag_bind(carte_id, "<Button-1>", lambda e: action())
        return carte_id

    XL, XR = 28, 392           # colonnes gauche / droite (comme le skin)
    FOND_TUILE = (232, 236, 253, 255)      # fond des tuiles PIL (#e8ecfd)
    ENCRE = (88, 104, 245, 255)            # encre des pictos PIL (ACCENT)
    Y1 = 410                   # haut de la grille (jauges et bandeau agrandis)

    # Cartes dont la visibilité dépend aussi d'un service.
    # Les autres cartes sont pilotées uniquement par leur préférence Visible.
    CARTE_SERVICE = {
        "c411": "c411",
        "midi": "midi",
        "stockage": "stockage",
    }
    COLONNE_GAUCHE = ("eclairage", "camera", "c411", "midi")
    COLONNE_DROITE = ("climat", "lanceur", "stockage", "fiches", "minuteur")
    CARTE_HAUTEUR = {
        "eclairage": 132, "climat": 132, "camera": 132,
        "lanceur": 132, "c411": 148, "midi": 320,
        "stockage": 258, "fiches": 132, "minuteur": 132,
    }
    # Positions d'origine, utilisées pour dessiner puis déplacer les
    # éléments Tk sans réécrire toutes les cartes.
    CARTE_OFFSET = {
        "eclairage": 0, "camera": 152, "c411": 304, "midi": 468,
        "climat": 0, "lanceur": 152, "stockage": 304,
        "fiches": 582, "minuteur": 728,
    }
    # Écarts d'origine ; ils sont conservés entre les cartes visibles.
    CARTE_ECART = {
        "camera": 20, "c411": 20, "midi": 20,
        "lanceur": 20, "stockage": 20, "fiches": 20, "minuteur": 20,
    }
    MARGE_BAS = 48             # place pour la note de version

    def _hauteur_carte(self, nom):
        """Hauteur logique courante, y compris l'alignement des colonnes."""
        hauteurs = getattr(self, "_hauteurs_cartes", self.CARTE_HAUTEUR)
        return hauteurs.get(nom, self.CARTE_HAUTEUR[nom])

    def _cible(self, ids, commande):
        """Rend des éléments canvas cliquables (curseur main, clic)."""
        for identifiant in ids:
            self.canvas.tag_bind(identifiant, "<Button-1>",
                                 lambda e, c=commande: c())
            self.canvas.tag_bind(identifiant, "<Enter>",
                                 lambda e: self.canvas.configure(cursor="hand2"))
            self.canvas.tag_bind(identifiant, "<Leave>",
                                 lambda e: self.canvas.configure(cursor=""))

    def _tuile(self, x, y, glyphe, coul_glyph, fond, taille=40,
               police=14, action=None, picto=None):
        """Petit carré arrondi ; avec `picto`, rendu PIL glossy à la
        place du glyphe texte."""
        if picto:
            img = self.pictos_animee.statique(picto, coul_glyph, fond)
            photo = _photo_image(img)
            if not hasattr(self, "_icones_pil"):
                self._icones_pil = []
            self._icones_pil.append(photo)
            ids = [self.canvas.create_image(x + taille // 2,
                                            y + taille // 2, image=photo)]
        else:
            id_fond = arrondi(self.canvas, x, y, x + taille, y + taille, 16,
                              fill=fond, outline="")
            id_glyphe = self.canvas.create_text(
                x + taille / 2, y + taille / 2, text=glyphe,
                font=("Segoe UI Semibold", police), fill=coul_glyph)
            ids = (id_fond, id_glyphe)
        if action:
            self._cible(ids, action)
        return ids

    def _pilule(self, x, y, largeur, texte, couleur, action):
        """Bouton pilule plein (fond coloré, texte blanc)."""
        id_fond = arrondi(self.canvas, x, y, x + largeur, y + 29, 15,
                          fill=couleur, outline="")
        id_texte = self.canvas.create_text(
            x + largeur / 2, y + 14, text=texte,
            font=("Segoe UI Semibold", 10), fill=_texte_sur_couleur(couleur))
        self._cible((id_fond, id_texte), action)
        return id_fond, id_texte

    def _pilule_centree(self, x, y, largeur, texte, couleur, action):
        """Bouton principal centré horizontalement dans une carte de 340 px."""
        return self._pilule(x + (340 - largeur) // 2, y, largeur,
                            texte, couleur, action)

    def _titre_carte(self, x, y, titre, sous=None, id_sous=None, taille=15):
        self.canvas.create_text(x + 71, y + 18, anchor="w", text=titre,
                                font=("Segoe UI Semibold", taille), fill=TEXT)
        if id_sous is not None:
            return self.canvas.create_text(
                x + 71, y + 43, anchor="w", text=sous or "",
                font=("Segoe UI", 9), fill=MUTED,
                width=210, justify="left")
        if sous:
            self.canvas.create_text(x + 71, y + 43, anchor="w", text=sous,
                                    font=("Segoe UI", 9), fill=MUTED)

    def _icone_lampe(self, x, y):
        """Petite lampe dessinée comme le LightDot du skin (tuile 40x40)."""
        c = self.canvas
        arrondi(c, x, y, x + 40, y + 40, 16, fill="#eef0ff", outline="")
        c.create_oval(x + 11.5, y + 6.5, x + 28.5, y + 23.5,
                      fill=ACCENT, outline="")
        c.create_rectangle(x + 15, y + 21, x + 25, y + 29,
                           fill=ACCENT, outline="")
        c.create_rectangle(x + 16, y + 31, x + 24, y + 33,
                           fill=ACCENT, outline="")
        c.create_rectangle(x + 16, y + 34, x + 24, y + 36,
                           fill=ACCENT, outline="")

    def _icone_minuteur(self, x, y):
        """Petite horloge dessinée (tuile 40x40) pour la carte Minuteur :
        cadran cerclé, bouton de rappel et deux aiguilles."""
        c = self.canvas
        arrondi(c, x, y, x + 40, y + 40, 16, fill="#eef0ff", outline="")
        c.create_rectangle(x + 17, y + 5, x + 23, y + 10,
                           fill=ACCENT, outline="")
        c.create_oval(x + 8, y + 10, x + 32, y + 34,
                      outline=ACCENT, width=2, fill="")
        cx, cy = x + 20, y + 22
        c.create_line(cx, cy, cx - 5, cy - 5, fill=ACCENT, width=2)
        c.create_line(cx, cy, cx + 6, cy - 2, fill=ACCENT, width=2)
        c.create_oval(cx - 1.5, cy - 1.5, cx + 1.5, cy + 1.5,
                      fill=ACCENT, outline="")


    def _icone_animee(self, x, y, nom, action=None):
        """Tuile 40 px animée (PictosVifs) : le picto vit en boucle
        sobre ; les frames arrivent en tâche de fond."""
        taille = 40
        identifiant = self.canvas.create_image(
            x + taille // 2, y + taille // 2, image="")
        self.pictos_ids[nom] = identifiant
        if action:
            self._cible((identifiant,), action)
        self._generer_picto(nom)
        return identifiant

    def _generer_picto(self, nom):
        if nom in self.pictos_frames:
            return

        def travail():
            try:
                images = self.pictos_animee.frames(nom)
            except Exception as exc:
                journaliser("Picto animé %s impossible : %s" % (nom, exc))
                return

            def appliquer():
                self.pictos_frames[nom] = tuple(
                    _photo_image(img, taille_logique=(40, 40)) for img in images)

            self.racine.after(0, appliquer)

        threading.Thread(target=travail, daemon=True).start()

    def _tick_pictos(self):
        """Boucle des pictos animés : 20 i/s partagée par toutes les tuiles."""
        if self.pictos_frames:
            self.pictos_i = (self.pictos_i + 1) % max(
                len(v) for v in self.pictos_frames.values())
            for nom, identifiant in self.pictos_ids.items():
                frames = self.pictos_frames.get(nom)
                if frames:
                    self.canvas.itemconfigure(
                        identifiant, image=frames[self.pictos_i % len(frames)])
        self.racine.after(50, self._tick_pictos)

    def _normaliser_cartes(self, valeurs):
        """Normalise les préférences d'affichage des cartes du panneau."""
        if not isinstance(valeurs, dict):
            valeurs = {}
        return {
            nom: bool(valeurs.get(nom, True))
            for nom in self.COLONNE_GAUCHE + self.COLONNE_DROITE
        }

    def _normaliser_etudes(self, valeurs):
        """Normalise l'année de licence et le semestre (L1/L2/L3, S1/S2)."""
        if not isinstance(valeurs, dict):
            valeurs = {}
        licence = str(valeurs.get("licence") or "L1").strip().upper()
        semestre = str(valeurs.get("semestre") or "S1").strip().upper()
        if licence in ("1", "2", "3"):
            licence = "L" + licence
        if semestre in ("1", "2"):
            semestre = "S" + semestre
        return {
            "licence": licence if licence in ("L1", "L2", "L3") else "L1",
            "semestre": semestre if semestre in ("S1", "S2") else "S1",
        }

    def _lire_etudes_config(self):
        """Relit les réglages Études, ou None si le fichier est illisible."""
        try:
            cfg = json.loads(FICHIER_CONFIG.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(cfg, dict):
            return None
        return self._normaliser_etudes(cfg.get("etudes"))

    def _sous_titre_etudes(self):
        etudes = getattr(self, "etudes", None) or self._normaliser_etudes(None)
        return "%s - %s" % (etudes["licence"], etudes["semestre"])

    def _actualiser_etudes(self):
        """Applique à chaud un changement des réglages Études."""
        etudes = self._lire_etudes_config()
        if etudes is None or etudes == getattr(self, "etudes", None):
            return False
        self.etudes = etudes
        identifiant = getattr(self, "id_sous_fiches", None)
        if identifiant is not None:
            self.canvas.itemconfigure(
                identifiant, text=self._sous_titre_etudes())
        return True

    def _lire_cartes_config(self):
        """Relit les préférences partagées avec les Paramètres.

        None signifie que la lecture a échoué : on conserve alors l'état
        courant plutôt que de réafficher des cartes par accident.
        """
        try:
            cfg = json.loads(FICHIER_CONFIG.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(cfg, dict):
            return None
        return cfg.get("cartes")

    def _ecrire_cartes_config(self):
        """Écrit les préférences sans effacer position et thème."""
        try:
            cfg = json.loads(FICHIER_CONFIG.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cfg = {}
        if not isinstance(cfg, dict):
            cfg = {}
        cfg["cartes"] = self.cartes_visibles
        try:
            DOSSIER_CONFIG.mkdir(parents=True, exist_ok=True)
            FICHIER_CONFIG.write_text(
                json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError as exc:
            journaliser("Préférences des cartes impossibles à écrire : %s" % exc)

    def _lire_etat_grille(self):
        """État partagé utilisé pour décider quelles cartes sont visibles."""
        with ETAT.verrou:
            valides = ETAT.services_cartes_valides
            services = dict(ETAT.services_cartes) if valides else {}
            c411_state = ETAT.c411_state
        return services, valides, c411_state

    def _carte_visible(self, nom, services, services_valides, c411_state):
        # La case Visible peut masquer n'importe quelle carte. Pour une carte
        # liée à un service, l'arrêt du service la masque également.
        if not self.cartes_visibles.get(nom, True):
            return False
        service = self.CARTE_SERVICE.get(nom)
        if service is None:
            return True
        if service == "c411":
            # None = état pas encore connu : on ne masque pas la carte.
            # La pause C411 compte comme un service désactivé.
            return (c411_state is None
                    or c411_state in c411_control.ETATS_ACTIFS)
        if not services_valides:
            return True
        # Une clé absente ou un superviseur injoignable ne doit pas masquer
        # la carte ; seul un état explicitement False la retire.
        return services.get(service) is not False

    def _signature_etat_grille(self, services, services_valides, c411_state):
        """Signature minimale : seuls les changements de visibilité comptent."""
        return tuple(
            (nom, self._carte_visible(
                nom, services, services_valides, c411_state))
            for nom in self.COLONNE_GAUCHE + self.COLONNE_DROITE
        )

    def _construire_cartes(self):
        self._construire_grille()

    def _reconstruire_grille_dynamique(self):
        """Reconstruit les cartes dans le thread Tk, après un changement d'état."""
        # Ne jamais détruire un Entry pendant que l'utilisateur le remplit.
        if self._edition_minuteur:
            return
        try:
            self._construire_grille()
        except Exception as exc:
            journaliser("Reconstruction des cartes impossible : %s" % exc)
            journaliser(traceback.format_exc())

    def _hauteur_grille_maximale(self):
        """Hauteur logique nécessaire si toutes les cartes sont visibles."""
        totaux = []
        for noms in (self.COLONNE_GAUCHE, self.COLONNE_DROITE):
            total = self.Y1 + self.MARGE_BAS
            for index, nom in enumerate(noms):
                if index:
                    total += self.CARTE_ECART.get(nom, 20)
                total += self.CARTE_HAUTEUR[nom]
            totaux.append(total)
        return max(totaux)

    def _calculer_echelle(self, racine, cfg):
        """Adapte l'échelle au moniteur standard ou au second écran vertical."""
        vertical = self.mode_ecran == "ecran_vertical"
        try:
            demande = float(cfg.get("echelle", ECHELLE_DEFAUT))
        except (TypeError, ValueError):
            demande = ECHELLE_DEFAUT
        plafond = 2.0 if vertical else 1.25
        demande = max(0.65, min(plafond, demande))
        try:
            x = int(cfg.get("x", 3519))
            y = int(cfg.get("y", 60))
        except (TypeError, ValueError):
            x, y = 3519, 60
        zone = _zone_verticale() if vertical else _zone_ecran(x, y, racine)
        if zone:
            gauche, haut, droite, bas = zone
            disponible_largeur = max(320, droite - gauche - 24)
            disponible_hauteur = max(380, bas - haut - 16)
            if vertical:
                # En vertical, on remplit la largeur/hauteur utile plutôt que
                # de conserver l'échelle du moniteur principal.
                demande = min(plafond, disponible_largeur / LARGEUR,
                              disponible_hauteur / self._hauteur_grille_maximale())
            else:
                demande = min(demande, disponible_largeur / LARGEUR,
                              disponible_hauteur / HAUTEUR)
        return max(0.65, demande)

    def _zone_courante(self):
        """Zone utile du mode actif, sans confondre les deux moniteurs."""
        if self.mode_ecran == "ecran_vertical":
            return _zone_verticale() or _zone_ecran(self.x, self.y, self.racine)
        return _zone_ecran(self.x, self.y, self.racine)

    def _appliquer_hauteur(self, hauteur):
        """Adapte le canvas, le fond et la fenêtre à la hauteur des cartes."""
        hauteur = max(380, int(hauteur))
        hauteur_ecran = max(1, int(round(hauteur * self.echelle)))
        changee = hauteur != self._hauteur_courante
        self._hauteur_courante = hauteur
        if changee:
            self.canvas.configure(height=hauteur)
            self._fond_degrade()
        if hasattr(self, "x"):
            zone = self._zone_courante()
            if zone:
                gauche, haut, droite, bas = zone
                self.x = max(gauche, min(self.x, droite - self.largeur))
                self.y = max(haut, min(self.y, bas - hauteur_ecran))
            else:
                self.y = max(0, min(
                    self.y, self.racine.winfo_screenheight() - hauteur_ecran))
            self.racine.geometry("%dx%d+%d+%d" % (
                self.largeur, hauteur_ecran, self.x, self.y))

    def _construire_grille(self):
        # Les éléments des disques sont recréés par _maj_disques et ne
        # portent pas la tag « carte » ; on les supprime explicitement.
        for identifiant in getattr(self, "_ids_disques", []):
            self.canvas.delete(identifiant)
        self.canvas.delete("carte")

        # Réinitialise toutes les références aux objets détruits.
        self.pictos_ids = {}
        # Les anciennes tuiles sont supprimées avec les cartes ; ne pas
        # conserver leurs PhotoImage à chaque reconstruction.
        self._icones_pil = []
        self._ids_disques = []
        self.faders = []
        self.knobs = []
        self.boutons_midi = []
        self.boutons_midi_map = []
        self.entrees_minuteur = []
        self.id_c411 = None
        self.id_sous_fiches = None
        self.id_net = None
        self.id_minuteur_reste = None
        self.id_midi_vide = None
        self.id_fond_midi = None
        self._y_stockage = None

        services, services_valides, c411_state = self._lire_etat_grille()
        positions = {}
        bas_colonnes = {}
        dernieres_cartes = {}
        hauteurs = dict(self.CARTE_HAUTEUR)
        for colonne, noms in (("gauche", self.COLONNE_GAUCHE),
                              ("droite", self.COLONNE_DROITE)):
            y = self.Y1
            precedent = False
            for nom in noms:
                if not self._carte_visible(
                        nom, services, services_valides, c411_state):
                    continue
                if precedent:
                    y += self.CARTE_ECART.get(nom, 20)
                x = self.XL if colonne == "gauche" else self.XR
                positions[nom] = (x, y)
                y += hauteurs[nom]
                precedent = True
                dernieres_cartes[colonne] = nom
            bas_colonnes[colonne] = y

        # Les deux colonnes ont des cartes de hauteurs différentes. On étire
        # la dernière carte de la colonne la plus courte plutôt que d'augmenter
        # les écarts : les intervalles restent donc uniformes à 20 px. Dans la
        # configuration courante, c'est la carte MIDI qui absorbe l'écart.
        bas_cible = max(bas_colonnes.values())
        for colonne in ("gauche", "droite"):
            if bas_colonnes[colonne] < bas_cible:
                nom = dernieres_cartes.get(colonne)
                if nom:
                    hauteurs[nom] += bas_cible - bas_colonnes[colonne]
                    bas_colonnes[colonne] = bas_cible

        self._hauteurs_cartes = hauteurs
        self._positions_cartes = positions
        self._hauteur_grille = max(bas_colonnes.values())
        self._appliquer_hauteur(self._hauteur_grille + self.MARGE_BAS)

        # Chaque méthode de carte dessine à sa position d'origine. On tags
        # puis déplace ses nouveaux éléments : cela évite de dupliquer le
        # code de dessin et préserve les interactions existantes.
        for nom in self.COLONNE_GAUCHE + self.COLONNE_DROITE:
            if nom not in positions:
                continue
            avant = set(self.canvas.find_all())
            getattr(self, "_carte_%s" % nom)()
            nouveaux = [i for i in self.canvas.find_all() if i not in avant]
            x, y = positions[nom]
            x_origine = self.XL if nom in self.COLONNE_GAUCHE else self.XR
            y_origine = self.Y1 + self.CARTE_OFFSET[nom]
            dx, dy = x - x_origine, y - y_origine
            if dx or dy:
                for identifiant in nouveaux:
                    self.canvas.move(identifiant, dx, dy)
                if nom == "midi":
                    for fader in self.faders:
                        fader["x"] += dx
                        fader["y"] += dy
                elif nom == "stockage":
                    self._y_stockage = y
            for identifiant in nouveaux:
                self.canvas.addtag_withtag("carte", identifiant)
                self.canvas.addtag_withtag("carte_" + nom, identifiant)

        # Note de version discrète, en bas à droite (comme le skin).
        version, datemaj = self._lire_version()
        etiquette = "Ziskbit %s — %s" % (version, datemaj) if version \
            else "Ziskbit"
        id_version = self.canvas.create_text(
            LARGEUR - 26, self._hauteur_courante - 14, anchor="e",
            text=etiquette, font=("Segoe UI", 8), fill=MUTED)
        self.canvas.addtag_withtag("carte", id_version)
        self._signature_grille_courante = self._signature_etat_grille(
            services, services_valides, c411_state)

    def _carte_eclairage(self):
        y = self.Y1
        self._carte(self.XL, y, self.XL + 340,
                    y + self._hauteur_carte("eclairage"))
        self._icone_animee(self.XL + 17, y + 18, "eclairage")
        self._titre_carte(self.XL, y, "Éclairage",
                          "Lampes, pièces, couleurs et scènes")
        self._pilule_centree(self.XL, y + 75, 130, "Ouvrir les lumières  ›",
                             ACCENT, lambda: self._lancer_module("lighting"))

    def _carte_climat(self):
        y = self.Y1
        self._carte(self.XR, y, self.XR + 340,
                    y + self._hauteur_carte("climat"))
        self._icone_animee(self.XR + 17, y + 18, "climat")
        self._titre_carte(self.XR, y, "Climatisation",
                          "Splits Daikin et programmes ONECTA")
        self._pilule_centree(self.XR, y + 75, 118, "Ouvrir le climat  ›",
                             ACCENT, lambda: self._lancer_module("climate"))

    def _carte_camera(self):
        y = self.Y1 + 152
        self._carte(self.XL, y, self.XL + 340,
                    y + self._hauteur_carte("camera"))
        self._icone_animee(self.XL + 17, y + 18, "camera")
        self._titre_carte(self.XL, y, "Caméra IP",
                          "Direct · réglages serveur · clips")
        self._pilule(self.XL + 17, y + 75, 92, "Direct  ›",
                     ACCENT, lambda: self._lancer_module("camera"))
        self._pilule(self.XL + 117, y + 75, 112, "Paramètres  ›",
                     ACCENT, self._ouvrir_parametres_camera)
        self._pilule(self.XL + 237, y + 75, 86, "Clips  ›",
                     ACCENT, self._ouvrir_dossier_clips)

    def _ouvrir_parametres_camera(self):
        """Ouvre le volet Paramètres sur la config du SERVEUR.

        Le service caméra tourne sur le serveur (pilote unique) : les
        réglages de la carte visent donc sa config réseau, et les
        boutons Démarrer/Arrêter du volet agissent sur le service
        serveur via le fichier d'arrêt partagé.
        """
        journaliser("Carte caméra : ouverture des paramètres serveur")
        env = dict(os.environ)
        env["ZISKBIT_CONFIG_DIR"] = r"\\HICHEM\C\SERVICES"
        try:
            subprocess.Popen(
                [sys.executable, str(Path(__file__).with_name("configuration_gui.py"))],
                env=env, close_fds=True, creationflags=DETACHE)
        except OSError as exc:
            journaliser("Échec ouverture paramètres caméra : %s" % exc)

    def _ouvrir_dossier_clips(self):
        """Ouvre le dossier des clips caméra (configuré dans la config)."""
        dossier = ""
        try:
            config = json.loads(
                (Path(os.environ.get("LOCALAPPDATA", "")) / "Ziskbit"
                 / "camera-surveillance.json").read_text(encoding="utf-8-sig"))
            dossier = str(config.get("dossier") or "")
        except Exception:
            pass
        if not dossier:
            dossier = r"\\HICHEM\p\Captures\CAMIP"
        journaliser("Carte caméra : ouverture des clips %s" % dossier)
        self._ouvrir_chemin(dossier)

    def _carte_lanceur(self):
        y = self.Y1 + 152
        self._carte(self.XR, y, self.XR + 340,
                    y + self._hauteur_carte("lanceur"))
        self._icone_animee(self.XR + 17, y + 18, "lanceur")
        self._titre_carte(self.XR, y, "Lanceur",
                          "Disquettes, NFC, QR code et générateur")
        for i, (picto, module) in enumerate((
                ("lecture", "generateur"), ("ondes", "nfc"),
                ("fenetre", "ziskbit"), ("journal", "log"))):
            self._tuile(self.XR + 71 + 52 * i, y + 75, "", OR, "#f7f1e7",
                        picto=picto,
                        action=lambda m=module: self._lancer_module(m))

    def _carte_c411(self):
        y = self.Y1 + 304
        self._carte(self.XL, y, self.XL + 340,
                    y + self._hauteur_carte("c411"))
        self._icone_animee(self.XL + 17, y + 18, "c411")
        self._titre_carte(self.XL, y, "Surveillance C411",
                          "qBittorrent, ratio, filtres et favoris")
        self._pilule_centree(self.XL, y + 75, 132, "Tableau de bord  ›",
                             ACCENT, lambda: self._lancer_module("c411-gui"))
        self.id_c411 = self.canvas.create_text(
            self.XL + 104, y + 116, anchor="w", text="—",
            font=("Segoe UI", 9), fill=MUTED)

    def _icone_telephone(self, x, y, action=None):
        """Tuile 40x40 : smartphone glossy."""
        self._tuile(x, y, "", "#3b4a6b", "#e8ecfd", picto="smartphone",
                    action=action)

    def _icone_photo(self, x, y, action=None):
        """Tuile 40x40 : appareil photo glossy."""
        self._tuile(x, y, "", "#3b4a6b", "#e4f0ee", picto="appareil",
                    action=action)

    def _carte_midi(self):
        y = self.Y1 + 468
        x = self.XL
        hauteur = self._hauteur_carte("midi")
        # Si la carte est étirée pour aligner les colonnes, on centre le
        # panneau photo et tous ses contrôles dans l'espace vertical gagné.
        decalage = max(
            0.0, (hauteur - self.CARTE_HAUTEUR["midi"]) / 2.0)
        self._carte(x, y, x + 340, y + hauteur)
        # Interface photoréaliste plein cadre : le panneau M-Audio occupe
        # la carte de haut en bas — knobs, faders, boutons.
        self.id_fond_midi = None
        try:
            _fond = self.pictos_animee.fond_appareil(False)
        except Exception:
            _fond = None
        if _fond is not None:
            self.id_fond_midi = self.canvas.create_image(
                x + 170, y + 183 + decalage,
                image=self._image_fond_midi(False))
        self._icone_animee(x + 17, y + 18, "midi")
        self._titre_carte(x, y, "MIDI")
        self._pilule(x + 218, y + 10, 112, "Ouvrir le volet  ›",
                     VIOLET, lambda: self._lancer_module("midi"))
        # Faders 1 à 4, verticaux, calés sur les fentes du panneau photo
        for i in range(4):
            tx = x + (86, 142, 199, 256)[i]
            top = y + 140 + decalage
            id_fond = arrondi(self.canvas, tx - 4, top, tx + 4, top + 113,
                              4, fill=BARRE_FOND, outline="")
            self.canvas.itemconfigure(id_fond, state="hidden")
            id_fill = arrondi(self.canvas, tx - 3, top + 107, tx + 3,
                              top + 113, 3, fill=VIOLET, outline="")
            self.canvas.itemconfigure(id_fill, state="hidden")
            id_nom = self.canvas.create_text(
                tx, y + 265 + decalage, text="",
                font=("Segoe UI", 7, "bold"), fill="#33363e")
            id_pct = self.canvas.create_text(
                tx, y + 130 + decalage, text="",
                font=("Segoe UI", 7, "bold"), fill="#33363e")
            self.faders.append({"fond": id_fond, "fill": id_fill,
                                "nom": id_nom, "pct": id_pct,
                                "x": tx - 3, "y": top,
                                "val": None, "nom_txt": "", "pct_txt": ""})
        # Knobs 1 à 4 : anneaux violets centrés sur les knobs du panneau photo
        for i in range(4):
            kx = x + (86, 143, 200, 258)[i]
            id_img = self.canvas.create_image(
                kx, y + 93 + decalage, image="")
            id_nom = self.canvas.create_text(
                kx, y + 120 + decalage, text="",
                font=("Segoe UI", 7, "bold"), fill="#33363e")
            self.knobs.append({"img": id_img, "nom": id_nom,
                               "val": None, "image": None})
        # Boutons 1 à 4 de la photo : voile violet si le bouton mappé
        # correspondant (bouton_bleu_N) vient d'être pressé
        self.boutons_midi = []
        self.boutons_midi_map = []
        for i in range(4):
            bx = x + (86, 142, 199, 256)[i]
            id_btn = arrondi(self.canvas, bx - 12, y + 278 + decalage,
                             bx + 12, y + 297 + decalage,
                             4, fill=VIOLET, outline="")
            self.canvas.itemconfigure(id_btn, state="hidden")
            self.boutons_midi.append(id_btn)
            id_map = self.canvas.create_text(
                bx, y + 308 + decalage, text="",
                font=("Segoe UI", 7, "bold"), fill="#33363e")
            self.boutons_midi_map.append(id_map)
        self.id_midi_vide = self.canvas.create_text(
            x + 170, y + 200 + decalage, anchor="center",
            text="Aucun fader ni knob assigné — MIDI Learn dans le volet MIDI",
            font=("Segoe UI", 9), fill=MUTED, state="hidden",
            width=300, justify="center")

    def _image_fond_midi(self, actif):
        """PhotoImage (mise en cache) du filigrane M-Audio, boutons
        allumés en violet si l'appareil est actif."""
        if not hasattr(self, "_tk_fonds_midi"):
            self._tk_fonds_midi = {}
        if actif not in self._tk_fonds_midi:
            img = self.pictos_animee.fond_appareil(actif)
            if img is None:
                return None
            self._tk_fonds_midi[actif] = _photo_image(img)
        return self._tk_fonds_midi[actif]

    def _badge_appareil(self, x, y, appareil, picto="tfp"):
        """Badge appareil MIDI : icône glossy PIL, violette si actif."""
        ids = [arrondi(self.canvas, x, y, x + 40, y + 40, 16,
                       fill="#edeff4", outline="")]
        ids.append(self.canvas.create_image(
            x + 20, y + 20, image=self._image_badge(picto, False)))
        self._cible(ids, lambda: self._midi_appareil(appareil))
        return ids

    def _badge_arturia(self, x, y, appareil):
        """Badge Arturia : keylab glossy PIL, violet si actif."""
        return self._badge_appareil(x, y, appareil, picto="arturia")

    def _image_badge(self, picto, actif):
        """PhotoImage mise en cache d'un badge (état normal/actif)."""
        cle = (picto, actif)
        if not hasattr(self, "_imgs_badges"):
            self._imgs_badges = {}
        if cle not in self._imgs_badges:
            if picto in self.pictos_animee.PHOTOS_APPAREIL:
                try:
                    img = self.pictos_animee.photo_appareil(picto, actif)
                except Exception:
                    img = None
            else:
                img = None
            if img is None:
                encre = "#9b59b6" if actif else "#6a7080"
                fond = "#f0eefa" if actif else "#edeff4"
                img = self.pictos_animee.statique(picto, encre, fond)
            self._imgs_badges[cle] = _photo_image(img)
        return self._imgs_badges[cle]

    def _carte_stockage(self):
        y = self.Y1 + 304
        x = self.XR
        ids_carte = [self._carte(
            x, y, x + 340, y + self._hauteur_carte("stockage"))]
        self._icone_animee(x + 17, y + 18, "reseau")
        self._titre_carte(x, y, "Gestion réseau", "Disques réseau et locaux")
        self._icone_telephone(x + 235, y + 18,
                              action=lambda: self._lancer_module(
                                  "telephone-assistant"))
        self._icone_photo(x + 283, y + 18,
                          action=lambda: self._lancer_module("photos"))
        self.id_net = self.canvas.create_text(
            x + 17, y + 232, anchor="w", text="",
            font=("Segoe UI", 9), fill=MUTED)
        self._cible(ids_carte, lambda: self._lancer_module("stockage"))
        self._y_stockage = y

    def _carte_fiches(self):
        y = self.Y1 + 582
        self._carte(self.XR, y, self.XR + 340,
                    y + self._hauteur_carte("fiches"))
        self._icone_animee(self.XR + 17, y + 18, "fiches")
        self.id_sous_fiches = self._titre_carte(
            self.XR, y, "Études de Psychologie", self._sous_titre_etudes(),
            id_sous=True, taille=11)
        self._tuile(self.XR + 235, y + 18, "", TEAL, "#e4f0ee",
                    taille=40, picto="crayon",
                    action=lambda: self._lancer_python(
                        FICHES_REVISION / "fiche_gui.py"))
        self._tuile(self.XR + 283, y + 18, "", TEAL, "#e4f0ee",
                    taille=40, picto="liste",
                    action=lambda: self._lancer_python(
                        FICHES_REVISION / "fiche_gui.py", "--vue", "encyclo"))
        self._pilule_centree(self.XR, y + 75, 130, "Ouvrir les fiches  ›",
                             TEAL, lambda: self._lancer_python(
                                 FICHES_REVISION / "fiche_gui.py"))

    def _carte_minuteur(self):
        """Minuteur de l'écran LCD du boîtier : champs HH/MM/SS, boutons
        Démarrer/Arrêter et temps restant. Le service lcd-soeyi.py lit
        %LOCALAPPDATA%\\Ziskbit\\lcd-soeyi.json (clés minuteur_duree en
        secondes, minuteur_debut timestamp) et expose 8417/lcd."""
        x, y = self.XR, self.Y1 + self.CARTE_OFFSET["minuteur"]
        self._carte(x, y, x + 340,
                    y + self._hauteur_carte("minuteur"))
        self._icone_animee(x + 17, y + 18, "minuteur")
        self._titre_carte(x, y, "Minuteur", "Heures · minutes · secondes")
        # Trois champs Heures / Minutes / Secondes (00 / 05 / 00 par défaut).
        # La fenêtre du panneau étant NOACTIVATE, un clic dans un champ
        # lui rend temporairement le focus clavier (voir _minuteur_edition_debut).
        self.entrees_minuteur = []
        taille_entree = max(1, int(round(10 * self.echelle)))
        bord_entree = max(1, int(round(self.echelle)))
        for defaut, cx in (("00", x + 89), ("05", x + 139), ("00", x + 189)):
            entree = tk.Entry(
                self.canvas._canvas, width=3, justify="center",
                font=("Segoe UI", taille_entree), relief="flat",
                bg=PANEL, fg=TEXT, insertbackground=TEXT,
                selectbackground=ACCENT, selectforeground="#ffffff",
                highlightthickness=bord_entree, highlightbackground=LINE,
                highlightcolor=ACCENT)
            entree.insert(0, defaut)
            entree.bind("<Button-1>",
                        lambda e, w=entree: self._minuteur_edition_debut(w))
            entree.bind("<FocusIn>",
                        lambda e, w=entree: self._minuteur_edition_debut(w))
            entree.bind("<FocusOut>", lambda e: self._minuteur_edition_fin())
            self.canvas.create_window(cx, y + 72, window=entree)
            self.entrees_minuteur.append(entree)
        for cx in (x + 114, x + 164):
            self.canvas.create_text(cx, y + 72, text=":",
                                    font=("Segoe UI Semibold", 12), fill=MUTED)
        # Temps restant, mis à jour chaque seconde depuis 8417/lcd.
        self.id_minuteur_reste = self.canvas.create_text(
            x + 323, y + 72, anchor="e", text="—",
            font=("Segoe UI", 9), fill=MUTED)
        self._pilule(x + 68, y + 90, 104, "Démarrer", ACCENT,
                     self._minuteur_demarrer)
        self._pilule(x + 180, y + 90, 92, "Arrêter", MUTED,
                     self._minuteur_arret)
        # La désactivation de la fenêtre termine l'édition du minuteur.
        self.racine.bind("<Deactivate>",
                         lambda e: self._minuteur_edition_terminee())

    # --- minuteur : focus clavier temporaire (fenêtre NOACTIVATE) --------
    def _minuteur_edition_debut(self, entree):
        """Clic dans un champ HH/MM/SS : retire NOACTIVATE, active la
        fenêtre et donne le focus clavier au champ (sinon la saisie est
        impossible tant que le panneau reste « sans alt-tab »)."""
        self._edition_minuteur = True
        hwnd = self._hwnd()
        if hwnd:
            user32 = ctypes.windll.user32
            style = user32.GetWindowLongPtrW(hwnd, -20)   # GWL_EXSTYLE
            user32.SetWindowLongPtrW(hwnd, -20, style & ~0x08000000)
            user32.SetForegroundWindow(hwnd)
        entree.focus_set()

    def _minuteur_edition_fin(self):
        """FocusOut d'un champ : vérifie en différé si le focus a quitté
        les champs (il peut être passé d'un champ à l'autre)."""
        if self._edition_minuteur:
            self.racine.after_idle(self._minuteur_edition_verifier)

    def _minuteur_edition_verifier(self):
        if self.racine.focus_get() in self.entrees_minuteur:
            return          # focus passé à un autre champ : on reste en édition
        self._minuteur_edition_terminee()

    def _minuteur_edition_terminee(self):
        """Fin d'édition : rétablit NOACTIVATE et renvoie le panneau au
        fond du bureau, comme le fait _fond_bureau."""
        if not self._edition_minuteur:
            return
        self._edition_minuteur = False
        hwnd = self._hwnd()
        if hwnd:
            user32 = ctypes.windll.user32
            style = user32.GetWindowLongPtrW(hwnd, -20)   # GWL_EXSTYLE
            user32.SetWindowLongPtrW(hwnd, -20, style | 0x08000000 | 0x00000080)
            user32.SetWindowPos(hwnd, 1, 0, 0, 0, 0, 0x0013)
            # HWND_BOTTOM|NOMOVE|NOSIZE|NOACTIVATE

    # --- minuteur : écriture de lcd-soeyi.json ---------------------------
    def _minuteur_lire_json(self):
        """Contenu de lcd-soeyi.json ({} s'il est absent ou illisible)."""
        try:
            donnees = json.loads(FICHIER_MINUTEUR.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return donnees if isinstance(donnees, dict) else {}

    def _minuteur_ecrire_json(self, cle_valeur):
        """Fusionne cle_valeur dans lcd-soeyi.json en conservant les
        autres clés du fichier."""
        donnees = self._minuteur_lire_json()
        donnees.update(cle_valeur)
        try:
            DOSSIER_CONFIG.mkdir(parents=True, exist_ok=True)
            FICHIER_MINUTEUR.write_text(
                json.dumps(donnees, ensure_ascii=False, indent=2),
                encoding="utf-8")
        except OSError as exc:
            journaliser("Minuteur : écriture impossible : %s" % exc)

    def _minuteur_demarrer(self):
        """Arme le minuteur de l'écran LCD depuis les champs HH/MM/SS
        (heures 0-99, minutes/secondes 0-59)."""
        valeurs = []
        for entree, maximum in zip(self.entrees_minuteur, (99, 59, 59)):
            try:
                valeurs.append(max(0, min(maximum, int(entree.get() or 0))))
            except ValueError:
                valeurs.append(0)
        total = valeurs[0] * 3600 + valeurs[1] * 60 + valeurs[2]
        if total <= 0:
            self.canvas.itemconfigure(self.id_minuteur_reste,
                                      text="Durée nulle", fill=DANGER)
            return
        self._minuteur_ecrire_json(
            {"minuteur_duree": total, "minuteur_debut": time.time()})
        self.canvas.itemconfigure(
            self.id_minuteur_reste,
            text="Reste : %02d:%02d:%02d" % (
                total // 3600, total % 3600 // 60, total % 60),
            fill=TEXT)

    def _minuteur_arret(self):
        """Éteint le minuteur de l'écran LCD."""
        self._minuteur_ecrire_json({"minuteur_duree": 0, "minuteur_debut": 0})
        self.canvas.itemconfigure(self.id_minuteur_reste, text="—", fill=MUTED)

    def _icone_pil(self, x, y, taille, dessinateur, action=None, fond=None):
        """Tuile PIL antialiasée : fond bien arrondi + picto dessiné.
        dessinateur(img, d, s, encre, fond) dessine dans l'image."""
        ech = 4
        cote = taille * ech
        img = Image.new("RGBA", (cote, cote), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        if isinstance(fond, str):
            fond_t = tuple(int(fond[i:i + 2], 16) for i in (1, 3, 5)) + (255,)
        else:
            fond_t = fond or self.FOND_TUILE
        d.rounded_rectangle((0, 0, cote - 1, cote - 1), int(cote * .32),
                            fill=fond_t)
        dessinateur(img, d, cote, self.ENCRE, fond_t)
        photo = _photo_image(img.resize((taille, taille), Image.LANCZOS))
        if not hasattr(self, "_icones_pil"):
            self._icones_pil = []
        self._icones_pil.append(photo)   # anti-GC
        identifiant = self.canvas.create_image(x + taille // 2,
                                               y + taille // 2, image=photo)
        if action:
            self._cible((identifiant,), action)
        return identifiant

    def _picto(self, dessin, encre):
        """Adapte un dessinateur libre à une encre imposée (tuple RGBA)."""
        return lambda img, d, s, e, f: dessin(img, d, s, encre, f)

    def _dess_disquette(self, img, d, s, encre, fond):
        """Disquette (lanceur)."""
        d.rounded_rectangle((s * .16, s * .16, s * .84, s * .84), s * .10,
                            fill=encre)
        d.rounded_rectangle((s * .36, s * .16, s * .68, s * .38), 0,
                            fill=fond)
        d.rounded_rectangle((s * .58, s * .20, s * .63, s * .34), 0,
                            fill=encre)
        d.rounded_rectangle((s * .28, s * .50, s * .72, s * .84), s * .04,
                            fill=fond)
        d.rounded_rectangle((s * .33, s * .58, s * .67, s * .61), s * .015,
                            fill=encre)
        d.rounded_rectangle((s * .33, s * .65, s * .67, s * .68), s * .015,
                            fill=encre)

    def _dess_climat(self, img, d, s, encre, fond):
        """Tuile coupée en diagonale : froid (flocon) / chaud (cheminée)."""
        froid = (33, 153, 145, 255)        # TEAL
        chaud = (224, 138, 60, 255)        # orange chaud
        blanc = (255, 255, 255, 255)
        d.rounded_rectangle((0, 0, s - 1, s - 1), int(s * .32), fill=froid)
        overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(overlay).polygon(((s, 0), (s, s), (0, s)),
                                        fill=chaud)
        masque = Image.new("L", img.size, 0)
        ImageDraw.Draw(masque).rounded_rectangle(
            (0, 0, s - 1, s - 1), int(s * .32), fill=255)
        # On borne l'alpha de l'overlay par le masque arrondi puis on
        # composite (paste effacerait la zone froide avec les pixels
        # transparents de l'overlay).
        overlay.putalpha(ImageChops.multiply(overlay.getchannel("A"),
                                             masque))
        img.alpha_composite(overlay)
        # Flocon (zone froide)
        cx, cy, r = s * .34, s * .30, s * .15
        epais = max(2, s // 20)
        for i in range(3):
            a = math.radians(60 * i)
            dx, dy = r * math.cos(a), r * math.sin(a)
            d.line((cx - dx, cy - dy, cx + dx, cy + dy), fill=blanc,
                   width=epais)
        # Flamme « feu de bois » (zone chaude) : gouttelette à pointe
        # courbée, cœur clair — bien plus lisible qu'une cheminée.
        fx, fy, r0 = s * .65, s * .64, s * .17

        def bez(p0, c, p1, n=14):
            return [((1 - t) ** 2 * p0[0] + 2 * (1 - t) * t * c[0]
                     + t * t * p1[0],
                     (1 - t) ** 2 * p0[1] + 2 * (1 - t) * t * c[1]
                     + t * t * p1[1]) for t in (i / n for i in range(n + 1))]

        def flamme(centre, echelle, couleur):
            cx, cy = centre
            rb = r0 * echelle
            pointe = (cx, cy - 1.7 * rb)
            gauche = (cx - .95 * rb, cy + .15 * rb)
            droite = (cx + .95 * rb, cy + .15 * rb)
            bas = [(cx + rb * math.cos(math.pi + math.pi * i / 14),
                    cy + .85 * rb * math.sin(math.pi + math.pi * i / 14))
                   for i in range(1, 14)]
            d.polygon(bez(pointe, (cx - .05 * rb, cy - .55 * rb), gauche)
                      + bas + bez(droite, (cx + .45 * rb, cy - .45 * rb),
                                  pointe), fill=couleur)

        flamme((fx, fy), 1.0, blanc)
        flamme((fx, fy + .38 * r0), .42, (255, 236, 200, 255))

    def _dess_objectif(self, img, d, s, encre, fond):
        """Objectif de caméra (caméra IP)."""
        d.ellipse((s * .14, s * .14, s * .86, s * .86), fill=encre)
        d.ellipse((s * .26, s * .26, s * .74, s * .74), fill=fond)
        d.ellipse((s * .36, s * .36, s * .64, s * .64), fill=encre)
        r = s * .07
        d.ellipse((s * .30 - r, s * .30 - r, s * .30 + r, s * .30 + r),
                  fill=fond)

    def _dess_doc(self, img, d, s, encre, fond):
        """Document à lignes (captures / journal)."""
        d.rounded_rectangle((s * .24, s * .14, s * .76, s * .86), s * .10,
                            outline=encre, width=max(3, s // 12))
        for i, x2 in enumerate((.64, .64, .48)):
            ly = s * (.34 + .15 * i)
            d.rounded_rectangle((s * .33, ly, s * x2, ly + s * .045),
                                s * .02, fill=encre)

    def _dess_eclair(self, img, d, s, encre, fond):
        """Éclair (générateur)."""
        d.polygon(((s * .56, s * .10), (s * .30, s * .52), (s * .46, s * .52),
                   (s * .40, s * .90), (s * .70, s * .44), (s * .52, s * .44)),
                  fill=encre)

    def _dess_ondes(self, img, d, s, encre, fond):
        """Ondes NFC : trois arcs + point."""
        cx, cy = s * .5, s * .5
        for r in (.15, .25, .35):
            d.arc((cx - r * s, cy - r * s, cx + r * s, cy + r * s),
                  -55, 55, fill=encre, width=max(3, s // 11))
        r = s * .05
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=encre)

    def _dess_compteur(self, img, d, s, encre, fond):
        """Cadran avec aiguille (tableau de bord qBittorrent)."""
        d.arc((s * .18, s * .18, s * .82, s * .82), 150, 390,
              fill=encre, width=max(3, s // 11))
        a = math.radians(150 + 240 * .62)
        cx, cy = s / 2, s / 2
        d.line((cx, cy, cx + s * .24 * math.cos(a),
                cy + s * .24 * math.sin(a)), fill=encre,
               width=max(3, s // 13))
        r = s * .06
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=encre)

    def _dess_piano(self, img, d, s, encre, fond):
        """Clavier pianote (MIDI)."""
        x0, x1, y0, y1 = s * .14, s * .86, s * .26, s * .74
        d.rounded_rectangle((x0, y0, x1, y1), s * .12, fill=encre)
        marge = s * .05
        d.rounded_rectangle((x0 + marge, y0 + marge, x1 - marge, y1 - marge),
                            s * .05, fill=fond)
        inter = (x1 - x0 - 2 * marge) / 4
        for i in range(1, 4):
            xx = x0 + marge + inter * i
            d.line((xx, y0 + marge, xx, y1 - marge), fill=encre,
                   width=max(2, s // 26))
        for i in (1, 2, 3):
            xx = x0 + marge + inter * i
            d.rounded_rectangle((xx - s * .028, y0 + marge,
                                 xx + s * .028, y0 + s * .32), s * .015,
                                fill=encre)

    def _dess_crayon(self, img, d, s, encre, fond):
        """Crayon (éditer les fiches)."""
        d.polygon(((s * .28, s * .62), (s * .64, s * .20), (s * .78, s * .34),
                   (s * .42, s * .76)), fill=encre)
        d.polygon(((s * .28, s * .62), (s * .42, s * .76),
                   (s * .22, s * .80)), fill=encre)

    def _dess_w(self, img, d, s, encre, fond):
        """W stylisé (Wikipédia)."""
        d.line(((s * .20, s * .28), (s * .33, s * .74), (s * .48, s * .40),
                (s * .63, s * .74), (s * .76, s * .28)), fill=encre,
               width=max(3, s // 9), joint="curve")

    def _dess_ampoule(self, img, d, s, encre, fond):
        """Ampoule (éclairage)."""
        d.ellipse((s * .24, s * .10, s * .76, s * .62), fill=encre)
        d.rounded_rectangle((s * .36, s * .58, s * .64, s * .68), s * .03,
                            fill=encre)
        for i in range(3):
            ly = s * (.72 + .07 * i)
            d.rounded_rectangle((s * .38, ly, s * .62, ly + s * .04),
                                s * .02, fill=encre)

    def _dess_smartphone(self, img, d, s, encre, fond):
        """Smartphone arrondi, écran en creux."""
        d.rounded_rectangle((s * .28, s * .08, s * .72, s * .92), s * .12,
                            fill=encre)
        d.rounded_rectangle((s * .34, s * .17, s * .66, s * .74), s * .05,
                            fill=fond)
        r = s * .04
        d.ellipse((s / 2 - r, s * .80 - r, s / 2 + r, s * .80 + r),
                  fill=fond)

    def _dess_appareil(self, img, d, s, encre, fond):
        """Appareil photo arrondi, objectif à double anneau."""
        d.rounded_rectangle((s * .34, s * .18, s * .66, s * .34), s * .04,
                            fill=encre)
        d.rounded_rectangle((s * .12, s * .28, s * .88, s * .82), s * .12,
                            fill=encre)
        d.ellipse((s * .34, s * .40, s * .66, s * .72), fill=fond)
        d.ellipse((s * .40, s * .46, s * .60, s * .66), fill=encre)
        r = s * .04
        d.ellipse((s * .78 - r, s * .36 - r, s * .78 + r, s * .36 + r),
                  fill=fond)

    def _lire_version(self):
        """Version et date affichées en bas à droite, lues dans
        apps/version.txt (source unique)."""
        try:
            vars_txt = {}
            for ligne in (DOSSIER_APPS / "version.txt").read_text(
                    encoding="utf-8").splitlines():
                if "=" in ligne:
                    cle, valeur = ligne.split("=", 1)
                    vars_txt[cle.strip()] = valeur.strip()
            return vars_txt.get("Version", ""), vars_txt.get("DateMAJ", "")
        except OSError:
            return "", ""

    # --- actions des cartes ---
    def _ouvrir_gestionnaire_taches(self):
        self._lancer_python(Path(__file__).with_name("gestionnaire_taches.py"))

    def _ouvrir_parametres(self):
        journaliser("Carte : ouverture des Paramètres")
        script = Path(__file__).with_name("configuration_gui.py")
        try:
            subprocess.Popen([sys.executable, str(script)],
                             close_fds=True, creationflags=DETACHE)
        except OSError as exc:
            journaliser("Échec ouverture Paramètres : %s" % exc)

    def _demarrer_monitoring_lcd_pour_minuteur(self):
        """Minuteur a besoin du service LCD pour ses valeurs en direct."""
        if not self.cartes_visibles.get("minuteur", True):
            return
        with ETAT.verrou:
            actif = ETAT.services.get("monitoring_lcd")
        if actif is True:
            return
        # _basculer_item utilise aussi le repli direct si le superviseur est
        # absent ; l'appel de démarrage est idempotent si le service est actif.
        self._basculer_item("monitoring_lcd")

    def _basculer_carte(self, nom):
        """Masque/affiche une carte sans modifier son service."""
        self.cartes_visibles[nom] = not self.cartes_visibles.get(nom, True)
        self._ecrire_cartes_config()
        self._reconstruire_grille_dynamique()
        if nom == "minuteur" and self.cartes_visibles[nom]:
            self._demarrer_monitoring_lcd_pour_minuteur()

    def _basculer_carte_lanceur(self):
        """Compatibilité : bascule de la carte Lanceur."""
        self._basculer_carte("lanceur")

    def _basculer_c411(self):
        """Inverse C411 sans bloquer l'interface ni redémarrer HTTP."""
        if self._bascule_en_cours:
            return
        self._bascule_en_cours = True
        threading.Thread(target=self._appliquer_c411, daemon=True).start()

    def _appliquer_c411(self):
        try:
            try:
                message = c411_control.basculer()
            except Exception as exc:
                message = erreurs.court(exc)
            journaliser("C411 On/Off : " + message)
            with ETAT.verrou:
                ETAT.c411_message = message
                ETAT.c411_message_t = time.time()
        finally:
            self._bascule_en_cours = False

    def _basculer_item(self, service):
        """Interrupteur individuel d'un service supervisé du bandeau."""
        if self._bascule_en_cours:
            return
        with ETAT.verrou:
            activer = not ETAT.services.get(service, False)
        self._bascule_en_cours = True
        threading.Thread(target=self._appliquer_service,
                         args=(service, activer), daemon=True).start()

    def _appliquer_service(self, nom, activer):
        try:
            if activer:
                try:
                    _get_texte("http://127.0.0.1:8420/demarrer/%s" % nom,
                               timeout=2)
                except OSError:
                    # Superviseur absent : on le relance pour CE service.
                    script = Path(__file__).with_name("ziskbit-services.py")
                    subprocess.Popen([sys.executable, str(script), nom],
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            else:
                try:
                    _get_texte("http://127.0.0.1:8420/arreter/%s" % nom,
                               timeout=2)
                except OSError:
                    pass
        finally:
            self._bascule_en_cours = False

    def _lancer_module(self, module):
        journaliser("Carte : module %s" % module)
        signatures = CIBLES_FENETRE.get(module)
        if signatures:
            hwnd = _fenetre_ouverte(signatures)
            if hwnd:
                journaliser("Carte : module %s déjà ouvert — bascule"
                            % module)
                _basculer_fenetre(hwnd)
                return
        try:
            subprocess.Popen([LANCEUR, str(CHEMIN_LAUNCH), module],
                             close_fds=True, creationflags=DETACHE)
        except OSError as exc:
            journaliser("Échec lancement %s : %s" % (module, exc))

    def _lancer_python(self, script, *args):
        journaliser("Carte : script %s" % script)
        try:
            subprocess.Popen([sys.executable, str(script), *args],
                             close_fds=True, creationflags=DETACHE)
        except OSError as exc:
            journaliser("Échec lancement %s : %s" % (script, exc))

    def _ouvrir_chemin(self, chemin):
        try:
            os.startfile(chemin)
        except OSError as exc:
            journaliser("Échec ouverture %s : %s" % (chemin, exc))
            self._lancer_module("stockage")

    def _midi_appareil(self, appareil):
        journaliser("MIDI : bascule %s" % appareil)
        try:
            subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy",
                 "Bypass", "-File", str(CHEMIN_MIDI_PS1), appareil],
                close_fds=True, creationflags=DETACHE)
        except OSError as exc:
            journaliser("Échec bascule %s : %s" % (appareil, exc))

    # --- mise à jour des cartes ---
    def _maj_disques(self):
        if getattr(self, "_y_stockage", None) is None:
            self._ids_disques = []
            return
        with ETAT.verrou:
            disques = list(ETAT.disques)
        for identifiant in self._ids_disques:
            self.canvas.delete(identifiant)
        self._ids_disques = []
        x = self.XR
        for i, disque in enumerate(disques[:4]):
            y = self._y_stockage + 86 + 34 * i
            couleur = DANGER if disque["rouge"] else VERT
            # Zone cliquable (blanc sur blanc) sous la ligne.
            zone = self.canvas.create_rectangle(
                x + 17, y - 4, x + 323, y + 30, fill=PANEL, outline="")
            self._ids_disques.append(zone)
            point = self.canvas.create_oval(
                x + 17, y, x + 25, y + 8, fill=couleur, outline="")
            nom = self.canvas.create_text(
                x + 31, y + 4, anchor="w", text=disque["nom"],
                font=("Segoe UI Semibold", 9), fill=TEXT)
            texte = self.canvas.create_text(
                x + 323, y + 4, anchor="e", text=disque["txt"],
                font=("Segoe UI", 9), fill=MUTED)
            self._ids_disques += [point, nom, texte]
            fond_barre = arrondi(self.canvas, x + 17, y + 16,
                                 x + 17 + 306, y + 16 + 8, 4,
                                 fill=BARRE_FOND, outline="")
            largeur = max(6, int(306 * disque["calc"] / 100.0))
            rempli = arrondi(self.canvas, x + 17, y + 16,
                             x + 17 + largeur, y + 16 + 8, 4,
                             fill=DANGER if disque["rouge"] else ACCENT,
                             outline="")
            self._ids_disques += [fond_barre, rempli]
            if disque["chemin"]:
                self._cible((zone, nom),
                            lambda c=disque["chemin"]: self._ouvrir_chemin(c))

    def _maj_c411(self):
        if getattr(self, "id_c411", None) is None:
            return
        with ETAT.verrou:
            texte = ETAT.c411_txt
            message = ETAT.c411_message
            message_t = ETAT.c411_message_t
        if message and time.time() - message_t < 6:
            texte = message
        self.canvas.itemconfigure(self.id_c411, text=texte or "—")

    def _maj_net(self):
        if getattr(self, "id_net", None) is None:
            return
        with ETAT.verrou:
            texte = ETAT.net_txt
        self.canvas.itemconfigure(self.id_net, text=texte or "")

    def _maj_minuteur(self):
        """Temps restant du minuteur LCD, lu par boucle_minuteur (8417/lcd).
        Service injoignable : on garde le dernier texte affiché."""
        if getattr(self, "id_minuteur_reste", None) is None:
            return
        with ETAT.verrou:
            minuteur = ETAT.minuteur
        if not isinstance(minuteur, dict):
            return
        try:
            actif = bool(minuteur.get("actif"))
            reste = max(0, int(minuteur.get("reste") or 0))
            duree = max(0, int(minuteur.get("duree") or 0))
        except (TypeError, ValueError):
            return
        if actif:
            self.canvas.itemconfigure(
                self.id_minuteur_reste,
                text="Reste : %02d:%02d:%02d" % (
                    reste // 3600, reste % 3600 // 60, reste % 60),
                fill=TEXT)
        elif duree > 0 and reste <= 0:
            self.canvas.itemconfigure(self.id_minuteur_reste,
                                      text="Terminé", fill=VERT)
        else:
            self.canvas.itemconfigure(self.id_minuteur_reste,
                                      text="—", fill=MUTED)

    def _rendre_anneau(self, taille, frac, couleur, trait=5):
        """Petit anneau 280° antialiasé (PIL), pour les knobs MIDI."""
        ech = 4
        cote = taille * ech
        img = Image.new("RGBA", (cote, cote), (0, 0, 0, 0))
        dessin = ImageDraw.Draw(img)
        marge = (trait // 2 + 2) * ech
        boite = (marge, marge, cote - marge, cote - marge)
        dessin.arc(boite, 130, 410, fill=LINE, width=trait * ech)
        if frac > 0:
            dessin.arc(boite, 130, 130 + max(1.0, 280 * frac),
                       fill=couleur, width=trait * ech)
        return _photo_image(img.resize((taille, taille), Image.LANCZOS))

    def _tick_midi_rapide(self):
        """Boucle UI du MIDI à 10 Hz : les faders et knobs suivent le
        contrôleur en direct (données poussées à 4 Hz par boucle_midi)."""
        self._maj_midi()
        self.racine.after(100, self._tick_midi_rapide)

    def _maj_midi(self):
        with ETAT.verrou:
            m = dict(ETAT.midi)
        if not m:
            return
        # La carte MIDI peut être masquée par le service superviseur.
        if (len(self.faders) < 4 or len(self.knobs) < 4
                or len(self.boutons_midi) < 4
                or getattr(self, "id_midi_vide", None) is None):
            return
        # Sous-titre fixe (banque/profil jugés inutiles ici).
        # État appareils : le filigrane suit (boutons allumés/éteints)
        actif_m, actif_a = m.get("maudio") == "1", m.get("arturia") == "1"
        # boutons allumés seulement sur activité MIDI récente (< 30 s) :
        # le drapeau maudio du deck reste à 1 même appareil au repos
        recent = (time.monotonic()
                  - getattr(self, "_midi_act_quand", -1e9)) < 30
        actif_m, actif_a = actif_m and recent, actif_a and recent
        if (actif_m, actif_a) != getattr(self, "_etat_badges", None):
            self._etat_badges = (actif_m, actif_a)
            if getattr(self, "ids_maudio", None) is not None:
                self.canvas.itemconfigure(
                    self.ids_maudio[0],
                    fill="#f0eefa" if actif_m else "#edeff4")
                self.canvas.itemconfigure(
                    self.ids_maudio[1],
                    image=self._image_badge("tfp", actif_m))
                self.canvas.itemconfigure(
                    self.ids_arturia[0],
                    fill="#f0eefa" if actif_a else "#edeff4")
                self.canvas.itemconfigure(
                    self.ids_arturia[1],
                    image=self._image_badge("arturia", actif_a))
            # le fond garde ses boutons gris : l'état de chaque bouton
            # mappé est affiché individuellement (voir boutons_midi)
        # Faders et knobs, mis à jour EN PLACE (coords, pas de recréation)
        vide = m.get("pn") == "1"
        faders_knobs = False
        for i in range(4):
            fader = self.faders[i]
            titre = m.get("f%dt" % (i + 1), "")
            try:
                valeur = max(0.0, min(1.0, float(m.get("f%dv" % (i + 1), "0"))))
            except ValueError:
                valeur = 0.0
            if titre and not vide:
                faders_knobs = True
                if (fader["val"] is None
                        or abs(valeur - fader["val"]) >= 0.004):
                    fader["val"] = valeur
                    self._midi_act_quand = time.monotonic()
                    hauteur = max(6, int(113 * valeur))
                    self.canvas.coords(
                        fader["fill"], *_points_arrondi(
                            fader["x"], fader["y"] + 113 - hauteur,
                            fader["x"] + 6, fader["y"] + 113,
                            min(3, hauteur / 2)))
                    self.canvas.itemconfigure(
                        fader["fill"], state="normal")
                if titre != fader["nom_txt"]:
                    fader["nom_txt"] = titre
                    self.canvas.itemconfigure(fader["nom"], text=titre)
                pct = "%d%%" % round(valeur * 100)
                if pct != fader["pct_txt"]:
                    fader["pct_txt"] = pct
                    self.canvas.itemconfigure(fader["pct"], text=pct)
            else:
                if fader["val"] is not None:
                    fader["val"] = None
                    self.canvas.itemconfigure(
                        fader["fill"], state="hidden")
                if fader["nom_txt"]:
                    fader["nom_txt"] = fader["pct_txt"] = ""
                    self.canvas.itemconfigure(fader["nom"], text="")
                    self.canvas.itemconfigure(fader["pct"], text="")
            # Knob (petit anneau PIL, redessiné seulement si la valeur bouge)
            knob = self.knobs[i]
            ktitre = m.get("k%dt" % (i + 1), "")
            try:
                kvaleur = max(0.0, min(1.0, float(m.get("k%dv" % (i + 1), "0"))))
            except ValueError:
                kvaleur = 0.0
            if ktitre and not vide:
                faders_knobs = True
                if ktitre != knob.get("nom_txt"):
                    knob["nom_txt"] = ktitre
                    self.canvas.itemconfigure(knob["nom"], text=ktitre)
                if (knob["val"] is None
                        or abs(kvaleur - knob["val"]) >= 0.02):
                    knob["image"] = self._rendre_anneau(46, kvaleur, VIOLET)
                    knob["val"] = kvaleur
                    self._midi_act_quand = time.monotonic()
                    self.canvas.itemconfigure(knob["img"], image=knob["image"])
            else:
                if knob.get("nom_txt"):
                    knob["nom_txt"] = ""
                    self.canvas.itemconfigure(knob["nom"], text="")
                    self.canvas.itemconfigure(knob["img"], image="")
                    knob["val"] = None
        # Boutons de la photo : allumés si mappés et pressés (b1v..b4v),
        # libellé du mapping affiché sous le cadre (b1t..b4t)
        for i in range(4):
            etat = "normal" if m.get("b%dv" % (i + 1)) == "1" else "hidden"
            self.canvas.itemconfigure(self.boutons_midi[i], state=etat)
            titre = m.get("b%dt" % (i + 1), "")
            self.canvas.itemconfigure(
                self.boutons_midi_map[i], text=titre,
                state=("normal" if titre else "hidden"))
        vide_affiche = vide or not faders_knobs
        if vide_affiche != getattr(self, "_midi_vide_affiche", None):
            self._midi_vide_affiche = vide_affiche
            self.canvas.itemconfigure(
                self.id_midi_vide,
                state=("normal" if vide_affiche else "hidden"))

    # --- position et couche ---
    def _place(self):
        position = {}
        try:
            position = json.loads(FICHIER_CONFIG.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        zone_vertical = (_zone_verticale()
                         if self.mode_ecran == "ecran_vertical" else None)
        if zone_vertical:
            self.x, self.y = zone_vertical[0], zone_vertical[1]
        else:
            self.x = int(position.get("x", 3519))
            self.y = int(position.get("y", 60))
        # Garde le panneau dans la zone utile du moniteur actif, barre des
        # tâches comprise. Les dimensions sont converties depuis le repère
        # logique vers les pixels affichés.
        hauteur = max(1, int(round(
            self._hauteur_courante * self.echelle)))
        zone = self._zone_courante()
        if zone:
            gauche, haut, droite, bas = zone
            self.x = max(gauche, min(self.x, droite - self.largeur))
            self.y = max(haut, min(self.y, bas - hauteur))
        else:
            self.y = max(0, min(
                self.y, self.racine.winfo_screenheight() - hauteur))
        self.racine.geometry("%dx%d+%d+%d" % (
            self.largeur, hauteur, self.x, self.y))

    def _sauver_position(self):
        try:
            DOSSIER_CONFIG.mkdir(parents=True, exist_ok=True)
            try:
                cfg = json.loads(FICHIER_CONFIG.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                cfg = {}
            cfg.update({"x": self.x, "y": self.y})
            cfg.setdefault("theme", self.theme)
            FICHIER_CONFIG.write_text(json.dumps(cfg), encoding="utf-8")
        except OSError:
            pass

    def _quitter(self):
        """Fermeture demandee depuis le menu : differee au tick suivant,
        jamais dans le dispatcher d'evenements (voir _basculer_theme)."""
        self.redemarrer = False
        self.fermeture = True

    def _basculer_theme(self):
        """Bascule jour / nuit : sauvegarde le choix puis demande la
        reconstruction de la fenêtre dans le MÊME processus (pas de
        double instance, pas de conflit de mutex)."""
        nouveau = "jour" if self.theme == "nuit" else "nuit"
        try:
            cfg = json.loads(FICHIER_CONFIG.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cfg = {}
        cfg.update({"theme": nouveau, "x": self.x, "y": self.y})
        try:
            FICHIER_CONFIG.write_text(json.dumps(cfg), encoding="utf-8")
        except OSError:
            pass
        # AUCUN appel Tk ici : nous sommes dans le dispatcher d'evenements
        # du clic. Détruire l'interpreter (ou meme appeler after) a cet
        # instant corrompt le tas Tk et tue le processus (crash natif).
        # Le flag est traite par _tick_seconde, hors dispatch.
        self.redemarrer = True
        self.fermeture = True

    def _basculer_mode_ecran(self):
        """Bascule Bureau / écran vertical et reconnecte la position standard."""
        nouveau = ("standard" if self.mode_ecran == "ecran_vertical"
                   else "ecran_vertical")
        try:
            cfg = json.loads(FICHIER_CONFIG.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cfg = {}
        if nouveau == "ecran_vertical":
            cfg["position_standard"] = {"x": self.x, "y": self.y}
            zone = _zone_verticale()
            if zone:
                cfg["x"], cfg["y"] = zone[0], zone[1]
        else:
            position = cfg.get("position_standard", {})
            if not isinstance(position, dict):
                position = {}
            try:
                cfg["x"] = int(position.get("x", 3519))
                cfg["y"] = int(position.get("y", 60))
            except (TypeError, ValueError):
                cfg["x"], cfg["y"] = 3519, 60
        cfg["mode_ecran"] = nouveau
        try:
            FICHIER_CONFIG.write_text(json.dumps(cfg), encoding="utf-8")
        except OSError:
            pass
        self.redemarrer = True
        self.fermeture = True

    def _hwnd(self):
        return ctypes.windll.user32.GetParent(self.racine.winfo_id())

    def _appliquer_alpha(self):
        """Translucide globale (mode --dessus : sans la boucle _fond_bureau)."""
        hwnd = self._hwnd()
        if hwnd:
            ctypes.windll.user32.SetLayeredWindowAttributes(
                hwnd, 0x020301, ALPHA_PANNEAU, 0x1 | 0x2)

    def _fond_bureau(self):
        """Envoie la fenêtre tout au fond, sans jamais voler le focus."""
        if self._au_dessus_temporaire or self._edition_minuteur:
            # Pendant l'édition du minuteur, on ne touche ni au style
            # NOACTIVATE ni à la position : la fenêtre a le focus.
            self.racine.after(500, self._fond_bureau)
            return
        hwnd = self._hwnd()
        if not hwnd:
            self.racine.after(500, self._fond_bureau)
            return
        user32 = ctypes.windll.user32
        GWL_EXSTYLE = -20
        style = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongPtrW(
            hwnd, GWL_EXSTYLE, style | 0x08000000 | 0x00000080)  # NOACTIVATE|TOOLWINDOW
        # Translucide globale : l'attribut -transparentcolor de tkinter pose
        # déjà LWA_COLORKEY ; on y ajoute LWA_ALPHA (fond + couleur-clé).
        user32.SetLayeredWindowAttributes(
            hwnd, 0x020301, ALPHA_PANNEAU, 0x1 | 0x2)
        user32.SetWindowPos(hwnd, 1, 0, 0, 0, 0, 0x0013)  # HWND_BOTTOM|NOMOVE|NOSIZE|NOACTIVATE
        self.racine.after(5000, self._fond_bureau)

    # --- interactions ---
    def _menu(self, evenement):
        self.menu.tk_popup(evenement.x_root, evenement.y_root)

    def _debut_deplacement(self, evenement):
        self.ancrage = (evenement.x_root - self.x, evenement.y_root - self.y)

    def _deplacement(self, evenement):
        if self.ancrage:
            self.x = evenement.x_root - self.ancrage[0]
            self.y = evenement.y_root - self.ancrage[1]
            self.racine.geometry("+%d+%d" % (self.x, self.y))

    def _fin_deplacement(self, evenement):
        if self.ancrage:
            self.ancrage = None
            self._sauver_position()

    def rafraichir_tout(self):
        threading.Thread(target=boucle_mesures, daemon=True).start()

    # --- rafraîchissement ---
    def _tick_seconde(self):
        if self.fermeture:
            # Hors dispatcher d'evenements : destruction sure de la fenetre.
            self.racine.destroy()
            return
        # Reconstruction uniquement si la visibilité d'une carte change.
        # Le calcul est trivial et reste dans le thread Tk. La petite
        # configuration est relue pour prendre en compte les Paramètres.
        minuteur_avant = self.cartes_visibles.get("minuteur", True)
        cartes_lues = self._lire_cartes_config()
        if cartes_lues is not None:
            self.cartes_visibles = self._normaliser_cartes(cartes_lues)
        self._actualiser_etudes()
        minuteur_apres = self.cartes_visibles.get("minuteur", True)
        if minuteur_apres and not minuteur_avant:
            self._demarrer_monitoring_lcd_pour_minuteur()
        services_grille, valides_grille, c411_grille = self._lire_etat_grille()
        signature = self._signature_etat_grille(
            services_grille, valides_grille, c411_grille)
        if signature != getattr(self, "_signature_grille_courante", None):
            self._reconstruire_grille_dynamique()
        maintenant = datetime.now()
        self.canvas.itemconfigure(self.id_heure, text=maintenant.strftime("%H:%M"))
        # En français : la locale C de Python donnerait l'anglais.
        date_fr = "%s %d %s %d" % (JOURS_FR[maintenant.weekday()],
                                   maintenant.day,
                                   MOIS_FR[maintenant.month - 1],
                                   maintenant.year)
        self.canvas.itemconfigure(self.id_date, text=date_fr)
        with ETAT.verrou:
            cpu, ram, gpu = ETAT.cpu, ETAT.ram, ETAT.gpu
            t_cpu, t_gpu = ETAT.temp_cpu, ETAT.temp_gpu
            sante = dict(ETAT.sante)
            meteo_txt, cond = ETAT.meteo_txt, ETAT.meteo_cond
        self.jauge_cpu.mettre(cpu, "%d°" % t_cpu if t_cpu else "")
        self.jauge_ram.mettre(ram)
        self.jauge_gpu.mettre(gpu, "%d°" % t_gpu if t_gpu else "")
        with ETAT.verrou:
            services = dict(ETAT.services)
        with ETAT.verrou:
            c411_state = ETAT.c411_state
        for cle, ids in self.bandeau_ids.items():
            service = ids["service"]
            carte = ids["carte"]
            if service:
                on = services.get(service)
            elif cle == "c411":
                on = (c411_state in c411_control.ETATS_ACTIFS
                      if c411_state is not None else None)
            elif carte:
                on = self.cartes_visibles.get(carte, True)
            else:
                on = sante.get(cle)
            if service or carte:
                self.canvas.itemconfigure(
                    ids["action"], text="■" if on else "▶",
                    fill=VERT if on else MUTED)
                self.canvas.itemconfigure(
                    ids["fond"], outline=VERT if on else LINE)
            if on is None:
                statut, coul = "—", MUTED
            elif on:
                statut = ("Visible" if carte and not service and cle != "c411"
                          else "Actif")
                coul = VERT
            elif cle == "c411" and c411_state in c411_control.ETATS_PAUSE:
                statut, coul = "Pause", MUTED
            elif carte and not service and cle != "c411":
                statut, coul = "Masquée", MUTED
            else:
                statut, coul = ("Arrêté" if (service or cle == "c411") else "Inactif"), DANGER
            self.canvas.itemconfigure(ids["statut"], text=statut, fill=coul)
            self.canvas.itemconfigure(ids["point"], fill=coul)
        with ETAT.verrou:
            ram_app, ram_t = ETAT.ram_app, ETAT.ram_app_t
        if time.time() - ram_t > 5:
            ram_app = _ram_app_mo()
            with ETAT.verrou:
                ETAT.ram_app = ram_app
                ETAT.ram_app_t = time.time()
        texte_ram = (("%d Mo" % ram_app)
                     if ram_app else "Services : arrêtés")
        self.canvas.itemconfigure(self.id_ram_services, text=texte_ram)
        if meteo_txt is None:
            self.canvas.itemconfigure(self.id_meteo_txt, text="—", fill=MUTED)
        else:
            self.canvas.itemconfigure(self.id_meteo_txt, text=meteo_txt.split(" ")[0] + "°",
                                      fill=TEXT)
        self._meteo(cond)
        self._maj_disques()
        self._maj_c411()
        self._maj_net()
        self._maj_minuteur()
        self.racine.after(1000, self._tick_seconde)

    def _tick_demi(self):
        """Fond périodique : renvoyer la fenêtre au fond (elle ne bouge plus)."""
        self._fond_bureau_once()
        self.racine.after(5000, self._tick_demi)

    def _fond_bureau_once(self):
        if self._au_dessus_temporaire or self._edition_minuteur:
            return
        hwnd = self._hwnd()
        if hwnd:
            ctypes.windll.user32.SetWindowPos(hwnd, 1, 0, 0, 0, 0, 0x0013)

    def afficher_au_premier_plan(self):
        """Clic « Panneau du bureau » dans le menu de l'icône : le widget
        vient au premier plan le temps de le voir, puis retourne au fond
        du bureau (reste au-dessus en mode --dessus)."""
        journaliser("Affichage demande par le menu de l'icone.")
        self._au_dessus_temporaire = True
        hwnd = self._hwnd()
        if hwnd:
            ctypes.windll.user32.SetWindowPos(
                hwnd, -1, 0, 0, 0, 0, 0x0043)  # HWND_TOPMOST|SHOWWINDOW|NOMOVE|NOSIZE
        self.racine.deiconify()
        self.racine.lift()
        self.racine.after(4000, self._retour_fond_bureau)

    def _retour_fond_bureau(self):
        self._au_dessus_temporaire = False
        if not self.essai_au_dessus:
            self._fond_bureau_once()

    def _tick_meteo(self, generation):
        if generation != self._meteo_generation or not self.frames_meteo:
            return
        self.frame_courant = (self.frame_courant + 1) % len(self.frames_meteo)
        self._image_courante = self.frames_meteo[self.frame_courant]
        self.canvas.itemconfigure(self.id_meteo_img, image=self._image_courante)
        self.racine.after(33, lambda: self._tick_meteo(generation))

    def _meteo(self, cond):
        """Pictogramme animé dessiné (30 i/s), généré en tâche de fond
        pour ne jamais bloquer l'interface ; repli sur les PNG du skin."""
        if cond == self.cond_chargee:
            return
        self.cond_chargee = cond
        self.frame_courant = 0
        self.frames_meteo = ()
        self._meteo_generation += 1
        generation = self._meteo_generation
        if not cond:
            return

        def travail():
            try:
                images = self.meteo_animee.images(cond)
            except Exception as exc:
                journaliser("Picto animé %s impossible : %s" % (cond, exc))
                images = ()

            def appliquer():
                if generation != self._meteo_generation:
                    return
                if images:
                    self.frames_meteo = tuple(
                        _photo_image(img, taille_logique=(METEO_TAILLE, METEO_TAILLE))
                        for img in images)
                    self._tick_meteo(generation)
                else:
                    for i in range(8):
                        try:
                            self.frames_meteo += (tk.PhotoImage(file=str(
                                DOSSIER_ICONES / cond / ("%d.png" % i))),)
                        except tk.TclError:
                            break
                    if self.frames_meteo:
                        self._tick_meteo(generation)

            self.racine.after(0, appliquer)

        threading.Thread(target=travail, daemon=True).start()


def main():
    journaliser("=== Ziskbit panel (en-tête) ===")
    journaliser("Icônes météo : %s" % DOSSIER_ICONES)
    # Un seul panneau : mutex partagé avec le menu tray du lanceur, qui
    # vérifie la présence du panneau avant de (re)le lancer.
    h_mutex = ctypes.windll.kernel32.CreateMutexW(
        None, False, "Local\\ZiskbitPanel")
    if h_mutex and ctypes.windll.kernel32.GetLastError() == 183:  # ALREADY_EXISTS
        journaliser("Panneau déjà affiché — sortie silencieuse.")
        return 0
    essai_au_dessus = "--dessus" in sys.argv   # test : premier plan au lieu du fond
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    # Événement partagé avec le menu tray du lanceur : « Panneau du
    # bureau » y fait venir le widget au premier plan à la demande.
    h_affichage = ctypes.windll.kernel32.CreateEventW(
        None, False, False, "Local\\ZiskbitPanelAfficher")
    courant = {}          # fenêtre courante (reconstruite au changement de thème)
    if h_affichage:
        threading.Thread(target=attendre_affichage,
                         args=(h_affichage, courant), daemon=True).start()
    threading.Thread(target=boucle_mesures, daemon=True).start()
    threading.Thread(target=boucle_midi, daemon=True).start()
    threading.Thread(target=boucle_minuteur, daemon=True).start()
    while True:
        racine = tk.Tk()
        panneau = Panneau(racine, essai_au_dessus=essai_au_dessus)
        courant["racine"] = racine
        courant["panneau"] = panneau
        if essai_au_dessus:
            racine.attributes("-topmost", True)
            racine.after(400, panneau._appliquer_alpha)
        racine.mainloop()
        if not getattr(panneau, "redemarrer", False):
            break
        journaliser("Redémarrage du panneau (changement de thème).")
    journaliser("Panneau fermé.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
