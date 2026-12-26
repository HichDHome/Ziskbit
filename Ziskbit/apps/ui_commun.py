# -*- coding: utf-8 -*-
"""ui_commun.py — design system des volets Ziskbit.

Une seule source pour les couleurs, les polices et les composants
d'interface de tous les volets — panneau du bureau compris : plus
besoin de copier-coller la palette ou les cartes arrondies d'un volet
à l'autre, le look évolue au même endroit partout.

Palette alignée sur ZiskbitPanel.ini :
    fond de fenêtre  #f8faff   (Paper)
    carte            #ffffff   (Card)
    texte            #182742   (Ink)
    texte atténué    #697791   (Muted)
    accent           #4960ee   (Blue)
    accent vert      #219991   (Teal)
    danger           #eb5757   (Rouge)
    filet            #dde4f0   (Line)

Les anciens noms (BG, PANEL, TEXT, MUTED, LINE) restent définis comme
alias pour les volets historiques — ne pas les utiliser dans du neuf.

Usage type :

    import ui_commun as ui

    root = tk.Tk()
    ui.preparer_fenetre(root, "Ziskbit · Mon volet", "ziskbit-ecran.ico", "Ziskbit.MonVolet",
                        taille="560x520", minsize=(520, 480))
    entete, zone_etat = ui.entete(root, "Mon volet", "Ce que fait le volet")
    carte = ui.RoundedPanel(root)          # carte blanche arrondie, ombre douce
    ui.PillButton(carte.content, "Action", self.action, variant="accent")
    ui.titre_section(carte.content, "MA SECTION")
"""

import ctypes
import tkinter as tk
from pathlib import Path
from tkinter import ttk

# --- Palette (mêmes noms partout ; ne jamais redéfinir dans un volet) ------

FOND = "#f8faff"        # fond de la fenêtre (Paper du panneau)
CARTE = "#ffffff"       # fond des cartes (Card)
ENCRE = "#182742"       # texte principal (Ink)
ATTENUE = "#697791"     # texte secondaire (Muted)
ACCENT = "#4960ee"      # bleu d'action (Blue)
ACCENT_SURVOL = "#3a50d8"
VERT = "#219991"        # ok / actif (Teal)
VERT_SURVOL = "#1b7f78"
DANGER = "#eb5757"
FILET = "#dde4f0"       # bordures et séparateurs (Line)
CHAMP = "#f4f6fc"       # fond d'une rangée / d'un champ
SURVOL = "#eef1fa"      # survol d'un bouton secondaire
OMBRE = "#dfe6f0"       # ombre portée des cartes
VIOLET = "#9b59b6"      # MIDI
OR = "#a07637"          # lanceur / accents chauds

# Alias historiques (volets écrits avant le kit) — ne pas utiliser dans du neuf.
BG = FOND
PANEL = CARTE
TEXT = ENCRE
MUTED = ATTENUE
LINE = FILET
TEAL = VERT

# --- Polices ---------------------------------------------------------------

POLICE = "Segoe UI"
POLICE_TITRE = "Segoe UI Semibold"

F_TITRE = (POLICE_TITRE, 15)
F_SOUS_TITRE = (POLICE, 9)
F_SECTION = (POLICE_TITRE, 9)
F_TEXTE = (POLICE, 10)
F_PETIT = (POLICE, 8)
F_MONO = ("Consolas", 10, "bold")


# --- Outils de dessin --------------------------------------------------------

def points_arrondi(x1, y1, x2, y2, rayon):
    """Points d'un rectangle aux coins pleinement arrondis (polygone lissé).
    Un seul tracé pour tout Ziskbit : cartes, pilules, tuiles, badges."""
    rayon = max(0, min(rayon, (x2 - x1) / 2, (y2 - y1) / 2))
    return (x1 + rayon, y1, x2 - rayon, y1, x2, y1, x2, y1 + rayon,
            x2, y2 - rayon, x2, y2, x2 - rayon, y2, x1 + rayon, y2,
            x1, y2, x1, y2 - rayon, x1, y1 + rayon, x1, y1)


def arrondi(canvas, x1, y1, x2, y2, rayon, **kwargs):
    """Rectangle aux coins arrondis sur un Canvas existant."""
    return canvas.create_polygon(
        *points_arrondi(x1, y1, x2, y2, rayon), smooth=True, **kwargs)


def melange(c1, c2, t):
    """Mélange deux couleurs hex : t=0 → c1, t=1 → c2 (reliefs, teintages)."""
    try:
        c1, c2 = c1.lstrip("#"), c2.lstrip("#")
        a = [int(c1[i:i + 2], 16) for i in (0, 2, 4)]
        b = [int(c2[i:i + 2], 16) for i in (0, 2, 4)]
        return "#%02x%02x%02x" % tuple(
            int(a[i] + (b[i] - a[i]) * t) for i in range(3))
    except (ValueError, IndexError):
        return c1


def _iconer(fenetre, fichier, identifiant):
    """Icône de fenêtre + identité de barre des tâches (AppUserModelID)."""
    import sys
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(identifiant)
    except Exception:
        pass
    # Exe compilé (Ziskbit.exe) : l'icône est embarquée à la racine du
    # dossier d'extraction (_MEIPASS) ; sinon elle reste à côté du script.
    if getattr(sys, "frozen", False):
        ico = Path(getattr(sys, "_MEIPASS", "")) / fichier
    else:
        ico = Path(__file__).with_name(fichier)
    if ico.is_file():
        try:
            fenetre.iconbitmap(default=str(ico))
        except tk.TclError:
            pass


# --- Fenêtre -----------------------------------------------------------------

def preparer_fenetre(root: tk.Tk, titre: str, icone: str, identifiant: str,
                     taille: str = "", minsize: tuple | None = None) -> None:
    """Réglages communs de la fenêtre : fond, icône, identité de barre des tâches."""
    root.title(titre)
    root.configure(bg=FOND)
    if taille:
        root.geometry(taille)
    if minsize:
        root.minsize(*minsize)
    chemin = Path(__file__).with_name(icone)
    try:
        if chemin.exists():
            root.iconbitmap(str(chemin))
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(identifiant)
    except Exception:
        pass
    _styler_ttk()


def _styler_ttk() -> None:
    """ttk (Combobox, Checkbutton…) habillé aux couleurs Ziskbit."""
    style = ttk.Style()
    try:
        style.theme_use("clam")
    except tk.TclError:
        return
    style.configure("TCombobox", fieldbackground=CARTE, background=CHAMP,
                    foreground=ENCRE, arrowcolor=ATTENUE, bordercolor=FILET,
                    lightcolor=FILET, darkcolor=FILET, borderwidth=1,
                    arrowsize=12, padding=(8, 4))
    style.map("TCombobox",
              fieldbackground=[("readonly", CARTE)],
              foreground=[("readonly", ENCRE)],
              bordercolor=[("focus", ACCENT)])
    style.configure("TCheckbutton", background=CARTE, foreground=ENCRE,
                    font=F_TEXTE, focuscolor=CARTE, padding=(0, 2))
    style.map("TCheckbutton",
              background=[("active", CARTE)],
              indicatorcolor=[("selected", ACCENT), ("!selected", CARTE)])
    style.configure("TScale", background=CARTE, troughcolor=CHAMP,
                    bordercolor=FILET, lightcolor=ACCENT, darkcolor=ACCENT)
    style.configure("TProgressbar", background=ACCENT, troughcolor=CHAMP,
                    bordercolor=FILET)


# --- Composants -------------------------------------------------------------

def entete(root: tk.Tk, titre: str, sous_titre: str = "") -> tk.Frame:
    """En-tête standard : titre + sous-titre. Renvoie le cadre (pour ajouter
    un état à droite avec .pack(side='right'))."""
    bandeau = tk.Frame(root, bg=FOND)
    bandeau.pack(fill="x", padx=18, pady=(14, 4))
    colonne = tk.Frame(bandeau, bg=FOND)
    colonne.pack(side="left", fill="x", expand=True)
    tk.Label(colonne, text=titre, bg=FOND, fg=ENCRE,
             font=F_TITRE).pack(anchor="w")
    if sous_titre:
        tk.Label(colonne, text=sous_titre, bg=FOND, fg=ATTENUE,
                 font=F_SOUS_TITRE).pack(anchor="w")
    return bandeau


def puce(parent: tk.Widget, bg: str) -> tk.Canvas:
    """Petit rond d'état (vert/rouge…) — dessiner avec changer_puce()."""
    point = tk.Canvas(parent, width=14, height=14, bg=bg, bd=0, highlightthickness=0)
    return point


def changer_puce(point: tk.Canvas, couleur: str) -> None:
    point.delete("all")
    point.create_oval(2, 2, 12, 12, fill=couleur, outline="")


def panneau(root: tk.Tk, remplir: bool = True) -> tk.Frame:
    """Carte blanche simple, bordée d'un filet (sans arrondi ni ombre)."""
    cadre = tk.Frame(root, bg=CARTE, highlightbackground=FILET,
                     highlightthickness=1)
    cadre.pack(fill="both" if remplir else "x", expand=remplir,
               padx=18, pady=(8, 0))
    return cadre


def titre_section(parent: tk.Widget, texte: str) -> None:
    tk.Label(parent, text=texte, bg=parent["bg"], fg=ATTENUE,
             font=F_SECTION).pack(anchor="w", padx=14, pady=(12, 2))


def rangee(parent: tk.Widget) -> tk.Frame:
    """Rangée zébrée à l'intérieur d'un panneau (fond légèrement teinté)."""
    ligne = tk.Frame(parent, bg=CHAMP, highlightbackground=FILET,
                     highlightthickness=1)
    ligne.pack(fill="x", padx=14, pady=4)
    return ligne


def etiquette(parent: tk.Widget, texte: str, principale: bool = False,
              mono: bool = False) -> tk.Label:
    return tk.Label(parent, text=texte, bg=parent["bg"],
                    fg=ENCRE if principale else ATTENUE,
                    font=F_MONO if mono else F_TEXTE)


def bouton(parent: tk.Widget, texte: str, commande, genre: str = "secondaire",
           gauche: bool = True, padding: tuple = (12, 6)) -> tk.Button:
    """Bouton plat unifié.

    genre : 'principal' (bleu plein), 'vert' (teal plein, actions positives),
            'danger' (rouge), 'secondaire' (blanc bordé, défaut).
    """
    styles = {
        "principal": (ACCENT, "white", ACCENT_SURVOL),
        "vert": (VERT, "white", VERT_SURVOL),
        "danger": (DANGER, "white", "#d24444"),
        "secondaire": (CARTE, ENCRE, SURVOL),
    }
    fond, devant, survol = styles[genre]
    bouton = tk.Button(parent, text=texte, font=(POLICE, 9),
                       bg=fond, fg=devant, relief="flat", bd=0,
                       activebackground=survol, activeforeground=devant,
                       padx=padding[0], pady=padding[1], cursor="hand2",
                       command=commande)
    if genre == "secondaire":
        bouton.configure(highlightbackground=FILET, highlightthickness=1)
        bouton.bind("<Enter>", lambda _e: bouton.configure(bg=SURVOL))
        bouton.bind("<Leave>", lambda _e: bouton.configure(bg=CARTE))
    else:
        bouton.bind("<Enter>", lambda _e: bouton.configure(bg=survol))
        bouton.bind("<Leave>", lambda _e: bouton.configure(bg=fond))
    if gauche:
        bouton.pack(side="left")
    return bouton


def note(parent: tk.Widget, texte: str) -> None:
    """Petite ligne d'aide en bas de fenêtre."""
    tk.Label(parent, text=texte, bg=parent["bg"], fg=ATTENUE,
             font=F_PETIT).pack(anchor="w", padx=18, pady=(8, 12))


def pied_de_page(root: tk.Tk, texte: str) -> None:
    note(root, texte)


# --- Cartes arrondies (le look du panneau, partagé par tous les volets) ------

class RoundedPanel(tk.Frame):
    """Carte blanche aux coins arrondis, ombre douce, contenu décalé du bord.

    API : .content (Frame où poser les widgets), .canvas (dessin de fond).
    L'ombre et l'arrondi se redessinent seuls au redimensionnement.
    """

    def __init__(self, parent, fill=CARTE, pad=18, radius=22, shadow=True,
                 line=FILET, ombre=OMBRE):
        parent_bg = parent.cget("background") if "background" in parent.keys() else FOND
        super().__init__(parent, bg=parent_bg, bd=0, highlightthickness=0)
        self.fill, self.pad, self.radius, self.shadow = fill, pad, radius, shadow
        self.line, self.ombre = line, ombre
        self.canvas = tk.Canvas(self, bg=parent_bg, bd=0, highlightthickness=0, height=40)
        self.canvas.pack(fill="both", expand=True)
        self.content = tk.Frame(self.canvas, bg=fill, bd=0, highlightthickness=0)
        self.window = self.canvas.create_window((pad, pad), anchor="nw", window=self.content)
        self.canvas.bind("<Configure>", self._resize)
        self.content.bind("<Configure>", self._content_resize)
        self._background = []

    def _content_resize(self, event=None):
        height = self.content.winfo_reqheight() + self.pad * 2 + 5
        if abs(self.canvas.winfo_height() - height) > 2:
            self.canvas.configure(height=height)
        self._draw()

    def _resize(self, event):
        self.canvas.coords(self.window, self.pad, self.pad)
        self.canvas.itemconfigure(self.window, width=max(1, event.width - self.pad * 2))
        self._draw(event.width, event.height)

    def _draw(self, width=None, height=None):
        width = width or self.canvas.winfo_width()
        height = height or self.canvas.winfo_height()
        if width < 3 or height < 3:
            return
        for item in self._background:
            self.canvas.delete(item)
        self._background.clear()
        if self.shadow:
            shadow_id = self.canvas.create_polygon(
                *points_arrondi(3, 5, width - 3, height - 2, self.radius),
                smooth=True, splinesteps=20, fill=self.ombre, outline="")
            self._background.append(shadow_id)
        panel_id = self.canvas.create_polygon(
            *points_arrondi(2, 1, width - 4, height - 6, self.radius),
            smooth=True, splinesteps=20, fill=self.fill, outline=self.line, width=1)
        self._background.append(panel_id)
        if self.shadow:
            self.canvas.tag_lower(shadow_id)
            self.canvas.tag_raise(panel_id, shadow_id)
        self.canvas.tag_raise(self.window, panel_id)


class GlassPanel(RoundedPanel):
    """Carte arrondie avec relief de verre, sans dépendance graphique externe.

    Tkinter ne gère pas la transparence des widgets ; les reflets sont donc
    simulés avec des couleurs opaques douces, comme dans le lanceur.
    """

    def _draw(self, width=None, height=None):
        width = width or self.canvas.winfo_width()
        height = height or self.canvas.winfo_height()
        if width < 3 or height < 3:
            return
        for item in self._background:
            self.canvas.delete(item)
        self._background.clear()
        ombre = self.canvas.create_polygon(
            *points_arrondi(4, 7, width - 3, height - 2, self.radius),
            smooth=True, splinesteps=20, fill=self.ombre, outline="",
        )
        carte = self.canvas.create_polygon(
            *points_arrondi(2, 1, width - 4, height - 6, self.radius),
            smooth=True, splinesteps=20, fill=self.fill, outline=self.line, width=1,
        )
        reflet = melange(self.fill, "#ffffff", 0.16)
        ligne_haut = self.canvas.create_line(
            self.radius + 5, 4, width - self.radius - 5, 4,
            fill=reflet, width=2,
        )
        ligne_bas = self.canvas.create_line(
            self.radius + 5, height - 9, width - self.radius - 5, height - 9,
            fill=melange(self.fill, "#000000", 0.16), width=1,
        )
        self._background.extend((ombre, carte, ligne_haut, ligne_bas))
        self.canvas.tag_lower(ombre)
        self.canvas.tag_raise(carte, ombre)
        self.canvas.tag_raise(self.window, ligne_bas)


class PillButton(tk.Canvas):
    """Bouton pilule (coins pleinement ronds), survol et variants.

    variant : 'accent' (bleu plein), 'primary' (encre plein), 'quiet'
    (gris clair, défaut), 'retro' (vert anis), 'vert' / 'teal', 'danger',
    'violet', 'or'.
    """

    PALETTES = {
        "accent": ("#5868f5", "#ffffff"),
        "primary": ("#202943", "#ffffff"),
        "quiet": ("#eff1f7", "#303b58"),
        "retro": ("#edf4d8", "#52652a"),
        "vert": ("#219991", "#ffffff"),
        "teal": ("#219991", "#ffffff"),
        "danger": ("#eb5757", "#ffffff"),
        "violet": ("#9b59b6", "#ffffff"),
        "or": ("#a07637", "#ffffff"),
        # Variantes nuit, reprises de la palette du panneau de bureau.
        "nuit": ("#2a3145", "#e8eaf2"),
        "nuit_accent": ("#7c8bff", "#10121c"),
        "nuit_danger": ("#f0798f", "#10121c"),
    }
    SURVOLS = {
        "accent": "#6e7cff", "primary": "#334263", "quiet": "#e3e6f0",
        "retro": "#e3edc5", "vert": "#2fb3aa", "teal": "#2fb3aa",
        "danger": "#f07575", "violet": "#ab6fc9", "or": "#bb8a4e",
        "nuit": "#35405a", "nuit_accent": "#96a3ff",
        "nuit_danger": "#ff96a8",
    }

    def __init__(self, parent, text, command, variant="quiet", width=None, height=36,
                 police=9):
        self.label, self.command, self.variant = text, command, variant
        self.police = police
        self.button_width = width or max(72, len(text) * 7 + 28)
        self.button_height = height
        parent_bg = parent.cget("background") if "background" in parent.keys() else FOND
        super().__init__(parent, width=self.button_width, height=height, bg=parent_bg,
                         highlightthickness=0, bd=0, cursor="hand2")
        self._paint(False)
        self.bind("<Enter>", lambda _e: self._paint(True))
        self.bind("<Leave>", lambda _e: self._paint(False))
        self.bind("<ButtonRelease-1>", self._click)
        self.bind("<Configure>", self._redimensionner)

    def _redimensionner(self, event):
        """Redessine la pilule si le grid l'étire sur toute la largeur."""
        if event.width > 1 and event.height > 1:
            if event.width != self.button_width or event.height != self.button_height:
                self.button_width, self.button_height = event.width, event.height
                self._paint(False)

    def _paint(self, hover):
        bg, fg = self.PALETTES[self.variant]
        if hover:
            bg = self.SURVOLS.get(self.variant, bg)
        self.delete("all")
        self.create_polygon(
            *points_arrondi(1, 1, self.button_width - 1, self.button_height - 1,
                            self.button_height / 2),
            smooth=True, splinesteps=16, fill=bg, outline="")
        self.create_text(self.button_width / 2, self.button_height / 2, text=self.label,
                         fill=fg, font=(POLICE_TITRE, self.police))

    def _click(self, _event):
        if self.command:
            self.command()

    def set_text(self, texte):
        self.label = texte
        self.button_width = max(72, len(texte) * 7 + 28)
        self.configure(width=self.button_width)
        self._paint(False)


class GlassButton(PillButton):
    """Bouton pilule avec reflet supérieur et ombre douce de type Glass HD."""

    def _paint(self, hover):
        bg, fg = self.PALETTES[self.variant]
        if hover:
            bg = self.SURVOLS.get(self.variant, bg)
        self.delete("all")
        w = max(1, self.button_width)
        h = max(1, self.button_height)
        rayon = h / 2
        self.create_polygon(
            *points_arrondi(2, 3, w - 1, h - 1, rayon),
            smooth=True, splinesteps=16, fill=melange(bg, "#000000", 0.24), outline="",
        )
        self.create_polygon(
            *points_arrondi(1, 1, w - 2, h - 3, rayon),
            smooth=True, splinesteps=16, fill=bg,
            outline=melange(bg, "#ffffff", 0.28),
        )
        self.create_line(
            rayon + 3, 4, w - rayon - 3, 4,
            fill=melange(bg, "#ffffff", 0.48), width=2,
        )
        self.create_text(
            w / 2, h / 2 - 1, text=self.label, fill=fg,
            font=(POLICE_TITRE, self.police),
        )


class Pastille(tk.Canvas):
    """Chip d'état : point coloré + libellé, comme les pastilles du panneau.

    etat : 'ok' (vert), 'ko' (rouge), 'neutre' (gris) — set_etat() recolore.
    """

    ETATS = {"ok": VERT, "ko": DANGER, "neutre": ATTENUE}

    def __init__(self, parent, texte="", etat="neutre", font=F_PETIT,
                 fond=CHAMP, padx=10, height=24):
        self.texte, self._etat = texte, etat
        self._fond, self._padx, self._font = fond, padx, font
        self._largeur = max(64, len(texte) * 7 + 34)
        super().__init__(parent, width=self._largeur, height=height,
                         bg=parent.cget("background") if "background" in parent.keys() else FOND,
                         bd=0, highlightthickness=0)
        self._dessiner()

    def _dessiner(self):
        self.delete("all")
        h = int(self["height"])
        arrondi(self, 1, 1, self._largeur - 1, h - 1, (h - 2) / 2,
                fill=self._fond, outline=FILET)
        couleur = self.ETATS.get(self._etat, ATTENUE)
        self.create_oval(9, h / 2 - 4, 17, h / 2 + 4, fill=couleur, outline="")
        self.create_text(24 + self._padx - 10, h / 2, anchor="w", text=self.texte,
                         font=self._font,
                         fill=ENCRE if self._etat == "ok" else
                         (DANGER if self._etat == "ko" else ATTENUE))

    def set_etat(self, etat, texte=None):
        self._etat = etat
        if texte is not None:
            self.texte = texte
            self._largeur = max(64, len(texte) * 7 + 34)
            self.configure(width=self._largeur)
        self._dessiner()


class Tuile(tk.Canvas):
    """Badge icône : carré arrondi avec un glyphe ( LOOK des cartes du panneau).

    Avec `commande`, la tuile entière devient cliquable (curseur main).
    """

    def __init__(self, parent, glyphe, taille=40, fond="#eef0fa",
                 couleur=ATTENUE, police=14, commande=None):
        self._taille, self._fond = taille, fond
        self._glyphe, self._couleur, self._police = glyphe, couleur, police
        self._commande = commande
        super().__init__(parent, width=taille, height=taille,
                         bg=parent.cget("background") if "background" in parent.keys() else FOND,
                         bd=0, highlightthickness=0,
                         cursor="hand2" if commande else "")
        self._dessiner()
        if commande:
            self.bind("<ButtonRelease-1>", lambda _e: commande())
            self.bind("<Enter>", lambda _e: self._dessiner(True))
            self.bind("<Leave>", lambda _e: self._dessiner())

    def _dessiner(self, survol=False):
        self.delete("all")
        t = self._taille
        arrondi(self, 1, 1, t - 1, t - 1, 14,
                fill=melange(self._fond, "#000000", 0.06) if survol else self._fond,
                outline="")
        self.create_text(t / 2, t / 2, text=self._glyphe,
                         font=(POLICE_TITRE, self._police), fill=self._couleur)

    def set_glyph(self, glyphe, couleur=None):
        self._glyphe = glyphe
        if couleur is not None:
            self._couleur = couleur
        self._dessiner()
