# -*- coding: utf-8 -*-
"""Interface locale « Tags NFC & QR codes » de Ziskbit.

Remplace la page web des tags côté PC : chaque action de nfc.json est une
carte avec son QR code et ses boutons Renommer / Copier l'URL / Tester /
Supprimer. La page d'écriture, elle, reste une page web — le téléphone
doit pouvoir l'ouvrir (bouton dédié, serveur démarré au besoin).
"""

import importlib.util
import geometrie_volets
import io
import math
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

import erreurs
import interface
import nfc_contexte

try:
    from PIL import Image, ImageTk, ImageDraw, ImageColor
except Exception:
    Image = None
    ImageTk = None
    ImageDraw = None
    ImageColor = None

try:
    import qrcode
except Exception:
    qrcode = None

import ui_commun
from ui_commun import RoundedPanel, PillButton, _iconer
from ui_commun import BG, PANEL, TEXT, MUTED, DANGER, LINE  # alias historiques du kit

# Le volet adopte le thème nuit du panneau de bureau. On redéfinit les
# alias localement : les autres volets conservent leur thème clair.
BG = "#1b1f2e"
PANEL = "#232838"
TEXT = "#e8eaf2"
MUTED = "#9aa3b8"
ACCENT = "#7c8bff"
DANGER = "#f0798f"
LINE = "#363e55"
VERT = "#3fbf8f"
CHAMP = "#2a3145"
OMBRE = "#12141d"
DELAI_BARRE_JAQUETTE_MS = 4000
DELAI_MAX_GENERATION_JAQUETTE_S = 180


def titre_affichage(nom: str, action: dict | None = None) -> str:
    """Titre lisible pour l'interface, sans tirets techniques.

    Le module de contexte utilise le nom fourni, les scripts et les URLs.
    Le nom technique reste inchangé pour les URLs, dossiers et tags.
    """
    return nfc_contexte.titre_action(nom, action)


def _sprite_halo(couleur, diametre: int, seed: int = 0):
    """Sprite RGBA texturé, repris du fondu radial du panneau de bureau."""
    from PIL import Image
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
            px[x, y] = tuple(couleur) + (max(0, min(255, a)),)
    return img.resize((diametre, diametre), Image.BICUBIC)


def _generer_fond_halos(largeur: int, hauteur: int):
    """Dégradé nuit + quatre halos multicolores, comme le panneau.

    Le calcul est fait en quart de résolution puis agrandi : le rendu est
    doux et le coût reste faible, même dans une fenêtre redimensionnée.
    """
    from PIL import Image, ImageColor
    largeur, hauteur = max(1, largeur), max(1, hauteur)
    c1 = ImageColor.getrgb("#10121c")
    c2 = ImageColor.getrgb("#1a1430")
    c3 = ImageColor.getrgb("#0f1d1a")
    petit = Image.new("RGB", (48, 48))
    px = petit.load()
    for yy in range(48):
        for xx in range(48):
            t = (xx + yy) / 94.0
            if t < 0.5:
                u = t * 2
                couleur = tuple(int(c1[k] * (1 - u) + c2[k] * u) for k in range(3))
            else:
                u = (t - 0.5) * 2
                couleur = tuple(int(c2[k] * (1 - u) + c3[k] * u) for k in range(3))
            px[xx, yy] = couleur
    img = petit.resize((max(1, largeur // 4), max(1, hauteur // 4)),
                       Image.BICUBIC).convert("RGBA")
    sprites = [
        _sprite_halo((124, 139, 255), 170, 1),   # violet
        _sprite_halo((76, 201, 240), 190, 2),    # cyan
        _sprite_halo((240, 114, 182), 160, 3),   # rose
        _sprite_halo((63, 191, 143), 180, 4),    # turquoise
    ]
    # Positions du panneau à t=0, avec les mêmes couleurs et la même
    # organisation : haut gauche, haut droit, bas gauche, bas droit.
    blobs = [
        (0, 60, 75, 120),
        (1, largeur - 20, 60, 110),
        (2, 130, hauteur - 80, 105),
        (3, largeur - 90, hauteur - 35, 110),
    ]
    for indice, cx, cy, alpha in blobs:
        sprite = sprites[indice]
        sprite = sprite.copy()
        sprite.putalpha(sprite.getchannel("A").point(lambda v: v * alpha // 255))
        img.alpha_composite(sprite, (int(cx / 4 - sprite.width / 2),
                                     int(cy / 4 - sprite.height / 2)))
    return img.resize((largeur, hauteur), Image.BICUBIC).convert("RGB")

# Bulles du volet : une bulle par action, jaquette grande et lisible
# (environ 4 fois l'ancienne vignette de 44x66).
LARGEUR_BULLE = 212
IMAGE_LARGEUR = 184
IMAGE_HAUTEUR = 276
IMAGE_VIDE = 140            # hauteur du cadre quand il n'y a pas d'image


def charger_serveur():
    """Charge nfc-serveur.py comme module (nom de fichier avec tiret)."""
    spec = importlib.util.spec_from_file_location(
        "nfc_serveur", Path(__file__).with_name("nfc-serveur.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules["nfc_serveur"] = module
    spec.loader.exec_module(module)
    return module


def charger_biblio():
    """Charge nfc-biblio.py comme module (nom de fichier avec tiret)."""
    spec = importlib.util.spec_from_file_location(
        "nfc_biblio", Path(__file__).with_name("nfc-biblio.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules["nfc_biblio"] = module
    spec.loader.exec_module(module)
    return module


def port_ouvert(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.4)
        return s.connect_ex(("127.0.0.1", int(port))) == 0


def journaliser_volet(message: str) -> None:
    """Trace du volet dans %TEMP%\\nfc.log (meme journal que le serveur)."""
    try:
        chemin = Path(os.environ.get("TEMP", ".")) / "nfc.log"
        horodatage = time.strftime("%H:%M:%S")
        with chemin.open("a", encoding="utf-8") as fh:
            for ligne in str(message).splitlines():
                fh.write(f"{horodatage} [volet] {ligne}\n")
    except OSError:
        pass


def copier_presse_papiers(texte: str, racine=None) -> tuple[bool, str]:
    """Copie du texte sans jamais bloquer l'interface.

    root.clipboard_append() peut attendre indefiniment quand une autre
    application (gestionnaire de presse-papiers, DAW...) garde le
    presse-papiers verrouille : la fenetre entiere se fige. L'API
    Windows echoue au contraire immediatement si le presse-papiers est
    occupe : on reessaie ~1 s puis on rend la main avec un message clair.
    """
    if os.name != "nt":
        try:
            racine.clipboard_clear()
            racine.clipboard_append(texte)
            return True, ""
        except Exception as exc:
            return False, erreurs.complet(exc, "Copie dans le presse-papiers")
    try:
        import ctypes
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        # Types explicites : sans eux, les handles 64 bits sont tronques en
        # int 32 (access violation des la premiere copie sur Windows 64 bits).
        user32.OpenClipboard.argtypes = [ctypes.c_void_p]
        user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
        user32.SetClipboardData.restype = ctypes.c_void_p
        kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
        kernel32.GlobalAlloc.restype = ctypes.c_void_p
        CF_UNICODETEXT = 13
        GMEM_FIXED = 0x0000
        brut = texte.encode("utf-16-le") + b"\x00\x00"
        for _essai in range(50):          # ~1 s au total
            if user32.OpenClipboard(None):
                try:
                    user32.EmptyClipboard()
                    pointeur = kernel32.GlobalAlloc(GMEM_FIXED, len(brut))
                    if not pointeur:
                        return False, ("Copie impossible : plus assez de mémoire "
                                       "pour le presse-papiers.")
                    ctypes.memmove(pointeur, brut, len(brut))
                    if not user32.SetClipboardData(CF_UNICODETEXT, pointeur):
                        kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
                        kernel32.GlobalFree(pointeur)
                        return False, ("Copie impossible : le presse-papiers a refusé le texte "
                                       "(réessaie, puis redémarre le volet si ça persiste).")
                    return True, ""
                finally:
                    user32.CloseClipboard()
            time.sleep(0.02)
        return False, ("Presse-papiers occupé par une autre application : "
                       "ferme-la (ou réessaie dans un instant), la fenêtre reste utilisable.")
    except Exception as exc:
        return False, erreurs.complet(exc, "Copie dans le presse-papiers")


class ChoixJaquettes(tk.Toplevel):
    """Fenêtre de choix parmi six maquettes complètes."""

    def __init__(self, parent: tk.Tk, nom: str, propositions: list[bytes],
                 choisir, annuler=None):
        super().__init__(parent)
        self.nom = nom
        self.propositions = propositions
        self._choisir = choisir
        self._sur_annulation = annuler
        self._photos: list = []
        self._choisi = False
        self._annule = False
        self.title("Ziskbit · Choix de la jaquette")
        self.configure(bg=BG)
        _iconer(self, "ziskbit-nfc.ico", "Ziskbit.ChoixJaquette")
        largeur = min(1100, max(520, parent.winfo_screenwidth() - 180))
        hauteur = min(850, max(560, parent.winfo_screenheight() - 120))
        self.geometry(f"{largeur}x{hauteur}")
        self.minsize(480, 420)
        self.transient(parent)

        parent_contenu = interface.volet_defilant(self, fond=BG)
        entete = tk.Frame(parent_contenu, bg=BG)
        entete.pack(fill="x", padx=18, pady=(18, 8))
        tk.Label(entete, bg=BG, fg=TEXT,
                 text=f"Choisis la maquette de « {titre_affichage(nom)} »",
                 font=("Segoe UI Semibold", 16)).pack(anchor="w")
        description = tk.Label(
            entete, bg=BG, fg=MUTED, justify="left",
            text="Six propositions sont prêtes. Choisis celle à enregistrer ; "
                 "l’ancienne jaquette reste intacte jusqu’à ta validation.")
        description.pack(anchor="w", pady=(4, 0))
        interface.texte_fluide(description, marge=36)

        self._grille = tk.Frame(parent_contenu, bg=BG)
        self._grille.pack(fill="x", padx=10, pady=(4, 8))
        self._grille.bind("<Configure>", self._reorganiser, add="+")
        self._cartes = []
        for index, donnees in enumerate(propositions):
            carte = self._construire_carte(index, donnees)
            self._cartes.append(carte)
        self.after_idle(self._reorganiser)

        bas = tk.Frame(parent_contenu, bg=BG)
        bas.pack(fill="x", padx=18, pady=(4, 18))
        PillButton(bas, "Annuler", self.annuler, variant="nuit",
                   width=110, height=32).pack(side="right")
        self.bind("<Escape>", lambda _e: self.annuler())
        self.protocol("WM_DELETE_WINDOW", self.annuler)
        try:
            self.grab_set()
        except tk.TclError:
            pass

    def _construire_carte(self, index: int, donnees: bytes) -> tk.Frame:
        carte = tk.Frame(self._grille, bg=PANEL, highlightthickness=1,
                         highlightbackground=LINE, bd=0)
        photo = None
        try:
            with Image.open(io.BytesIO(donnees)) as image:
                image.thumbnail((150, 225), Image.LANCZOS)
                photo = ImageTk.PhotoImage(image, master=self)
            self._photos.append(photo)
            tk.Label(carte, image=photo, bg=PANEL).pack(padx=8, pady=(8, 4))
        except Exception:
            tk.Label(carte, text="Aperçu indisponible", bg=PANEL, fg=MUTED,
                     width=22, height=12).pack(padx=8, pady=8)
        tk.Label(carte, text=f"Maquette {index + 1}", bg=PANEL, fg=TEXT,
                 font=("Segoe UI", 10, "bold")).pack(pady=(2, 0))
        PillButton(carte, "Choisir",
                   lambda i=index: self._valider(i), variant="nuit_accent",
                   width=92, height=28, police=9).pack(pady=(4, 8))
        return carte

    def _reorganiser(self, _event=None):
        try:
            largeur = self._grille.winfo_width()
        except tk.TclError:
            return
        if largeur < 100:
            return
        colonnes = max(1, min(3, largeur // 210))
        for colonne in range(3):
            self._grille.columnconfigure(colonne, weight=1 if colonne < colonnes else 0)
        for index, carte in enumerate(self._cartes):
            carte.grid(row=index // colonnes, column=index % colonnes,
                       padx=8, pady=8, sticky="nsew")

    def _valider(self, index: int):
        if self._choisi:
            return
        self._choisi = True
        try:
            self._choisir(self.propositions[index])
        except Exception as exc:
            self._choisi = False
            erreurs.afficher(self, "Jaquette", exc, f"Jaquette de « {self.nom} »")
            return
        self.destroy()

    def annuler(self):
        if self._choisi or self._annule:
            return
        self._annule = True
        if self._sur_annulation is not None:
            self._sur_annulation()
        self.destroy()


class TagsNfc:
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title("Ziskbit · Tags NFC & QR codes")
        _iconer(root, "ziskbit-nfc.ico", "Ziskbit.Nfc")
        root.configure(bg=BG)
        # Taille de départ adaptée à l'écran ; une géométrie mémorisée
        # peut ensuite être restaurée par geometrie_volets.restaurer().
        largeur = min(1180, max(760, root.winfo_screenwidth() - 160))
        hauteur = min(820, max(560, root.winfo_screenheight() - 140))
        root.geometry(f"{largeur}x{hauteur}")
        root.minsize(500, 420)

        # Toute erreur dans un callback Tk est journalisee et affichee
        # dans la barre de statut : une fenetre qui devient vide sans
        # explication ne doit plus jamais arriver.
        root.report_callback_exception = self._erreur_callback

        self.serveur = charger_serveur()
        self.qr_images: list = []
        self.port = int(self.serveur.CONFIG_PAR_DEFAUT.get("port", 48721))

        self._style()
        self._construire()
        self.rafraichir()

    def _erreur_callback(self, _exc, valeur, _trace):
        """Exception dans un callback Tk : trace dans nfc.log + statut."""
        try:
            import traceback
            journaliser_volet("Erreur dans l'interface :\n"
                              + "".join(traceback.format_exception(valeur)).strip())
        except Exception:
            pass
        self._statut(erreurs.complet(valeur, "Erreur d'interface"), erreur=True)


    def _style(self):
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

    # --- construction -------------------------------------------------
    def _construire(self):
        parent = interface.volet_defilant(self.root, fond=BG)
        self._canvas_halos = None
        self._image_halos = None
        self._id_halos = None
        self._halos_attente = None
        self._halos_taille = None
        if Image is not None and ImageTk is not None:
            # Canvas placé sous le contenu : les halos restent visibles
            # dans les marges, sans modifier les cartes ni leur stabilité.
            self._canvas_halos = tk.Canvas(
                parent, bg=BG, highlightthickness=0, bd=0, takefocus=0)
            self._canvas_halos.place(x=0, y=0, relwidth=1, relheight=1)
            self._canvas_halos.tk.call("lower", self._canvas_halos._w)
            self._id_halos = self._canvas_halos.create_image(
                0, 0, anchor="nw", image="")
            self._canvas_halos.bind("<Configure>", self._programmer_halos, add="+")

        entete = RoundedPanel(parent, fill=PANEL, pad=18, radius=22,
                              line=LINE, ombre=OMBRE)
        entete.pack(fill="x", padx=18, pady=(18, 10))
        tk.Label(entete.content, text="Tags NFC & QR codes",
                 font=("Segoe UI Semibold", 18), bg=PANEL, fg=TEXT).pack(anchor="w")
        description = tk.Label(
            entete.content,
            text="Chaque action de nfc.json : écris-la dans un tag NFC ou imprime son QR code.",
            font=("Segoe UI", 10), bg=PANEL, fg=MUTED)
        description.pack(anchor="w", pady=(3, 8))
        interface.texte_fluide(description, marge=32)
        self.lbl_serveur = tk.Label(entete.content, font=("Segoe UI", 10, "bold"),
                                    bg=PANEL, fg=MUTED, anchor="w")
        self.lbl_serveur.pack(fill="x")
        interface.texte_fluide(self.lbl_serveur, marge=32)
        lignes = tk.Frame(entete.content, bg=PANEL)
        lignes.pack(fill="x", pady=(12, 0))
        ajouter_bouton = interface.rangee_fluide(lignes, espace=8, dessous=6)
        ajouter_bouton(PillButton(lignes, "Créer une action…", self.ouvrir_generateur,
                                  variant="nuit_accent", height=34))
        ajouter_bouton(PillButton(lignes, "Page d'écriture (téléphone)",
                                  self.ouvrir_ecriture, variant="nuit", height=34))
        ajouter_bouton(PillButton(lignes, "Rafraîchir", self.rafraichir,
                                  variant="nuit", height=34))

        self.carte_actions = tk.Frame(parent, bg=BG)
        self.carte_actions.pack(fill="x", padx=18, pady=(0, 8))
        self.cadre_chargement = tk.Frame(self.carte_actions, bg=BG)
        self.barre_chargement = ttk.Progressbar(
            self.cadre_chargement, mode="indeterminate")
        self.barre_chargement.pack(fill="x", padx=6, pady=(4, 2))
        self._barre_chargement_visible = False
        self._chargement_jaquette_apres = None
        self.cadre_cartes = tk.Frame(self.carte_actions, bg=BG)
        self.cadre_cartes.pack(fill="x")
        self.cadre_cartes.columnconfigure(0, weight=1)
        # Disposition en bulles : recalculee quand la fenetre change de
        # largeur (debounce : un seul recalcul par rafale de Configure).
        self.cadre_cartes.bind("<Configure>", self._programmer_disposition)
        self.bulles: list[tk.Frame] = []
        self._disposition_prevue = None
        self._disposition_attente = None

        self.lbl_statut = tk.Label(parent, font=("Segoe UI", 10), bg=BG, fg=MUTED,
                                   anchor="w", justify="left")
        self.lbl_statut.pack(fill="x", padx=6, pady=(4, 2))
        interface.texte_fluide(self.lbl_statut, marge=24)
        if self._canvas_halos is not None:
            self._canvas_halos.tk.call("lower", self._canvas_halos._w)
            self.root.after_idle(self._redessiner_halos)

    def _programmer_halos(self, _event=None):
        """Recalcule les halos après une rafale de redimensionnement."""
        if self._canvas_halos is None:
            return
        if self._halos_attente is not None:
            self.root.after_cancel(self._halos_attente)
        self._halos_attente = self.root.after(150, self._redessiner_halos)

    def _redessiner_halos(self):
        self._halos_attente = None
        if self._canvas_halos is None:
            return
        try:
            largeur = self._canvas_halos.winfo_width()
            hauteur = self._canvas_halos.winfo_height()
        except tk.TclError:
            return
        if largeur < 20 or hauteur < 20 or (largeur, hauteur) == self._halos_taille:
            return
        self._halos_taille = (largeur, hauteur)
        if largeur * hauteur > 16_000_000:
            journaliser_volet("Halos NFC : fond trop grand, affichage ignoré")
            return
        try:
            image = _generer_fond_halos(largeur, hauteur)
            photo = ImageTk.PhotoImage(image, master=self.root)
            self._image_halos = photo       # référence anti-GC
            self._canvas_halos.itemconfigure(self._id_halos, image=photo)
            self._canvas_halos.tag_lower(self._id_halos)
            self._canvas_halos.tk.call("lower", self._canvas_halos._w)
        except Exception as exc:
            journaliser_volet(f"Halos NFC : {exc}")

    def _statut(self, texte, erreur=False):
        self.lbl_statut.config(text=texte, fg=DANGER if erreur else MUTED)

    def _afficher_barre_chargement(self):
        """Affiche la barre seulement si la génération dure trop longtemps."""
        self._chargement_jaquette_apres = None
        if not getattr(self, "_generation_jaquette_active", False):
            return
        if self._barre_chargement_visible:
            return
        try:
            self.cadre_chargement.pack(fill="x", before=self.cadre_cartes,
                                       padx=6, pady=(4, 2))
            self.barre_chargement.start(12)
            self._barre_chargement_visible = True
        except tk.TclError:
            pass

    def _arret_barre_chargement(self):
        """Annule le délai et masque la barre sans toucher aux cartes."""
        if self._chargement_jaquette_apres is not None:
            try:
                self.root.after_cancel(self._chargement_jaquette_apres)
            except (tk.TclError, ValueError):
                pass
            self._chargement_jaquette_apres = None
        if not self._barre_chargement_visible:
            return
        try:
            self.barre_chargement.stop()
            self.cadre_chargement.pack_forget()
        except tk.TclError:
            pass
        self._barre_chargement_visible = False

    # --- donnees -------------------------------------------------------
    def config_actuelle(self) -> dict:
        config, _cree = self.serveur.charger_config()
        self.port = int(config.get("port", self.port))
        return config

    def rafraichir(self):
        try:
            config = self.config_actuelle()
            en_ligne = port_ouvert(self.port)
            self.lbl_serveur.config(
                text=(f"Serveur NFC : en ligne sur le port {self.port}" if en_ligne
                      else f"Serveur NFC : arrêté (port {self.port} — il démarre tout seul quand tu écris une puce)"),
                fg=VERT if en_ligne else DANGER)
            for bulle in self.bulles:
                bulle.destroy()
            self.bulles.clear()
            self.qr_images.clear()
            self._disposition_prevue = None
            actions = config.get("actions") if isinstance(config.get("actions"), dict) else {}
            if not actions:
                tk.Label(self.cadre_cartes, text="Aucune action déclarée dans nfc.json.",
                         font=("Segoe UI", 11), bg=BG, fg=MUTED).grid(row=0, column=0,
                                                                      pady=12)
            for nom, action in actions.items():
                try:
                    self.bulles.append(self._bulle(nom, action, config))
                except Exception as exc:
                    # Une bulle defective ne doit jamais vider le volet.
                    journaliser_volet(f"Bulle '{nom}' : {erreurs.complet(exc, 'Affichage')}")
                    tk.Label(self.cadre_cartes,
                             text=f"« {nom} » non affichable (voir %TEMP%\\nfc.log).",
                             font=("Segoe UI", 10), bg=BG, fg=DANGER
                             ).grid(row=len(self.bulles), column=0, pady=2)
            self._disposer_bulles()
            if self._canvas_halos is not None:
                # Les nouvelles cartes sont créées après le canvas : on le
                # replace explicitement au fond pour ne jamais les masquer.
                self._canvas_halos.tk.call("lower", self._canvas_halos._w)
        except Exception as exc:
            self._statut(erreurs.complet(exc, "Lecture de nfc.json"), erreur=True)

    # --- disposition en bulles -----------------------------------------
    def _programmer_disposition(self, _event=None):
        if self._disposition_attente is None:
            self._disposition_attente = self.root.after(120, self._disposer_bulles)

    def _disposer_bulles(self):
        if self._disposition_attente is not None:
            self.root.after_cancel(self._disposition_attente)
            self._disposition_attente = None
        if not self.bulles:
            return
        try:
            largeur = self.cadre_cartes.winfo_width()
        except tk.TclError:
            return
        if largeur < 120:
            return   # fenetre pas encore affichee : le Configure suivra
        colonnes = max(1, largeur // (LARGEUR_BULLE + 12))
        cle = (len(self.bulles), colonnes, largeur)
        if cle == self._disposition_prevue:
            return
        self._disposition_prevue = cle
        for colonne in range(colonnes):
            self.cadre_cartes.columnconfigure(colonne, weight=1)
        for i, bulle in enumerate(self.bulles):
            bulle.grid(row=i // colonnes, column=i % colonnes,
                       padx=6, pady=6, sticky="nsew")
        colonnes_effectives = max(1, min(colonnes, len(self.bulles)))
        largeur_disponible = max(
            80, (largeur - 12 * colonnes_effectives) // colonnes_effectives - 22)
        for bulle in self.bulles:
            info = getattr(bulle, "_nfc_info", None)
            if info is not None:
                info["largeur_disponible"] = largeur_disponible
            self._programmer_adaptation_bulle(bulle)

    def _programmer_adaptation_bulle(self, bulle):
        """Programme un recalcul des images après une rafale de Configure."""
        info = getattr(bulle, "_nfc_info", None)
        if not info or info.get("attente") is not None:
            return
        try:
            info["attente"] = self.root.after(
                100, lambda b=bulle: self._adapter_bulle(b))
        except tk.TclError:
            pass

    def _adapter_bulle(self, bulle):
        """Adapte jaquette, QR et libellés à la largeur réelle de la carte."""
        info = getattr(bulle, "_nfc_info", None)
        if not info:
            return
        info["attente"] = None
        try:
            largeur = (info.get("largeur_disponible")
                       or info["interieur"].winfo_width())
        except tk.TclError:
            return
        if largeur < 80 or abs(largeur - info.get("largeur", 0)) < 6:
            return
        info["largeur"] = largeur
        cible = max(96, min(420, largeur - 20))

        if info.get("photo_label") is not None:
            if abs(cible - info.get("largeur_jaquette", 0)) >= 6:
                ancienne = info.get("photo_jaquette")
                photo = self._photo_jaquette(info["nom"], largeur=cible)
                if photo is not None:
                    info["photo_label"].config(image=photo)
                    info["photo_jaquette"] = photo
                    info["largeur_jaquette"] = cible
                    if ancienne in self.qr_images:
                        self.qr_images.remove(ancienne)
        elif info.get("cadre_vide") is not None:
            info["cadre_vide"].config(width=cible)
            for enfant in info["cadre_vide"].winfo_children():
                if isinstance(enfant, tk.Label):
                    enfant.config(wraplength=max(80, cible - 12))

        if info.get("qr_label") is not None:
            cible_qr = max(80, min(280, largeur - 60))
            if abs(cible_qr - info.get("largeur_qr", 0)) >= 6:
                ancien_qr = info.get("qr_photo")
                qr = self._qr_photo(info["url"], largeur=cible_qr)
                if qr is not None:
                    info["qr_label"].config(image=qr)
                    info["qr_photo"] = qr
                    info["largeur_qr"] = cible_qr
                    if ancien_qr in self.qr_images:
                        self.qr_images.remove(ancien_qr)

        if info.get("nom_label") is not None:
            info["nom_label"].config(wraplength=max(120, largeur))

    def _bulle(self, nom: str, action: dict, config: dict) -> tk.Frame:
        """Une bulle = une carte nuit : jaquette, QR et actions."""
        type_action = str(action.get("type", "?")).lower()
        libelles = {"steam": "jeu Steam", "xbox": "Xbox / Store",
                    "url": "lien Playnite" if str(action.get("url", "")).startswith("playnite://")
                    else "lien web", "script": "programme", "exe": "programme"}
        accents = {"steam": ACCENT, "xbox": "#9b59b6", "url": VERT,
                   "script": "#f0a35e", "exe": "#f0a35e"}
        categorie = nfc_contexte.categorie_action(nom, action)
        accents_contexte = {"cours": ACCENT, "photos": "#4cc9f0",
                            "lumiere": "#f0a35e", "ecrans": VERT,
                            "musique": "#f072b6", "plex": "#e50914"}
        accent_type = accents_contexte.get(categorie, accents.get(type_action, ACCENT))

        # Carte simple volontairement : pas de RoundedPanel par bulle,
        # pour conserver la stabilité du volet sur les vieilles versions Tk.
        bulle = tk.Frame(self.cadre_cartes, bg=PANEL, highlightthickness=1,
                         highlightbackground=LINE, bd=0)
        tk.Frame(bulle, bg=accent_type, height=3).pack(fill="x")
        interieur = tk.Frame(bulle, bg=PANEL)
        interieur.pack(fill="x", padx=10, pady=10)
        photo_label = None
        cadre_vide = None
        etiquette_qr = None

        # Grande jaquette (ou cadre neutre tant qu'il n'y en a pas).
        photo = self._photo_jaquette(nom)
        if photo is not None:
            photo_label = tk.Label(interieur, image=photo, bg=PANEL)
            photo_label.pack()
        else:
            cadre_vide = tk.Frame(interieur, bg=CHAMP, highlightthickness=1,
                                  highlightbackground=LINE, width=IMAGE_LARGEUR,
                                  height=IMAGE_VIDE)
            cadre_vide.pack()
            cadre_vide.pack_propagate(False)
            tk.Label(cadre_vide, text="Pas d'image\n(bouton Jaquette)",
                     font=("Segoe UI", 9), bg=CHAMP, fg=MUTED,
                     justify="center").place(relx=0.5, rely=0.5, anchor="center")

        label_nom = tk.Label(interieur, text=titre_affichage(nom, action),
                             font=("Segoe UI Semibold", 12),
                             bg=PANEL, fg=TEXT, wraplength=IMAGE_LARGEUR - 6,
                             justify="center")
        label_nom.pack(pady=(10, 0))
        interface.texte_fluide(label_nom, marge=20)
        tk.Label(interieur, text=libelles.get(type_action, type_action),
                 font=("Segoe UI", 9, "bold"), bg=PANEL, fg=accent_type).pack(pady=(2, 0))

        ip = self.serveur.ip_serveur(config)
        url = f"http://{ip}:{self.port}/launch/{nom}?t={config.get('token', '')}"
        apercu = self._qr_photo(url)
        if apercu is not None:
            tuile_qr = tk.Frame(interieur, bg="#ffffff", highlightthickness=1,
                                highlightbackground=LINE, bd=0)
            tuile_qr.pack(pady=(10, 0), padx=18)
            etiquette_qr = tk.Label(tuile_qr, image=apercu, bg="#ffffff", cursor="hand2")
            etiquette_qr.pack(padx=6, pady=6)
            etiquette_qr.bind("<Button-1>",
                              lambda e, n=nom, u=url: self.imprimer_qr(n, u))
            tk.Label(interieur, text="Scan pour lancer · clic pour imprimer",
                     font=("Segoe UI", 8), bg=PANEL, fg=MUTED).pack(pady=(5, 0))

        boutons = tk.Frame(interieur, bg=PANEL)
        boutons.pack(fill="x", pady=(10, 0))
        for colonne in range(3):
            boutons.columnconfigure(colonne, weight=1)
        PillButton(boutons, "Tester", lambda n=nom: self.tester(n),
                   variant="nuit_accent", width=86, height=28, police=8
                   ).grid(row=0, column=0, columnspan=3, sticky="ew", pady=(0, 4))
        PillButton(boutons, "Copier l'URL", lambda u=url: self.copier(u),
                   variant="nuit", width=86, height=28, police=8
                   ).grid(row=1, column=0, columnspan=3, sticky="ew", pady=(0, 4))
        PillButton(boutons, "Imprimer le QR", lambda n=nom, u=url: self.imprimer_qr(n, u),
                   variant="nuit", width=86, height=28, police=8
                   ).grid(row=2, column=0, columnspan=3, sticky="ew", pady=(0, 4))
        PillButton(boutons, "Renommer", lambda n=nom: self.renommer(n),
                   variant="nuit", width=58, height=28, police=8
                   ).grid(row=3, column=0, sticky="ew")
        bouton_jaquette = PillButton(boutons, "Jaquette", lambda: None,
                                     variant="nuit", width=58, height=28, police=8)
        bouton_jaquette.command = (lambda n=nom, a=action, b=bouton_jaquette:
                                   self.jaquette_menu(n, a, b))
        bouton_jaquette.grid(row=3, column=1, sticky="ew", padx=(2, 2))
        PillButton(boutons, "Supprimer", lambda n=nom: self.supprimer(n),
                   variant="nuit_danger", width=58, height=28, police=8
                   ).grid(row=3, column=2, sticky="ew")
        bulle._nfc_info = {
            "nom": nom,
            "url": url,
            "interieur": interieur,
            "photo_label": photo_label,
            "photo_jaquette": photo,
            "largeur_jaquette": IMAGE_LARGEUR if photo is not None else 0,
            "cadre_vide": cadre_vide,
            "nom_label": label_nom,
            "qr_label": etiquette_qr,
            "qr_photo": apercu,
            "largeur_qr": IMAGE_LARGEUR if apercu is not None else 0,
            "largeur": 0,
            "attente": None,
        }
        interieur.bind(
            "<Configure>",
            lambda _e, b=bulle: self._programmer_adaptation_bulle(b))
        self._programmer_adaptation_bulle(bulle)
        return bulle

    def imprimer_qr(self, nom: str, url: str):
        """Ouvre une page prete a imprimer : le QR en grand + le nom.

        Page HTML dans %TEMP% : le navigateur ouvre le dialogue
        d'impression tout seul (sinon Ctrl+P). Le QR est genere en
        haute resolution pour rester net sur le papier.
        """
        if qrcode is None:
            self._statut("Module qrcode manquant : pip install qrcode")
            return
        try:
            import base64
            import html as module_html
            import tempfile
            image = qrcode.make(url,
                                error_correction=qrcode.constants.ERROR_CORRECT_M,
                                box_size=10, border=4)
            tampon = io.BytesIO()
            image.save(tampon, "PNG")
            data_uri = ("data:image/png;base64,"
                        + base64.b64encode(tampon.getvalue()).decode("ascii"))
            nom_affiche = titre_affichage(nom)
            nom_sure = module_html.escape(nom_affiche)
            url_sure = module_html.escape(url)
            page = f"""<!doctype html>
<html lang="fr"><head><meta charset="utf-8">
<title>Ziskbit — QR {nom_sure}</title>
<style>
  body {{ font-family: "Segoe UI", Arial, sans-serif; text-align: center;
         margin: 24px; }}
  img {{ width: 400px; height: 400px; image-rendering: pixelated; }}
  h1 {{ font-size: 24px; margin: 10px 0; }}
  p {{ color: #555; font-size: 13px; }}
  .noprint {{ display: none; }}
  @media screen {{ .noprint {{ display: block; color: #999; font-size: 12px; }} }}
</style></head>
<body onload="window.print()">
<h1>{nom_sure}</h1>
<img src="{data_uri}" alt="QR code de {nom_sure}">
<p>Scannez ce code avec la caméra du téléphone pour lancer « {nom_sure} ».</p>
<p style="font-size: 11px">{url_sure}</p>
<p class="noprint">Si le dialogue d'impression ne s'est pas ouvert,
appuyez sur Ctrl+P.</p>
</body></html>"""
            sans_risque = "".join(
                c if c.isalnum() or c in "._-" else "_" for c in nom) or "action"
            chemin = Path(tempfile.gettempdir()) / f"Ziskbit-QR-{sans_risque}.html"
            chemin.write_text(page, encoding="utf-8")
            os.startfile(str(chemin))
            self._statut(f"QR de « {nom_affiche} » prêt à imprimer "
                         "(le dialogue s'ouvre dans le navigateur).")
        except Exception as exc:
            self._statut(f"Impression du QR impossible : {exc}")

    def _qr_photo(self, url: str, largeur: int = IMAGE_LARGEUR):
        if qrcode is None or ImageTk is None:
            return None
        try:
            # Taille dynamique : le QR remplit la largeur de la bulle,
            # avec des modules entiers (net, sans redimensionnement).
            qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M,
                               border=2)
            qr.add_data(url)
            qr.make(fit=True)
            modules = qr.modules_count + 4        # bordure de 2 de chaque cote
            qr.box_size = max(1, largeur // modules)
            image = qr.make_image(fill_color="black", back_color="white")
            # PilImage.width est le nombre de modules ; get_image() donne
            # le vrai PIL Image pour contrôler les pixels affichés.
            pil = image.get_image() if hasattr(image, "get_image") else image
            if pil.width > largeur:
                # URL tres longue : on reste dans la largeur de la bulle
                haut = max(1, round(pil.height * largeur / pil.width))
                pil = pil.resize((largeur, haut), Image.LANCZOS)
            photo = ImageTk.PhotoImage(pil, master=self.root)
            self.qr_images.append(photo)
            return photo
        except Exception:
            return None

    # --- jaquettes ------------------------------------------------------
    def _dossier_disquettes(self) -> Path:
        return Path(self.serveur.DOSSIER) / "disquettes"

    def _photo_jaquette(self, nom: str, largeur: int = IMAGE_LARGEUR):
        """Grande jaquette de la bulle, ou None si absente."""
        chemin = self.serveur.chemin_jaquette(nom)
        if chemin is None or Image is None or ImageTk is None:
            return None
        try:
            # Lecture en memoire + load() : un fichier a moitie ecrit par
            # une generation concurrente ne peut pas laisser une
            # PhotoImage morte dans la bulle.
            with Image.open(io.BytesIO(chemin.read_bytes())) as image:
                image.load()
                ratio = image.height / max(1, image.width)
                hauteur = max(1, round(largeur * ratio))
                if image.size != (largeur, hauteur):
                    image = image.resize((largeur, hauteur), Image.LANCZOS)
                # Coins arrondis peints avec la couleur de la carte : le
                # rendu reste fiable même sur les versions Tk sans alpha.
                fond = ImageColor.getrgb(PANEL)
                if "A" in image.getbands():
                    image = Image.alpha_composite(
                        Image.new("RGBA", image.size, fond + (255,)),
                        image.convert("RGBA"))
                image = image.convert("RGB")
                masque = Image.new("L", image.size, 0)
                rayon = min(14, image.width // 4, image.height // 4)
                ImageDraw.Draw(masque).rounded_rectangle(
                    (0, 0, image.width - 1, image.height - 1), radius=rayon, fill=255)
                affiche = Image.new("RGB", image.size, fond)
                affiche.paste(image, (0, 0), masque)
                ImageDraw.Draw(affiche).rounded_rectangle(
                    (0, 0, image.width - 1, image.height - 1), radius=rayon,
                    outline=ImageColor.getrgb(LINE), width=1)
                photo = ImageTk.PhotoImage(affiche, master=self.root)
            self.qr_images.append(photo)
            return photo
        except Exception as exc:
            journaliser_volet(f"Image de '{nom}' illisible : {exc}")
            return None

    def _retirer_jaquettes(self, nom: str):
        """Supprime les fichiers jaquette existants (png et jpg)."""
        dossier = self._dossier_disquettes() / nom
        for fichier in ("jaquette.png", "jaquette.jpg"):
            (dossier / fichier).unlink(missing_ok=True)

    def jaquette_menu(self, nom: str, action: dict, bouton):
        menu = tk.Menu(self.root, tearoff=0, bg=PANEL, fg=TEXT,
                       activebackground=ACCENT, activeforeground="#10121c",
                       relief="flat", bd=0)
        menu.add_command(label="Générer automatiquement",
                         command=lambda: self.jaquette_automatique(nom, action))
        menu.add_command(label="Générer 6 maquettes…",
                         command=lambda: self.jaquette_generer(nom, action))
        menu.add_command(label="Choisir une image…",
                         command=lambda: self.jaquette_choisir(nom))
        menu.add_separator()
        menu.add_command(label="Supprimer la jaquette",
                         command=lambda: self.jaquette_supprimer(nom))
        try:
            menu.tk_popup(bouton.winfo_rootx(),
                          bouton.winfo_rooty() + bouton.winfo_height())
        finally:
            menu.grab_release()

    def jaquette_automatique(self, nom: str, action: dict):
        """Conserve l'ancienne génération automatique, sans bloquer Tk."""
        if getattr(self, "_generation_jaquette_active", False):
            self._statut("La génération de maquettes est déjà en cours…")
            return
        self._arret_barre_chargement()
        self._generation_jaquette_active = True
        self._statut(f"Jaquette de « {nom} » : recherche en cours…")
        self.root.update_idletasks()
        resultat: dict = {}
        echeance = time.monotonic() + DELAI_MAX_GENERATION_JAQUETTE_S

        def travail():
            try:
                biblio = charger_biblio()
                resultat["chemin"] = biblio.jaquette_action(nom, action)
            except Exception as exc:
                resultat["erreur"] = exc

        def surveiller():
            if "chemin" in resultat:
                self._generation_jaquette_active = False
                self._apres_jaquette(nom, resultat["chemin"])
            elif "erreur" in resultat:
                self._generation_jaquette_active = False
                journaliser_volet(f"Generation '{nom}' : {resultat['erreur']}")
                self._statut(erreurs.complet(resultat["erreur"],
                                             f"Jaquette de « {nom} »"), erreur=True)
            elif time.monotonic() >= echeance:
                self._generation_jaquette_active = False
                self._statut("La génération a expiré : l'ancienne image est conservée.",
                             erreur=True)
            else:
                self.root.after(200, surveiller)

        threading.Thread(target=travail, daemon=True, name=f"jaquette-{nom}").start()
        self.root.after(200, surveiller)

    def _apres_jaquette(self, nom: str, chemin):
        if chemin is not None:
            dossier = chemin.parent
            for nom_fichier in ("jaquette.png", "jaquette.jpg"):
                ancien = dossier / nom_fichier
                if ancien != chemin:
                    try:
                        ancien.unlink(missing_ok=True)
                    except OSError:
                        pass
            self._statut(f"Jaquette de « {nom} » mise à jour (affichée aussi sur le téléphone).")
        else:
            self._statut(f"Pas de jaquette trouvée pour « {nom} » : essaie « Choisir une image… ».",
                         erreur=True)
        self.rafraichir()

    def jaquette_generer(self, nom: str, action: dict):
        """Propose six maquettes, puis n'enregistre que le choix validé."""
        if getattr(self, "_generation_jaquette_active", False):
            self._statut("La génération de maquettes est déjà en cours…")
            return
        self._arret_barre_chargement()
        self._generation_jaquette_active = True
        self._chargement_jaquette_apres = self.root.after(
            DELAI_BARRE_JAQUETTE_MS, self._afficher_barre_chargement)
        self._statut(f"Génération de 6 maquettes pour « {nom} »…")
        self.root.update_idletasks()
        resultat: dict = {}
        echeance = time.monotonic() + DELAI_MAX_GENERATION_JAQUETTE_S

        def travail():
            try:
                biblio = charger_biblio()
                resultat["propositions"] = biblio.propositions_jaquettes(
                    nom, action, nombre=6)
            except Exception as exc:
                resultat["erreur"] = exc

        def surveiller():
            """Relit le résultat du thread sans appeler Tk depuis celui-ci."""
            if "propositions" in resultat:
                self._arret_barre_chargement()
                self._generation_jaquette_active = False
                propositions = resultat["propositions"]
                if not propositions:
                    self._statut("Aucune maquette générée : l'ancienne image est conservée.",
                                 erreur=True)
                    return
                try:
                    ChoixJaquettes(
                        self.root, nom, propositions,
                        lambda donnees: self._enregistrer_proposition(nom, donnees),
                        annuler=lambda: self._statut(
                            "Choix annulé : jaquette actuelle conservée."))
                except Exception as exc:
                    journaliser_volet(f"Choix des jaquettes '{nom}' : {exc}")
                    self._statut(erreurs.complet(exc, f"Jaquette de « {nom} »"),
                                 erreur=True)
            elif "erreur" in resultat:
                self._arret_barre_chargement()
                self._generation_jaquette_active = False
                journaliser_volet(f"Generation '{nom}' : {resultat['erreur']}")
                self._statut(erreurs.complet(resultat["erreur"],
                                             f"Jaquette de « {nom} »"), erreur=True)
            elif time.monotonic() >= echeance:
                self._arret_barre_chargement()
                self._generation_jaquette_active = False
                self._statut("La génération a expiré : l'ancienne image est conservée.",
                             erreur=True)
            else:
                self.root.after(200, surveiller)

        threading.Thread(target=travail, daemon=True, name=f"jaquette-{nom}").start()
        self.root.after(200, surveiller)

    def _enregistrer_proposition(self, nom: str, donnees: bytes):
        """Enregistre le choix et ne supprime l'ancien format qu'ensuite."""
        biblio = charger_biblio()
        chemin = biblio.enregistrer_jaquette(nom, donnees)
        if chemin is None:
            raise RuntimeError("La maquette n'a pas pu être enregistrée.")
        dossier = chemin.parent
        for nom_fichier in ("jaquette.png", "jaquette.jpg"):
            ancien = dossier / nom_fichier
            if ancien != chemin:
                try:
                    ancien.unlink(missing_ok=True)
                except OSError:
                    pass
        self._statut(f"Jaquette de « {nom} » remplacée par ta sélection.")
        self.rafraichir()

    def jaquette_choisir(self, nom: str):
        fichier = filedialog.askopenfilename(
            parent=self.root, title=f"Jaquette pour « {titre_affichage(nom)} »",
            filetypes=[("Images", "*.png *.jpg *.jpeg *.webp *.bmp"),
                       ("Tous les fichiers", "*.*")])
        if not fichier:
            return
        dossier = self._dossier_disquettes() / nom
        try:
            dossier.mkdir(parents=True, exist_ok=True)
            self._retirer_jaquettes(nom)
            destination = dossier / "jaquette.png"
            if Image is not None:
                with Image.open(fichier) as image:
                    image.thumbnail((600, 900))
                    if image.mode not in ("RGB", "RGBA"):
                        image = image.convert("RGB")
                    image.save(destination)
            else:
                extension = Path(fichier).suffix.lower()
                destination = dossier / ("jaquette.png" if extension == ".png" else "jaquette.jpg")
                shutil.copyfile(fichier, destination)
        except Exception as exc:
            erreurs.afficher(self.root, "Jaquette", exc, f"Jaquette de « {nom} »")
            return
        self._statut(f"Jaquette de « {nom} » remplacée (affichée aussi sur le téléphone).")
        self.rafraichir()

    def jaquette_supprimer(self, nom: str):
        self._retirer_jaquettes(nom)
        self._statut(f"Jaquette de « {nom} » supprimée : la page du téléphone reste sans image.")
        self.rafraichir()


    # --- actions -------------------------------------------------------
    def renommer(self, nom: str):
        nouveau = simpledialog.askstring(
            "Renommer l'action", f"Nouveau nom pour « {nom} » :\n(minuscules, chiffres et tirets)",
            initialvalue=nom, parent=self.root)
        if not nouveau or nouveau.strip() == nom:
            return
        try:
            ok, message = self.serveur.renommer_action(nom, nouveau)
        except Exception as exc:
            erreurs.afficher(self.root, "Renommer l'action", exc, "Renommage")
            return
        if ok:
            self._statut(f"{message} (réécris la puce ou réimprime le QR.)")
            self.rafraichir()
        else:
            messagebox.showwarning("Renommer l'action", message, parent=self.root)

    def supprimer(self, nom: str):
        if not messagebox.askyesno(
                "Supprimer l'action",
                f"Supprimer « {nom} » ?\n\nLe tag NFC ou le QR code déjà écrits ne "
                "répondront plus, et le sous-dossier disquette correspondant est supprimé.",
                parent=self.root):
            return
        try:
            ok, message = self.serveur.supprimer_action(nom)
        except Exception as exc:
            erreurs.afficher(self.root, "Supprimer l'action", exc, "Suppression")
            return
        if ok:
            self._statut(message)
            self.rafraichir()
        else:
            messagebox.showwarning("Supprimer l'action", message, parent=self.root)

    def copier(self, url: str):
        ok, message = copier_presse_papiers(url, racine=self.root)
        if ok:
            self._statut("URL copiée : colle-la dans NFC Tools (Écrire > Ajouter un enregistrement > URL).")
        else:
            self._statut(message, erreur=True)

    def tester(self, nom: str):
        try:
            config = self.config_actuelle()
            ok, message = self.serveur.lancer_action(nom, config.get("actions") or {})
        except Exception as exc:
            erreurs.afficher(self.root, "Tester l'action", exc, f"Test de « {nom} »")
            return
        self._statut(message, erreur=not ok)

    def _demarrer_serveur_si_besoin(self):
        if port_ouvert(self.port):
            return True
        # Processus fusionné : transmet au superviseur s'il tourne déjà.
        script = Path(__file__).with_name("ziskbit-services.py")
        if not script.is_file():
            self._statut(f"ziskbit-services.py introuvable : {script}", erreur=True)
            return False
        subprocess.Popen([sys.executable, str(script), "nfc"], cwd=str(script.parent),
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.root.update_idletasks()
        self.root.after(1200, self.rafraichir)
        return True

    def ouvrir_ecriture(self):
        try:
            config = self.config_actuelle()
            if not self._demarrer_serveur_si_besoin():
                return
            ip = self.serveur.ip_serveur(config)
            url = f"http://{ip}:{self.port}/ecriture?t={config.get('token', '')}"
            webbrowser.open(url)
            self._statut("Page d'écriture ouverte : ouvre-la sur le téléphone (même réseau), ou scanne le QR affiché.")
            self.rafraichir()
        except Exception as exc:
            erreurs.afficher(self.root, "Page d'écriture", exc, "Ouverture de la page d'écriture")

    def ouvrir_generateur(self):
        script = Path(__file__).with_name("nfc-generateur.py")
        if not script.is_file():
            self._statut(f"nfc-generateur.py introuvable : {script}", erreur=True)
            return
        subprocess.Popen([sys.executable, str(script)], cwd=str(script.parent),
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def main():
    journaliser_volet("Volet Tags NFC ouvert")
    try:
        root = tk.Tk()
        TagsNfc(root)
        geometrie_volets.restaurer(root, "nfc")
        geometrie_volets.brancher_fermeture(root, "nfc")
        root.mainloop()
    except Exception as exc:
        # pythonw n'affiche rien : le plantage est trace dans nfc.log et
        # montre a l'utilisateur au lieu de laisser une fenetre vide.
        import traceback
        journaliser_volet("Plantage du volet :\n" + traceback.format_exc())
        try:
            erreurs.afficher(None, "Volet Tags NFC", exc, "Ouverture du volet")
        except Exception:
            pass
        raise


if __name__ == "__main__":
    main()
