# -*- coding: utf-8 -*-
"""Paramètres de Ziskbit — fenêtre unifiée (ex-« Configuration »).

Toutes les préférences et tous les réglages transverses du système,
classés en 7 catégories (barre latérale) :

  Général                météo du skin, bulles de notification, pastilles
                         d'action à l'écran (surcouche)
  Appareils              écran du boîtier (zones LCD), éclairage
  Caméra & surveillance  surveillance caméra IP, identifiants RTSP
                         (chiffrés DPAPI), dossier des captures
  Réseau                 réveil serveur (Wake-on-LAN)
  Média                  vidéos Discord
  Sécurité               audit complet du système + actions correctives
                         (moteur : securite.py)
  Système & aide         journal du lanceur, tutoriels, redémarrage

Chaque section lit et écrit directement les fichiers de configuration
dans %LOCALAPPDATA%\\Ziskbit, partagés avec les services et le skin.
Les catégories sont construites à la demande (premier affichage) et
gardées en mémoire ensuite ; l'audit Sécurité tourne dans un thread de
fond pour ne jamais bloquer l'interface.
"""

import json

import erreurs
import geometrie_volets
import interface
import migration_appdata
import os
import re
import socket
import subprocess
import sys
import threading
import time
import tkinter as tk
import urllib.request
import webbrowser

import ui_commun
from ui_commun import RoundedPanel, PillButton, _iconer
from pathlib import Path
from tkinter import ttk, messagebox

try:
    import securite
except Exception:                                     # pragma: no cover
    securite = None

DOSSIER_CONFIG = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Ziskbit"
DOSSIER_BIBLIOTHEQUE_SONS = Path(r"C:\Ziskbit\lanceur\Pastilles")
FICHIER_METEO = DOSSIER_CONFIG / "meteo.json"
FICHIER_STOCKAGE = DOSSIER_CONFIG / "stockage.json"
FICHIER_NOTIFS = DOSSIER_CONFIG / "notifications.json"
FICHIER_CAMERA = DOSSIER_CONFIG / "camera-surveillance.json"
FICHIER_BOITIER = DOSSIER_CONFIG / "lcd-soeyi.json"
FICHIER_LAMPE = DOSSIER_CONFIG / "lampe.json"
FICHIER_VIDEOS = DOSSIER_CONFIG / "videosdiscord.json"
# Configs stockées à côté des scripts (partagées avec les services) :
FICHIER_PHOTOS = Path(__file__).with_name("photos.json")
FICHIER_AMBILIGHT = Path(__file__).with_name("ambilight.json")
DOSSIER_RACINE = Path(__file__).resolve().parents[1]
CHEMIN_JOURNAL = Path(os.environ.get("TEMP", "")) / "ziskbit-launcher.log"
CHEMIN_TUTORIELS = DOSSIER_RACINE / "docs" / "TUTORIELS.md"

try:
    import notifications as _module_notifs
    services_notifs = _module_notifs.services_disponibles
except Exception:
    def services_notifs():
        return {
            "lanceur": "Lanceur — disquette insérée ou enregistrée",
            "stockage": "Gestion réseau — disque presque plein",
            "telephone": "Téléphone — reconnexion du disque T:",
            "photos": "Import des photos",
            "videosdiscord": "Vidéos Discord — compression terminée",
            "midi": "Contrôleurs MIDI — action lancée",
            "c411": "Surveillance C411",
            "nfc": "Serveur NFC",
        }

BG = "#eff1f7"
PANEL = "#ffffff"
TEXT = "#202943"
MUTED = "#78829a"
ACCENT = "#5868f5"
DANGER = "#d65e7c"
LINE = "#e1e5ef"

# Couleurs d'état de l'audit (alignées sur le kit graphique).
ETAT_COULEUR = {
    "ok": ui_commun.VERT,
    "attention": "#a07637",
    "danger": ui_commun.DANGER,
    "inconnu": MUTED,
}
ETAT_LIBELLE = {
    "ok": "OK", "attention": "Vigilance", "danger": "Danger", "inconnu": "?",
}

# Les 7 catégories de la barre latérale : (clé, glyphe, titre, description).
CATEGORIES = (
    ("general", "⌂", "Général",
     "Réglages transverses du quotidien : la météo affichée à côté de la "
     "date et les bulles de notification de chaque service."),
    ("pastilles", "💬", "Pastilles",
     "Les pastilles d'action à l'écran : apparence globale (thème, taille, "
     "durée) et personnalisation action par action (icône, couleur, GIF, "
     "position)."),
    ("appareils", "▤", "Appareils",
     "Les écrans et périphériques du boîtier : contenu de l'écran LCD et "
     "éclairage (préréglages de blancs, luminosité au démarrage)."),
    ("camera", "◉", "Caméra & surveillance",
     "Surveillance de la caméra IP du portail, identifiants chiffrés et "
     "clips enregistrés."),
    ("reseau", "≋", "Réseau",
     "Le réveil du PC serveur depuis le réseau local."),
    ("media", "▶", "Média",
     "Les outils vidéos et médias."),
    ("securite", "✓", "Sécurité",
     "Audit du système : secrets, services, réseau et sécurité Windows, "
     "avec les corrections possibles d'un clic."),
    ("systeme", "⚙", "Système & aide",
     "Le journal du lanceur, les tutoriels et le redémarrage du lanceur."),
)


def lire_json(chemin: Path) -> dict:
    try:
        return json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def ecrire_json(chemin: Path, data: dict) -> bool:
    try:
        chemin.parent.mkdir(parents=True, exist_ok=True)
        chemin.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return True
    except OSError:
        return False


def _actions_pastilles():
    """Catalogue unique des actions qui émettent une pastille.

    Les clés sont celles utilisées par les services, y compris les espaces
    des noms de lampes. Une même commande MIDI présente dans plusieurs
    banques ne doit produire qu'une ligne : elle partage la même
    personnalisation dans ``surcouche.json``.
    """
    actions = []
    deck = DOSSIER_CONFIG / "midi-deck.json"
    try:
        data = json.loads(deck.read_text(encoding="utf-8"))
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}
    appareils = data.get("appareils") or {}
    if not isinstance(appareils, dict):
        appareils = {}
    for app_id, app in appareils.items():
        if not isinstance(app, dict):
            continue
        banques = app.get("banques") or {}
        if not isinstance(banques, dict):
            continue
        for _banque, controls in banques.items():
            if not isinstance(controls, dict):
                continue
            for cid, entry in controls.items():
                if not isinstance(entry, dict) or not entry.get("mapped"):
                    continue
                actions.append({
                    "cle": "%s/%s" % (app_id, cid),
                    "titre": str(entry.get("titre") or cid),
                    "type": str(entry.get("type") or ""),
                    "picto": str(entry.get("picto") or ""),
                })
    actions.append({
        "cle": "minuteur/fin",
        "titre": "Minuteur terminé",
        "type": "minuteur",
        "picto": "⏰",
    })
    # Événements système — température
    actions.extend([
        {
            "cle": "temperature/avertissement",
            "titre": "Température élevée (avertissement)",
            "type": "temperature",
            "picto": "🌡️",
        },
        {
            "cle": "temperature/critique",
            "titre": "Température critique",
            "type": "temperature",
            "picto": "🌡️",
        },
        {
            "cle": "temperature/normal",
            "titre": "Température revenue à la normale",
            "type": "temperature",
            "picto": "🌡️",
        },
    ])
    # Événements C411 — téléchargements
    actions.extend([
        {
            "cle": "c411/telechargement/debut",
            "titre": "C411 : téléchargement lancé",
            "type": "c411",
            "picto": "⬇️",
        },
        {
            "cle": "c411/telechargement/fin",
            "titre": "C411 : téléchargement terminé",
            "type": "c411",
            "picto": "⬇️",
        },
    ])
    # Événements système — lumières (on/off pour chaque lampe configurée)
    try:
        lampes_file = Path.home() / "tuya" / "lampe_lampes.json"
        lampes = json.loads(lampes_file.read_text(encoding="utf-8"))
        if not isinstance(lampes, list):
            lampes = []
        for lampe in lampes:
            if not isinstance(lampe, dict):
                continue
            nom = lampe.get("name") or ""
            if not isinstance(nom, str):
                nom = str(nom)
            if not nom.strip():
                continue
            actions.append({
                "cle": "lumiere/%s/on" % nom,
                "titre": "Lumière %s allumée" % nom,
                "type": "lumiere",
                "picto": "💡",
            })
            actions.append({
                "cle": "lumiere/%s/off" % nom,
                "titre": "Lumière %s éteinte" % nom,
                "type": "lumiere",
                "picto": "💡",
            })
    except Exception:
        # Une lampe illisible ne doit pas masquer les autres actions.
        pass
    # Les banques MIDI peuvent contenir deux fois le même identifiant.
    # On conserve la première entrée, sans modifier la clé partagée par le
    # service et les personnalisations déjà enregistrées.
    uniques = []
    cles_vues = set()
    for action in actions:
        cle = str(action.get("cle") or "")
        if not cle or cle in cles_vues:
            continue
        cles_vues.add(cle)
        uniques.append(action)
    return uniques


def _carte(parent, titre):
    """Carte blanche standard avec son petit titre de section."""
    carte = RoundedPanel(parent, pad=16)
    carte.pack(fill="x", padx=18, pady=8)
    tk.Label(carte.content, text=titre, bg=PANEL, fg=MUTED,
             font=("Segoe UI Semibold", 9)).pack(anchor="w")
    return carte


def _pack_info_sur(widget):
    try:
        return widget.pack_info()
    except tk.TclError:
        return {}


def _widget_rangee_adoptable(widget):
    """Widgets simples que l'on peut replacer dans une rangée repliable."""
    if isinstance(widget, (tk.Frame, RoundedPanel, ttk.Scrollbar,
                           ttk.Treeview, tk.Text)):
        return False
    if isinstance(widget, tk.Canvas) and not isinstance(widget, PillButton):
        return widget.winfo_reqwidth() <= 100
    return isinstance(widget, (tk.Label, tk.Entry, ttk.Entry, ttk.Combobox,
                               ttk.Scale, tk.Checkbutton, tk.Button,
                               PillButton, tk.Canvas))


def _adopter_rangee_responsive(cadre, espace=8, dessous=4):
    """Transforme une rangée packée existante en grille qui se replie.

    La conversion est différée jusqu'à ce que le cadre ait une largeur
    exploitable. En cas d'erreur, les widgets reviennent à leur pack d'origine
    au lieu de rester invisibles.
    """
    enfants = list(cadre.winfo_children())
    if len(enfants) < 2:
        return
    infos = [(e, _pack_info_sur(e)) for e in enfants]
    if any(not info for _e, info in infos):
        return
    if not all(_widget_rangee_adoptable(e) for e in enfants):
        return

    options_pack = []
    for e, info in infos:
        options = {cle: info[cle] for cle in
                   ("side", "anchor", "fill", "expand", "ipadx", "ipady",
                    "padx", "pady") if cle in info}
        if info.get("in") is not None:
            options["in_"] = info["in"]
        for cle in ("before", "after"):
            if info.get(cle) is not None:
                options[cle] = info[cle]
        options_pack.append((e, options))

    # Une rangée packée avec anchor="w" rétrécirait à 1 px une fois ses
    # enfants retirés. fill="x" lui donne une largeur stable pendant le grid.
    try:
        if cadre.pack_info():
            cadre.pack_configure(fill="x")
    except tk.TclError:
        pass
    etat = {"largeur": 0, "occupe": False, "convertis": False}

    def restaurer_pack():
        # Retirer d'abord tous les grid pour ne jamais mélanger les deux
        # gestionnaires sur le même master.
        for e, _options in options_pack:
            try:
                gestionnaire = e.winfo_manager()
                if gestionnaire == "grid":
                    e.grid_forget()
                elif gestionnaire == "pack":
                    e.pack_forget()
            except Exception:
                pass
        for e, options in options_pack:
            try:
                e.pack(**options)
            except Exception:
                pass
        etat["convertis"] = False
        etat["largeur"] = 0

    def relayout(_e=None):
        if etat["occupe"]:
            return
        try:
            largeur = cadre.winfo_width()
        except tk.TclError:
            return
        if largeur < 40:
            # Tant qu’aucune conversion n’a eu lieu, les enfants restent
            # packés et visibles. Si le cadre s'effondre après conversion,
            # on restaure immédiatement leur affichage.
            if etat["convertis"]:
                restaurer_pack()
            return
        if etat["convertis"] and largeur == etat["largeur"]:
            return
        etat["occupe"] = True
        try:
            if not etat["convertis"]:
                for e, _info in infos:
                    e.pack_forget()
                etat["convertis"] = True
            positions = []
            ligne = colonne = 0
            curseur = 0
            for e, _info in infos:
                long_texte = False
                if isinstance(e, tk.Label):
                    texte = str(e.cget("text") or "")
                    long_texte = len(texte) > 42 or bool(e.cget("wraplength"))
                    if long_texte:
                        e.config(wraplength=max(120, largeur - 24),
                                 justify="left")
                extensible = isinstance(
                    e, (tk.Entry, ttk.Entry, ttk.Combobox, ttk.Scale)
                ) or (isinstance(e, tk.Label) and long_texte)
                demandé = max(1, min(e.winfo_reqwidth(), largeur)) + espace
                if curseur and curseur + demandé - espace > largeur:
                    ligne += 1
                    colonne = 0
                    curseur = 0
                positions.append((e, ligne, colonne, extensible))
                curseur += demandé
                colonne += 1
            # Les colonnes sont partagées entre les lignes : leur somme de
            # largeurs maximales doit aussi tenir dans le cadre.
            largeurs_colonnes = {}
            for e, _lig, col, _extensible in positions:
                largeurs_colonnes[col] = max(
                    largeurs_colonnes.get(col, 0), e.winfo_reqwidth() + espace)
            if sum(largeurs_colonnes.values()) > largeur:
                # Repli sûr : un enfant par ligne, sans colonnes partagées.
                positions = [
                    (e, index, 0, extensible)
                    for index, (e, _lig, _col, extensible) in enumerate(positions)
                ]
                largeurs_colonnes = {
                    0: max(e.winfo_reqwidth() + espace
                           for e, _lig, _col, _ext in positions)
                }
            if sum(largeurs_colonnes.values()) > largeur:
                # Dernier filet de sécurité : rester visible plutôt que vide.
                restaurer_pack()
                return
            for col in range(len(enfants)):
                cadre.grid_columnconfigure(col, weight=0)
            colonnes_extensibles = {
                col for _e, _lig, col, extensible in positions if extensible
            }
            for col in colonnes_extensibles:
                cadre.grid_columnconfigure(col, weight=1)
            for e, lig, col, extensible in positions:
                e.grid(row=lig, column=col,
                       sticky="ew" if extensible else "w",
                       padx=(0, espace), pady=(0, dessous))
            etat["largeur"] = largeur
        except Exception:
            restaurer_pack()
        finally:
            etat["occupe"] = False

    cadre.bind("<Configure>", relayout, add="+")
    cadre.after_idle(relayout)
    return relayout


def _adopter_rangees_responsives(racine):
    """Audite récursivement les rangées simples d'un volet déjà construit."""
    def visite(widget):
        enfants = list(widget.winfo_children())
        if (not isinstance(widget, (tk.Canvas, RoundedPanel))
                and len(enfants) >= 2
                and all(_widget_rangee_adoptable(e) and _pack_info_sur(e)
                        for e in enfants)):
            _adopter_rangee_responsive(widget)
        for enfant in enfants:
            visite(enfant)
    visite(racine)


def _adapter_textes_responsives(racine):
    """Active le wraplength fluide sur les labels longs d'un volet."""
    def visite(widget):
        if isinstance(widget, tk.Label) and not getattr(
                widget, "_ziskbit_fluide", False):
            try:
                texte = str(widget.cget("text") or "")
                if len(texte) > 42 or widget.cget("wraplength"):
                    interface.texte_fluide(widget, marge=24)
                    widget._ziskbit_fluide = True
            except Exception:
                pass
        for enfant in widget.winfo_children():
            visite(enfant)
    visite(racine)


def _adapter_grilles_champs(racine):
    """Rend responsive les grilles label + champ de largeur fixe.

    Les formulaires déjà en grid ne sont pas convertis : on borne seulement
    les champs trop larges et on leur donne de la place à l'élargissement.
    """
    def visite(widget):
        enfants = [c for c in widget.winfo_children()
                   if c.winfo_manager() == "grid"]
        champs = []
        for enfant in enfants:
            if not isinstance(enfant, (tk.Entry, ttk.Entry, ttk.Combobox)):
                continue
            try:
                if int(enfant.cget("width")) >= 20:
                    champs.append(enfant)
            except (tk.TclError, TypeError, ValueError):
                pass
        colonnes = {c.grid_info().get("column", 0) for c in enfants}
        if champs and len(colonnes) >= 2 and not getattr(
                widget, "_ziskbit_grille_champs_adaptee", False):
            largeurs_initiales = {}
            for champ in champs:
                try:
                    largeurs_initiales[champ] = int(champ.cget("width"))
                except (tk.TclError, TypeError, ValueError):
                    largeurs_initiales[champ] = 20
            etat = {"largeur": 0, "occupe": False}

            def relayout(_e=None):
                if etat["occupe"]:
                    return
                largeur = widget.winfo_width()
                if largeur < 80 or largeur == etat["largeur"]:
                    return
                etat["largeur"] = largeur
                etat["occupe"] = True
                try:
                    lignes_champs = {
                        c.grid_info().get("row", 0) for c in champs
                    }
                    for enfant in enfants:
                        info = enfant.grid_info()
                        if isinstance(enfant, tk.Label) \
                                and info.get("row", 0) in lignes_champs:
                            enfant.config(
                                wraplength=max(120, int(largeur * 0.45)))
                            enfant.grid_configure(sticky="ew")
                        elif enfant in champs:
                            # Environ 7 px par caractère pour Segoe UI 9/10.
                            cible = max(60, int(largeur * 0.50))
                            largeur_caracteres = max(
                                4, min(largeurs_initiales[enfant],
                                       cible // 7))
                            enfant.config(width=largeur_caracteres)
                            enfant.grid_configure(sticky="ew")
                    for col in colonnes:
                        widget.grid_columnconfigure(col, weight=1)
                finally:
                    etat["occupe"] = False

            widget.bind("<Configure>", relayout, add="+")
            widget.after_idle(relayout)
            widget._ziskbit_grille_champs_adaptee = True
        for enfant in widget.winfo_children():
            visite(enfant)
    visite(racine)


class Parametres:
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title("Ziskbit · Paramètres")
        _iconer(root, "ziskbit-config.ico", "Ziskbit.Configuration")
        root.configure(bg=BG)
        root.geometry("940x700")
        root.minsize(560, 480)

        self._style()
        self._construire()

    def _style(self):
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("Champ.TEntry", fieldbackground="#ffffff", background="#ffffff",
                        foreground=TEXT, bordercolor=LINE, lightcolor=LINE, darkcolor=LINE,
                        padding=6)

    # ------------------------------------------------------------------
    #  Squelette : barre latérale + pages
    # ------------------------------------------------------------------

    def _construire(self):
        barre = tk.Frame(self.root, bg=PANEL, width=200)
        barre.pack(side="left", fill="y")
        barre.pack_propagate(False)

        def adapter_barre(_e=None):
            try:
                barre.configure(
                    width=160 if self.root.winfo_width() < 700 else 200)
            except tk.TclError:
                pass

        self.root.bind("<Configure>", adapter_barre, add="+")
        barre.after_idle(adapter_barre)
        tk.Frame(barre, bg=LINE, width=1).pack(side="right", fill="y")

        tk.Label(barre, text="Paramètres", bg=PANEL, fg=TEXT,
                 font=("Segoe UI Semibold", 15)).pack(anchor="w", padx=18,
                                                      pady=(20, 4))
        tk.Label(barre, text="Ziskbit", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).pack(anchor="w", padx=18, pady=(0, 14))

        self.entrees_categorie = {}
        self.pages = {}
        self.categorie_active = None
        for cle, glyphe, titre, _description in CATEGORIES:
            entree = tk.Label(
                barre, text="  %s  %s" % (glyphe, titre), bg=PANEL, fg=TEXT,
                font=("Segoe UI", 10), anchor="w", padx=10, pady=9)
            entree.pack(fill="x", padx=8, pady=1)
            entree.bind("<Button-1>", lambda _e, c=cle: self.afficher_categorie(c))
            entree.bind("<Enter>", lambda e, w=entree: self._survol_entree(w, True))
            entree.bind("<Leave>", lambda e, w=entree: self._survol_entree(w, False))
            self.entrees_categorie[cle] = entree

        conteneur = tk.Frame(self.root, bg=BG)
        conteneur.pack(side="right", fill="both", expand=True)
        self.conteneur = conteneur
        self.afficher_categorie("general")

    def _survol_entree(self, widget, survol):
        if self.categorie_active and \
                self.entrees_categorie[self.categorie_active] is widget:
            return                       # la catégorie active garde son style
        widget.configure(bg="#f1f3fb" if survol else PANEL)

    def afficher_categorie(self, cle):
        self.categorie_active = cle
        for autre, entree in self.entrees_categorie.items():
            if autre == cle:
                entree.configure(bg="#e8ecfd", fg=ACCENT,
                                 font=("Segoe UI Semibold", 10))
            else:
                entree.configure(bg=PANEL, fg=TEXT, font=("Segoe UI", 10))
        if cle not in self.pages:
            constructeur = getattr(self, "_page_" + cle)
            self.pages[cle] = constructeur()
        page = self.pages[cle]
        _adapter_textes_responsives(page)
        _adopter_rangees_responsives(page)
        _adapter_grilles_champs(page)
        if getattr(self, "_page_visible", None) is not None \
                and self._page_visible is not page:
            self._page_visible.pack_forget()
        page.pack(fill="both", expand=True)
        self._page_visible = page
        page.tkraise()

    def _nouvelle_page(self):
        """Hôte + corps défilant d'une catégorie. On retourne l'HÔTE
        (l'unique enfant de conteneur) : ainsi, basculer de catégorie
        retire bien canvas et barre de défilement avec lui."""
        hote = tk.Frame(self.conteneur, bg=BG)
        corps = interface.volet_defilant(hote)
        return hote, corps

    def _entete_categorie(self, parent):
        cle = self.categorie_active
        _c, _g, titre, description = next(
            c for c in CATEGORIES if c[0] == cle)
        entete = RoundedPanel(parent, pad=16)
        entete.pack(fill="x", padx=18, pady=(18, 8))
        tk.Label(entete.content, text=titre, bg=PANEL, fg=TEXT,
                 font=("Segoe UI Semibold", 17)).pack(anchor="w")
        tk.Label(entete.content, text=description, bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9), wraplength=640,
                 justify="left").pack(anchor="w", pady=(2, 0))

    # ------------------------------------------------------------------
    #  Page Général : météo + notifications
    # ------------------------------------------------------------------

    def _page_general(self):
        hote, page = self._nouvelle_page()
        self._entete_categorie(page)
        self._carte_meteo(page)
        self._carte_notifications(page)
        self._carte_demarrage(page)
        return hote

    def _page_pastilles(self):
        """Page dédiée aux pastilles : réglages globaux + gestion par action."""
        hote, page = self._nouvelle_page()
        self._entete_categorie(page)
        self._carte_pastilles(page)
        self._carte_evenements_systeme(page)
        return hote

    # Raccourcis du dossier Démarrage gérés par la carte ci-dessous :
    # (fichier .lnk, libellé). Le lanceur et le panneau y sont installés
    # par défaut ; la gestion réseau démarre la surveillance des disques.
    RACCOURCIS_DEMARRAGE = (
        ("Ziskbit.lnk", "Lanceur (zone de notification, disquettes)"),
        ("Ziskbit - Panneau du bureau.lnk", "Panneau du bureau (widget)"),
        ("Ziskbit - Gestion reseau.lnk", "Gestion réseau (disques surveillés)"),
    )

    def _carte_pastilles(self, parent):
        """Réglages globaux des pastilles d'action (surcouche.json).

        Sections claires : activation, apparence (thème, taille, durée),
        et accès à la gestion action par action.
        """
        carte = _carte(parent, "APPARENCE DES PASTILLES")
        tk.Label(carte.content, text="Les pastilles apparaissent en bas de l’écran "
                                     "quand une action se déclenche (MIDI, boutons, événements).",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 9), wraplength=620,
                 justify="left").pack(anchor="w", pady=(4, 8))
        try:
            import surcouche
        except Exception:
            tk.Label(carte.content, text="Module surcouche indisponible (surcouche.py manquant).",
                     bg=PANEL, fg=DANGER, font=("Segoe UI", 9)).pack(anchor="w")
            return
        cfg = surcouche.config_lire()
        themes = list(surcouche.THEMES)

        # --- Activation ---
        self.case_pastilles_actif = tk.BooleanVar(value=bool(cfg.get("actif", True)))
        ttk.Checkbutton(carte.content, text="Afficher les pastilles d’action",
                        variable=self.case_pastilles_actif).pack(anchor="w", pady=1)

        # --- Thème avec aperçu visuel ---
        tk.Label(carte.content, text="Thème", bg=PANEL, fg=MUTED,
                 font=("Segoe UI Semibold", 9)).pack(anchor="w", pady=(10, 2))
        rangee_theme = tk.Frame(carte.content, bg=PANEL)
        rangee_theme.pack(anchor="w", fill="x")
        self.var_pastilles_theme = tk.StringVar(
            value=cfg.get("theme") if cfg.get("theme") in themes else "Nuit")
        combo_theme = ttk.Combobox(rangee_theme, textvariable=self.var_pastilles_theme,
                                   state="readonly", values=themes, width=14)
        combo_theme.pack(side="left")

        # Aperçu de la pastille avec le thème sélectionné
        apercu_cadre = tk.Frame(rangee_theme, bg=PANEL)
        apercu_cadre.pack(side="left", padx=(16, 0))
        self._apercu_pastille = tk.Label(
            apercu_cadre, text="  💬  Pastille  ",
            bg="#10141c", fg="#f2f5fb", font=("Segoe UI", 10, "bold"),
            relief="groove", bd=1, padx=12, pady=6)
        self._apercu_pastille.pack()

        def maj_apercu(_e=None):
            coul = surcouche.THEMES.get(self.var_pastilles_theme.get(), {})
            self._apercu_pastille.config(
                bg=coul.get("fond", "#10141c"),
                fg=coul.get("texte", "#f2f5fb"))

        combo_theme.bind("<<ComboboxSelected>>", maj_apercu)
        maj_apercu()

        # --- Taille et durée ---
        tk.Label(carte.content, text="Réglages", bg=PANEL, fg=MUTED,
                 font=("Segoe UI Semibold", 9)).pack(anchor="w", pady=(10, 2))

        def rangee_curseur(texte, de, a, valeur, fmt):
            rangee = tk.Frame(carte.content, bg=PANEL)
            rangee.pack(fill="x", pady=(4, 0))
            tk.Label(rangee, text=texte, bg=PANEL, fg=MUTED,
                     font=("Segoe UI", 9), width=24, anchor="w").pack(side="left")
            var = tk.DoubleVar(value=valeur)
            etiquette = tk.Label(rangee, text=fmt(valeur), bg=PANEL, fg=TEXT,
                                 font=("Segoe UI", 9, "bold"), width=7)
            curseur = ttk.Scale(rangee, from_=de, to=a, variable=var, length=240,
                                command=lambda _v: etiquette.config(text=fmt(var.get())))
            curseur.pack(side="left")
            etiquette.pack(side="left", padx=(10, 0))
            return var

        self.var_pastilles_echelle = rangee_curseur(
            "Taille de la pastille", 0.5, 2.0, float(cfg.get("echelle", 1.0)),
            lambda v: "%d %%" % round(v * 100))
        self.var_pastilles_duree = rangee_curseur(
            "Durée d’affichage", 0.5, 5.0, float(cfg.get("duree", 1.4)),
            lambda v: "%.1f s" % v)

        # --- Actions ---
        rangee_boutons = tk.Frame(carte.content, bg=PANEL)
        rangee_boutons.pack(anchor="w", pady=(14, 2))
        resultat = tk.Label(rangee_boutons, text="", bg=PANEL, fg=ui_commun.VERT,
                            font=("Segoe UI", 9))

        def appliquer():
            ok = surcouche.config_ecrire({
                "actif": bool(self.case_pastilles_actif.get()),
                "theme": self.var_pastilles_theme.get(),
                "echelle": round(float(self.var_pastilles_echelle.get()), 2),
                "duree": round(float(self.var_pastilles_duree.get()), 2),
            })
            resultat.config(text="Enregistré — appliqué en ~1 s" if ok
                            else "Échec de l’enregistrement",
                            fg=ui_commun.VERT if ok else DANGER)

        def tester():
            surcouche.SURCOUCHE.afficher("💬", None, "Aperçu de la pastille")

        PillButton(rangee_boutons, "Gérer les pastilles par action…",
                   self._fenetre_gestion_pastilles, "accent").pack(side="left")
        PillButton(rangee_boutons, "Tester", tester, "quiet").pack(side="left", padx=(8, 0))
        PillButton(rangee_boutons, "Appliquer", appliquer, "quiet").pack(side="left")
        resultat.pack(side="left", padx=(12, 0))

    def _carte_evenements_systeme(self, parent):
        """Configuration des événements système : seuils de température.

        Permet de définir les seuils d'alerte température (avertissement /
        critique) qui déclenchent des pastilles. La surveillance tourne
        via evenements_systeme.py.
        """
        carte = _carte(parent, "ÉVÉNEMENTS SYSTÈME")
        tk.Label(carte.content, text="Surveillance des événements système : température CPU "
                                     "(via Core Temp), avec seuils d'alerte configurables. "
                                     "Des pastilles s'affichent quand les seuils sont franchis.",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 9), wraplength=620,
                 justify="left").pack(anchor="w", pady=(4, 8))
        try:
            import evenements_systeme
        except Exception:
            tk.Label(carte.content, text="Module evenements_systeme indisponible.",
                     bg=PANEL, fg=DANGER, font=("Segoe UI", 9)).pack(anchor="w")
            return
        cfg = evenements_systeme.config_lire()
        config_temp = cfg.get("temperature", {})

        # Activation de la surveillance température
        self.case_temp_actif = tk.BooleanVar(
            value=bool(config_temp.get("actif", True)))
        ttk.Checkbutton(carte.content, text="Surveiller la température CPU",
                        variable=self.case_temp_actif).pack(anchor="w", pady=1)

        # Seuils
        rangee_seuils = tk.Frame(carte.content, bg=PANEL)
        rangee_seuils.pack(anchor="w", pady=(8, 0))

        tk.Label(rangee_seuils, text="Seuil avertissement (°C)", bg=PANEL,
                 fg=MUTED, font=("Segoe UI", 9), width=24, anchor="w").pack(side="left")
        self.var_seuil_avert = tk.IntVar(value=int(config_temp.get("seuil_avertissement", 70)))
        ttk.Entry(rangee_seuils, textvariable=self.var_seuil_avert, width=8,
                  style="Champ.TEntry").pack(side="left", padx=(6, 16))

        tk.Label(rangee_seuils, text="Seuil critique (°C)", bg=PANEL,
                 fg=MUTED, font=("Segoe UI", 9), width=20, anchor="w").pack(side="left")
        self.var_seuil_crit = tk.IntVar(value=int(config_temp.get("seuil_critique", 85)))
        ttk.Entry(rangee_seuils, textvariable=self.var_seuil_crit, width=8,
                  style="Champ.TEntry").pack(side="left", padx=(6, 0))

        # Intervalle de surveillance
        rangee_intervalle = tk.Frame(carte.content, bg=PANEL)
        rangee_intervalle.pack(anchor="w", pady=(6, 0))
        tk.Label(rangee_intervalle, text="Intervalle de mesure (s)", bg=PANEL,
                 fg=MUTED, font=("Segoe UI", 9), width=24, anchor="w").pack(side="left")
        self.var_intervalle_temp = tk.IntVar(value=int(config_temp.get("intervalle_s", 5)))
        ttk.Entry(rangee_intervalle, textvariable=self.var_intervalle_temp, width=8,
                  style="Champ.TEntry").pack(side="left", padx=(6, 0))

        # Boutons
        rangee_boutons = tk.Frame(carte.content, bg=PANEL)
        rangee_boutons.pack(anchor="w", pady=(10, 2))
        resultat = tk.Label(rangee_boutons, text="", bg=PANEL, fg=ui_commun.VERT,
                            font=("Segoe UI", 9))

        def appliquer():
            try:
                seuil_avert = max(30, min(100, int(self.var_seuil_avert.get())))
                seuil_crit = max(seuil_avert + 1, min(120, int(self.var_seuil_crit.get())))
                intervalle = max(1, min(60, int(self.var_intervalle_temp.get())))
            except (ValueError, tk.TclError):
                resultat.config(text="Valeurs invalides", fg=DANGER)
                return
            ok = evenements_systeme.config_ecrire({
                "temperature": {
                    "actif": bool(self.case_temp_actif.get()),
                    "seuil_avertissement": seuil_avert,
                    "seuil_critique": seuil_crit,
                    "intervalle_s": intervalle,
                }
            })
            resultat.config(text="Enregistré — surveillance redémarrée au prochain cycle" if ok
                            else "Échec de l'enregistrement",
                            fg=ui_commun.VERT if ok else DANGER)

        def tester():
            try:
                import surcouche
                surcouche.SURCOUCHE.afficher(
                    "🌡️", None, "Test : Température élevée : 75°C",
                    cle_action="temperature/avertissement")
                resultat.config(text="Pastille de test envoyée", fg=ui_commun.VERT)
            except Exception as exc:
                resultat.config(text="Erreur : %s" % exc, fg=DANGER)

        PillButton(rangee_boutons, "Tester", tester, "quiet").pack(side="left", padx=(0, 8))
        PillButton(rangee_boutons, "Appliquer", appliquer, "accent").pack(side="left")
        resultat.pack(side="left", padx=(12, 0))

    def _fenetre_gestion_pastilles(self):
        """Catalogue des actions qui émettent une pastille (mappings MIDI
        + fin du minuteur + événements système) et édition PAR ACTION :
        pastille on/off, nom, icône, couleur, taille, GIF animé, logo de
        programme, son WAV/MP3 et position à l’écran. Écrit la section « actions » de
        surcouche.json, relue à chaud par le service."""
        try:
            import surcouche
        except Exception:
            messagebox.showerror("Pastilles", "Module surcouche indisponible.")
            return
        try:
            import pictos_animes
        except Exception:
            pictos_animes = None
        from tkinter import colorchooser

        cfg = surcouche.config_lire()
        if not isinstance(cfg, dict):
            cfg = {}
        actions = _actions_pastilles()
        # Une section actions malformée ne doit pas empêcher l'ouverture du
        # volet ni masquer les actions valides.
        actions_brutes = cfg.get("actions") or {}
        if not isinstance(actions_brutes, dict):
            actions_brutes = {}
        configs = {
            str(cle): dict(reglage)
            for cle, reglage in actions_brutes.items()
            if isinstance(reglage, dict)
        }
        # État propre au volet, séparé de la configuration des pastilles.
        ui_sauve = lire_json(DOSSIER_CONFIG / "pastilles-ui.json")
        if not isinstance(ui_sauve, dict):
            ui_sauve = {}
        recherche_initiale = str(ui_sauve.get("recherche") or "")
        action_initiale = str(ui_sauve.get("action_selectionnee") or "")
        noeuds_sauves = ui_sauve.get("noeuds_ouverts")
        restaurer_noeuds = isinstance(noeuds_sauves, list)
        noeuds_ouverts = ({str(n) for n in noeuds_sauves}
                          if restaurer_noeuds else set())
        categories_sauve = ui_sauve.get("categories_ouvertes")

        # Bibliothèque lue une fois à l'ouverture ; un dossier absent donne
        # simplement une liste vide, sans empêcher l'ouverture du volet.
        try:
            sons_bibliotheque = sorted(
                (str(p.resolve()) for p in DOSSIER_BIBLIOTHEQUE_SONS.iterdir()
                 if p.is_file() and p.suffix.lower() in (".wav", ".mp3")),
                key=lambda chemin: Path(chemin).name.lower())
        except OSError:
            sons_bibliotheque = []

        fenetre = tk.Toplevel(self.root)
        fenetre.title("Gérer les pastilles")
        fenetre.configure(bg=BG)
        fenetre.transient(self.root)
        fenetre.geometry("900x620")
        fenetre.minsize(560, 480)
        geometrie_volets.restaurer(fenetre, "pastilles_gestion")

        tk.Label(fenetre, text="Pastilles par action",
                 bg=BG, fg=TEXT, font=("Segoe UI Semibold", 12)
                 ).pack(anchor="w", padx=14, pady=(12, 2))
        tk.Label(fenetre, text="Chaque action a sa propre pastille : active/désactive, nom, "
                 "icône, couleur, taille, GIF animé, logo, son WAV/MP3 et position à l’écran.",
                 bg=BG, fg=MUTED, font=("Segoe UI", 9), wraplength=860,
                 justify="left").pack(anchor="w", padx=14)

        # Layout principal : PanedWindow horizontal (volet gauche redimensionnable)
        paned = tk.PanedWindow(fenetre, orient="horizontal", showhandle=True,
                               sashrelief="flat", sashwidth=6, bg=LINE)
        paned.pack(fill="both", expand=True, padx=14, pady=10)

        # --- Volet gauche : recherche + arbre des actions ---
        volet_gauche = tk.Frame(paned, bg=PANEL, highlightthickness=1,
                                highlightbackground=LINE, width=300)
        paned.add(volet_gauche, minsize=180, width=300, sticky="nsew")

        # Barre de recherche / filtrage
        recherche_cadre = tk.Frame(volet_gauche, bg=PANEL)
        recherche_cadre.pack(fill="x", padx=8, pady=(8, 4))
        tk.Label(recherche_cadre, text="🔍", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 10)).pack(side="left")
        var_recherche = tk.StringVar(value=recherche_initiale)
        entree_recherche = ttk.Entry(recherche_cadre, textvariable=var_recherche,
                                     font=("Segoe UI", 9))
        entree_recherche.pack(side="left", fill="x", expand=True, padx=(4, 0))

        arbre_cadre = tk.Frame(volet_gauche, bg=PANEL)
        arbre_cadre.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        arbre = ttk.Treeview(arbre_cadre, show="tree", selectmode="browse")
        scroll = ttk.Scrollbar(arbre_cadre, orient="vertical",
                               command=arbre.yview)
        scroll_x = ttk.Scrollbar(arbre_cadre, orient="horizontal",
                                 command=arbre.xview)
        arbre.config(yscrollcommand=scroll.set, xscrollcommand=scroll_x.set)
        arbre.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        scroll_x.pack(side="bottom", fill="x")

        CATEGORIES = {
            "voicemeeter": "Volume / Audio", "audio": "Musique",
            "lampe": "Lumières", "launch_exe": "Programmes", "url": "Sites web",
            "disquette": "Disquettes / jeux", "obs": "OBS / caméra",
            "hotkey": "Raccourcis clavier", "commande": "Commandes",
            "minuteur": "Minuteur", "temperature": "Température",
            "lumiere": "Lumières", "c411": "C411 / Téléchargements",
        }

        # Tk convertit une valeur Treeview contenant des espaces en tuple.
        # On associe donc chaque nœud à sa clé dans un mapping interne au
        # lieu de relire cette valeur avec ``arbre.item(..., "value")``.
        actions_par_noeud = {}

        def remplir_arbre():
            nonlocal restaurer_noeuds
            actions_par_noeud.clear()
            enfants_racine = arbre.get_children()
            if enfants_racine:
                arbre.delete(*enfants_racine)
            terme = var_recherche.get().strip().lower()
            groupes = {}
            for a in actions:
                # Filtre par nom d'action, type ou catégorie
                cat = CATEGORIES.get(a["type"], "Autres")
                if terme:
                    haystack = " ".join([
                        a["titre"], a["type"], cat, a["cle"]
                    ]).lower()
                    if terme not in haystack:
                        continue
                groupes.setdefault(cat, []).append(a)
            for cat in sorted(groupes):
                if not restaurer_noeuds:
                    noeuds_ouverts.add(cat)
                noeud_cat = arbre.insert(
                    "", "end", text=cat, open=cat in noeuds_ouverts)
                for a in groupes[cat]:
                    reg = configs.get(a["cle"], {})
                    suffixe = "" if reg.get("pastille", True) else "  (off)"
                    noeud_action = arbre.insert(
                        noeud_cat, "end",
                        text="%s  [%s]%s" % (
                            a["titre"], a["type"] or "?", suffixe),
                        value=a["cle"])
                    actions_par_noeud[noeud_action] = a["cle"]
            restaurer_noeuds = True

        def valeur_action(noeud):
            """Clé complète de l'action, sans parsing de liste Tk."""
            return actions_par_noeud.get(str(noeud), "")

        def selectionner_cle(cle):
            """Sélectionne une action si elle est visible dans le filtre."""
            for noeud in arbre.get_children():
                for enfant in arbre.get_children(noeud):
                    if valeur_action(enfant) == cle:
                        arbre.selection_set(enfant)
                        arbre.focus(enfant)
                        return True
            return False

        def selectionner_action(index):
            if (index is not None and 0 <= index < len(actions)
                    and selectionner_cle(actions[index]["cle"])):
                return
            # Si le filtre masque l'action demandée, prendre la première visible.
            for noeud in arbre.get_children():
                enfants = arbre.get_children(noeud)
                if enfants:
                    arbre.selection_set(enfants[0])
                    arbre.focus(enfants[0])
                    return

        # --- Volet droit : formulaire dans un canvas scrollable ---
        volet_droit = tk.Frame(paned, bg=PANEL, highlightthickness=1,
                               highlightbackground=LINE)
        paned.add(volet_droit, minsize=280, width=560, sticky="nsew")

        def _placer_diviseur():
            try:
                largeur = paned.winfo_width()
                if largeur > 1:
                    gauche = max(180, min(300, largeur - 286))
                    paned.sash_place(0, gauche, 0)
            except tk.TclError:
                pass

        def _contraindre_diviseur(_e=None):
            try:
                largeur = paned.winfo_width()
                if largeur <= 1:
                    return
                position = paned.sash_coord(0)[0]
                maximum = max(180, largeur - 286)
                if position > maximum:
                    paned.sash_place(0, maximum, 0)
            except tk.TclError:
                pass

        paned.bind("<Configure>", _contraindre_diviseur, add="+")
        fenetre.after(120, _placer_diviseur)

        # Canvas scrollable pour le formulaire
        form_canvas = tk.Canvas(volet_droit, bg=PANEL, highlightthickness=0)
        form_scroll = ttk.Scrollbar(volet_droit, orient="vertical",
                                    command=form_canvas.yview)
        form_canvas.config(yscrollcommand=form_scroll.set)
        form_scroll.pack(side="right", fill="y")
        form_canvas.pack(side="left", fill="both", expand=True)

        form_interieur = tk.Frame(form_canvas, bg=PANEL)
        form_window = form_canvas.create_window((0, 0), window=form_interieur,
                                                anchor="nw")

        def _on_form_configure(e):
            form_canvas.configure(scrollregion=form_canvas.bbox("all"))
        form_interieur.bind("<Configure>", _on_form_configure)

        def _on_canvas_configure(e):
            form_canvas.itemconfig(form_window, width=e.width)
        form_canvas.bind("<Configure>", _on_canvas_configure)

        # Molette de souris sur le canvas scrollable
        def _on_mousewheel(e):
            form_canvas.yview_scroll(int(-1 * (e.delta / 120)), "units")
        form_canvas.bind("<MouseWheel>", _on_mousewheel)
        form_interieur.bind("<MouseWheel>", _on_mousewheel)

        form_grille = tk.Frame(form_interieur, bg=PANEL)
        form_grille.grid(row=0, column=0, sticky="nsew")
        form_interieur.grid_columnconfigure(0, weight=1)
        form_interieur.grid_rowconfigure(0, weight=1)
        form = form_grille

        index_par_cle = {a["cle"]: i for i, a in enumerate(actions)}
        etat = {"index": None}
        var_active = tk.BooleanVar(value=True)
        var_nom = tk.StringVar()
        var_icone = tk.StringVar()
        var_couleur = tk.StringVar(value="#8b93a7")
        var_taille = tk.DoubleVar(value=1.0)
        var_gif = tk.BooleanVar(value=True)
        var_logo = tk.StringVar()
        var_audio = tk.StringVar()
        var_bibliotheque = tk.StringVar()
        var_volume = tk.DoubleVar(value=100)
        var_position = tk.StringVar(value="bas")

        def synchroniser_bibliotheque():
            chemin = var_audio.get().strip()
            var_bibliotheque.set(chemin if chemin in sons_bibliotheque else "")

        def maj_apercu_couleur(*_a):
            try:
                coul = var_couleur.get()
                int(coul[1:3], 16); int(coul[3:5], 16); int(coul[5:7], 16)
            except Exception:
                coul = "#8b93a7"
            apercu_couleur.config(bg=coul)

        def action_courante():
            if etat["index"] is None:
                return None
            return actions[etat["index"]]

        def charger(_e=None):
            selection = arbre.selection()
            if not selection:
                return
            noeud = selection[0]
            if not arbre.parent(noeud):
                return   # catégorie parente : pas une action
            cle = valeur_action(noeud)
            index = index_par_cle.get(cle)
            if index is None:
                return
            etat["index"] = index
            a = actions[etat["index"]]
            reg = configs.get(a["cle"], {})
            var_active.set(bool(reg.get("pastille", True)))
            var_nom.set(str(reg.get("nom") or ""))
            defaut_icone = a["picto"] or surcouche.PICTOS.get(a["type"], "")
            var_icone.set(str(reg.get("icone") or defaut_icone or ""))
            defaut_couleur = surcouche.COULEURS_PICTOS.get(defaut_icone, "#8b93a7")
            var_couleur.set(str(reg.get("couleur") or defaut_couleur))
            try:
                var_taille.set(float(reg.get("taille", 1.0)))
            except (TypeError, ValueError):
                var_taille.set(1.0)
            try:
                import pictos_animes as _pa
                a_une_anim = defaut_icone in _pa.PICTOS_ANIMES
            except Exception:
                a_une_anim = False
            var_gif.set(bool(reg.get("gif", True)) and a_une_anim)
            case_gif.config(state="normal" if a_une_anim else "disabled")
            var_logo.set(str(reg.get("logo") or ""))
            var_audio.set(str(reg.get("audio") or ""))
            synchroniser_bibliotheque()
            var_volume.set(surcouche.normaliser_volume(reg.get("volume", 100)))
            maj_apercu_logo()
            var_position.set(str(reg.get("position") or "bas"))
            lab_type.config(text="%s  [%s]" % (a["titre"], a["type"] or "?"))
            maj_apercu_couleur()
            dessiner_icones()
            sauvegarder_etat_ui()

        def charger_securise(_e=None):
            """Une action illisible ne bloque jamais les sélections suivantes."""
            try:
                charger(_e)
            except Exception:
                # Ne jamais afficher de trace brute dans l'interface. Le
                # formulaire précédent reste utilisable et l'arbre reste
                # cliquable pour choisir une autre action.
                try:
                    lab_type.config(
                        text="Action illisible — choisissez une autre action.")
                except Exception:
                    pass

        def choisir_couleur():
            _rgb, hexa = colorchooser.askcolor(color=var_couleur.get(),
                                               parent=fenetre,
                                               title="Couleur de la pastille")
            if hexa:
                var_couleur.set(hexa)
                maj_apercu_couleur()

        def maj_apercu_logo():
            """Aperçu du logo de programme choisi pour le GIF animé."""
            from PIL import Image
            chemin = var_logo.get().strip()
            apercu_logo.delete("all")
            if not chemin:
                apercu_logo.create_text(24, 24, text="—",
                                        font=("Segoe UI", 10), fill=MUTED)
                return
            try:
                import pictos_animes
                img = pictos_animes.extraire_icône(chemin)
                if img is None:
                    raise ValueError("icône illisible")
                img = img.convert("RGBA").resize((40, 40), Image.LANCZOS)
                from PIL import ImageTk
                photo = ImageTk.PhotoImage(img, master=fenetre)
                apercu_logo.image = photo   # référence anti-GC
                apercu_logo.create_image(24, 24, image=photo)
            except Exception:
                apercu_logo.create_text(24, 24, text="!",
                                        font=("Segoe UI", 10), fill=DANGER)

        def choisir_logo():
            from tkinter import filedialog
            chemin = filedialog.askopenfilename(
                parent=fenetre,
                title="Choisir le programme ou son icône (logo du GIF)",
                filetypes=[("Programmes et icônes", "*.exe *.dll *.ico"),
                           ("Tous les fichiers", "*.*")])
            if chemin:
                var_logo.set(chemin)
                maj_apercu_logo()

        def retirer_logo():
            var_logo.set("")
            maj_apercu_logo()

        def choisir_audio():
            from tkinter import filedialog
            chemin = filedialog.askopenfilename(
                parent=fenetre,
                title="Choisir le son de la pastille",
                filetypes=[("Fichiers audio", "*.wav *.mp3"),
                           ("WAV", "*.wav"), ("MP3", "*.mp3")])
            if chemin:
                var_audio.set(chemin)
                synchroniser_bibliotheque()

        def retirer_audio():
            var_audio.set("")
            synchroniser_bibliotheque()

        def choisir_son_bibliotheque(_e=None):
            chemin = var_bibliotheque.get().strip()
            if chemin in sons_bibliotheque:
                # Les valeurs du Combobox sont déjà des chemins complets.
                var_audio.set(chemin)

        def enregistrer():
            a = action_courante()
            if a is None:
                return
            reg = {}
            if not var_active.get():
                reg["pastille"] = False
            nom = var_nom.get().strip()
            if nom:
                reg["nom"] = nom
            defaut_icone = a["picto"] or surcouche.PICTOS.get(a["type"], "")
            icone = var_icone.get().strip()
            if icone and icone != defaut_icone:
                reg["icone"] = icone
            defaut_couleur = surcouche.COULEURS_PICTOS.get(defaut_icone, "#8b93a7")
            if var_couleur.get().lower() != defaut_couleur.lower():
                reg["couleur"] = var_couleur.get()
            # Conserver une taille explicite pour cette action : elle ne
            # dépend plus de l'échelle globale des autres pastilles.
            reg["taille"] = round(var_taille.get(), 2)
            if not var_gif.get():
                reg["gif"] = False
            logo = var_logo.get().strip()
            if logo:
                reg["logo"] = logo
            audio = var_audio.get().strip()
            if audio:
                reg["audio"] = audio
            volume = surcouche.normaliser_volume(var_volume.get())
            if audio or volume != 100:
                reg["volume"] = volume
            position = var_position.get()
            if position and position != "bas":
                reg["position"] = position
            if reg:
                configs[a["cle"]] = reg
            else:
                configs.pop(a["cle"], None)
            surcouche.config_ecrire({"actions": configs})
            remplir_arbre()
            selectionner_action(etat["index"])
            charger_securise()

        def reinitialiser():
            a = action_courante()
            if a is None:
                return
            configs.pop(a["cle"], None)
            surcouche.config_ecrire({"actions": configs})
            remplir_arbre()
            selectionner_action(etat["index"])
            charger_securise()

        def _section_titre(texte):
            """En-tête de section avec ligne de séparation."""
            cadre = tk.Frame(form, bg=PANEL)
            cadre.pack(fill="x", padx=12, pady=(14, 4))
            tk.Label(cadre, text=texte, bg=PANEL, fg=ACCENT,
                     font=("Segoe UI Semibold", 9)).pack(side="left")
            tk.Frame(cadre, bg=LINE, height=1).pack(fill="x", side="left",
                                                     padx=(8, 0), pady=6)

        lab_type = tk.Label(form, text="Action : —", bg=PANEL, fg=TEXT,
                            font=("Segoe UI Semibold", 11))
        lab_type.pack(anchor="w", padx=12, pady=(12, 4))

        _section_titre("Activation")
        case_active = tk.Checkbutton(form, text="Pastille activée pour cette action",
                                     variable=var_active, bg=PANEL, fg=TEXT,
                                     font=("Segoe UI", 10),
                                     activebackground=PANEL, selectcolor=PANEL)
        case_active.pack(anchor="w", padx=12, pady=(0, 4))

        _section_titre("Nom")
        tk.Label(form, text="Nom personnalisé (vide = titre de l’action)",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 9)).pack(anchor="w", padx=12)
        tk.Entry(form, textvariable=var_nom, font=("Segoe UI", 10)
                 ).pack(fill="x", padx=12, pady=(2, 4))

        _section_titre("Icône")
        tk.Label(form, text="Clique sur une catégorie pour la replier, sur un pictogramme pour le choisir",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 9)).pack(anchor="w", padx=12)

        # Palette classée par catégories
        ICONES_CATEGORIEES = [
            ("Audio / Volume", ["🎚️", "🎛️", "🔊", "🔉", "🔇", "🔈", "🔔", "📢"]),
            ("Lumières", ["💡", "🔦", "🕯️", "🏮", "🔆", "🔅"]),
            ("Micro / Enregistrement", ["🎤", "🎙️", "⏺", "⏯", "⏮", "⏭", "⏸", "▶", "⏹"]),
            ("Caméra / Vidéo", ["🎥", "📹", "🎬", "🎞", "📼", "📷", "📸"]),
            ("Programmes", ["🚀", "💻", "🖥️", "⌨️", "🖱️", "📟", "💾", "📀"]),
            ("Jeux / Disquettes", ["🎮", "🕹️", "🎲", "🃏", "♠️", "♥️", "♣️", "♦️"]),
            ("Web / Sites", ["🌐", "🔗", "📎", "🔍", "📡", "📶"]),
            ("Système / Commandes", ["⚙️", "🔧", "🔨", "🛠️", "⚡", "🔌", "🔋", "🔒", "🔓"]),
            ("Température / Météo", ["🌡️", "❄️", "☀️", "🌧️", "⛈️"]),
            ("Temps / Minuteur", ["⏰", "⏱️", "⌛", "⏳", "📅", "📆"]),
            ("Notifications", ["🔔", "🔕", "📣", "📯", "🚨", "🚓"]),
            ("Musique", ["🎵", "🎶", "🎼", "🎹", "🥁", "🎸", "🎺", "🎷"]),
            ("Couleurs / Design", ["🎨", "🖌️", "🖍️", "✏️", "📝", "📋"]),
            ("Divers", ["⭐", "🌟", "💎", "🔥", "💯", "✅", "❌", "⚠️",
                         "❓", "❗", "💤", "😴", "🎯", "🏆", "👑"]),
        ]
        # Fusion avec les icônes existantes (sans doublons, en conservant l'ordre)
        _vues = set()
        ICONES_CATEGORIEES = [
            (nom, [e for e in icones if not (e in _vues or _vues.add(e))])
            for nom, icones in ICONES_CATEGORIEES
        ]
        _existantes = set(surcouche.COULEURS_PICTOS.keys()) | set(surcouche.PICTOS.values())
        _toutes_vues = {e for _n, lst in ICONES_CATEGORIEES for e in lst}
        restantes = [e for e in _existantes if e not in _toutes_vues]
        if restantes:
            ICONES_CATEGORIEES.append(("Autres", restantes))

        # Catalogue PNG : les valeurs img:<id> sont stockées telles quelles
        # dans la configuration de la pastille.
        try:
            catalogue_icones = surcouche.charger_catalogue_icones()
        except Exception:
            catalogue_icones = []
        noms_categories = {nom for nom, _icones in ICONES_CATEGORIEES}
        for categorie in catalogue_icones:
            valeurs = ["img:" + icone["id"] for icone in categorie["icones"]]
            if not valeurs:
                continue
            nom_cat = categorie["nom"]
            if nom_cat in noms_categories:
                nom_cat += " (catalogue)"
            ICONES_CATEGORIEES.append((nom_cat, valeurs))
            noms_categories.add(nom_cat)

        CELL = 44
        TARIE_CAT = 24   # hauteur d'un en-tête de catégorie
        ICONE_PX = 32    # taille carrée fixe de chaque icône rendu
        categories_ouvertes = {nom: True for nom, _icones in ICONES_CATEGORIEES}
        if isinstance(categories_sauve, dict):
            for nom, ouvert in categories_sauve.items():
                categories_ouvertes[str(nom)] = bool(ouvert)

        # Cache des images PhotoImage par emoji (rendu à taille fixe pour
        # un alignement parfait quelle que soit la taille native de l'emoji).
        _cache_icones = {}

        def _image_emoji(e):
            cle_cache = e
            if cle_cache in _cache_icones:
                return _cache_icones[cle_cache]
            if e.startswith("img:"):
                chemin_png = surcouche.chemin_icône(e)
                if chemin_png:
                    try:
                        from PIL import Image, ImageTk
                        with Image.open(chemin_png) as source:
                            image_png = source.convert("RGBA")
                        image_png = image_png.resize(
                            (ICONE_PX, ICONE_PX), Image.LANCZOS)
                        photo = ImageTk.PhotoImage(image_png, master=icone_canvas)
                        _cache_icones[cle_cache] = photo
                        return photo
                    except Exception:
                        pass
                # PNG absent/illisible : utilise l'emoji du catalogue.
                e = surcouche.emoji_icône(e)
                if e in _cache_icones:
                    _cache_icones[cle_cache] = _cache_icones[e]
                    return _cache_icones[cle_cache]
            from PIL import Image, ImageDraw, ImageFont
            import os as _os
            # Rend l'emoji sur une image carrée avec Pillow.
            # Cherche la police emoji Windows (seguiemj.ttf).
            size = ICONE_PX * 4  # sur-échantillonnage
            fonts_dir = _os.path.join(_os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
            candidats = [
                _os.path.join(fonts_dir, "seguiemj.ttf"),
                _os.path.join(fonts_dir, "seguiemod.ttf"),
                "seguiemj.ttf",
            ]
            font = None
            for chemin in candidats:
                try:
                    font = ImageFont.truetype(chemin, int(size * 0.72))
                    break
                except Exception:
                    continue
            if font is None:
                # Police emoji introuvable : retourne None pour que le code
                # utilise create_text avec la police Tk "Segoe UI Emoji".
                return None
            img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
            d = ImageDraw.Draw(img)
            bbox = d.textbbox((0, 0), e, font=font)
            tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
            # Centre l'emoji dans l'image carrée
            tx = (size - tw) // 2 - bbox[0]
            ty = (size - th) // 2 - bbox[1]
            d.text((tx, ty), e, font=font, fill=(30, 30, 30, 255))
            img = img.resize((ICONE_PX, ICONE_PX), Image.LANCZOS)
            from PIL import ImageTk
            photo = ImageTk.PhotoImage(img, master=icone_canvas)
            _cache_icones[cle_cache] = photo
            return photo

        # Canvas scrollable pour la grille d'icônes (hauteur fixe avec scroll)
        icone_cadre = tk.Frame(form, bg=PANEL)
        icone_cadre.pack(fill="x", padx=12, pady=(2, 4))
        icone_canvas = tk.Canvas(icone_cadre, bg=PANEL, highlightthickness=0,
                                 height=280)
        icone_scroll = ttk.Scrollbar(icone_cadre, orient="vertical",
                                     command=icone_canvas.yview)
        icone_canvas.config(yscrollcommand=icone_scroll.set)
        icone_scroll.pack(side="right", fill="y")
        icone_canvas.pack(side="left", fill="both", expand=True)

        # Zones cliquables : icônes et en-têtes des boîtes repliables.
        _zones_clic = []
        _zones_categories = []
        _derniere_largeur = [0]

        def dessiner_icones():
            largeur = icone_canvas.winfo_width()
            if largeur <= 1:
                return
            _derniere_largeur[0] = largeur
            icone_canvas.delete("all")
            _zones_clic.clear()
            _zones_categories.clear()
            selection = var_icone.get()
            cols = max(1, (largeur - 16) // CELL)
            cell = max(32, min(CELL, (largeur - 16) // cols))
            y = 4
            for cat_nom, icones in ICONES_CATEGORIEES:
                if not icones:
                    continue
                ouvert = categories_ouvertes.get(cat_nom, True)
                nb_lig = (len(icones) + cols - 1) // cols
                hauteur = TARIE_CAT + (nb_lig * cell + 8 if ouvert else 0) + 4
                # Chaque catégorie est une boîte avec un en-tête cliquable.
                icone_canvas.create_rectangle(
                    2, y, largeur - 2, y + hauteur,
                    outline=LINE, fill=BG)
                icone_canvas.create_text(
                    8, y + 5, text=("▾ " if ouvert else "▸ ") + cat_nom,
                    anchor="nw", font=("Segoe UI Semibold", 9), fill=ACCENT)
                _zones_categories.append((cat_nom, 2, y, largeur - 4, TARIE_CAT))
                if ouvert:
                    for i, e in enumerate(icones):
                        col = i % cols
                        lig = i // cols
                        cx = 8 + col * cell + cell // 2
                        cy = y + TARIE_CAT + lig * cell + cell // 2
                        if e == selection:
                            icone_canvas.create_rectangle(
                                cx - cell // 2 + 2, cy - cell // 2 + 2,
                                cx + cell // 2 - 2, cy + cell // 2 - 2,
                                outline=ACCENT, width=2)
                        texte_icône = surcouche.emoji_icône(e)
                        try:
                            photo = _image_emoji(e)
                            if photo is not None:
                                icone_canvas.create_image(cx, cy, image=photo)
                            else:
                                icone_canvas.create_text(
                                    cx, cy, text=texte_icône,
                                    font=("Segoe UI Emoji", 18))
                        except Exception:
                            icone_canvas.create_text(
                                cx, cy, text=texte_icône,
                                font=("Segoe UI Emoji", 18))
                        _zones_clic.append((
                            e, 8 + col * cell,
                            y + TARIE_CAT + lig * cell, cell, cell))
                y += hauteur + 8
            icone_canvas.config(scrollregion=(0, 0, largeur, y + 4))

        def clic_icone(evenement):
            x, y = evenement.x, evenement.y + icone_canvas.canvasy(0)
            for cat_nom, zx, zy, zw, zh in _zones_categories:
                if zx <= x < zx + zw and zy <= y < zy + zh:
                    categories_ouvertes[cat_nom] = not categories_ouvertes.get(
                        cat_nom, True)
                    sauvegarder_etat_ui()
                    dessiner_icones()
                    return
            for e, zx, zy, zw, zh in _zones_clic:
                if zx <= x < zx + zw and zy <= y < zy + zh:
                    var_icone.set(e)
                    return

        def _sur_configure(e):
            # Redessine seulement si la largeur a vraiment changé
            if e.width != _derniere_largeur[0]:
                dessiner_icones()

        icone_canvas.bind("<Button-1>", clic_icone)
        icone_canvas.bind("<MouseWheel>", lambda e: icone_canvas.yview_scroll(
            int(-1 * (e.delta / 120)), "units"))
        icone_canvas.bind("<Configure>", _sur_configure)
        var_icone.trace_add("write", lambda *_a: dessiner_icones())
        # Dessin initial après que le widget ait une largeur
        icone_canvas.after(80, dessiner_icones)

        _section_titre("Apparence")
        case_gif = tk.Checkbutton(form, text="Animation GIF animée (si disponible)",
                                  variable=var_gif, bg=PANEL, fg=TEXT,
                                  font=("Segoe UI", 10),
                                  activebackground=PANEL, selectcolor=PANEL)
        case_gif.pack(anchor="w", padx=12, pady=(0, 4))

        rangee_logo = tk.Frame(form, bg=PANEL)
        rangee_logo.pack(anchor="w", padx=12, pady=(0, 4))
        tk.Label(rangee_logo, text="Logo du programme (GIF)",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 9)).pack(side="left")
        apercu_logo = tk.Canvas(rangee_logo, width=48, height=48, bg=PANEL,
                                highlightthickness=0)
        apercu_logo.pack(side="left", padx=(8, 6))
        PillButton(rangee_logo, "Choisir…", choisir_logo, "quiet"
                   ).pack(side="left", padx=(0, 4))
        PillButton(rangee_logo, "Retirer", retirer_logo, "quiet"
                   ).pack(side="left")
        maj_apercu_logo()

        _section_titre("Son à lancer")
        rangee_audio = tk.Frame(form, bg=PANEL)
        rangee_audio.pack(anchor="w", padx=12, pady=(0, 4))
        tk.Label(rangee_audio, text="WAV / MP3", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).pack(side="left")
        PillButton(rangee_audio, "Choisir…", choisir_audio, "quiet"
                   ).pack(side="left", padx=(8, 4))
        PillButton(rangee_audio, "Retirer", retirer_audio, "quiet"
                   ).pack(side="left")
        tk.Label(rangee_audio, text="Bibliothèque", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).pack(side="left", padx=(8, 4))
        combo_bibliotheque = ttk.Combobox(
            rangee_audio, textvariable=var_bibliotheque,
            values=sons_bibliotheque, state="readonly", width=26)
        combo_bibliotheque.pack(side="left")
        combo_bibliotheque.bind("<<ComboboxSelected>>", choisir_son_bibliotheque)
        tk.Entry(form, textvariable=var_audio, font=("Segoe UI", 10)
                 ).pack(fill="x", padx=12, pady=(2, 4))
        tk.Label(form, text="Le son est joué quand la pastille apparaît (anti-rebond de 2 s).",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 8)).pack(
                     anchor="w", padx=12, pady=(0, 4))

        rangee_volume = tk.Frame(form, bg=PANEL)
        rangee_volume.pack(fill="x", padx=12, pady=(2, 4))
        tk.Label(rangee_volume, text="Volume du son", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9), width=18, anchor="w").pack(side="left")
        lab_volume = tk.Label(rangee_volume, text="100 %", bg=PANEL, fg=TEXT,
                              font=("Segoe UI", 9, "bold"), width=7)

        def maj_label_volume(*_a):
            lab_volume.config(text="%d %%" % round(var_volume.get()))

        ttk.Scale(rangee_volume, from_=0, to=100, variable=var_volume,
                  length=200, command=lambda _v: maj_label_volume()
                  ).pack(side="left", padx=(6, 0))
        lab_volume.pack(side="left", padx=(10, 0))
        var_volume.trace_add("write", maj_label_volume)
        maj_label_volume()

        rangee_couleur = tk.Frame(form, bg=PANEL)
        rangee_couleur.pack(anchor="w", padx=12, pady=(0, 4))
        tk.Label(rangee_couleur, text="Couleur", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).pack(side="left")
        apercu_couleur = tk.Label(rangee_couleur, text="  ", bg="#8b93a7",
                                  width=4, relief="groove", bd=1)
        apercu_couleur.pack(side="left", padx=(10, 6))
        PillButton(rangee_couleur, "Choisir…", choisir_couleur, "quiet"
                   ).pack(side="left")
        var_couleur.trace_add("write", maj_apercu_couleur)

        rangee_taille = tk.Frame(form, bg=PANEL)
        rangee_taille.pack(fill="x", padx=12, pady=(0, 4))
        tk.Label(rangee_taille, text="Taille de cette action", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9), width=18, anchor="w").pack(side="left")
        lab_taille = tk.Label(rangee_taille, text="100 %", bg=PANEL, fg=TEXT,
                              font=("Segoe UI", 9, "bold"), width=7)
        ttk.Scale(rangee_taille, from_=0.5, to=2.0, variable=var_taille,
                  length=200,
                  command=lambda _v: lab_taille.config(
                      text="%d %%" % round(var_taille.get() * 100))
                  ).pack(side="left", padx=(6, 0))
        lab_taille.pack(side="left", padx=(10, 0))
        var_taille.trace_add("write", lambda *_a: lab_taille.config(
            text="%d %%" % round(var_taille.get() * 100)))
        tk.Label(form, text="Cette taille remplace l’échelle globale pour cette action uniquement.",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 8)).pack(
                     anchor="w", padx=12, pady=(0, 4))

        _section_titre("Position à l’écran")
        rangee_position = tk.Frame(form, bg=PANEL)
        rangee_position.pack(anchor="w", padx=12, pady=(0, 4))
        ttk.Combobox(rangee_position, textvariable=var_position, state="readonly",
                     values=["bas", "haut", "bas_gauche", "bas_droite"],
                     width=16).pack(side="left")
        tk.Label(rangee_position, text="(bas = bas-centre par défaut)",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 8)).pack(side="left", padx=(8, 0))

        _section_titre("Actions")
        rangee_actions = tk.Frame(form, bg=PANEL)
        rangee_actions.pack(anchor="w", padx=12, pady=(0, 12))
        PillButton(rangee_actions, "Enregistrer", enregistrer, "accent"
                   ).pack(side="left", padx=(0, 8))
        PillButton(rangee_actions, "Réinitialiser", reinitialiser,
                   "quiet").pack(side="left", padx=(0, 8))
        PillButton(rangee_actions, "Fermer", lambda: fermer(), "quiet"
                   ).pack(side="left")

        # Les enfants directs du formulaire passent de pack à grid : une
        # seule colonne extensible, sans mélanger pack et grid sur ce master.
        enfants_form = list(form.winfo_children())
        infos_form = [(enfant, _pack_info_sur(enfant)) for enfant in enfants_form]
        for enfant, info in infos_form:
            if info:
                enfant.pack_forget()
        for index, (enfant, info) in enumerate(infos_form):
            if not info:
                continue
            remplissage = info.get("fill", "none")
            ancrage = info.get("anchor", "center")
            etirer = remplissage in ("x", "both") or ancrage in ("w", "ew")
            if isinstance(enfant, tk.Label):
                enfant.config(anchor="w")
                etirer = True
            enfant.grid(row=index, column=0, sticky="ew" if etirer else "w",
                        padx=info.get("padx", 0), pady=info.get("pady", 0))
        form.grid_columnconfigure(0, weight=1)
        _adapter_textes_responsives(fenetre)
        _adopter_rangees_responsives(fenetre)
        _adapter_grilles_champs(fenetre)

        def sauvegarder_etat_ui():
            """Mémorise uniquement l'état graphique du volet."""
            try:
                selection = arbre.selection()
                cle_selection = ""
                if selection and arbre.parent(selection[0]):
                    cle_selection = valeur_action(selection[0])
                elif etat.get("index") is not None:
                    cle_selection = actions[etat["index"]]["cle"]
                ecrire_json(DOSSIER_CONFIG / "pastilles-ui.json", {
                    "recherche": var_recherche.get(),
                    "action_selectionnee": cle_selection,
                    "noeuds_ouverts": sorted(noeuds_ouverts),
                    "categories_ouvertes": dict(categories_ouvertes),
                })
            except Exception:
                pass

        def maj_noeud_ouvert(_e=None):
            noeud = arbre.focus()
            if noeud and not arbre.parent(noeud):
                nom = str(arbre.item(noeud, "text") or "")
                if arbre.item(noeud, "open"):
                    noeuds_ouverts.add(nom)
                else:
                    noeuds_ouverts.discard(nom)
                sauvegarder_etat_ui()

        def _memoire_geometrie():
            try:
                geometrie_volets.sauvegarder(fenetre, "pastilles_gestion")
            except Exception:
                pass

        def fermer():
            sauvegarder_etat_ui()
            _memoire_geometrie()
            fenetre.destroy()

        fenetre.protocol("WM_DELETE_WINDOW", fermer)

        def _destroy(evenement):
            if evenement.widget is fenetre:
                sauvegarder_etat_ui()
                _memoire_geometrie()
        fenetre.bind("<Destroy>", _destroy)
        arbre.bind("<<TreeviewSelect>>", charger_securise)
        arbre.bind("<<TreeviewOpen>>", maj_noeud_ouvert)
        arbre.bind("<<TreeviewClose>>", maj_noeud_ouvert)
        def recherche_modifiee(*_a):
            remplir_arbre()
            sauvegarder_etat_ui()
        var_recherche.trace_add("write", recherche_modifiee)
        remplir_arbre()
        if actions:
            if not selectionner_cle(action_initiale):
                selectionner_action(0)
            fenetre.after(120, charger_securise)  # laisse l'arbre maj sa sélection
        sauvegarder_etat_ui()

    def _carte_demarrage(self, parent):
        carte = _carte(parent, "DÉMARRAGE AVEC WINDOWS")
        tk.Label(carte.content, text="Coche ce qui doit se lancer tout seul à "
                                     "l'ouverture de la session (raccourcis du "
                                     "dossier Démarrage). Décoché = le volet se "
                                     "lance uniquement à la main.",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 9), wraplength=620,
                 justify="left").pack(anchor="w", pady=(4, 8))
        self.coches_demarrage = {}
        for nom, libelle in self.RACCOURCIS_DEMARRAGE:
            var = tk.BooleanVar(value=self._raccourci_present(nom))
            case = ttk.Checkbutton(carte.content, text=libelle, variable=var)
            case.pack(anchor="w", pady=1)
            self.coches_demarrage[nom] = var
        actions = tk.Frame(carte.content, bg=PANEL)
        actions.pack(anchor="w", pady=(8, 0))
        PillButton(actions, "Appliquer", self.appliquer_demarrage,
                   variant="primary").pack(side="left")
        self.statut_demarrage = tk.Label(carte.content, text=" ", bg=PANEL,
                                         fg=MUTED, font=("Segoe UI", 9))
        self.statut_demarrage.pack(anchor="w", pady=(8, 0))

    def _dossier_demarrage(self) -> Path:
        return (Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows"
                / "Start Menu" / "Programs" / "Startup")

    def _raccourci_present(self, nom: str) -> bool:
        return (self._dossier_demarrage() / nom).is_file()

    def _creer_raccourci(self, nom: str) -> bool:
        """Crée un .lnk du dossier Démarrage (COM via PowerShell, comme
        l'installeur) : pythonw + le script apps correspondant."""
        cible = {
            "Ziskbit.lnk": DOSSIER_RACINE / "lanceur" / "ziskbit-launcher.py",
            "Ziskbit - Panneau du bureau.lnk": Path(__file__).with_name("ziskbit-panel.py"),
            "Ziskbit - Gestion reseau.lnk": Path(__file__).with_name("stockage_gui.py"),
        }.get(nom)
        if cible is None or not cible.is_file():
            return False
        pythonw = sys.executable.replace("python.exe", "pythonw.exe")
        script = (
            "$l = (New-Object -ComObject WScript.Shell).CreateShortcut("
            "'%s'); $l.TargetPath = '%s'; $l.Arguments = '\"%s\"'; "
            "$l.WorkingDirectory = '%s'; $l.Save()"
            % (self._dossier_demarrage() / nom, pythonw, cible,
               str(cible.parent)))
        try:
            subprocess.run(
                ["powershell.exe", "-NoProfile", "-Command", script],
                capture_output=True, timeout=15, check=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return True
        except (OSError, subprocess.SubprocessError):
            return False

    def appliquer_demarrage(self):
        for nom, _libelle in self.RACCOURCIS_DEMARRAGE:
            voulu = self.coches_demarrage[nom].get()
            present = self._raccourci_present(nom)
            if voulu and not present:
                if not self._creer_raccourci(nom):
                    self.statut_demarrage.configure(
                        text="Impossible de créer %s." % nom, fg=DANGER)
                    return
            elif not voulu and present:
                try:
                    (self._dossier_demarrage() / nom).unlink()
                except OSError:
                    self.statut_demarrage.configure(
                        text="Impossible de retirer %s." % nom, fg=DANGER)
                    return
        self.statut_demarrage.configure(
            text="Démarrage enregistré ✓ — actif à la prochaine session.",
            fg=MUTED)

    def _carte_meteo(self, parent):
        carte = _carte(parent, "MÉTÉO DU SKIN")
        self.meteo_actuelle = tk.Label(carte.content, text=" ", bg=PANEL, fg="#4a5578",
                                       font=("Segoe UI", 9))
        self.meteo_actuelle.pack(anchor="w", pady=(4, 0))
        tk.Label(carte.content, text="Température et picto (soleil, pluie, neige…) mis à jour toutes les 10 minutes.\n"
                                     "Entrez votre code postal, puis choisissez votre commune dans la liste.",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 9), justify="left").pack(anchor="w", pady=(2, 8))
        ligne = tk.Frame(carte.content, bg=PANEL)
        ligne.pack(fill="x", pady=(0, 8))
        tk.Label(ligne, text="Code postal", bg=PANEL, fg=MUTED, font=("Segoe UI", 9)).pack(side="left")
        self.champ_cp = ttk.Entry(ligne, style="Champ.TEntry", width=12)
        self.champ_cp.pack(side="left", padx=(10, 0))
        self.champ_cp.bind("<Return>", lambda _e: self.rechercher_communes())
        PillButton(ligne, "Rechercher", self.rechercher_communes, variant="accent").pack(side="left", padx=(8, 0))
        self.liste_communes = tk.Listbox(carte.content, width=44, height=5, font=("Segoe UI", 10),
                                         bg="#ffffff", fg=TEXT, bd=0, highlightthickness=1,
                                         highlightbackground=LINE, highlightcolor=ACCENT)
        self.liste_communes.pack(anchor="w", pady=(0, 8))
        self.liste_communes.bind("<Double-Button-1>", lambda _e: self.enregistrer_meteo())
        actions = tk.Frame(carte.content, bg=PANEL)
        actions.pack(anchor="w")
        PillButton(actions, "Enregistrer cette commune", self.enregistrer_meteo, variant="primary").pack(side="left")
        self.statut_meteo = tk.Label(carte.content, text=" ", bg=PANEL, fg=MUTED,
                                     font=("Segoe UI", 9), wraplength=600, justify="left")
        self.statut_meteo.pack(anchor="w", pady=(8, 0))
        self.communes_trouvees = []
        self._afficher_meteo_actuelle()

    def _carte_notifications(self, parent):
        carte = _carte(parent, "BULLES DE NOTIFICATION WINDOWS")
        tk.Label(carte.content, text="Choisis quels services ont le droit d'afficher un ballon en bas à droite. "
                                     "Décoché = service silencieux (le service continue de fonctionner).",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 9), wraplength=620, justify="left").pack(anchor="w", pady=(4, 8))
        self.coches_notifs = {}
        config_notifs = lire_json(FICHIER_NOTIFS)
        for cle, libelle in services_notifs().items():
            var = tk.BooleanVar(value=bool(config_notifs.get(cle, True)))
            case = ttk.Checkbutton(carte.content, text=libelle, variable=var)
            case.pack(anchor="w", pady=1)
            self.coches_notifs[cle] = var
        actions_notifs = tk.Frame(carte.content, bg=PANEL)
        actions_notifs.pack(anchor="w", pady=(8, 0))
        PillButton(actions_notifs, "Enregistrer", self.enregistrer_notifs, variant="primary").pack(side="left")
        PillButton(actions_notifs, "Tester une bulle", self.tester_notifs, variant="retro").pack(side="left", padx=(8, 0))
        self.statut_notifs = tk.Label(carte.content, text=" ", bg=PANEL, fg=MUTED,
                                      font=("Segoe UI", 9), wraplength=600, justify="left")
        self.statut_notifs.pack(anchor="w", pady=(8, 0))

    # ------------------------------------------------------------------
    #  Page Appareils
    # ------------------------------------------------------------------

    def _page_appareils(self):
        hote, page = self._nouvelle_page()
        self._entete_categorie(page)
        self._carte_zones_boitier(page)
        self._carte_eclairage(page)
        return hote

    # Sources de l'écran du boîtier — miroir de lcd-soeyi.py (SOURCES_2_CHIFFRES
    # / SOURCES_4_CHIFFRES). Ne pas renommer les clés : ce sont celles du JSON.
    SOURCES_BOITIER_2 = (
        ("cpu_temp", "Température CPU (°C)"),
        ("gpu_temp", "Température GPU (°C)"),
        ("cpu_usage", "Utilisation CPU (%)"),
        ("gpu_usage", "Utilisation GPU (%)"),
        ("ram_usage", "Utilisation RAM (%)"),
    )
    SOURCES_BOITIER_4 = (
        ("cpu_mhz", "Fréquence CPU (MHz)"),
        ("gpu_mhz", "Fréquence GPU (MHz)"),
        ("cpu_w", "Puissance CPU (W)"),
        ("gpu_w", "Puissance GPU (W)"),
        ("ram_mo", "RAM utilisée (Mo)"),
        ("fan_rpm", "Ventilateur (RPM)"),
        ("net_down", "Réseau descendant (Mb/s)"),
        ("net_up", "Réseau montant (Mb/s)"),
        ("heure", "Heure (HH:MM)"),
    )

    def _carte_zones_boitier(self, parent):
        """Contenu des 3 zones de l'écran LCD du boîtier (lcd-soeyi.json).

        Fusion de l'outil « Écran du boîtier » (ecran-boitier_gui.py) :
        zones, case d'activation, test, journal, valeurs et état du service
        en direct (API http://127.0.0.1:8417/lcd, rafraîchie toutes les 2 s
        quand la page est affichée).
        """
        carte = _carte(parent, "ÉCRAN DU BOÎTIER")
        tk.Label(carte.content, text="L'écran LCD du boîtier affiche 3 mesures en permanence : "
                                     "2 chiffres en haut, 4 chiffres en bas à gauche et 2 chiffres "
                                     "en bas à droite. Le réglage s'applique en direct, au prochain "
                                     "rafraîchissement de l'écran.",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 9), wraplength=620,
                 justify="left").pack(anchor="w", pady=(4, 8))
        config = lire_json(FICHIER_BOITIER)
        sources_2 = [libelle for _cle, libelle in self.SOURCES_BOITIER_2]
        sources_4 = [libelle for _cle, libelle in self.SOURCES_BOITIER_4]
        libelle_vers_cle = {libelle: cle for cle, libelle in
                            self.SOURCES_BOITIER_2 + self.SOURCES_BOITIER_4}
        cle_vers_libelle = {cle: libelle for cle, libelle in
                            self.SOURCES_BOITIER_2 + self.SOURCES_BOITIER_4}

        self.case_boitier_actif = tk.BooleanVar(value=bool(config.get("actif", True)))
        ttk.Checkbutton(carte.content, text="Écran activé (sinon toutes les zones affichent 0)",
                        variable=self.case_boitier_actif).pack(anchor="w", pady=(0, 2))
        self.case_boitier_demo = tk.BooleanVar(value=bool(config.get("demo_quatre", False)))
        ttk.Checkbutton(carte.content, text="Animation décorative (défilement continu 1 ↔ 9999)",
                        variable=self.case_boitier_demo).pack(anchor="w", pady=(0, 2))

        zone_valeurs = {}
        for texte, cle, var_nom, sources, defaut in (
                ("Zone haute (2 chiffres)", "haut", "var_boitier_haut", sources_2,
                 "Température CPU (°C)"),
                ("Bas-gauche (4 chiffres)", "quatre", "var_boitier_quatre", sources_4,
                 "Fréquence CPU (MHz)"),
                ("Bas-droite (2 chiffres)", "bas", "var_boitier_bas", sources_2,
                 "Température GPU (°C)")):
            rangee = tk.Frame(carte.content, bg=PANEL)
            rangee.pack(anchor="w", pady=2)
            tk.Label(rangee, text=texte, bg=PANEL, fg=MUTED,
                     font=("Segoe UI", 9), width=22, anchor="w").pack(side="left")
            var = tk.StringVar(value=cle_vers_libelle.get(config.get(cle), defaut))
            setattr(self, var_nom, var)
            ttk.Combobox(rangee, textvariable=var, state="readonly",
                         values=sources, width=26).pack(side="left")
            valeur = tk.Label(rangee, text="—", bg=PANEL, fg=TEXT,
                              font=("Segoe UI", 9, "bold"), width=8, anchor="e")
            valeur.pack(side="left", padx=(12, 0))
            zone_valeurs[cle] = valeur

        vitesse_presets = (("Rapide (500 ms)", 0.5), ("Rapide (1 s)", 1.0),
                           ("Normal (3 s)", 3.0), ("Normal (5 s)", 5.0),
                           ("Calme (10 s)", 10.0), ("Très calme (20 s)", 20.0))
        try:
            intervalle_actuel = float(config.get("intervalle_mesures", 10.0))
        except (TypeError, ValueError):
            intervalle_actuel = 10.0
        correspondances_vitesse = dict(vitesse_presets)
        libelles_vitesse = [t for t, _s in vitesse_presets]
        courant_vitesse = next((t for t, s in vitesse_presets
                                if abs(s - intervalle_actuel) < 0.01), None)
        if courant_vitesse is None:
            courant_vitesse = "Personnalisé (%g s)" % intervalle_actuel
            libelles_vitesse.append(courant_vitesse)
            correspondances_vitesse[courant_vitesse] = intervalle_actuel
        rangee_vitesse = tk.Frame(carte.content, bg=PANEL)
        rangee_vitesse.pack(anchor="w", pady=2)
        tk.Label(rangee_vitesse, text="Vitesse de rafraîchissement", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9), width=22, anchor="w").pack(side="left")
        self.var_boitier_vitesse = tk.StringVar(value=courant_vitesse)
        ttk.Combobox(rangee_vitesse, textvariable=self.var_boitier_vitesse, state="readonly",
                     values=libelles_vitesse, width=26).pack(side="left")

        self.etat_boitier = tk.Label(carte.content, text="", bg=PANEL, fg=MUTED,
                                     font=("Segoe UI", 8))
        self.etat_boitier.pack(anchor="w", pady=(6, 0))

        rangee_boutons = tk.Frame(carte.content, bg=PANEL)
        rangee_boutons.pack(anchor="w", pady=(10, 2))
        resultat = tk.Label(rangee_boutons, text="", bg=PANEL, fg=ui_commun.VERT,
                            font=("Segoe UI", 9))

        def appliquer():
            data = lire_json(FICHIER_BOITIER)
            data["actif"] = bool(self.case_boitier_actif.get())
            data["intervalle_mesures"] = correspondances_vitesse.get(
                self.var_boitier_vitesse.get(), 10.0)
            data["demo_quatre"] = bool(self.case_boitier_demo.get())
            for cle, var in (("haut", self.var_boitier_haut),
                             ("quatre", self.var_boitier_quatre),
                             ("bas", self.var_boitier_bas)):
                data[cle] = libelle_vers_cle.get(var.get(), "cpu_temp")
            ok = ecrire_json(FICHIER_BOITIER, data)
            resultat.config(text="Enregistré — appliqué en direct" if ok
                            else "Échec de l'enregistrement",
                            fg=ui_commun.VERT if ok else DANGER)

        def tester():
            data = lire_json(FICHIER_BOITIER)
            data["test_jusqua"] = time.time() + 5
            ecrire_json(FICHIER_BOITIER, data)
            resultat.config(text="Test en cours (tous les 8) pendant 5 s",
                            fg=ui_commun.VERT)

        def journal():
            fichier = Path(os.environ.get("TEMP", str(Path.home()))) / "ziskbit-lcd-soeyi.log"
            if fichier.exists():
                subprocess.Popen(["notepad.exe", str(fichier)])
            else:
                messagebox.showinfo(
                    "Ziskbit · Écran du boîtier",
                    "Le journal n'existe pas encore : l'écran n'a jamais tourné.")

        PillButton(rangee_boutons, "Appliquer", appliquer, "accent").pack(side="left")
        PillButton(rangee_boutons, "Test (tous les 8)", tester, "quiet").pack(
            side="left", padx=(8, 0))
        PillButton(rangee_boutons, "Journal", journal, "quiet").pack(
            side="left", padx=(8, 0))
        resultat.pack(side="left", padx=(12, 0))

        # Valeurs et état du service en direct (2 s), seulement si affichée.
        def rafraichir_boitier():
            try:
                if carte.winfo_ismapped():
                    try:
                        with urllib.request.urlopen("http://127.0.0.1:8417/lcd",
                                                    timeout=1.5) as reponse:
                            etat = json.loads(reponse.read().decode("utf-8"))
                    except Exception:
                        etat = None
                    if etat is None:
                        self.etat_boitier.config(text="Service Surveillance LCD arrêté",
                                                 fg=MUTED)
                    elif etat.get("absent"):
                        self.etat_boitier.config(text="Écran non détecté sur ce PC",
                                                 fg=MUTED)
                    elif etat.get("connecte") and etat.get("ecriture_ok", False):
                        self.etat_boitier.config(
                            text="Connecté — dernière trame %s" % etat.get("derniere", ""),
                            fg=ui_commun.VERT)
                    else:
                        self.etat_boitier.config(text="Écran présent mais écriture en échec",
                                                 fg="#a07637")
                    mesures = (etat or {}).get("mesures", {})
                    for cle, etiquette in zone_valeurs.items():
                        valeur = mesures.get(lire_json(FICHIER_BOITIER).get(cle))
                        if isinstance(valeur, (int, float)):
                            etiquette.config(text="%g" % valeur, fg=TEXT)
                        else:
                            etiquette.config(text="—", fg=MUTED)
            finally:
                self.root.after(2000, rafraichir_boitier)

        self.root.after(2000, rafraichir_boitier)

    def _carte_eclairage(self, parent):
        """Préréglages de blancs et état au démarrage (lampe.json → lampe.py).

        lampe.py embarquait ces valeurs en dur (WHITES, ETAT_LUMIERE) ;
        il les lit désormais dans lampe.json, écrites ici.
        """
        carte = _carte(parent, "ÉCLAIRAGE")
        tk.Label(carte.content, text="Les préréglages de blancs « Travail » et « Normal » (voix, "
                                     "panneau, contrôles mappés) et la luminosité appliquée au "
                                     "démarrage. S'appliquent à la prochaine commande lumière.",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 9), wraplength=620,
                 justify="left").pack(anchor="w", pady=(4, 8))
        prefs = lire_json(FICHIER_LAMPE)
        blancs = prefs.get("blancs") or {}
        demarrage = prefs.get("demarrage") or {}

        def valeur_blanc(nom, index, defaut):
            valeurs = blancs.get(nom)
            try:
                return max(0, min(100, int(valeurs[index])))
            except (TypeError, ValueError, IndexError):
                return defaut

        def valeur_demarrage(cle, defaut):
            try:
                return max(0, min(100, int(demarrage.get(cle, defaut))))
            except (TypeError, ValueError):
                return defaut

        self.champ_blancs = {}
        grille = tk.Frame(carte.content, bg=PANEL)
        grille.pack(fill="x")
        lignes = (
            ("Travail — luminosité (%)", "travail", 0, valeur_blanc("travail", 0, 90)),
            ("Travail — température (%)", "travail", 1, valeur_blanc("travail", 1, 80)),
            ("Normal — luminosité (%)", "normal", 0, valeur_blanc("normal", 0, 100)),
            ("Normal — température (%)", "normal", 1, valeur_blanc("normal", 1, 50)),
            ("Au démarrage — luminosité (%)", "demarrage", None,
             valeur_demarrage("luminosite", 70)),
        )
        for rangee, (libelle, nom, index, valeur) in enumerate(lignes):
            tk.Label(grille, text=libelle, bg=PANEL, fg=MUTED,
                     font=("Segoe UI", 9)).grid(row=rangee, column=0, sticky="w", pady=1)
            champ = ttk.Entry(grille, style="Champ.TEntry", width=6)
            champ.grid(row=rangee, column=1, sticky="w", padx=(10, 0))
            champ.insert(0, str(valeur))
            self.champ_blancs[(nom, index)] = champ
        tk.Label(grille, text="Température : 0 = blanc froid, 100 = blanc chaud.",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 8)).grid(
            row=len(lignes), column=0, columnspan=2, sticky="w", pady=(4, 0))

        rangee_boutons = tk.Frame(carte.content, bg=PANEL)
        rangee_boutons.pack(anchor="w", pady=(10, 2))
        resultat = tk.Label(rangee_boutons, text="", bg=PANEL, fg=ui_commun.VERT,
                            font=("Segoe UI", 9))

        def appliquer():
            data = lire_json(FICHIER_LAMPE)
            try:
                travail = [int(self.champ_blancs[("travail", 0)].get()),
                           int(self.champ_blancs[("travail", 1)].get())]
                normal = [int(self.champ_blancs[("normal", 0)].get()),
                          int(self.champ_blancs[("normal", 1)].get())]
                dem = int(self.champ_blancs[("demarrage", None)].get())
            except ValueError:
                resultat.config(text="Valeurs invalides : nombres entiers attendus",
                                fg=DANGER)
                return
            data["blancs"] = {"travail": [max(0, min(100, travail[0])),
                                          max(0, min(100, travail[1]))],
                              "normal": [max(0, min(100, normal[0])),
                                         max(0, min(100, normal[1]))]}
            data["demarrage"] = {"luminosite": max(0, min(100, dem)),
                                 "temperature": (data.get("demarrage") or {}).get(
                                     "temperature", 50)}
            ok = ecrire_json(FICHIER_LAMPE, data)
            resultat.config(text="Enregistré — appliqué à la prochaine commande lumière" if ok
                            else "Échec de l'enregistrement",
                            fg=ui_commun.VERT if ok else DANGER)

        PillButton(rangee_boutons, "Appliquer", appliquer, "accent").pack(side="left")
        resultat.pack(side="left", padx=(12, 0))

        # --- Ambilight : lampes qui suivent les couleurs de l'écran -------
        tk.Label(carte.content, text="AMBILIGHT (LAMPES QUI SUIVENT L'ÉCRAN)",
                 bg=PANEL, fg=TEXT, font=("Segoe UI Semibold", 9)).pack(
            anchor="w", pady=(14, 0))
        tk.Label(carte.content, text="Réglages du rendu (ambilight.json). Le placement des lampes "
                                     "autour de l'écran et l'écran source se règlent dans le volet "
                                     "Lumière, qui a aussi ces curseurs (bouton Réglages). "
                                     "S'applique au prochain démarrage de l'ambilight.",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 9), wraplength=620,
                 justify="left").pack(anchor="w", pady=(2, 6))
        amb = lire_json(FICHIER_AMBILIGHT)

        def valeur_ambi(cle, defaut, mini, maxi):
            try:
                return max(mini, min(maxi, float(amb.get(cle, defaut))))
            except (TypeError, ValueError):
                return defaut

        grille_ambi = tk.Frame(carte.content, bg=PANEL)
        grille_ambi.pack(fill="x")
        champs_ambi = {}
        lignes_ambi = (
            ("Luminosité des lampes (% du max)", "luminosite",
             round(valeur_ambi("luminosite", 0.65, 0.05, 1.0) * 100)),
            ("Blanc max (%)", "blanc_max",
             int(valeur_ambi("blanc_max", 5, 1, 100))),
            ("Lissage (0 = brut qui clignote, 1 = figé)", "lissage",
             valeur_ambi("lissage", 0.30, 0.0, 1.0)),
            ("Mesures par seconde", "fps",
             int(valeur_ambi("fps", 12, 1, 60))),
            ("Écran suivi (1 = principal)", "ecran",
             int(valeur_ambi("ecran", 1, 1, 8))),
        )
        for rangee, (libelle, cle, valeur) in enumerate(lignes_ambi):
            tk.Label(grille_ambi, text=libelle, bg=PANEL, fg=MUTED,
                     font=("Segoe UI", 9)).grid(row=rangee, column=0, sticky="w", pady=1)
            champ = ttk.Entry(grille_ambi, style="Champ.TEntry", width=7)
            champ.grid(row=rangee, column=1, sticky="w", padx=(10, 0))
            champ.insert(0, str(valeur))
            champs_ambi[cle] = champ

        case_blanches = tk.BooleanVar(value=bool(amb.get("lumieres_blanches", False)))
        ttk.Checkbutton(carte.content, text="Activer lumière blanches (attention, risque de flashs)",
                        variable=case_blanches).pack(anchor="w", pady=(6, 0))

        rangee_ambi = tk.Frame(carte.content, bg=PANEL)
        rangee_ambi.pack(anchor="w", pady=(10, 2))
        resultat_ambi = tk.Label(rangee_ambi, text="", bg=PANEL, fg=ui_commun.VERT,
                                 font=("Segoe UI", 9))

        def appliquer_ambilight():
            data = lire_json(FICHIER_AMBILIGHT)
            try:
                lum = int(champs_ambi["luminosite"].get())
                blanc = int(champs_ambi["blanc_max"].get())
                lis = float(champs_ambi["lissage"].get())
                fps = int(champs_ambi["fps"].get())
                ecr = int(champs_ambi["ecran"].get())
            except ValueError:
                resultat_ambi.config(text="Valeurs invalides", fg=DANGER)
                return
            data["luminosite"] = max(0.05, min(1.0, lum / 100.0))
            data["blanc_max"] = max(1, min(100, blanc))
            data["lumieres_blanches"] = bool(case_blanches.get())
            data["lissage"] = max(0.0, min(1.0, lis))
            data["fps"] = max(1, min(60, fps))
            data["ecran"] = max(1, min(8, ecr))
            ok = ecrire_json(FICHIER_AMBILIGHT, data)
            resultat_ambi.config(text="Enregistré — appliqué au prochain démarrage de l'ambilight"
                                 if ok else "Échec de l'enregistrement",
                                 fg=ui_commun.VERT if ok else DANGER)

        PillButton(rangee_ambi, "Appliquer", appliquer_ambilight, "accent").pack(side="left")
        resultat_ambi.pack(side="left", padx=(12, 0))

    # ------------------------------------------------------------------
    #  Page Caméra & surveillance
    # ------------------------------------------------------------------

    def _page_camera(self):
        hote, page = self._nouvelle_page()
        self._entete_categorie(page)
        self._carte_identifiants_camera(page)
        self._carte_camera(page)
        self._carte_animaux(page)
        self._carte_captures(page)
        return hote

    def _carte_animaux(self, parent):
        """Réglages de la reconnaissance des animaux du service caméra."""
        carte = _carte(parent, "RECONNAISSANCE DES ANIMAUX")
        tk.Label(carte.content, text="La caméra distingue personnes, animaux et véhicules. "
                                     "Les clips d'animaux vont dans le sous-dossier « animaux », avec "
                                     "l'espèce reconnue dans le nom du fichier quand elle est connue.",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 9), wraplength=620,
                 justify="left").pack(anchor="w", pady=(4, 8))
        config = lire_json(FICHIER_CAMERA)
        self.case_animaux_actif = tk.BooleanVar(value=bool(config.get("animaux_actif", True)))
        self.case_animaux_especes = tk.BooleanVar(value=bool(config.get("animaux_especes", True)))
        self.case_animaux_araignees = tk.BooleanVar(value=bool(config.get("animaux_araignees", True)))
        ttk.Checkbutton(carte.content, text="Détecter les animaux (chien, chat, oiseau…)",
                        variable=self.case_animaux_actif).pack(anchor="w", pady=1)
        ttk.Checkbutton(carte.content, text="Reconnaître l'espèce (races de chiens et de chats, oiseaux, araignées)",
                        variable=self.case_animaux_especes).pack(anchor="w", pady=1)
        ttk.Checkbutton(carte.content, text="Clips d'araignées (gros plan de mouvement sans objet connu — "
                                            "nécessite la reconnaissance d'espèce)",
                        variable=self.case_animaux_araignees).pack(anchor="w", pady=1)
        grille = tk.Frame(carte.content, bg=PANEL)
        grille.pack(fill="x", pady=(8, 0))
        tk.Label(grille, text="Taille minimale d'un animal (% de l'image)", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).grid(row=0, column=0, sticky="w")
        self.champ_taille_animal = ttk.Entry(grille, style="Champ.TEntry", width=6)
        self.champ_taille_animal.grid(row=0, column=1, sticky="w", padx=(10, 0))
        self.champ_taille_animal.insert(0, str(config.get("taille_animal_min", 5)))
        tk.Label(grille, text="Montre uniquement les animaux assez proches (anti-fausses détections au loin)",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 8)).grid(row=1, column=0, columnspan=2, sticky="w")
        tk.Label(grille, text="Confiance de détection (0.20 – 0.80)", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).grid(row=2, column=0, sticky="w", pady=(6, 0))
        self.champ_confiance = ttk.Entry(grille, style="Champ.TEntry", width=6)
        self.champ_confiance.grid(row=2, column=1, sticky="w", padx=(10, 0), pady=(6, 0))
        self.champ_confiance.insert(0, str(config.get("confiance_detection", 0.45)))
        tk.Label(grille, text="Bas pour tout détecter (risque de fausses alertes), haut pour ne garder que l'évident",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 8)).grid(row=3, column=0, columnspan=2, sticky="w")
        actions = tk.Frame(carte.content, bg=PANEL)
        actions.pack(anchor="w", pady=(10, 0))
        PillButton(actions, "Appliquer (redémarre la surveillance)",
                   self.appliquer_animaux, variant="primary").pack(side="left")
        self.statut_animaux = tk.Label(carte.content, text=" ", bg=PANEL, fg=MUTED,
                                       font=("Segoe UI", 9), wraplength=600, justify="left")
        self.statut_animaux.pack(anchor="w", pady=(8, 0))

    def appliquer_animaux(self):
        """Enregistre les options animales puis redémarre la surveillance
        (le service lit sa configuration au démarrage seulement)."""
        try:
            taille = max(1, min(30, int(self.champ_taille_animal.get())))
        except ValueError:
            self.statut_animaux.configure(text="Taille minimale invalide (nombre entier).", fg=DANGER)
            return
        try:
            confiance = float(self.champ_confiance.get().replace(",", "."))
            if not 0.20 <= confiance <= 0.80:
                raise ValueError
        except ValueError:
            self.statut_animaux.configure(text="Confiance invalide (nombre entre 0.20 et 0.80).", fg=DANGER)
            return
        config = lire_json(FICHIER_CAMERA)
        config["animaux_actif"] = bool(self.case_animaux_actif.get())
        config["animaux_especes"] = bool(self.case_animaux_especes.get())
        config["animaux_araignees"] = bool(self.case_animaux_araignees.get())
        config["taille_animal_min"] = taille
        config["confiance_detection"] = confiance
        if not ecrire_json(FICHIER_CAMERA, config):
            self.statut_animaux.configure(text="Écriture de camera-surveillance.json impossible.", fg=DANGER)
            return
        self.statut_animaux.configure(text="Options enregistrées ✓ — application en cours…", fg=MUTED)
        # Redémarrage du service pour appliquer (même mécanique que la
        # surveillance : arrêt propre puis démarrage via le superviseur).
        threading.Thread(target=self._appliquer_camera,
                         args=(bool(config.get("actif", True)),),
                         daemon=True).start()

    def _carte_camera(self, parent):
        carte = _carte(parent, "SURVEILLANCE CAMÉRA IP")
        tk.Label(carte.content, text="Enregistre des clips vidéo quand la caméra du portail voit une personne, "
                                     "un animal, ou un véhicule arrêté. Une voiture qui passe ne déclenche rien. "
                                     "Les clips plus vieux que la durée de conservation sont supprimés automatiquement.",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 9), wraplength=620, justify="left").pack(anchor="w", pady=(4, 8))
        config_camera = lire_json(FICHIER_CAMERA)
        self.case_camera_active = tk.BooleanVar(value=bool(config_camera.get("actif", True)))
        ttk.Checkbutton(carte.content, text="Activer la surveillance (le service enregistre les clips)",
                        variable=self.case_camera_active).pack(anchor="w", pady=(0, 6))
        lignes_cam = tk.Frame(carte.content, bg=PANEL)
        lignes_cam.pack(fill="x")
        lignes_cam.columnconfigure(1, weight=1)
        tk.Label(lignes_cam, text="Flux caméra", bg=PANEL, fg=MUTED, font=("Segoe UI", 9)).grid(row=0, column=0, sticky="w")
        self.champ_flux = ttk.Entry(lignes_cam, style="Champ.TEntry")
        self.champ_flux.grid(row=0, column=1, sticky="we", padx=(10, 0), pady=2)
        self.champ_flux.insert(0, str(config_camera.get("stream_url", "rtsp://192.168.1.XXX:554/11")))
        tk.Label(lignes_cam, text="Dossier clips", bg=PANEL, fg=MUTED, font=("Segoe UI", 9)).grid(row=1, column=0, sticky="w")
        self.champ_dossier = ttk.Entry(lignes_cam, style="Champ.TEntry")
        self.champ_dossier.grid(row=1, column=1, sticky="we", padx=(10, 0), pady=2)
        self.champ_dossier.insert(0, str(config_camera.get("dossier", "")))
        tk.Label(lignes_cam, text="Vide = dossier par défaut (%LOCALAPPDATA%\\Ziskbit\\camera)",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 8)).grid(row=2, column=1, sticky="w", padx=(10, 0))
        tk.Label(lignes_cam, text="Sensibilité (1-20)", bg=PANEL, fg=MUTED, font=("Segoe UI", 9)).grid(row=3, column=0, sticky="w")
        self.champ_sensibilite = ttk.Entry(lignes_cam, style="Champ.TEntry", width=8)
        self.champ_sensibilite.grid(row=3, column=1, sticky="w", padx=(10, 0), pady=2)
        self.champ_sensibilite.insert(0, str(config_camera.get("sensibilite", 6)))
        tk.Label(lignes_cam, text="1 = détecte tout, 20 = ne détecte que les gros mouvements",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 8)).grid(row=4, column=1, sticky="w", padx=(10, 0))
        tk.Label(lignes_cam, text="Voiture arrêtée depuis (s)", bg=PANEL, fg=MUTED, font=("Segoe UI", 9)).grid(row=5, column=0, sticky="w")
        self.champ_seuil_vehicule = ttk.Entry(lignes_cam, style="Champ.TEntry", width=8)
        self.champ_seuil_vehicule.grid(row=5, column=1, sticky="w", padx=(10, 0), pady=2)
        self.champ_seuil_vehicule.insert(0, str(config_camera.get("seuil_arret_vehicule", 6)))
        tk.Label(lignes_cam, text="Durée d'un véhicule présent avant enregistrement (une qui passe ne compte pas)",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 8)).grid(row=6, column=1, sticky="w", padx=(10, 0))
        tk.Label(lignes_cam, text="Poursuite après (s)", bg=PANEL, fg=MUTED, font=("Segoe UI", 9)).grid(row=7, column=0, sticky="w")
        self.champ_apres = ttk.Entry(lignes_cam, style="Champ.TEntry", width=8)
        self.champ_apres.grid(row=7, column=1, sticky="w", padx=(10, 0), pady=2)
        self.champ_apres.insert(0, str(config_camera.get("apres_secondes", 6)))
        tk.Label(lignes_cam, text="Le clip continue encore ce temps après la dernière détection",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 8)).grid(row=8, column=1, sticky="w", padx=(10, 0))
        tk.Label(lignes_cam, text="Conservation (jours)", bg=PANEL, fg=MUTED, font=("Segoe UI", 9)).grid(row=9, column=0, sticky="w")
        self.champ_conservation = ttk.Entry(lignes_cam, style="Champ.TEntry", width=8)
        self.champ_conservation.grid(row=9, column=1, sticky="w", padx=(10, 0), pady=2)
        self.champ_conservation.insert(0, str(config_camera.get("jours_conservation", 7)))
        tk.Label(lignes_cam, text="Au-delà, les clips les plus anciens sont supprimés",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 8)).grid(row=10, column=1, sticky="w", padx=(10, 0))
        tk.Label(lignes_cam, text="Taille max (Mo)", bg=PANEL, fg=MUTED, font=("Segoe UI", 9)).grid(row=11, column=0, sticky="w")
        self.champ_taille = ttk.Entry(lignes_cam, style="Champ.TEntry", width=8)
        self.champ_taille.grid(row=11, column=1, sticky="w", padx=(10, 0), pady=2)
        self.champ_taille.insert(0, str(config_camera.get("taille_max_mo", 2048)))
        tk.Label(lignes_cam, text="Au-delà, les clips les plus anciens sont supprimés",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 8)).grid(row=12, column=1, sticky="w", padx=(10, 0))
        actions_cam = tk.Frame(carte.content, bg=PANEL)
        actions_cam.pack(anchor="w", pady=(10, 0))
        PillButton(actions_cam, "Enregistrer", self.enregistrer_camera, variant="primary").pack(side="left")
        PillButton(actions_cam, "Tester le flux", self.tester_flux_camera, variant="retro").pack(side="left", padx=(8, 0))
        PillButton(actions_cam, "Démarrer maintenant", self.demarrer_camera, variant="quiet").pack(side="left", padx=(8, 0))
        PillButton(actions_cam, "Arrêter", self.arreter_camera, variant="quiet").pack(side="left", padx=(8, 0))
        self.statut_camera = tk.Label(carte.content, text=" ", bg=PANEL, fg=MUTED,
                                      font=("Segoe UI", 9), wraplength=600, justify="left")
        self.statut_camera.pack(anchor="w", pady=(8, 0))

    def _carte_identifiants_camera(self, parent):
        carte = _carte(parent, "IDENTIFIANTS DE LA CAMÉRA")
        chemin = (securite.CHEMIN_CREDS_CAMERA
                  if securite is not None else None)
        etat = " "
        if chemin is not None and chemin.is_file():
            try:
                modifie = time.strftime("%d/%m/%Y %H:%M",
                                        time.localtime(chemin.stat().st_mtime))
                etat = ("Identifiants enregistrés et chiffrés DPAPI pour ce "
                        "compte Windows (le %s). Ils ne sont jamais écrits "
                        "dans les fichiers de configuration." % modifie)
            except OSError:
                etat = "Identifiants enregistrés (chiffrés DPAPI)."
        else:
            etat = ("Aucun identifiant enregistré : si la caméra en exige, "
                    "le flux ne peut pas s'ouvrir.")
        self.etat_identifiants = tk.Label(carte.content, text=etat, bg=PANEL,
                                          fg=MUTED, font=("Segoe UI", 9),
                                          wraplength=620, justify="left")
        self.etat_identifiants.pack(anchor="w", pady=(4, 8))
        ligne_ident = tk.Frame(carte.content, bg=PANEL)
        ligne_ident.pack(fill="x", pady=(0, 6))
        tk.Label(ligne_ident, text="Utilisateur", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).pack(side="left")
        self.champ_utilisateur_camera = ttk.Entry(ligne_ident,
                                                  style="Champ.TEntry", width=22)
        self.champ_utilisateur_camera.pack(side="left", padx=(10, 0))
        tk.Label(ligne_ident, text="Mot de passe", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).pack(side="left", padx=(16, 0))
        self.champ_motdepasse_camera = ttk.Entry(ligne_ident,
                                                 style="Champ.TEntry", width=22,
                                                 show="•")
        self.champ_motdepasse_camera.pack(side="left", padx=(10, 0))
        actions_ident = tk.Frame(carte.content, bg=PANEL)
        actions_ident.pack(anchor="w")
        PillButton(actions_ident, "Enregistrer (chiffré DPAPI)",
                   self.enregistrer_identifiants_camera,
                   variant="primary").pack(side="left")

    def enregistrer_identifiants_camera(self):
        utilisateur = self.champ_utilisateur_camera.get().strip()
        mot_de_passe = self.champ_motdepasse_camera.get()
        if not utilisateur:
            self.etat_identifiants.configure(
                text="Un nom d'utilisateur est requis (souvent « admin »).",
                fg=DANGER)
            return
        if not mot_de_passe:
            self.etat_identifiants.configure(
                text="Le mot de passe est vide : entrez celui de la caméra "
                     "(ou laissez les identifiants actifs).", fg=DANGER)
            return
        try:
            chemin = securite.enregistrer_identifiants_camera(
                utilisateur, mot_de_passe)
        except (OSError, ValueError) as exc:
            self.etat_identifiants.configure(
                text="Enregistrement impossible : " + str(exc), fg=DANGER)
            return
        self.champ_motdepasse_camera.delete(0, "end")
        self.etat_identifiants.configure(
            text="Identifiants enregistrés ✓ — chiffrés DPAPI pour ce compte "
                 "Windows (%s). La fenêtre caméra du lanceur les utilisera "
                 "automatiquement." % chemin.name, fg=MUTED)

    def _carte_captures(self, parent):
        carte = _carte(parent, "CLIPS ENREGISTRÉS")
        tk.Label(carte.content, text="Les clips de détection arrivent dans le dossier réglé "
                                     "ci-dessus (par défaut %LOCALAPPDATA%\\Ziskbit\\camera). "
                                     "Les clips d'animaux vont dans un sous-dossier « animaux ».",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 9), wraplength=620,
                 justify="left").pack(anchor="w", pady=(4, 8))
        PillButton(carte.content, "Ouvrir le dossier des captures",
                   self.ouvrir_captures, variant="accent").pack(side="left")
        PillButton(carte.content, "Vider les clips",
                   self.vider_captures, variant="danger").pack(side="left", padx=(8, 0))

    def vider_captures(self):
        """Supprime tous les clips (surveillance + animaux) après
        confirmation : la conservation automatique fait le reste en
        temps normal, ceci sert à repartir de zéro."""
        config = lire_json(FICHIER_CAMERA)
        dossier = str(config.get("dossier") or "") or str(DOSSIER_CONFIG / "camera")
        if not messagebox.askyesno(
                "Ziskbit · Caméra",
                "Supprimer TOUS les clips enregistrés (animaux compris) "
                "dans :\n%s\n\nCette action est définitive." % dossier,
                icon="warning"):
            return
        supprimes, echecs = 0, 0
        for racine, _dossiers, fichiers in os.walk(dossier):
            for nom in fichiers:
                if nom.lower().endswith((".mp4", ".avi", ".mkv", ".mov")):
                    try:
                        os.remove(os.path.join(racine, nom))
                        supprimes += 1
                    except OSError:
                        echecs += 1
        if echecs:
            messagebox.showwarning("Ziskbit · Caméra",
                                   "%d clip(s) supprimé(s), %d en échec "
                                   "(fichier en cours d'écriture ?)."
                                   % (supprimes, echecs))
        else:
            messagebox.showinfo("Ziskbit · Caméra",
                                "%d clip(s) supprimé(s)." % supprimes)

    def ouvrir_captures(self):
        config = lire_json(FICHIER_CAMERA)
        dossier = str(config.get("dossier") or "")
        if not dossier or not os.path.isdir(dossier):
            dossier = str(DOSSIER_CONFIG / "camera")
            if not os.path.isdir(dossier):
                try:
                    os.makedirs(dossier)
                except OSError:
                    dossier = str(DOSSIER_CONFIG)
        try:
            os.startfile(dossier)
        except OSError as exc:
            messagebox.showerror("Ziskbit", "Ouverture impossible : " + erreurs.court(exc))

    # ------------------------------------------------------------------
    #  Page Réseau : réveil serveur
    # ------------------------------------------------------------------

    def _page_reseau(self):
        hote, page = self._nouvelle_page()
        self._entete_categorie(page)
        carte = _carte(page, "RÉVEIL SERVEUR (WAKE-ON-LAN)")
        tk.Label(carte.content, text="Adresse MAC de la carte réseau du PC serveur (voir ipconfig /all sur le serveur). "
                                     "Mémorisée une fois, le bouton « ⚡ Réveil serveur » du volet réseau n'en demandera plus.",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 9), wraplength=620, justify="left").pack(anchor="w", pady=(4, 8))
        ligne_mac = tk.Frame(carte.content, bg=PANEL)
        ligne_mac.pack(fill="x", pady=(0, 6))
        tk.Label(ligne_mac, text="Adresse MAC", bg=PANEL, fg=MUTED, font=("Segoe UI", 9)).pack(side="left")
        self.champ_mac = ttk.Entry(ligne_mac, style="Champ.TEntry")
        self.champ_mac.pack(side="left", fill="x", expand=True, padx=(10, 0))
        config = lire_json(FICHIER_STOCKAGE)
        if config.get("wol_mac"):
            self.champ_mac.insert(0, config["wol_mac"])
        ligne_diff = tk.Frame(carte.content, bg=PANEL)
        ligne_diff.pack(fill="x", pady=(0, 8))
        tk.Label(ligne_diff, text="Diffusion", bg=PANEL, fg=MUTED, font=("Segoe UI", 9)).pack(side="left")
        self.champ_diffusion = ttk.Entry(ligne_diff, style="Champ.TEntry", width=18)
        self.champ_diffusion.pack(side="left", padx=(10, 0))
        self.champ_diffusion.insert(0, str(config.get("wol_broadcast", "255.255.255.255")))
        actions_reveil = tk.Frame(carte.content, bg=PANEL)
        actions_reveil.pack(anchor="w")
        PillButton(actions_reveil, "Enregistrer", self.enregistrer_reveil, variant="primary").pack(side="left")
        PillButton(actions_reveil, "⚡ Tester le réveil", self.tester_reveil, variant="retro").pack(side="left", padx=(8, 0))
        self.statut_reveil = tk.Label(carte.content, text=" ", bg=PANEL, fg=MUTED,
                                      font=("Segoe UI", 9), wraplength=600, justify="left")
        self.statut_reveil.pack(anchor="w", pady=(8, 0))
        self._carte_alertes_disques(page)
        return hote

    def _carte_alertes_disques(self, parent):
        """Seuil de l'alerte « disque presque plein » (ballon Windows).
        Lu par le service stockage à chaque mesure : appliqué à chaud."""
        carte = _carte(parent, "ALERTES DISQUES PLEINS")
        tk.Label(carte.content, text="Un ballon Windows prévient quand un disque "
                                     "surveillé (gestion réseau) dépasse ce taux de "
                                     "remplissage. Appliqué immédiatement, sans "
                                     "redémarrage.",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 9), wraplength=620,
                 justify="left").pack(anchor="w", pady=(4, 8))
        ligne = tk.Frame(carte.content, bg=PANEL)
        ligne.pack(fill="x")
        tk.Label(ligne, text="Seuil d'alerte (%)", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).pack(side="left")
        self.champ_seuil_disque = ttk.Entry(ligne, style="Champ.TEntry", width=6)
        self.champ_seuil_disque.pack(side="left", padx=(10, 0))
        config = lire_json(FICHIER_STOCKAGE)
        self.champ_seuil_disque.insert(0, str(config.get("seuil_alerte", 95)))
        PillButton(ligne, "Enregistrer", self.enregistrer_seuil_disque,
                   variant="primary").pack(side="left", padx=(10, 0))
        self.statut_seuil_disque = tk.Label(carte.content, text=" ", bg=PANEL,
                                            fg=MUTED, font=("Segoe UI", 9))
        self.statut_seuil_disque.pack(anchor="w", pady=(8, 0))

    def enregistrer_seuil_disque(self):
        try:
            seuil = max(50, min(100, int(self.champ_seuil_disque.get())))
        except ValueError:
            self.statut_seuil_disque.configure(
                text="Entrez un nombre entre 50 et 100.", fg=DANGER)
            return
        config = lire_json(FICHIER_STOCKAGE)
        config["seuil_alerte"] = seuil
        if not ecrire_json(FICHIER_STOCKAGE, config):
            self.statut_seuil_disque.configure(
                text="Écriture du fichier stockage.json impossible.", fg=DANGER)
            return
        self.champ_seuil_disque.delete(0, "end")
        self.champ_seuil_disque.insert(0, str(seuil))
        self.statut_seuil_disque.configure(
            text="Seuil enregistré ✓ — appliqué dès la prochaine mesure.",
            fg=MUTED)

    # ------------------------------------------------------------------
    #  Page Média
    # ------------------------------------------------------------------

    def _page_media(self):
        hote, page = self._nouvelle_page()
        self._entete_categorie(page)
        self._carte_videos(page)
        self._carte_photos(page)
        return hote

    def _carte_videos(self, parent):
        """Réglages des vidéos Discord (videosdiscord.json, partagés avec le volet)."""
        carte = _carte(parent, "VIDÉOS DISCORD")
        tk.Label(carte.content, text="Compression des vidéos vers une taille adaptée à l'envoi "
                                     "Discord. Réglages partagés avec le volet Vidéos Discord.",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 9), wraplength=620,
                 justify="left").pack(anchor="w", pady=(4, 8))
        config = lire_json(FICHIER_VIDEOS)
        grille = tk.Frame(carte.content, bg=PANEL)
        grille.pack(fill="x")
        tk.Label(grille, text="Taille visée du fichier (Mo)", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).grid(row=0, column=0, sticky="w", pady=1)
        champ_taille = ttk.Entry(grille, style="Champ.TEntry", width=7)
        champ_taille.grid(row=0, column=1, sticky="w", padx=(10, 0))
        champ_taille.insert(0, str(config.get("taille_mo", 25)))
        tk.Label(grille, text="Dossier ouvert par défaut (vidéos du téléphone exportées)",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 9)).grid(row=1, column=0, sticky="w", pady=1)
        champ_dossier = ttk.Entry(grille, style="Champ.TEntry", width=48)
        champ_dossier.grid(row=1, column=1, sticky="w", padx=(10, 0))
        champ_dossier.insert(0, str(config.get("dossier", "")))

        rangee_boutons = tk.Frame(carte.content, bg=PANEL)
        rangee_boutons.pack(anchor="w", pady=(10, 2))
        resultat = tk.Label(rangee_boutons, text="", bg=PANEL, fg=ui_commun.VERT,
                            font=("Segoe UI", 9))

        def appliquer():
            try:
                taille = int(champ_taille.get())
            except ValueError:
                resultat.config(text="Taille invalide : nombre entier attendu (Mo)", fg=DANGER)
                return
            data = lire_json(FICHIER_VIDEOS)
            data["taille_mo"] = max(1, min(2000, taille))
            data["dossier"] = champ_dossier.get().strip()
            ok = ecrire_json(FICHIER_VIDEOS, data)
            resultat.config(text="Enregistré" if ok else "Échec de l'enregistrement",
                            fg=ui_commun.VERT if ok else DANGER)

        PillButton(rangee_boutons, "Appliquer", appliquer, "accent").pack(side="left")
        PillButton(rangee_boutons, "Ouvrir Vidéos Discord", self.ouvrir_videosdiscord,
                   "quiet").pack(side="left", padx=(8, 0))
        resultat.pack(side="left", padx=(12, 0))

    def _carte_photos(self, parent):
        """Réglages de l'import des photos (photos.json, partagé avec photos.py)."""
        carte = _carte(parent, "IMPORT DES PHOTOS")
        tk.Label(carte.content, text="Importe les photos du téléphone (dossier synchronisé par "
                                     "Syncthing), triées et renommées à la date de prise de vue.",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 9), wraplength=620,
                 justify="left").pack(anchor="w", pady=(4, 8))
        config = lire_json(FICHIER_PHOTOS)
        grille = tk.Frame(carte.content, bg=PANEL)
        grille.pack(fill="x")
        tk.Label(grille, text="Photothèque (destination)", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).grid(row=0, column=0, sticky="w", pady=1)
        champ_destination = ttk.Entry(grille, style="Champ.TEntry", width=48)
        champ_destination.grid(row=0, column=1, sticky="w", padx=(10, 0))
        champ_destination.insert(0, str(config.get(
            "destination", r"%USERPROFILE%\Pictures\Phototheque")))
        tk.Label(grille, text="Export des vidéos vers le serveur (vide = désactivé)",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 9)).grid(row=1, column=0, sticky="w", pady=1)
        champ_videos = ttk.Entry(grille, style="Champ.TEntry", width=48)
        champ_videos.grid(row=1, column=1, sticky="w", padx=(10, 0))
        champ_videos.insert(0, str(config.get("videos_export", "")))
        case_album = tk.BooleanVar(value=bool(config.get("open_album", True)))
        ttk.Checkbutton(grille, text="Ouvrir la photothèque à la fin de l'import",
                        variable=case_album).grid(row=2, column=0, columnspan=2,
                                                  sticky="w", pady=(4, 0))

        rangee_boutons = tk.Frame(carte.content, bg=PANEL)
        rangee_boutons.pack(anchor="w", pady=(10, 2))
        resultat = tk.Label(rangee_boutons, text="", bg=PANEL, fg=ui_commun.VERT,
                            font=("Segoe UI", 9))

        def appliquer():
            data = lire_json(FICHIER_PHOTOS)
            data["destination"] = champ_destination.get().strip()
            data["videos_export"] = champ_videos.get().strip()
            data["open_album"] = bool(case_album.get())
            ok = ecrire_json(FICHIER_PHOTOS, data)
            resultat.config(text="Enregistré — appliqué au prochain import" if ok
                            else "Échec de l'enregistrement",
                            fg=ui_commun.VERT if ok else DANGER)

        PillButton(rangee_boutons, "Appliquer", appliquer, "accent").pack(side="left")
        PillButton(rangee_boutons, "Lancer l'import", self.lancer_photos,
                   "quiet").pack(side="left", padx=(8, 0))
        resultat.pack(side="left", padx=(12, 0))

    def lancer_photos(self):
        script = Path(__file__).with_name("photos.py")
        try:
            subprocess.Popen([sys.executable, str(script)],
                             creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError as exc:
            messagebox.showerror("Ziskbit", "Lancement impossible : " + erreurs.court(exc))

    def ouvrir_videosdiscord(self):
        script = str(Path(__file__).with_name("videosdiscord_gui.py"))
        try:
            subprocess.Popen([sys.executable, script],
                             creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError as exc:
            messagebox.showerror("Ziskbit", "Ouverture impossible : " + erreurs.court(exc))

    # ------------------------------------------------------------------
    #  Page Sécurité : audit + actions
    # ------------------------------------------------------------------

    def _page_securite(self):
        hote, page = self._nouvelle_page()
        self._entete_categorie(page)

        entete = RoundedPanel(page, pad=16)
        entete.pack(fill="x", padx=18, pady=8)
        self.resume_securite = tk.Label(
            entete.content, text="Audit en cours… (quelques secondes)",
            bg=PANEL, fg=MUTED, font=("Segoe UI Semibold", 10))
        self.resume_securite.pack(anchor="w")
        ligne_audit = tk.Frame(entete.content, bg=PANEL)
        ligne_audit.pack(fill="x", pady=(8, 0))
        PillButton(ligne_audit, "Relancer l'audit", self.lancer_audit,
                   variant="accent").pack(side="left")
        self.statut_securite = tk.Label(ligne_audit, text=" ", bg=PANEL, fg=MUTED,
                                        font=("Segoe UI", 9))
        self.statut_securite.pack(side="left", padx=(12, 0))
        self._carte_ports_autorises(page)
        if securite is None:
            self.resume_securite.configure(
                text="Moteur d'audit indisponible (securite.py introuvable).",
                fg=DANGER)
            return hote

        self.pile_constats = tk.Frame(page, bg=BG)
        self.pile_constats.pack(fill="x")
        self.lancer_audit()
        return hote

    def lancer_audit(self):
        if securite is None:
            return
        self.statut_securite.configure(text="Audit en cours…")
        threading.Thread(target=self._audit_fond, daemon=True).start()

    def _audit_fond(self):
        try:
            resume, constats = securite.auditer()
        except Exception as exc:
            resume, constats = None, exc
        self.root.after(0, lambda: self._afficher_audit(resume, constats))

    def _afficher_audit(self, resume, constats):
        for enfant in self.pile_constats.winfo_children():
            enfant.destroy()
        if resume is None:
            self.resume_securite.configure(
                text="Audit impossible : " + erreurs.court(constats), fg=DANGER)
            return
        morceaux = []
        if resume["danger"]:
            morceaux.append("%d danger%s" % (
                resume["danger"], "s" if resume["danger"] > 1 else ""))
        if resume["attention"]:
            morceaux.append("%d point%s de vigilance" % (
                resume["attention"], "s" if resume["attention"] > 1 else ""))
        if not morceaux:
            morceaux.append("Rien à signaler")
        couleur = DANGER if resume["danger"] else (
            "#a07637" if resume["attention"] else ui_commun.VERT)
        self.resume_securite.configure(
            text="%s — audit de %s" % (" · ".join(morceaux), resume["quand"]),
            fg=couleur)
        self.statut_securite.configure(text=" ")
        for constat in constats:
            self._ligne_constat(constat)

    def _ligne_constat(self, constat):
        carte = RoundedPanel(self.pile_constats, pad=14)
        carte.pack(fill="x", padx=18, pady=6)
        haut = tk.Frame(carte.content, bg=PANEL)
        haut.pack(fill="x")
        couleur = ETAT_COULEUR.get(constat.etat, MUTED)
        tk.Label(haut, text="●", bg=PANEL, fg=couleur,
                 font=("Segoe UI", 11)).pack(side="left")
        tk.Label(haut, text=constat.titre, bg=PANEL, fg=TEXT,
                 font=("Segoe UI Semibold", 10)).pack(side="left", padx=(8, 0))
        tk.Label(haut, text=constat.categorie, bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 8)).pack(side="right")
        tk.Label(carte.content, text=constat.detail, bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9), wraplength=600,
                 justify="left").pack(anchor="w", pady=(4, 0))
        if constat.action:
            libelle = str(constat.action.get("libelle") or "Corriger")
            genre = {"clic": "primary", "guidee": "or",
                     "lien": "quiet"}.get(constat.action.get("type"), "quiet")
            PillButton(carte.content, libelle,
                       lambda c=constat: self.appliquer_action_constat(c),
                       variant=genre).pack(anchor="w", pady=(8, 0))

    def appliquer_action_constat(self, constat):
        action = constat.action or {}
        genre = action.get("type")
        if genre == "clic":
            if securite is None:
                return
            if action.get("identifiant") == "chiffrer_secrets":
                try:
                    modifies = securite.chiffrer_secrets_en_clair()
                except OSError as exc:
                    messagebox.showerror(
                        "Ziskbit · Sécurité",
                        "Chiffrement impossible : " + str(exc))
                    return
                if modifies:
                    self.statut_securite.configure(
                        text="Chiffrés DPAPI : " + ", ".join(modifies)
                             + ". Les services relisent le préfixe dpapi: "
                               "automatiquement.")
                else:
                    self.statut_securite.configure(
                        text="Rien à chiffrer : tout est déjà chiffré.")
                self.lancer_audit()
            return
        if genre == "guidee":
            commande = str(action.get("commande") or "")
            texte = ("Ziskbit va exécuter cette commande Windows :\n\n%s\n\n"
                     % commande)
            if action.get("eleve"):
                texte += ("Windows demandera la confirmation administrateur "
                          "(UAC). Continuer ?")
            else:
                texte += "Continuer ?"
            if messagebox.askyesno("Ziskbit · Sécurité", texte,
                                   icon="warning"):
                if securite.executer_action_guidee(constat):
                    self.statut_securite.configure(
                        text="Commande lancée — relancez l'audit dans "
                             "quelques secondes pour vérifier.")
            return
        if genre == "lien":
            securite.ouvrir_reglage(str(action.get("cible") or ""))

    # ------------------------------------------------------------------
    #  Page Système & aide
    # ------------------------------------------------------------------

    def _carte_ports_autorises(self, parent):
        """Liste blanche des ports LAN voulus (securite.json → audit).

        Sans elle, tout nouveau service à l'écoute sur le réseau lève un
        constat « attention » à chaque audit.
        """
        carte = _carte(parent, "PORTS AUTORISÉS SUR LE RÉSEAU")
        tk.Label(carte.content, text="Les ports que tu déclares ici sont reconnus comme voulus par "
                                     "l'audit, au lieu d'être signalés en vigilance. Une ligne par "
                                     "port : le numéro, puis le nom du service.",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 9), wraplength=620,
                 justify="left").pack(anchor="w", pady=(4, 6))
        donnees = lire_json(Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
                            / "Ziskbit" / "securite.json")
        lignes_initiales = []
        for entree in donnees.get("ports_lan") or []:
            try:
                lignes_initiales.append("%d  %s" % (int(entree["port"]),
                                                    str(entree.get("nom") or "")))
            except (KeyError, TypeError, ValueError):
                continue
        self.texte_ports = tk.Text(carte.content, height=4, width=52, bg="#f7f8fc",
                                   fg=TEXT, relief="flat", font=("Consolas", 9))
        self.texte_ports.pack(anchor="w")
        self.texte_ports.insert("1.0", "\n".join(lignes_initiales))
        tk.Label(carte.content, text="Exemple :  8080  Serveur de développement",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 8)).pack(anchor="w", pady=(2, 0))

        rangee_boutons = tk.Frame(carte.content, bg=PANEL)
        rangee_boutons.pack(anchor="w", pady=(8, 2))
        resultat = tk.Label(rangee_boutons, text="", bg=PANEL, fg=ui_commun.VERT,
                            font=("Segoe UI", 9))

        def appliquer():
            entrees = []
            for ligne in self.texte_ports.get("1.0", "end").splitlines():
                morceaux = ligne.strip().split(None, 1)
                if not morceaux:
                    continue
                try:
                    port = int(morceaux[0])
                except ValueError:
                    resultat.config(text="Ligne ignorée (port invalide) : %s"
                                    % morceaux[0][:20], fg=DANGER)
                    continue
                if not 1 <= port <= 65535:
                    resultat.config(text="Port hors limites : %d" % port, fg=DANGER)
                    continue
                entrees.append({"port": port,
                                "nom": morceaux[1].strip() if len(morceaux) > 1 else ""})
            chemin = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) \
                / "Ziskbit" / "securite.json"
            ok = ecrire_json(chemin, {"ports_lan": entrees})
            if ok:
                resultat.config(text="Enregistré — pris en compte au prochain audit",
                                fg=ui_commun.VERT)
            else:
                resultat.config(text="Échec de l'enregistrement", fg=DANGER)

        PillButton(rangee_boutons, "Appliquer", appliquer, "accent").pack(side="left")
        resultat.pack(side="left", padx=(12, 0))

    def _carte_services(self, parent):
        """Carte « SERVICES » : pilotage de tous les services du superviseur.

        Liste chaque service avec son état en direct (Actif/Arrêté/inconnu,
        supervisé ou non) et des boutons Démarrer/Arrêter qui appellent
        l'API de contrôle du superviseur (port 8420). Les états sont
        rafraîchis toutes les 2 s quand la page est affichée.
        """
        import urllib.request
        import json as _json

        SERVICES = [
            ("stockage", "Gestion réseau (disques)"),
            ("monitoring_lcd", "Surveillance LCD (écran du boîtier)"),
            ("nfc", "NFC & QR codes"),
            ("midi", "MIDI (contrôleurs)"),
            ("camera", "Caméra & vidéosurveillance"),
            ("telephone", "Téléphone"),
            ("temperature", "Événements système (température)"),
        ]
        SERVICES_DEMARRAGE_DEFAUT = ["stockage", "monitoring_lcd", "midi",
                                     "camera", "telephone", "temperature"]
        CARTE_VISIBILITE = [
            ("eclairage", "Éclairage"),
            ("climat", "Climatisation"),
            ("camera", "Caméra IP"),
            ("lanceur", "Lanceur"),
            ("c411", "Surveillance C411"),
            ("midi", "MIDI"),
            ("stockage", "Gestion réseau"),
            ("fiches", "Études de Psychologie"),
            ("minuteur", "Minuteur"),
            ("home_assistant", "Home Assistant"),
        ]
        PORT_CONTROLE = 8420

        # Fichiers de configuration partagés avec le panneau.
        FICHIER_DEMARRAGE = DOSSIER_CONFIG / "services-demarrage.json"
        FICHIER_PANNEAU = DOSSIER_CONFIG / "ziskbit-panel.json"

        def _lire_demarrage():
            """Lit la liste des services lancés au démarrage."""
            try:
                data = _json.loads(FICHIER_DEMARRAGE.read_text(encoding="utf-8"))
                services = data.get("services")
                if isinstance(services, list):
                    noms = [nom for nom, _libelle in SERVICES if nom in services]
                    if len(noms) == len(services):
                        return noms
            except Exception:
                pass
            return list(SERVICES_DEMARRAGE_DEFAUT)

        def _ecrire_demarrage(services):
            """Écrit la liste des services lancés au démarrage."""
            try:
                FICHIER_DEMARRAGE.parent.mkdir(parents=True, exist_ok=True)
                FICHIER_DEMARRAGE.write_text(
                    _json.dumps({"services": services}, ensure_ascii=False, indent=2),
                    encoding="utf-8")
                return True
            except Exception:
                return False

        def _lire_cartes():
            """Lit les cartes masquées/affichées dans la config du panneau."""
            try:
                data = _json.loads(FICHIER_PANNEAU.read_text(encoding="utf-8"))
                cartes = data.get("cartes", {}) if isinstance(data, dict) else {}
                if not isinstance(cartes, dict):
                    cartes = {}
                return {nom: bool(cartes.get(nom, True))
                        for nom, _libelle in CARTE_VISIBILITE}
            except Exception:
                return {}

        def _ecrire_cartes(cartes):
            """Met à jour les cartes sans effacer position et thème."""
            try:
                try:
                    data = _json.loads(FICHIER_PANNEAU.read_text(encoding="utf-8"))
                except Exception:
                    data = {}
                if not isinstance(data, dict):
                    data = {}
                existantes = data.get("cartes")
                if not isinstance(existantes, dict):
                    existantes = {}
                existantes.update(cartes)
                data["cartes"] = existantes
                FICHIER_PANNEAU.parent.mkdir(parents=True, exist_ok=True)
                FICHIER_PANNEAU.write_text(
                    _json.dumps(data, ensure_ascii=False, indent=2),
                    encoding="utf-8")
                return True
            except Exception:
                return False

        def _normaliser_etudes(valeurs):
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

        def _lire_etudes():
            try:
                data = _json.loads(FICHIER_PANNEAU.read_text(encoding="utf-8"))
            except Exception:
                data = {}
            if not isinstance(data, dict):
                data = {}
            return _normaliser_etudes(data.get("etudes"))

        def _ecrire_etudes(etudes):
            try:
                try:
                    data = _json.loads(FICHIER_PANNEAU.read_text(encoding="utf-8"))
                except Exception:
                    data = {}
                if not isinstance(data, dict):
                    data = {}
                data["etudes"] = {
                    "licence": etudes["licence"],
                    "semestre": etudes["semestre"],
                }
                FICHIER_PANNEAU.parent.mkdir(parents=True, exist_ok=True)
                FICHIER_PANNEAU.write_text(
                    _json.dumps(data, ensure_ascii=False, indent=2),
                    encoding="utf-8")
                return True
            except Exception:
                return False

        carte = _carte(parent, "SERVICES")
        tk.Label(carte.content, text="Pilote les services du superviseur Ziskbit "
                                     "et l’affichage des cartes du panneau.",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 9), wraplength=620,
                 justify="left").pack(anchor="w", pady=(4, 8))

        # Conteneur pour les lignes de services
        conteneur = tk.Frame(carte.content, bg=PANEL)
        conteneur.pack(fill="x", pady=(4, 0))

        self._lignes_services = {}
        self._service_actif = True  # pour arrêter le rafraîchissement

        def _api_etat():
            """Récupère l'état de tous les services via l'API."""
            try:
                with urllib.request.urlopen(
                        "http://127.0.0.1:%d/etat" % PORT_CONTROLE,
                        timeout=2) as r:
                    return _json.loads(r.read().decode("utf-8"))
            except Exception:
                return None

        def _api_action(nom, action):
            """Envoie une commande démarrer/arrêter à un service."""
            try:
                with urllib.request.urlopen(
                        "http://127.0.0.1:%d/%s/%s" % (PORT_CONTROLE, action, nom),
                        timeout=3) as r:
                    return _json.loads(r.read().decode("utf-8"))
            except Exception as exc:
                return {"erreur": str(exc)}

        def _construire_lignes():
            for enfant in conteneur.winfo_children():
                enfant.destroy()
            self._lignes_services.clear()
            self._vars_demarrage = {}
            etat = _api_etat()
            demarrage = _lire_demarrage()
            for nom, libelle in SERVICES:
                # Bloc par service : deux lignes pour tenir à toutes les largeurs
                bloc = tk.Frame(conteneur, bg=PANEL)
                bloc.pack(fill="x", pady=(2, 6))

                # --- Ligne 1 : nom, état, case « Au démarrage » ---
                ligne1 = tk.Frame(bloc, bg=PANEL)
                ligne1.pack(fill="x")
                tk.Label(ligne1, text=libelle, bg=PANEL, fg=TEXT,
                         font=("Segoe UI", 9), anchor="w").pack(side="left")
                lbl_etat = tk.Label(ligne1, text="…", bg=PANEL, fg=MUTED,
                                    font=("Segoe UI", 9, "bold"))
                lbl_etat.pack(side="left", padx=(8, 0))
                var_dem = tk.BooleanVar(value=nom in demarrage)
                self._vars_demarrage[nom] = var_dem
                case_dem = tk.Checkbutton(
                    ligne1, text="Au démarrage", variable=var_dem,
                    bg=PANEL, fg=MUTED, font=("Segoe UI", 8),
                    activebackground=PANEL, selectcolor=PANEL)
                case_dem.pack(side="right")

                # --- Ligne 2 : boutons Démarrer / Arrêter ---
                ligne2 = tk.Frame(bloc, bg=PANEL)
                ligne2.pack(fill="x", pady=(2, 0))
                btn_dem = PillButton(ligne2, "Démarrer",
                                     lambda n=nom: _action(n, "demarrer"), "quiet")
                btn_dem.pack(side="left")
                btn_arr = PillButton(ligne2, "Arrêter",
                                     lambda n=nom: _action(n, "arreter"), "quiet")
                btn_arr.pack(side="left", padx=(6, 0))

                def _sur_changement_dem(_nom=nom, _var=var_dem):
                    services = _lire_demarrage()
                    if _var.get() and _nom not in services:
                        services.append(_nom)
                    elif not _var.get() and _nom in services:
                        services = [s for s in services if s != _nom]
                    _ecrire_demarrage(services)
                var_dem.trace_add("write", lambda *_a, f=_sur_changement_dem: f())
                self._lignes_services[nom] = lbl_etat

        def _action(nom, action):
            resultat = _api_action(nom, action)
            if "erreur" in resultat:
                messagebox.showerror("Services",
                                     "Erreur : %s" % resultat["erreur"])
            else:
                _rafraichir_etats()

        def _rafraichir_etats():
            if not self._service_actif:
                return
            etat = _api_etat()
            if etat is None:
                for lbl in self._lignes_services.values():
                    lbl.config(text="Superviseur injoignable", fg=DANGER)
            else:
                for nom, infos in etat.items():
                    lbl = self._lignes_services.get(nom)
                    if lbl is None:
                        continue
                    supervise = infos.get("supervise", False)
                    etat_svc = infos.get("etat", "inconnu")
                    if supervise and etat_svc == "actif":
                        lbl.config(text="● Actif", fg=ui_commun.VERT)
                    elif etat_svc == "arrete":
                        lbl.config(text="○ Arrêté", fg=MUTED)
                    else:
                        lbl.config(text="? %s" % etat_svc, fg=DANGER)
            # Replanifie le rafraîchissement
            self.root.after(2000, _rafraichir_etats)

        _construire_lignes()
        _rafraichir_etats()

        # Cartes qui ne sont pas des services du superviseur : leur case
        # commande seulement leur affichage sur le panneau.
        tk.Label(carte.content, text="CARTES DU PANNEAU",
                 bg=PANEL, fg=TEXT, font=("Segoe UI", 10, "bold")).pack(
                     anchor="w", pady=(12, 4))
        cartes_conteneur = tk.Frame(carte.content, bg=PANEL)
        cartes_conteneur.pack(fill="x")
        self._vars_cartes_visibilite = {}
        cartes = _lire_cartes()
        for nom, libelle in CARTE_VISIBILITE:
            ligne_carte = tk.Frame(cartes_conteneur, bg=PANEL)
            ligne_carte.pack(fill="x", pady=(1, 2))
            tk.Label(ligne_carte, text=libelle, bg=PANEL, fg=TEXT,
                     font=("Segoe UI", 9), anchor="w").pack(side="left")
            var_visible = tk.BooleanVar(value=cartes.get(nom, True))
            self._vars_cartes_visibilite[nom] = var_visible
            tk.Checkbutton(
                ligne_carte, text="Visible", variable=var_visible,
                bg=PANEL, fg=MUTED, font=("Segoe UI", 8),
                activebackground=PANEL, selectcolor=PANEL).pack(side="right")

            def _sur_changement_carte(_nom=nom, _var=var_visible):
                valeurs = _lire_cartes()
                valeurs[_nom] = _var.get()
                _ecrire_cartes(valeurs)

            var_visible.trace_add(
                "write", lambda *_a, f=_sur_changement_carte: f())

        tk.Label(carte.content, text="ÉTUDES DE PSYCHOLOGIE",
                 bg=PANEL, fg=TEXT, font=("Segoe UI", 10, "bold")).pack(
                     anchor="w", pady=(12, 4))
        etudes = _lire_etudes()
        var_licence = tk.StringVar(value=etudes["licence"])
        var_semestre = tk.StringVar(value=etudes["semestre"])
        rangee_etudes = tk.Frame(carte.content, bg=PANEL)
        rangee_etudes.pack(fill="x", anchor="w")
        tk.Label(rangee_etudes, text="Année de licence", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).pack(side="left")
        combo_licence = ttk.Combobox(
            rangee_etudes, textvariable=var_licence,
            values=["L1", "L2", "L3"], state="readonly", width=6)
        combo_licence.pack(side="left", padx=(6, 16))
        tk.Label(rangee_etudes, text="Semestre", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).pack(side="left")
        combo_semestre = ttk.Combobox(
            rangee_etudes, textvariable=var_semestre,
            values=["S1", "S2"], state="readonly", width=6)
        combo_semestre.pack(side="left", padx=(6, 0))

        def _sur_changement_etudes(*_a):
            _ecrire_etudes({
                "licence": var_licence.get(),
                "semestre": var_semestre.get(),
            })
        var_licence.trace_add("write", _sur_changement_etudes)
        var_semestre.trace_add("write", _sur_changement_etudes)
        tk.Label(carte.content,
                 text="Le sous-titre du panneau est mis à jour automatiquement.",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 8)).pack(
                     anchor="w", pady=(4, 0))

        tk.Label(carte.content,
                 text="Ces cases masquent ou affichent les cartes sans arrêter de service. "
                      "Pour une carte liée à un service, l'arrêt du service la masque aussi. "
                      "Minuteur est une carte ; Surveillance LCD est un service distinct. "
                      "Afficher Minuteur lance automatiquement Surveillance LCD si nécessaire.",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 8), wraplength=620,
                 justify="left").pack(anchor="w", pady=(4, 0))

        tk.Label(carte.content, text="La case « Au démarrage » choisit quels services "
                                     "sont lancés au prochain démarrage de Ziskbit. "
                                     "Elle ne démarre/arrête pas le service tout de suite — "
                                     "utilise les boutons ci-dessus.",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 8), wraplength=620,
                 justify="left").pack(anchor="w", pady=(6, 0))

        # Arrête le rafraîchissement quand la page n'est plus visible
        def _sur_detruire(_e):
            self._service_actif = False
        carte.content.bind("<Destroy>", _sur_detruire)

    def _page_systeme(self):
        hote, page = self._nouvelle_page()
        self._entete_categorie(page)

        self._carte_services(page)

        carte = _carte(page, "JOURNAL DU LANCEUR")
        tk.Label(carte.content, text="Tout ce que le lanceur fait est consigné "
                                     "(démarrages, volets ouverts, mises à jour, alertes). "
                                     "Le fichier : %s." % CHEMIN_JOURNAL,
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 9), wraplength=620,
                 justify="left").pack(anchor="w", pady=(4, 8))
        PillButton(carte.content, "Ouvrir le journal", self.ouvrir_journal,
                   variant="accent").pack(anchor="w")

        carte_tuto = _carte(page, "TUTORIELS")
        tk.Label(carte_tuto.content, text="Le guide pas à pas de tout le système "
                                          "(docs/TUTORIELS.md).",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 9), wraplength=620,
                 justify="left").pack(anchor="w", pady=(4, 8))
        PillButton(carte_tuto.content, "Ouvrir les tutoriels",
                   self.ouvrir_tutoriels, variant="accent").pack(anchor="w")

        carte_lanceur = _carte(page, "LANCEUR")
        tk.Label(carte_lanceur.content, text="Redémarre tous les services, le panneau du bureau "
                                             "et le lanceur (zone de notification). Nettoie aussi "
                                             "les processus zombies (doublons) avant de relancer.",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 9), wraplength=620,
                 justify="left").pack(anchor="w", pady=(4, 8))
        PillButton(carte_lanceur.content, "Redémarrer tous les services et l’application",
                   self.redemarrer_application, variant="accent").pack(anchor="w")
        self._carte_a_propos(page)
        return hote

    def _carte_a_propos(self, parent):
        carte = _carte(parent, "À PROPOS")
        version, datemaj = self._lire_version()
        tk.Label(carte.content,
                 text="Ziskbit %s — %s\nInstallation : %s"
                      % (version or "—", datemaj or "",
                         DOSSIER_RACINE),
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 9),
                 justify="left").pack(anchor="w", pady=(4, 0))
        lien = tk.Label(carte.content, text="github.com/HichDHome/Ziskbit",
                        bg=PANEL, fg=ACCENT, font=("Segoe UI", 9, "underline"),
                        cursor="hand2", justify="left")
        lien.pack(anchor="w", pady=(2, 0))
        lien.bind("<Button-1>", lambda _e: webbrowser.open(
            "https://github.com/HichDHome/Ziskbit"))

    def _lire_version(self):
        """Version et date, lues dans apps/version.txt (même source que
        le panneau de bureau)."""
        try:
            variables = {}
            for ligne in (Path(__file__).resolve().parent / "version.txt").read_text(
                    encoding="utf-8").splitlines():
                if "=" in ligne:
                    cle, valeur = ligne.split("=", 1)
                    variables[cle.strip()] = valeur.strip()
            if variables.get("Version"):
                return (variables.get("Version", ""),
                        variables.get("DateMAJ", variables.get("DateMaj", "")))
        except OSError:
            pass
        return "", ""

    def ouvrir_journal(self):
        if not CHEMIN_JOURNAL.is_file():
            messagebox.showinfo(
                "Ziskbit", "Le journal sera disponible après le premier "
                           "démarrage du lanceur.")
            return
        try:
            os.startfile(CHEMIN_JOURNAL)
        except OSError as exc:
            messagebox.showerror("Ziskbit", "Ouverture impossible : " + erreurs.court(exc))

    def ouvrir_tutoriels(self):
        if not CHEMIN_TUTORIELS.is_file():
            messagebox.showinfo("Ziskbit", "TUTORIELS.md est introuvable dans "
                                           "cette installation.")
            return
        try:
            os.startfile(CHEMIN_TUTORIELS)
        except OSError as exc:
            messagebox.showerror("Ziskbit", "Ouverture impossible : " + erreurs.court(exc))

    def redemarrer_lanceur(self):
        script = DOSSIER_RACINE / "lanceur" / "ziskbit-launcher.py"
        silencieux = DOSSIER_RACINE / "lanceur" / "lance-silencieux.exe"
        try:
            if script.is_file() and silencieux.is_file():
                subprocess.Popen([str(silencieux), str(script)],
                                 creationflags=subprocess.CREATE_NO_WINDOW)
            elif script.is_file():
                subprocess.Popen([sys.executable, str(script)],
                                 creationflags=subprocess.CREATE_NO_WINDOW)
            else:
                messagebox.showinfo("Ziskbit", "Le lanceur n'est pas présent "
                                               "dans cette installation.")
        except OSError as exc:
            messagebox.showerror("Ziskbit", "Redémarrage impossible : " + erreurs.court(exc))

    def redemarrer_application(self):
        """Redémarre toute l'application : scan des zombies, arrêt des services,
        puis relance services + panneau + lanceur via redemarrer_complet.py."""
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "redemarrer_complet.py")
        if not os.path.exists(script):
            messagebox.showerror("Ziskbit",
                                 "Script de redémarrage introuvable : " + script)
            return
        try:
            subprocess.Popen(
                [sys.executable, script],
                creationflags=subprocess.CREATE_NO_WINDOW
                if hasattr(subprocess, "CREATE_NO_WINDOW") else 0)
        except OSError as exc:
            messagebox.showerror("Ziskbit",
                                 "Redémarrage impossible : " + erreurs.court(exc))

    # ------------------------------------------------------------------
    #  Actions météo (inchangées)
    # ------------------------------------------------------------------

    def _statut_notifs(self, message, erreur=False):
        self.statut_notifs.configure(text=message, fg=DANGER if erreur else MUTED)

    def enregistrer_notifs(self):
        toggles = {cle: var.get() for cle, var in self.coches_notifs.items()}
        if ecrire_json(FICHIER_NOTIFS, toggles):
            self._statut_notifs("Préférences enregistrées ✓ — appliquées immédiatement, sans redémarrage.")
        else:
            self._statut_notifs("Écriture du fichier notifications.json impossible.", erreur=True)

    def tester_notifs(self):
        self.enregistrer_notifs()
        import notifications
        if notifications.notifier("Ziskbit · Paramètres",
                                  "Voici à quoi ressemble une bulle de Ziskbit."):
            self._statut_notifs("Bulle envoyée — si tu ne l'as pas vue, vérifie les notifications Windows.")
        else:
            self._statut_notifs("Bulle non envoyée (hors Windows ou service indisponible).", erreur=True)

    def _statut_meteo(self, message, erreur=False):
        self.statut_meteo.configure(text=message, fg=DANGER if erreur else MUTED)

    def _afficher_meteo_actuelle(self):
        config = lire_json(FICHIER_METEO)
        if config.get("nom"):
            self.meteo_actuelle.configure(text=f"Commune actuelle : {config['nom']} ({config.get('code_postal', '?')})")
            self.champ_cp.delete(0, "end")
            self.champ_cp.insert(0, str(config.get("code_postal", "")))
        else:
            self.meteo_actuelle.configure(text="Aucune commune choisie — le skin n'affiche pas encore la météo.")

    def rechercher_communes(self):
        cp = self.champ_cp.get().strip()
        if not (cp.isdigit() and len(cp) == 5):
            self._statut_meteo("Entrez un code postal à 5 chiffres.", erreur=True)
            return
        self._statut_meteo("Recherche…")

        def travail():
            trouvees = []
            try:
                url = f"https://geo.api.gouv.fr/communes?codePostal={cp}&fields=nom,centre&format=json"
                with urllib.request.urlopen(url, timeout=8) as reponse:
                    data = json.loads(reponse.read().decode("utf-8"))
                for c in data:
                    centre = c.get("centre", {}).get("coordinates", [])
                    if len(centre) == 2:
                        trouvees.append((c["nom"], centre[1], centre[0]))
            except Exception:
                trouvees = []

            def afficher():
                self.communes_trouvees = trouvees
                self.liste_communes.delete(0, "end")
                for nom, _, _ in trouvees:
                    self.liste_communes.insert("end", nom)
                if trouvees:
                    self._statut_meteo(f"{len(trouvees)} commune(s) trouvée(s) — cliquez la vôtre (double-clic) puis Enregistrer.")
                else:
                    self._statut_meteo("Aucune commune trouvée pour ce code postal.", erreur=True)

            self.root.after(0, afficher)

        threading.Thread(target=travail, daemon=True).start()

    def enregistrer_meteo(self):
        selection = self.liste_communes.curselection()
        if not selection:
            self._statut_meteo("Lancez d'abord la recherche et cliquez votre commune dans la liste.", erreur=True)
            return
        nom, lat, lon = self.communes_trouvees[selection[0]]
        ok = ecrire_json(FICHIER_METEO, {"code_postal": self.champ_cp.get().strip(),
                                         "nom": nom, "lat": lat, "lon": lon})
        if ok:
            self._afficher_meteo_actuelle()
            self._statut_meteo(f"Météo réglée sur {nom} — le skin se mettra à jour sous 10 minutes.")
        else:
            self._statut_meteo("Écriture du fichier de configuration impossible.", erreur=True)

    # ------------------------------------------------------------------
    #  Actions réveil (inchangées)
    # ------------------------------------------------------------------

    def _statut_reveil(self, message, erreur=False):
        self.statut_reveil.configure(text=message, fg=DANGER if erreur else MUTED)

    def enregistrer_reveil(self):
        mac = self.champ_mac.get().strip()
        if not re.fullmatch(r"[0-9a-fA-F]{2}([-:][0-9a-fA-F]{2}){5}", mac):
            self._statut_reveil("Adresse MAC invalide (ex : AA-BB-CC-DD-EE-FF).", erreur=True)
            return
        config = lire_json(FICHIER_STOCKAGE)
        config["wol_mac"] = mac.upper()
        config["wol_broadcast"] = self.champ_diffusion.get().strip() or "255.255.255.255"
        if ecrire_json(FICHIER_STOCKAGE, config):
            self._statut_reveil("Adresse MAC enregistrée ✓")
        else:
            self._statut_reveil("Écriture du fichier stockage.json impossible.", erreur=True)

    def tester_reveil(self):
        mac = self.champ_mac.get().strip()
        if not re.fullmatch(r"[0-9a-fA-F]{2}([-:][0-9a-fA-F]{2}){5}", mac):
            self._statut_reveil("Corrigez d'abord l'adresse MAC, puis Enregistrer.", erreur=True)
            return
        self.enregistrer_reveil()
        diffusion = self.champ_diffusion.get().strip() or "255.255.255.255"
        try:
            octets = bytes.fromhex(mac.replace(":", "").replace("-", ""))
            paquet = b"\xff" * 6 + octets * 16
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                sock.sendto(paquet, (diffusion, 9))
            self._statut_reveil("Paquet magique envoyé — le serveur démarre dans quelques secondes.")
        except OSError as exc:
            self._statut_reveil("Envoi impossible : " + erreurs.court(exc), erreur=True)
            erreurs.afficher(self.root, "Réveil du serveur", exc, "L'envoi du paquet magique")

    # ------------------------------------------------------------------
    #  Actions caméra (inchangées)
    # ------------------------------------------------------------------

    def _statut_camera(self, message, erreur=False):
        self.statut_camera.configure(text=message, fg=DANGER if erreur else MUTED)

    def _lire_champs_camera(self):
        try:
            return {
                "sensibilite": max(1, min(20, int(self.champ_sensibilite.get()))),
                "seuil_arret_vehicule": max(2, int(self.champ_seuil_vehicule.get())),
                "apres_secondes": max(1, int(self.champ_apres.get())),
                "jours_conservation": max(1, int(self.champ_conservation.get())),
                "taille_max_mo": max(64, int(self.champ_taille.get())),
            }
        except ValueError:
            return None

    def enregistrer_camera(self):
        valeurs = self._lire_champs_camera()
        if valeurs is None:
            self._statut_camera("Les réglages chiffrés (sensibilité, durées, taille) doivent être des nombres.", erreur=True)
            return
        config = lire_json(FICHIER_CAMERA)
        config.update(valeurs)
        config["actif"] = bool(self.case_camera_active.get())
        config["stream_url"] = self.champ_flux.get().strip() or "rtsp://192.168.1.XXX:554/11"
        config["dossier"] = self.champ_dossier.get().strip()
        if not ecrire_json(FICHIER_CAMERA, config):
            self._statut_camera("Écriture du fichier camera-surveillance.json impossible.", erreur=True)
            return
        # (L'ancienne case « démarrage auto » qui copiait un .vbs dans
        # shell:startup a été retirée : le superviseur des services démarre
        # la caméra au boot quand la config actif est vraie.)
        # Application immédiate (services à la demande, port 8420) : la case
        # n'attend plus un redémarrage. Si la caméra tournait déjà, elle est
        # redémarrée pour appliquer les nouveaux réglages, et OpenCV est
        # libéré à l'arrêt. En thread : la séquence peut prendre quelques
        # secondes, l'interface doit rester réactive.
        threading.Thread(target=self._appliquer_camera,
                         args=(bool(config["actif"]),),
                         daemon=True).start()

    def _appliquer_camera(self, actif):
        """Démarre, arrête ou redémarre le service caméra via le superviseur
        (port 8420), avec replis si le superviseur ne répond pas."""
        def statut(message, erreur=False):
            self.root.after(0, lambda: self._statut_camera(message,
                             erreur=erreur))

        def supervisor(url_sans_scheme, timeout=3):
            with urllib.request.urlopen(
                    "http://127.0.0.1:8420" + url_sans_scheme,
                    timeout=timeout) as reponse:
                return json.loads(reponse.read().decode("utf-8"))

        try:
            etat_avant = supervisor("/etat", 2).get("camera", {})
        except (OSError, ValueError):
            etat_avant = None

        if etat_avant is None:
            # Pas de superviseur : replis directs (processus ou fichier stop).
            try:
                if actif:
                    stop = DOSSIER_CONFIG / "camera-surveillance.stop"
                    if stop.exists():
                        stop.unlink()
                    script = Path(__file__).with_name("ziskbit-services.py")
                    pythonw = sys.executable.replace("python.exe", "pythonw.exe")
                    subprocess.Popen([pythonw, str(script), "camera"],
                                     creationflags=subprocess.CREATE_NO_WINDOW)
                    statut("Réglages enregistrés ✓ — surveillance démarrée (service direct).")
                else:
                    (DOSSIER_CONFIG / "camera-surveillance.stop").write_text(
                        "", encoding="ascii")
                    statut("Réglages enregistrés ✓ — arrêt de la surveillance demandé.")
            except OSError as exc:
                statut("Réglages enregistrés, mais application impossible : "
                       + erreurs.court(exc), erreur=True)
            return

        try:
            if not actif:
                if etat_avant.get("etat") == "actif":
                    supervisor("/arreter/camera")
                    statut("Réglages enregistrés ✓ — surveillance arrêtée, mémoire restituée.")
                else:
                    statut("Réglages enregistrés ✓ — la surveillance est déjà à l'arrêt.")
                return
            if etat_avant.get("etat") != "actif":
                supervisor("/demarrer/camera")
                statut("Réglages enregistrés ✓ — surveillance démarrée immédiatement.")
                return
            # Déjà active : redémarrage pour appliquer les nouveaux réglages.
            statut("Réglages enregistrés — application en cours (redémarrage du service)…")
            supervisor("/arreter/camera")
            for _ in range(24):  # jusqu'à ~12 s : fin du service en cours
                time.sleep(0.5)
                etat = supervisor("/etat", 2).get("camera", {})
                if etat.get("etat") != "actif":
                    break
            supervisor("/demarrer/camera")
            statut("Réglages enregistrés ✓ — surveillance redémarrée avec les nouveaux réglages.")
        except OSError as exc:
            statut("Réglages enregistrés, mais application impossible : "
                   + erreurs.court(exc), erreur=True)

    def tester_flux_camera(self):
        self._statut_camera("Test du flux… (jusqu'à 8 secondes)")

        def travail():
            message, erreur = "Flux OK — la caméra répond et envoie bien l'image.", False
            try:
                import cv2
                os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "rtsp_transport;tcp"
                capture = cv2.VideoCapture(self.champ_flux.get().strip())
                try:
                    if not capture.isOpened():
                        raise ConnectionError("la caméra n'a pas répondu sur cette adresse")
                    ok, _image = capture.read()
                    if not ok:
                        raise ConnectionError("le flux s'ouvre mais n'envoie pas d'image")
                finally:
                    capture.release()
            except Exception as exc:
                message, erreur = "Flux injoignable : " + erreurs.court(exc), True

            self.root.after(0, lambda: self._statut_camera(message, erreur=erreur))

        threading.Thread(target=travail, daemon=True).start()

    def demarrer_camera(self):
        self.enregistrer_camera()
        try:
            stop = DOSSIER_CONFIG / "camera-surveillance.stop"
            if stop.exists():
                stop.unlink()
            # Processus fusionné : transmet au superviseur s'il tourne déjà.
            script = Path(__file__).with_name("ziskbit-services.py")
            pythonw = sys.executable.replace("python.exe", "pythonw.exe")
            subprocess.Popen([pythonw, str(script), "camera"],
                             creationflags=subprocess.CREATE_NO_WINDOW)
            self._statut_camera("Service de surveillance démarré — les clips arrivent dans le dossier configuré.")
        except OSError as exc:
            self._statut_camera("Démarrage impossible : " + erreurs.court(exc), erreur=True)

    def arreter_camera(self):
        try:
            (DOSSIER_CONFIG / "camera-surveillance.stop").write_text("", encoding="ascii")
            self._statut_camera("Arrêt demandé — le service se ferme dans quelques secondes.")
        except OSError as exc:
            self._statut_camera("Impossible d'écrire le fichier d'arrêt : " + erreurs.court(exc), erreur=True)


# Compatibilité : l'ancien nom de classe reste importable.
Configuration = Parametres


def main():
    root = tk.Tk()
    Parametres(root)
    geometrie_volets.restaurer(root, "parametres")
    geometrie_volets.brancher_fermeture(root, "parametres")
    root.mainloop()


if __name__ == "__main__":
    main()
