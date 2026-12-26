# -*- coding: utf-8 -*-
"""Panneau Home Assistant Ziskbit — connexion, états, Bureau et scènes.

Fenêtre native responsive, indépendante des moteurs Tuya/MIDI. Dispositions
maximisées Vertical iOS et WQHD, halos décoratifs lents, formulaire local
sauvegardé, historique Bureau en lecture seule et jeton jamais affiché.
"""

from __future__ import annotations

import json
import math
import queue
import threading
import time
from datetime import datetime, timezone
import tkinter as tk
from tkinter import ttk

try:
    from PIL import ImageTk
except Exception:
    ImageTk = None

try:
    from . import erreurs, ui_commun as ui
    from .import_eclairage import importer_par_defaut
    from .home_assistant_client import (
        HomeAssistantError,
        chemin_config_par_defaut,
        client_depuis_config,
        config_formulaire,
        enregistrer_config,
    )
except ImportError:  # Exécution directe depuis Ziskbit/apps
    import erreurs
    import ui_commun as ui
    from import_eclairage import importer_par_defaut
    from home_assistant_client import (
        HomeAssistantError,
        chemin_config_par_defaut,
        client_depuis_config,
        config_formulaire,
        enregistrer_config,
    )


# Palette nuit locale : les autres volets conservent leur thème clair.
FOND = "#10121c"
CARTE = "#232838"
CHAMP = "#2a3145"
TEXTE = "#e8eaf2"
ATTENUE = "#9aa3b8"
ACCENT = "#7c8bff"
VERT = "#3fbf8f"
DANGER = "#f0798f"
FILET = "#363e55"
OMBRE = "#0b0d14"


def _generer_fond_halos(largeur, hauteur, temps=0.0):
    """Fond sombre avec des halos flous qui derivent très lentement."""
    from PIL import Image, ImageDraw, ImageFilter

    largeur, hauteur = max(1, largeur), max(1, hauteur)
    echelle = max(1.0, largeur / 480, hauteur / 320)
    petite_largeur = max(1, int(largeur / echelle))
    petite_hauteur = max(1, int(hauteur / echelle))
    base = Image.new("RGB", (48, 48))
    pixels = base.load()
    couleur_debut = (16, 18, 28)
    couleur_milieu = (35, 27, 64)
    couleur_fin = (15, 29, 42)
    for y in range(48):
        for x in range(48):
            t = (x + y) / 94.0
            if t < 0.5:
                u = t * 2
                couleur = tuple(
                    int(couleur_debut[k] * (1 - u) + couleur_milieu[k] * u)
                    for k in range(3)
                )
            else:
                u = (t - 0.5) * 2
                couleur = tuple(
                    int(couleur_milieu[k] * (1 - u) + couleur_fin[k] * u)
                    for k in range(3)
                )
            pixels[x, y] = couleur
    image = base.resize((petite_largeur, petite_hauteur), Image.BICUBIC).convert("RGBA")
    halos = Image.new("RGBA", image.size, (0, 0, 0, 0))
    dessin = ImageDraw.Draw(halos)
    w, h = image.size
    sources = (
        (0.16 + 0.035 * math.sin(temps * 0.11),
         0.18 + 0.030 * math.cos(temps * 0.09), 0.46, (124, 139, 255, 48)),
        (0.84 + 0.040 * math.cos(temps * 0.07),
         0.22 + 0.035 * math.sin(temps * 0.08), 0.42, (76, 201, 240, 38)),
        (0.18 + 0.035 * math.cos(temps * 0.06),
         0.84 + 0.030 * math.sin(temps * 0.10), 0.40, (240, 114, 182, 30)),
        (0.82 + 0.030 * math.sin(temps * 0.09),
         0.82 + 0.035 * math.cos(temps * 0.07), 0.44, (63, 191, 143, 32)),
    )
    for cx, cy, rayon, couleur in sources:
        rx, ry = w * rayon, h * rayon * 0.78
        x, y = cx * w, cy * h
        dessin.ellipse((x - rx, y - ry, x + rx, y + ry), fill=couleur)
    halos = halos.filter(ImageFilter.GaussianBlur(max(3, min(w, h) / 10)))
    image = Image.alpha_composite(image, halos)
    return image.resize((largeur, hauteur), Image.BICUBIC).convert("RGB")


def filtrer_etats(etats, domaine=None, recherche=""):
    """Filtre local les états sans exposer les attributs techniques."""
    recherche = str(recherche or "").strip().casefold()
    resultat = []
    for etat in etats or []:
        if not isinstance(etat, dict):
            continue
        entity_id = str(etat.get("entity_id", ""))
        if domaine and entity_id.split(".", 1)[0] != domaine:
            continue
        texte = (entity_id + " " + str(etat.get("state", ""))).casefold()
        if recherche and recherche not in texte:
            continue
        resultat.append(etat)
    return resultat


def repartition_etats(etats):
    """Compte les entités par domaine pour le graphique, sans exposer d'attributs."""
    comptes = {}
    for etat in etats or []:
        if not isinstance(etat, dict):
            continue
        domaine = str(etat.get("entity_id", "")).split(".", 1)[0].strip()
        if domaine:
            comptes[domaine] = comptes.get(domaine, 0) + 1
    return sorted(comptes.items(), key=lambda item: (-item[1], item[0]))


def resume_etat(etat):
    """Une ligne lisible, sans recopier les attributs potentiellement sensibles."""
    return "{} — {}".format(etat.get("entity_id", ""), etat.get("state", ""))


def intensite_etat(etat):
    """Retourne une luminosité HA sur 0–255, ou None si elle est inconnue."""
    if not isinstance(etat, dict):
        return None
    attributs = etat.get("attributes")
    if not isinstance(attributs, dict):
        attributs = {}
    brut = attributs.get("brightness")
    if isinstance(brut, bool):
        brut = None
    if brut is not None:
        try:
            valeur = float(brut)
        except (TypeError, ValueError, OverflowError):
            valeur = None
        if valeur is not None and 0 <= valeur <= 255:
            return valeur
    if etat.get("state") == "off":
        return 0.0
    return None


def _timestamp_etat(etat):
    brut = etat.get("last_changed") or etat.get("last_updated")
    if not brut:
        return None
    try:
        date = datetime.fromisoformat(str(brut).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if date.tzinfo is None:
        date = date.replace(tzinfo=timezone.utc)
    return date.timestamp()


def points_intensite(historique):
    """Extrait uniquement des couples (timestamp, luminosité), triés et bornés."""
    points = []
    for groupe in historique or []:
        if isinstance(groupe, dict):
            groupe = [groupe]
        if not isinstance(groupe, list):
            continue
        for etat in groupe:
            if not isinstance(etat, dict):
                continue
            valeur = intensite_etat(etat)
            instant = _timestamp_etat(etat)
            if valeur is not None and instant is not None:
                points.append((instant, valeur))
    points.sort(key=lambda point: point[0])
    return points


def parse_variables_texte(texte):
    """Convertit les variables JSON du panneau en objet, sans message brut."""
    if not str(texte or "").strip():
        return {}
    try:
        donnees = json.loads(texte)
    except (TypeError, json.JSONDecodeError):
        raise ValueError("Variables JSON invalides.") from None
    if not isinstance(donnees, dict):
        raise ValueError("Les variables JSON doivent être un objet.")
    return donnees


def mode_disposition(choix, largeur, hauteur):
    """Choisit la disposition automatique ou respecte le choix manuel."""
    if choix == "Auto":
        return "vertical" if hauteur > largeur else "wqhd"
    return "vertical" if choix == "Vertical" else "wqhd"


class NavigationOnglets(tk.Frame):
    """Contenu d'onglets avec une barre basse inspirée d'iOS."""

    ICONES = {
        "Connexion": "⚙", "États": "≡", "Bureau": "●",
        "Scènes": "✦", "Scripts": "▶",
    }

    def __init__(self, root):
        super().__init__(root, bg=FOND)
        self._frames = []
        self._boutons = []
        self._courant = 0
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        self.barre = tk.Frame(self, bg=CHAMP)
        self.barre.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 10))

    def add(self, onglet, text):
        index = len(self._frames)
        self._frames.append((onglet, text))
        icone = self.ICONES.get(text, "•")
        bouton = tk.Button(
            self.barre, text="{}\n{}".format(icone, text), command=lambda i=index: self.select(i),
            bg=CHAMP, fg=TEXTE, activebackground=ACCENT, activeforeground=FOND,
            relief="flat", bd=0, cursor="hand2", height=3,
            font=("Segoe UI", 8),
        )
        bouton.pack(side="left", fill="x", expand=True, padx=3, pady=4)
        self._boutons.append(bouton)
        if index == 0:
            self.select(0)
        return onglet

    def select(self, index):
        if not 0 <= index < len(self._frames):
            return
        self._courant = index
        for i, (cadre, _titre) in enumerate(self._frames):
            if i == index:
                cadre.grid(row=0, column=0, sticky="nsew")
            else:
                cadre.grid_remove()
        for i, bouton in enumerate(self._boutons):
            selectionne = i == index
            bouton.configure(
                bg=ACCENT if selectionne else CHAMP,
                fg=FOND if selectionne else TEXTE,
                activebackground=ACCENT if selectionne else "#35405a",
            )


class VoletHomeAssistant:
    def __init__(self, root):
        self.root = root
        self.ferme = False
        self._client = None
        self._events = queue.Queue()
        self._occupation = False
        self._etats = []
        self._points_bureau = []
        self._mode_courant = "auto"
        self.mode_var = tk.StringVar(value="Auto")
        self._config_chemin = chemin_config_par_defaut()
        largeur = min(1000, max(680, root.winfo_screenwidth() - 80))
        hauteur = min(700, max(520, root.winfo_screenheight() - 100))
        ui.preparer_fenetre(
            root, "Ziskbit · Home Assistant", "ziskbit-home-assistant.ico",
            "Ziskbit.HomeAssistant", taille="{}x{}".format(largeur, hauteur),
            minsize=(640, 500),
        )
        root.configure(bg=FOND)
        self._initialiser_fond()
        self._style_nuit()
        root.protocol("WM_DELETE_WINDOW", self.fermer)
        self._construire()
        self._charger_formulaire()
        self._appliquer_disposition()
        root.after(150, self._demarrage)
        root.after(100, self._traiter_events)

    def _adapter_bureau_scroll(self, event):
        self.bureau_scroll.itemconfigure(self._bureau_window, width=max(1, event.width))
        self._maj_bureau_scroll()

    def _maj_bureau_scroll(self):
        if not hasattr(self, "bureau_scroll"):
            return
        hauteur = max(
            self.bureau_scroll.winfo_height(), self.bureau_colonnes.winfo_reqheight(),
        )
        self.bureau_scroll.itemconfigure(self._bureau_window, height=max(1, hauteur))
        region = self.bureau_scroll.bbox("all")
        if region:
            self.bureau_scroll.configure(scrollregion=region)

    def _changer_disposition(self, _choix=None):
        self._appliquer_disposition()

    def _appliquer_disposition(self):
        if not hasattr(self, "bureau_colonnes"):
            return
        mode = mode_disposition(
            self.mode_var.get(), self.root.winfo_screenwidth(), self.root.winfo_screenheight(),
        )
        self._mode_courant = mode
        if mode == "vertical":
            self.bureau_scrollbar.pack(side="right", fill="y")
        else:
            self.bureau_scrollbar.pack_forget()
        self.bureau_gauche.pack_forget()
        self.bureau_droite.pack_forget()
        self.infos_bureau.pack_forget()
        self.gauge_canvas.pack_forget()
        if mode == "vertical":
            self.bureau_gauche.pack(side="top", fill="x", padx=12)
            self.bureau_droite.pack(
                side="top", fill="both", expand=True, padx=12, pady=(8, 0),
            )
            self.infos_bureau.pack(side="top", fill="x", padx=18, pady=14)
            self.gauge_canvas.pack(side="bottom", pady=(0, 12))
        else:
            self.bureau_gauche.pack(side="left", fill="both", padx=(12, 6))
            self.bureau_droite.pack(
                side="right", fill="both", expand=True, padx=(6, 12),
            )
            self.infos_bureau.pack(
                side="left", fill="both", expand=True, padx=18, pady=14,
            )
            self.gauge_canvas.pack(side="right", padx=18, pady=12)
        try:
            self.root.state("zoomed")
        except tk.TclError:
            try:
                self.root.attributes("-zoomed", True)
            except tk.TclError:
                pass
        self.root.after_idle(self._maj_bureau_scroll)
        self.root.after_idle(self._dessiner_jauge)
        self.root.after_idle(self._dessiner_graphique)

    def _initialiser_fond(self):
        self._image_fond = None
        self._fond_attente = None
        self._animation_fond = None
        self._canvas_fond = tk.Canvas(
            self.root, bg=FOND, highlightthickness=0, bd=0,
        )
        self._canvas_fond.place(x=0, y=0, relwidth=1, relheight=1)
        self._canvas_fond.tk.call("lower", self._canvas_fond._w)
        self._id_fond = self._canvas_fond.create_image(0, 0, anchor="nw", image="")
        self._canvas_fond.bind("<Configure>", self._programmer_fond)
        if ImageTk is not None:
            self.root.after(200, self._animer_fond)

    def _programmer_fond(self, _event=None):
        if self.ferme:
            return
        if self._fond_attente is not None:
            self.root.after_cancel(self._fond_attente)
        self._fond_attente = self.root.after(120, self._redessiner_fond)

    def _redessiner_fond(self):
        self._fond_attente = None
        if self.ferme or ImageTk is None:
            return
        try:
            if not self.root.winfo_viewable():
                return
            largeur = self._canvas_fond.winfo_width()
            hauteur = self._canvas_fond.winfo_height()
            if largeur < 20 or hauteur < 20:
                return
            image = _generer_fond_halos(largeur, hauteur, time.monotonic())
            photo = ImageTk.PhotoImage(image, master=self.root)
            self._image_fond = photo
            self._canvas_fond.itemconfigure(self._id_fond, image=photo)
            self._canvas_fond.tag_lower(self._id_fond)
            self._canvas_fond.tk.call("lower", self._canvas_fond._w)
        except Exception:
            # Le fond est décoratif : en cas d’échec, le fond uni reste utilisable.
            return

    def _animer_fond(self):
        if self.ferme:
            return
        self._redessiner_fond()
        if ImageTk is not None:
            self._animation_fond = self.root.after(250, self._animer_fond)

    def _style_nuit(self):
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            return
        style.configure(
            "HA.TNotebook", background=FOND, bordercolor=FILET,
            lightcolor=FOND, darkcolor=FOND,
        )
        style.configure(
            "HA.TNotebook.Tab", background=CHAMP, foreground=ATTENUE,
            padding=(14, 8), font=("Segoe UI", 9),
        )
        style.map(
            "HA.TNotebook.Tab",
            background=[("selected", ACCENT), ("active", "#35405a")],
            foreground=[("selected", FOND), ("active", TEXTE)],
        )
        style.configure(
            "HA.Vertical.TScrollbar", background=CHAMP, troughcolor=FOND,
            bordercolor=FILET, arrowcolor=TEXTE, lightcolor=FILET, darkcolor=FILET,
        )
        style.map("HA.Vertical.TScrollbar", background=[("active", ACCENT)])

    @staticmethod
    def _fluide(label, marge=0):
        label.bind(
            "<Configure>",
            lambda event: label.configure(wraplength=max(180, event.width - marge)),
        )

    @staticmethod
    def _entree(parent, variable, show=None, width=None):
        options = {
            "textvariable": variable, "bg": CHAMP, "fg": TEXTE,
            "insertbackground": TEXTE, "selectbackground": ACCENT,
            "selectforeground": FOND, "relief": "flat", "bd": 0,
            "highlightbackground": FILET, "highlightthickness": 1,
            "font": ("Segoe UI", 10),
        }
        if show:
            options["show"] = show
        if width:
            options["width"] = width
        return tk.Entry(parent, **options)

    def _construire(self):
        entete = tk.Frame(self.root, bg=FOND)
        entete.pack(fill="x", padx=22, pady=(18, 10))
        titres = tk.Frame(entete, bg=FOND)
        titres.pack(side="left", fill="x", expand=True)
        tk.Label(
            titres, text="Home Assistant", bg=FOND, fg=TEXTE,
            font=("Segoe UI Semibold", 22),
        ).pack(anchor="w")
        tk.Label(
            titres, text="Tableau de bord Glass HD", bg=FOND, fg=ATTENUE,
            font=("Segoe UI", 10),
        ).pack(anchor="w", pady=(2, 0))
        self.resume_var = tk.StringVar(value="États, Bureau et scènes au même endroit")
        tk.Label(
            titres, textvariable=self.resume_var, bg=FOND, fg=ATTENUE,
            font=("Segoe UI", 9),
        ).pack(anchor="w", pady=(5, 0))
        tk.Label(
            titres, text="Phase de test : Bureau uniquement", bg=FOND, fg=ACCENT,
            font=("Segoe UI", 9, "bold"),
        ).pack(anchor="w", pady=(3, 0))
        self.statut_var = tk.StringVar(value="Configuration à vérifier…")
        self.label_statut = tk.Label(
            entete, textvariable=self.statut_var, bg=CHAMP, fg=ATTENUE,
            font=("Segoe UI", 9), padx=12, pady=7, wraplength=280,
            justify="right",
        )
        self.label_statut.pack(side="right", anchor="e", padx=(12, 0))
        self.mode_menu = tk.OptionMenu(
            entete, self.mode_var, "Auto", "Vertical", "WQHD",
            command=self._changer_disposition,
        )
        self.mode_menu.configure(
            bg=CHAMP, fg=TEXTE, activebackground=ACCENT, activeforeground=FOND,
            relief="flat", bd=0, highlightthickness=0, font=("Segoe UI", 9),
        )
        self.mode_menu["menu"].configure(
            bg=CHAMP, fg=TEXTE, activebackground=ACCENT, activeforeground=FOND,
        )
        self.mode_menu.pack(side="right", padx=(8, 0))

        self._construire_apercu()

        pied = tk.Label(
            self.root, bg=FOND, fg=ATTENUE, font=("Segoe UI", 8),
            text="Configuration locale : %LOCALAPPDATA%\\Ziskbit\\home-assistant.json — le jeton reste masqué et une sauvegarde est créée avant modification.",
        )
        pied.pack(side="bottom", fill="x", padx=22, pady=(0, 12))
        self._fluide(pied, marge=4)
        self._construire_onglets()

    def _construire_apercu(self):
        """Tuiles Glass HD alimentées uniquement par les données HA réelles."""
        cadre = tk.Frame(self.root, bg=FOND)
        cadre.pack(fill="x", padx=22, pady=(0, 12))
        self.apercu_vars = {}
        tuiles = (
            ("connexion", "Connexion", "À configurer", ACCENT),
            ("entites", "Entités lues", "—", VERT),
            ("scenes", "Scènes", "—", "#f0798f"),
            ("bureau", "Bureau", "—", "#f0c674"),
        )
        for cle, titre, defaut, couleur in tuiles:
            carte = ui.GlassPanel(
                cadre, fill=CARTE, pad=12, radius=18, line=FILET, ombre=OMBRE,
            )
            carte.pack(side="left", fill="x", expand=True, padx=(0, 8))
            contenu = carte.content
            entete = tk.Frame(contenu, bg=CARTE)
            entete.pack(fill="x")
            tk.Label(
                entete, text="●", bg=CARTE, fg=couleur,
                font=("Segoe UI", 12),
            ).pack(side="left")
            tk.Label(
                entete, text=titre, bg=CARTE, fg=ATTENUE,
                font=("Segoe UI", 9),
            ).pack(side="left", padx=6)
            variable = tk.StringVar(value=defaut)
            self.apercu_vars[cle] = variable
            tk.Label(
                contenu, textvariable=variable, bg=CARTE, fg=TEXTE,
                font=("Segoe UI Semibold", 16), anchor="w",
            ).pack(anchor="w", pady=(3, 0))

    def _construire_connexion(self, parent):
        onglet = tk.Frame(parent, bg=FOND)
        self.onglets.add(onglet, text="Connexion")
        canvas = tk.Canvas(onglet, bg=FOND, highlightthickness=0, bd=0)
        defilement = ttk.Scrollbar(
            onglet, orient="vertical", command=canvas.yview,
            style="HA.Vertical.TScrollbar",
        )
        defilement.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        canvas.configure(yscrollcommand=defilement.set)
        cadre = tk.Frame(canvas, bg=FOND)
        fenêtre = canvas.create_window((0, 0), window=cadre, anchor="nw")

        def adapter_largeur(event):
            canvas.itemconfigure(fenêtre, width=max(1, event.width))

        def maj_region(_event=None):
            region = canvas.bbox("all")
            if region:
                canvas.configure(scrollregion=region)

        def molette(event):
            canvas.yview_scroll(int(-event.delta / 120), "units")

        cadre.bind("<Configure>", maj_region)
        canvas.bind("<Configure>", adapter_largeur)
        canvas.bind("<MouseWheel>", molette)
        cadre.bind("<MouseWheel>", molette)
        carte = ui.GlassPanel(
            cadre, fill=CARTE, pad=18, radius=22, line=FILET, ombre=OMBRE,
        )
        carte.pack(fill="x", padx=18, pady=18)
        contenu = carte.content
        tk.Label(
            contenu, text="Connexion locale", bg=CARTE, fg=TEXTE,
            font=("Segoe UI Semibold", 12),
        ).pack(anchor="w")
        description = tk.Label(
            contenu,
            text="Renseigne l’URL racine de Home Assistant et ton jeton. Le test ne modifie aucun équipement.",
            bg=CARTE, fg=ATTENUE, font=("Segoe UI", 9), wraplength=760, anchor="w",
        )
        description.pack(anchor="w", fill="x", pady=(3, 0))
        self._fluide(description, marge=4)
        formulaire = tk.Frame(contenu, bg=CARTE)
        formulaire.pack(fill="x", pady=(10, 0))

        tk.Label(
            formulaire, text="URL Home Assistant", bg=CARTE, fg=ATTENUE,
            font=("Segoe UI", 9),
        ).pack(anchor="w")
        self.url_var = tk.StringVar()
        self._entree(formulaire, self.url_var).pack(fill="x", ipady=5, pady=(4, 8))

        ligne_jeton = tk.Frame(formulaire, bg=CARTE)
        ligne_jeton.pack(fill="x")
        tk.Label(
            ligne_jeton, text="Jeton d’accès longue durée", bg=CARTE, fg=ATTENUE,
            font=("Segoe UI", 9),
        ).pack(side="left")
        tk.Label(
            ligne_jeton, text="laisser vide pour conserver l’existant", bg=CARTE,
            fg=ATTENUE, font=("Segoe UI", 8),
        ).pack(side="left", padx=8)
        self.token_var = tk.StringVar(value="")
        self._entree(formulaire, self.token_var, show="•").pack(
            fill="x", ipady=5, pady=(4, 8),
        )

        actions = tk.Frame(formulaire, bg=CARTE)
        actions.pack(fill="x", pady=(0, 2))
        tk.Label(
            actions, text="Délai (s)", bg=CARTE, fg=ATTENUE,
            font=("Segoe UI", 9),
        ).pack(side="left")
        self.timeout_var = tk.StringVar(value="10")
        self._entree(actions, self.timeout_var, width=7).pack(
            side="left", fill="x", padx=(6, 12),
        )
        ui.GlassButton(
            actions, "Enregistrer et tester", self._enregistrer_et_test,
            variant="nuit_accent", height=34,
        ).pack(side="left")
        ui.GlassButton(
            actions, "Actualiser", self.actualiser, variant="nuit", height=34,
        ).pack(side="left", padx=(8, 0))
        ui.GlassButton(
            contenu, "Importer mes lampes Ziskbit", self._importer_ziskbit,
            variant="nuit", height=34,
        ).pack(anchor="w", pady=(8, 0))
        note_import = tk.Label(
            contenu, text="Réutilise tes lampes, pièces et mappings locaux, sans les modifier.",
            bg=CARTE, fg=ATTENUE, font=("Segoe UI", 8), anchor="w", wraplength=760,
        )
        note_import.pack(anchor="w", fill="x", pady=(4, 0))
        self._fluide(note_import, marge=4)
        note = tk.Label(
            contenu,
            text="Saisie masquée, aucune trace du jeton dans les erreurs. Une copie .bak est conservée avant chaque enregistrement.",
            bg=CARTE, fg=ATTENUE, font=("Segoe UI", 8), wraplength=760, anchor="w",
        )
        note.pack(anchor="w", fill="x", pady=(8, 0))
        self._fluide(note, marge=4)

    def _construire_onglets(self):
        self.onglets = NavigationOnglets(self.root)
        self.onglets.pack(fill="both", expand=True, padx=18, pady=(0, 8))
        self._construire_connexion(self.onglets)
        self._construire_etats()
        self._construire_bureau()
        self._construire_scenes()

    @staticmethod
    def _liste(parent):
        cadre = tk.Frame(
            parent, bg=CARTE, highlightbackground=FILET, highlightthickness=1,
        )
        cadre.pack(fill="both", expand=True, padx=8, pady=8)
        liste = tk.Listbox(
            cadre, bg=CARTE, fg=TEXTE, selectbackground=ACCENT,
            selectforeground=FOND, font=("Segoe UI", 10), relief="flat", bd=0,
            highlightthickness=0, activestyle="none", exportselection=False,
        )
        defilement = ttk.Scrollbar(
            cadre, orient="vertical", command=liste.yview, style="HA.Vertical.TScrollbar",
        )
        liste.configure(yscrollcommand=defilement.set)
        liste.pack(side="left", fill="both", expand=True)
        defilement.pack(side="right", fill="y")
        return liste

    @staticmethod
    def _boutons(parent):
        ligne = tk.Frame(parent, bg=FOND)
        ligne.pack(fill="x", padx=8, pady=(0, 8))
        return ligne

    def _construire_etats(self):
        onglet = tk.Frame(self.onglets, bg=FOND)
        self.onglets.add(onglet, text="États")
        carte_graph = ui.GlassPanel(
            onglet, fill=CARTE, pad=12, radius=18, line=FILET, ombre=OMBRE,
        )
        carte_graph.pack(fill="x", padx=8, pady=(8, 0))
        contenu_graph = carte_graph.content
        tk.Label(
            contenu_graph, text="Répartition des entités", bg=CARTE, fg=TEXTE,
            font=("Segoe UI Semibold", 11),
        ).pack(anchor="w")
        self.repartition_canvas = tk.Canvas(
            contenu_graph, bg=CARTE, height=150, highlightthickness=0, bd=0,
        )
        self.repartition_canvas.pack(fill="x", pady=(4, 0))
        self.repartition_canvas.bind(
            "<Configure>", lambda _e: self._dessiner_repartition(),
        )
        filtre = tk.Frame(onglet, bg=FOND)
        filtre.pack(fill="x", padx=8, pady=(8, 0))
        tk.Label(
            filtre, text="Filtrer", bg=FOND, fg=ATTENUE, font=("Segoe UI", 9),
        ).pack(side="left")
        self.filtre_var = tk.StringVar()
        entree = self._entree(filtre, self.filtre_var)
        entree.pack(side="left", fill="x", expand=True, padx=8, ipady=4)
        entree.bind("<KeyRelease>", lambda _e: self._remplir_etats())
        self.liste_etats = self._liste(onglet)
        boutons = self._boutons(onglet)
        ui.GlassButton(
            boutons, "Actualiser les états", self.actualiser,
            variant="nuit_accent", height=34,
        ).pack(side="left")

    def _construire_bureau(self):
        onglet = tk.Frame(self.onglets, bg=FOND)
        self.onglets.add(onglet, text="Bureau")
        self.bureau_scroll = tk.Canvas(onglet, bg=FOND, highlightthickness=0, bd=0)
        self.bureau_scroll.pack(side="left", fill="both", expand=True)
        self.bureau_scrollbar = ttk.Scrollbar(
            onglet, orient="vertical", command=self.bureau_scroll.yview,
            style="HA.Vertical.TScrollbar",
        )
        self.bureau_scrollbar.pack(side="right", fill="y")
        self.bureau_scroll.configure(yscrollcommand=self.bureau_scrollbar.set)
        self.bureau_colonnes = tk.Frame(self.bureau_scroll, bg=FOND)
        self._bureau_window = self.bureau_scroll.create_window(
            (0, 0), window=self.bureau_colonnes, anchor="nw",
        )
        self.bureau_colonnes.bind("<Configure>", lambda _e: self._maj_bureau_scroll())
        self.bureau_scroll.bind("<Configure>", self._adapter_bureau_scroll)
        self.bureau_scroll.bind(
            "<MouseWheel>",
            lambda event: self.bureau_scroll.yview_scroll(int(-event.delta / 120), "units"),
        )
        self.bureau_colonnes.bind(
            "<MouseWheel>",
            lambda event: self.bureau_scroll.yview_scroll(int(-event.delta / 120), "units"),
        )
        self.bureau_gauche = tk.Frame(self.bureau_colonnes, bg=FOND)
        self.bureau_droite = tk.Frame(self.bureau_colonnes, bg=FOND)
        carte_formulaire = ui.GlassPanel(
            self.bureau_gauche, fill=CARTE, pad=12, radius=18, line=FILET, ombre=OMBRE,
        )
        carte_formulaire.pack(fill="x", pady=(12, 8))
        formulaire = carte_formulaire.content
        tk.Label(
            formulaire, text="Lampe du Bureau — lecture seule", bg=CARTE, fg=TEXTE,
            font=("Segoe UI Semibold", 11),
        ).pack(anchor="w", padx=14, pady=(12, 0))
        tk.Label(
            formulaire, text="Identifiant exact HA (ex. light.bureau)", bg=CARTE,
            fg=ATTENUE, font=("Segoe UI", 9),
        ).pack(anchor="w", padx=14, pady=(6, 0))
        self.bureau_entity_var = tk.StringVar()
        self._entree(formulaire, self.bureau_entity_var).pack(
            fill="x", padx=14, ipady=5, pady=(4, 8),
        )
        actions = tk.Frame(formulaire, bg=CARTE)
        actions.pack(fill="x", padx=14, pady=(0, 12))
        ui.GlassButton(
            actions, "Charger l’historique", self._charger_bureau,
            variant="nuit_accent", height=34,
        ).pack(side="left")
        ui.GlassButton(
            actions, "Actualiser", self._charger_bureau, variant="nuit", height=34,
        ).pack(side="left", padx=(8, 0))
        tk.Label(
            actions, text="24 h · aucune autre pièce", bg=CARTE, fg=ATTENUE,
            font=("Segoe UI", 8),
        ).pack(side="left", padx=10)

        carte_tableau = ui.GlassPanel(
            self.bureau_gauche, fill=CARTE, pad=12, radius=18, line=FILET, ombre=OMBRE,
        )
        carte_tableau.pack(fill="x", pady=(0, 8))
        tableau = carte_tableau.content
        self._pourcentage_bureau = None
        self.gauge_canvas = tk.Canvas(
            tableau, bg=CARTE, width=150, height=150, highlightthickness=0, bd=0,
        )
        self.gauge_canvas.pack(side="right", padx=18, pady=12)
        self.gauge_canvas.bind("<Configure>", lambda _e: self._dessiner_jauge())
        self.infos_bureau = tk.Frame(tableau, bg=CARTE)
        infos = self.infos_bureau
        infos.pack(side="left", fill="both", expand=True, padx=18, pady=14)
        tk.Label(
            infos, text="Bureau", bg=CARTE, fg=TEXTE,
            font=("Segoe UI Semibold", 24),
        ).pack(anchor="w")
        tk.Label(
            infos, text="Lampe · lecture seule", bg=CARTE, fg=ATTENUE,
            font=("Segoe UI", 10),
        ).pack(anchor="w", pady=(2, 8))
        self.bureau_etat_var = tk.StringVar(value="État : —")
        tk.Label(
            infos, textvariable=self.bureau_etat_var, bg=CARTE, fg=ACCENT,
            font=("Segoe UI Semibold", 20),
        ).pack(anchor="w")
        self.bureau_intensite_var = tk.StringVar(value="Intensité : —")
        tk.Label(
            infos, textvariable=self.bureau_intensite_var, bg=CARTE, fg=ATTENUE,
            font=("Segoe UI", 12),
        ).pack(anchor="w", pady=(4, 0))
        self._dessiner_jauge()

        carte_graphique = ui.GlassPanel(
            self.bureau_droite, fill=CARTE, pad=12, radius=18, line=FILET, ombre=OMBRE,
        )
        carte_graphique.pack(fill="both", expand=True, pady=(0, 12))
        graphique = carte_graphique.content
        tk.Label(
            graphique, text="Intensité du Bureau · 24 dernières heures",
            bg=CARTE, fg=TEXTE, font=("Segoe UI Semibold", 11),
        ).pack(anchor="w", padx=14, pady=(12, 0))
        self.graph_canvas = tk.Canvas(
            graphique, bg=CARTE, height=280, highlightthickness=0, bd=0,
        )
        self.graph_canvas.pack(fill="both", expand=True, padx=8, pady=8)
        self.graph_canvas.bind("<Configure>", lambda _e: self._dessiner_graphique())
        self._dessiner_graphique()

    def _construire_scenes(self):
        onglet = tk.Frame(self.onglets, bg=FOND)
        self.onglets.add(onglet, text="Scènes")
        description = tk.Label(
            onglet, text="Sélectionne une scène, puis active-la une seule fois.",
            bg=FOND, fg=ATTENUE, font=("Segoe UI", 9),
        )
        description.pack(anchor="w", padx=8, pady=(8, 0))
        self.liste_scenes = self._liste(onglet)
        self.liste_scenes.bind("<Double-Button-1>", lambda _e: self._activer_scene())
        boutons = self._boutons(onglet)
        ui.GlassButton(
            boutons, "Activer la scène", self._activer_scene,
            variant="nuit_accent", height=34,
        ).pack(side="left")
        ui.GlassButton(
            boutons, "Actualiser", self.actualiser, variant="nuit", height=34,
        ).pack(side="left", padx=(8, 0))

    def _construire_scripts(self):
        onglet = tk.Frame(self.onglets, bg=FOND)
        self.onglets.add(onglet, text="Scripts")
        variables = tk.Frame(onglet, bg=FOND)
        variables.pack(fill="x", padx=8, pady=(8, 0))
        tk.Label(
            variables, text="Variables JSON", bg=FOND, fg=ATTENUE,
            font=("Segoe UI", 9),
        ).pack(side="left")
        self.variables_var = tk.StringVar(value="{}")
        self._entree(variables, self.variables_var).pack(
            side="left", fill="x", expand=True, padx=8, ipady=4,
        )
        self.liste_scripts = self._liste(onglet)
        self.liste_scripts.bind("<Double-Button-1>", lambda _e: self._executer_script())
        boutons = self._boutons(onglet)
        ui.GlassButton(
            boutons, "Exécuter le script", self._executer_script,
            variant="nuit_accent", height=34,
        ).pack(side="left")
        ui.GlassButton(
            boutons, "Actualiser", self.actualiser, variant="nuit", height=34,
        ).pack(side="left", padx=(8, 0))

    def _charger_formulaire(self):
        try:
            config = config_formulaire(self._config_chemin)
        except ValueError as exc:
            self._statut(erreurs.court(exc), erreur=True)
            return
        self.url_var.set(config.get("url", ""))
        self.timeout_var.set(str(config.get("timeout", 10)))
        # Le jeton existant n'est jamais recopié dans le champ ou les logs.
        self.token_var.set("")
        self.onglets.select(0 if not config.get("url") else 1)

    def _demarrage(self):
        if self.ferme:
            return
        try:
            config = config_formulaire(self._config_chemin)
        except ValueError as exc:
            self._statut(erreurs.court(exc), erreur=True)
            return
        if not config.get("url"):
            self._statut("Renseigne la connexion pour commencer.", erreur=True)
            return
        self.actualiser()

    def _statut(self, texte, erreur=False):
        self.statut_var.set(texte)
        self.label_statut.config(fg=DANGER if erreur else ATTENUE)

    def _obtenir_client(self):
        if self._client is None:
            self._client = client_depuis_config(self._config_chemin)
        return self._client

    def _charger_bureau(self):
        if self.ferme:
            return
        entity_id = self.bureau_entity_var.get().strip()
        if not entity_id:
            self._statut("Renseigne l’identifiant exact de la lampe Bureau.", erreur=True)
            return
        if self._occupation:
            self._statut("Opération Home Assistant en cours…", erreur=True)
            return
        self._occupation = True
        self._statut("Lecture de l’historique Bureau…")

        def travail():
            try:
                client = self._obtenir_client()
                courant = client.etat(entity_id)
                historique = client.historique(entity_id, 24)
                self._events.put(("bureau", (entity_id, courant, historique)))
            except HomeAssistantError as exc:
                self._events.put(("erreur", erreurs.court(exc)))
            except (OSError, ValueError):
                self._events.put((
                    "erreur", "Identifiant Bureau ou configuration Home Assistant invalide.",
                ))
            except Exception:
                self._events.put(("erreur", "Historique Bureau indisponible."))

        threading.Thread(target=travail, daemon=True).start()

    def _maj_bureau(self, entity_id, courant, historique):
        if entity_id != self.bureau_entity_var.get().strip():
            return
        self._points_bureau = points_intensite(historique)
        etat = courant.get("state", "—") if isinstance(courant, dict) else "—"
        self.bureau_etat_var.set("État : {}".format(etat))
        intensite = intensite_etat(courant)
        texte = "—" if intensite is None else "{} %".format(round(intensite * 100 / 255))
        self.bureau_intensite_var.set("Intensité : {}".format(texte))
        self._pourcentage_bureau = (
            None if intensite is None else max(0, min(100, intensite * 100 / 255))
        )
        if hasattr(self, "apercu_vars"):
            self.apercu_vars["bureau"].set(
                etat if texte == "—" else "{} · {} %".format(etat, round(intensite * 100 / 255)),
            )
        self._dessiner_jauge()
        self._dessiner_graphique()

    def _dessiner_jauge(self):
        if not hasattr(self, "gauge_canvas"):
            return
        canvas = self.gauge_canvas
        canvas.delete("all")
        largeur, hauteur = canvas.winfo_width(), canvas.winfo_height()
        if largeur < 40 or hauteur < 40:
            return
        cx, cy = largeur / 2, hauteur / 2
        rayon = min(largeur, hauteur) * 0.36
        bounds = (cx - rayon, cy - rayon, cx + rayon, cy + rayon)
        canvas.create_arc(
            *bounds, start=-90, extent=360, style="arc", outline=FILET, width=10,
        )
        pourcentage = self._pourcentage_bureau
        if pourcentage is not None:
            pourcentage = max(0, min(100, pourcentage))
            couleur = VERT if pourcentage >= 60 else ACCENT
            canvas.create_arc(
                *bounds, start=-90, extent=360 * pourcentage / 100,
                style="arc", outline=couleur, width=10,
            )
            texte = "{} %".format(round(pourcentage))
        else:
            texte = "—"
        canvas.create_text(
            cx, cy - 5, text=texte, fill=TEXTE,
            font=("Segoe UI Semibold", 22),
        )
        canvas.create_text(
            cx, cy + 22, text="intensité", fill=ATTENUE, font=("Segoe UI", 9),
        )

    def _dessiner_graphique(self):
        if not hasattr(self, "graph_canvas"):
            return
        canvas = self.graph_canvas
        canvas.delete("all")
        largeur, hauteur = canvas.winfo_width(), canvas.winfo_height()
        if largeur < 120 or hauteur < 100:
            return
        if not self._points_bureau:
            canvas.create_text(
                largeur / 2, hauteur / 2,
                text="Aucun historique d’intensité\ndisponible pour cette entité.",
                fill=ATTENUE, font=("Segoe UI", 10), justify="center",
            )
            return
        gauche, droite = 46, largeur - 18
        haut, bas = 18, hauteur - 32
        if droite <= gauche or bas <= haut:
            return
        points = self._points_bureau
        premier, dernier_reel = points[0][0], points[-1][0]
        dernier = dernier_reel if dernier_reel > premier else premier + 1
        for percentage in (0, 25, 50, 75, 100):
            y = bas - (percentage / 100) * (bas - haut)
            canvas.create_line(gauche, y, droite, y, fill=FILET)
            canvas.create_text(
                gauche - 8, y, text="{} %".format(percentage), anchor="e",
                fill=ATTENUE, font=("Segoe UI", 8),
            )
        coordonnees = []
        for instant, valeur in points:
            x = gauche + (instant - premier) / (dernier - premier) * (droite - gauche)
            y = bas - (valeur / 255) * (bas - haut)
            coordonnees.append((x, y))
        if len(coordonnees) > 1:
            aplat = [coordonnee for point in coordonnees for coordonnee in point]
            polygone = aplat + [coordonnees[-1][0], bas, coordonnees[0][0], bas]
            canvas.create_polygon(polygone, fill=CHAMP, outline="")
            canvas.create_line(*aplat, fill=ACCENT, width=3)
        echantillon = coordonnees if len(coordonnees) <= 12 else coordonnees[::max(1, len(coordonnees) // 12)]
        for x, y in echantillon:
            canvas.create_oval(x - 3, y - 3, x + 3, y + 3, fill=ACCENT, outline="")
        canvas.create_text(
            gauche, bas + 16, text=datetime.fromtimestamp(premier).strftime("%H:%M"),
            anchor="w", fill=ATTENUE, font=("Segoe UI", 8),
        )
        canvas.create_text(
            droite, bas + 16, text=datetime.fromtimestamp(dernier_reel).strftime("%H:%M"),
            anchor="e", fill=ATTENUE, font=("Segoe UI", 8),
        )

    def _importer_ziskbit(self):
        if self.ferme:
            return
        if self._occupation:
            self._statut("Opération Home Assistant en cours…", erreur=True)
            return
        self._occupation = True
        self._statut("Import local de tes configurations…")

        def travail():
            try:
                resultat = importer_par_defaut(avec_ha=True)
                self._events.put(("import_ok", resultat))
            except Exception:
                self._events.put((
                    "erreur", "Import Ziskbit impossible. Vérifie les configurations locales.",
                ))

        threading.Thread(target=travail, daemon=True).start()

    def _enregistrer_et_test(self):
        if self._occupation:
            self._statut("Opération Home Assistant en cours…", erreur=True)
            return
        try:
            enregistrer_config(
                self.url_var.get(), self.token_var.get(), self.timeout_var.get(),
                self._config_chemin,
            )
        except (OSError, ValueError) as exc:
            self._statut(erreurs.court(exc), erreur=True)
            return
        except Exception:
            self._statut("Configuration Home Assistant impossible à enregistrer.", erreur=True)
            return
        self._client = None
        self.token_var.set("")
        self._statut("Configuration enregistrée. Test de connexion…")
        self.actualiser()

    def actualiser(self):
        if self.ferme:
            return
        if self._occupation:
            self._statut("Opération Home Assistant en cours…", erreur=True)
            return
        self._occupation = True
        self._statut("Lecture Home Assistant…")

        def travail():
            try:
                client = self._obtenir_client()
                client.disponible()
                self._events.put(("etats", client.etats()))
            except HomeAssistantError as exc:
                self._events.put(("erreur", erreurs.court(exc)))
            except (OSError, ValueError):
                self._events.put((
                    "erreur", "Renseigne ou corrige la configuration Home Assistant.",
                ))
            except Exception:
                self._events.put(("erreur", "Erreur Home Assistant inattendue."))

        threading.Thread(target=travail, daemon=True).start()

    def _dessiner_repartition(self):
        """Dessine les domaines réellement présents, sans attribut sensible."""
        if not hasattr(self, "repartition_canvas"):
            return
        canvas = self.repartition_canvas
        canvas.delete("all")
        largeur = canvas.winfo_width()
        hauteur = canvas.winfo_height()
        if largeur < 160 or hauteur < 60:
            return
        donnees = repartition_etats(self._etats)
        if not donnees:
            canvas.create_text(
                largeur / 2, hauteur / 2, text="Aucune entité lue pour le moment.",
                fill=ATTENUE, font=("Segoe UI", 10),
            )
            return
        donnees = donnees[:5]
        maximum = max(comptage for _domaine, comptage in donnees)
        hauteur_ligne = min(28, (hauteur - 16) / len(donnees))
        couleurs = (ACCENT, VERT, "#f0798f", "#f0c674", "#76c7f0")
        for index, (domaine, comptage) in enumerate(donnees):
            y = 10 + index * hauteur_ligne + hauteur_ligne / 2
            canvas.create_text(
                10, y, anchor="w", text=domaine[:14], fill=TEXTE,
                font=("Segoe UI", 9),
            )
            debut = 105
            fin = max(debut + 20, largeur - 38)
            ui.arrondi(
                canvas, debut, y - 6, fin, y + 6, 6, fill=CHAMP, outline="",
            )
            longueur = max(5, int((fin - debut) * comptage / maximum))
            ui.arrondi(
                canvas, debut, y - 6, debut + longueur, y + 6, 6,
                fill=couleurs[index % len(couleurs)], outline="",
            )
            canvas.create_text(
                largeur - 8, y, anchor="e", text=str(comptage), fill=TEXTE,
                font=("Segoe UI Semibold", 9),
            )

    def _remplir_etats(self):
        self.liste_etats.delete(0, "end")
        for etat in filtrer_etats(self._etats, recherche=self.filtre_var.get()):
            self.liste_etats.insert("end", resume_etat(etat))
        self._remplir_liste(self.liste_scenes, "scene")
        nombre_etats = len(filtrer_etats(self._etats))
        nombre_scenes = len(filtrer_etats(self._etats, "scene"))
        self.resume_var.set(
            "{} entités · {} scènes".format(nombre_etats, nombre_scenes)
        )
        if hasattr(self, "apercu_vars"):
            self.apercu_vars["connexion"].set("Connecté")
            self.apercu_vars["entites"].set(str(nombre_etats))
            self.apercu_vars["scenes"].set(str(nombre_scenes))
        self._dessiner_repartition()

    def _remplir_liste(self, liste, domaine):
        liste.delete(0, "end")
        for etat in filtrer_etats(self._etats, domaine):
            liste.insert("end", etat.get("entity_id", ""))

    def _traiter_events(self):
        if self.ferme:
            return
        try:
            while True:
                type_evenement, payload = self._events.get_nowait()
                self._occupation = False
                if type_evenement == "etats":
                    self._etats = payload
                    self._remplir_etats()
                    self._statut("{} entités lues.".format(len(payload)))
                elif type_evenement == "bureau":
                    entity_id, courant, historique = payload
                    self._maj_bureau(entity_id, courant, historique)
                    self._statut("Historique Bureau chargé.")
                elif type_evenement == "import_ok":
                    comptages = payload["rapport"]["comptages"]
                    message = "Import local préparé : {} lampes.".format(comptages["appareils"])
                    if payload["rapport"]["connexion_ha"] == "non_configuree":
                        message += " Connexion HA non configurée."
                    else:
                        message += " {} correspondances HA.".format(comptages["correspondances_ha"])
                    self._statut(message)
                elif type_evenement == "action_ok":
                    self._statut(payload)
                    self.root.after(600, self.actualiser)
                else:
                    self._statut(payload, erreur=True)
        except queue.Empty:
            pass
        self.root.after(100, self._traiter_events)

    def _selection(self, liste):
        selection = liste.curselection()
        if not selection:
            self._statut("Choisis d’abord une entrée dans la liste.", erreur=True)
            return None
        return liste.get(selection[0])

    def _activer_scene(self):
        entity_id = self._selection(self.liste_scenes)
        if entity_id:
            self._lancer_action("scene", entity_id)

    def _executer_script(self):
        entity_id = self._selection(self.liste_scripts)
        if not entity_id:
            return
        try:
            variables = parse_variables_texte(self.variables_var.get())
        except ValueError as exc:
            self._statut(str(exc), erreur=True)
            return
        self._lancer_action("script", entity_id, variables)

    def _lancer_action(self, type_action, entity_id, variables=None):
        if self._occupation:
            self._statut("Opération Home Assistant en cours…", erreur=True)
            return
        self._occupation = True
        self._statut("Commande Home Assistant…")

        def travail():
            try:
                client = self._obtenir_client()
                if type_action == "scene":
                    client.declencher_scene(entity_id)
                    message = "Scène {} demandée.".format(entity_id)
                else:
                    client.executer_script(entity_id, variables=variables or {})
                    message = "Script {} demandé.".format(entity_id)
                self._events.put(("action_ok", message))
            except HomeAssistantError as exc:
                self._events.put(("erreur", erreurs.court(exc)))
            except (OSError, ValueError):
                self._events.put((
                    "erreur", "Configuration ou variables Home Assistant invalides.",
                ))
            except Exception:
                self._events.put(("erreur", "Erreur Home Assistant inattendue."))

        threading.Thread(target=travail, daemon=True).start()

    def fermer(self):
        self.ferme = True
        self.root.destroy()


def main():
    root = tk.Tk()
    VoletHomeAssistant(root)
    root.mainloop()


if __name__ == "__main__":
    main()
