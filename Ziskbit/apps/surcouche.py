# -*- coding: utf-8 -*-
"""Surcouche visuelle des événements MIDI : pastille flottante en bas d'écran.

Quand une action mappée se déclenche, une pastille « pilule » apparaît en
bas-centre de l'écran : badge circulaire coloré selon le type d'action (avec
anneau de progression animé autour du pictogramme pour les knobs et faders),
titre et pourcentage. Elle apparaît en fondu avec une légère montée et
s'efface en fondu après ~1,4 s sans activité.

La forme est dessinée avec Pillow en sur-échantillonnage 4× puis réduite
(LANCZOS) : vrais demi-cercles parfaits et bords lissés (anti-aliasés),
ce que le Canvas de Tk ne sait pas faire (pas d'arcs nets, pas de
lissage). Les textes (pictogramme, titre, pourcentage) restent des polices
Tk dessinées par-dessus l'image, pour rester nets et recolorables à chaud.

Réglable depuis le volet MIDI (bouton « Pastilles… ») : activation,
thème de couleurs et échelle. Les réglages vivent dans
%LOCALAPPDATA%/Ziskbit/surcouche.json et sont lus à chaud : changer
thème/échelle dans le volet s'applique en ~1 s, sans redémarrage. Une action
peut aussi recevoir un fichier WAV/MP3 à jouer à son apparition.

Le fil Tk tourne en tâche de fond du service (pythonw) : les volets peuvent
être fermés, la pastille s'affiche quand même. Les événements arrivent par
une file : seuls le dernier picto/valeur/titre comptent, le rendu est
limité à ~30 img/s quelle que soit la cadence MIDI.
"""
import json
import os
import queue
import threading
from pathlib import Path

L_BASE, H_BASE = 340, 96
TRANSPARENCE = "#010101"   # couleur clé : invisible
DUREE = 1.4                # secondes avant effacement (par défaut)
SUR_ECH = 4                # sur-échantillonnage du dessin Pillow (anti-aliasing)

# Thèmes : nom -> couleurs (fond, contour, accent, texte). Fond sombre et
# profond, contour discret, accent vif : la pastille doit se lire d'un coup
# d'œil sans casser le fond d'écran. Les clés sont celles que le volet MIDI
# affiche dans son aperçu (surcouche_themes_couleurs) — ne pas les renommer.
THEMES = {
    "Nuit":     {"fond": "#10141c", "contour": "#2b3547", "accent": "#4f8cff", "texte": "#f2f5fb"},
    "Ardoise":  {"fond": "#171c26", "contour": "#3b455f", "accent": "#7aa2ff", "texte": "#eef2fa"},
    "Aurore":   {"fond": "#f7f8fc", "contour": "#d3dae8", "accent": "#4f63ff", "texte": "#1c2437"},
    "Ambre":    {"fond": "#171310", "contour": "#4d3c29", "accent": "#ffb84d", "texte": "#faf3e7"},
    "Rose":     {"fond": "#1a1216", "contour": "#513545", "accent": "#ff70a6", "texte": "#fdeef4"},
}

CONFIG_DEFAUT = {"actif": True, "theme": "Nuit", "echelle": 1.0, "duree": DUREE}

APPDATA = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local")))
FICHIER_CONFIG = APPDATA / "Ziskbit" / "surcouche.json"
DOSSIER_APPS = Path(__file__).resolve().parent
DOSSIER_PICTOS = DOSSIER_APPS / "pictos"
FICHIER_CATALOGUE_PICTOS = DOSSIER_PICTOS / "catalogue.json"

PICTOS = {
    "voicemeeter": "🎚️",
    "lampe": "💡",
    "obs": "🎥",
    "launch_exe": "🚀",
    "audio": "🎵",
    "disquette": "🎮",
    "url": "🌐",
    "hotkey": "⌨️",
    "commande": "⚙️",
}

# Couleur du badge (et de l'anneau de progression) par pictogramme : chaque
# type d'action a sa teinte, pour une lecture instantanée en périphérie de
# vision. La teinte est diluée dans le fond du thème (voir _melange).
COULEURS_PICTOS = {
    "🎚️": "#4f8cff",   # fader / volume : bleu
    "🎛️": "#8b93a7",   # knob / réglage : gris bleuté
    "💡": "#ffb84d",   # lampe : ambre
    "🎤": "#34d399",   # micro : vert
    "🎥": "#a78bfa",   # obs : violet
    "🚀": "#34d399",   # lancement : vert
    "🎮": "#f472b6",   # disquette : rose
    "🌐": "#38bdf8",   # url : cyan
    "⌨️": "#94a3b8",   # raccourci : gris bleuté
    "⚙️": "#fbbf24",   # commande : jaune
    "🔊": "#38bdf8",   # volume : cyan
    "🔇": "#64748b",   # muet : gris
    "⏺": "#ef4444",   # enregistrement : rouge
    "🎨": "#f472b6",   # couleur : rose
    "🌡️": "#fb923c",  # température : orange
    "🖥️": "#94a3b8",  # écran / PC : gris bleuté
    "🎵": "#a78bfa",   # musique : violet
    "⏰": "#fbbf24",   # minuteur : jaune
    "🔔": "#fbbf24",   # notification : jaune
}


# Nom lisible par défaut de chaque pictogramme (pour les listes et la
# gestion dans les Paramètres). La clé reste le pictogramme ; un nom
# personnalisé dans la config "types" prend le pas sur cette table.
NOMS_TYPES = {
    "🎚️": "Volume / fader", "🎛️": "Knob / réglage", "💡": "Lumière",
    "🎤": "Micro", "🎥": "OBS / caméra", "🚀": "Lancement programme",
    "🎮": "Disquette / jeu", "🌐": "Site web", "⌨️": "Raccourci clavier",
    "⚙️": "Commande", "🔊": "Volume", "🔇": "Muet", "⏺": "Enregistrement",
    "🎨": "Couleur", "🌡️": "Température", "🖥️": "Écran / PC",
    "🎵": "Musique", "⏰": "Minuteur", "🔔": "Notification",
}


def _melange(c1: str, c2: str, t: float) -> str:
    """Mélange deux couleurs hex (#rrggbb) : t=0 → c1, t=1 → c2."""
    try:
        r1, v1, b1 = int(c1[1:3], 16), int(c1[3:5], 16), int(c1[5:7], 16)
        r2, v2, b2 = int(c2[1:3], 16), int(c2[3:5], 16), int(c2[5:7], 16)
        m = lambda a, b: int(round(a + (b - a) * t))
        return "#%02x%02x%02x" % (m(r1, r2), m(v1, v2), m(b1, b2))
    except Exception:
        return c1


def _rgb(couleur: str):
    """'#rrggbb' -> (r, v, b)."""
    return (int(couleur[1:3], 16), int(couleur[3:5], 16), int(couleur[5:7], 16))


def config_lire() -> dict:
    """Réglages actuels, valeurs par défaut garanties et bornées."""
    cfg = dict(CONFIG_DEFAUT)
    try:
        cfg.update(json.loads(FICHIER_CONFIG.read_text(encoding="utf-8")))
    except Exception:
        pass
    if cfg.get("theme") not in THEMES:
        cfg["theme"] = CONFIG_DEFAUT["theme"]
    try:
        cfg["echelle"] = round(min(2.0, max(0.5, float(cfg["echelle"]))), 2)
    except (TypeError, ValueError):
        cfg["echelle"] = 1.0
    try:
        cfg["duree"] = round(min(5.0, max(0.5, float(cfg["duree"]))), 2)
    except (TypeError, ValueError):
        cfg["duree"] = DUREE
    cfg["actif"] = bool(cfg.get("actif", True))
    return cfg


def config_ecrire(partiel: dict) -> dict:
    """Fusionne et enregistre les réglages (appliqués à chaud par le service)."""
    cfg = config_lire()
    cfg.update(partiel or {})
    if cfg.get("theme") not in THEMES:
        cfg["theme"] = CONFIG_DEFAUT["theme"]
    FICHIER_CONFIG.parent.mkdir(parents=True, exist_ok=True)
    FICHIER_CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2),
                              encoding="utf-8")
    return cfg


def charger_catalogue_icones() -> list:
    """Catalogue des icônes PNG, ou liste vide s'il est illisible."""
    try:
        data = json.loads(FICHIER_CATALOGUE_PICTOS.read_text(encoding="utf-8"))
        categories = data.get("categories") or []
        if not isinstance(categories, list):
            return []
        resultat = []
        for categorie in categories:
            if not isinstance(categorie, dict):
                continue
            icones = []
            for icone in categorie.get("icones") or []:
                if not isinstance(icone, dict):
                    continue
                identifiant = str(icone.get("id") or "").strip()
                if not identifiant:
                    continue
                icones.append({
                    "id": identifiant,
                    "nom": str(icone.get("nom") or identifiant),
                    "fichier": str(icone.get("fichier") or ""),
                    "emoji": str(icone.get("emoji") or ""),
                })
            resultat.append({
                "nom": str(categorie.get("nom") or "Images"),
                "icones": icones,
            })
        return resultat
    except Exception:
        return []


def entree_icône(valeur):
    """Entrée du catalogue pour une valeur ``img:<id>``, sinon None."""
    valeur = str(valeur or "")
    if not valeur.startswith("img:"):
        return None
    identifiant = valeur[4:]
    for categorie in charger_catalogue_icones():
        for icone in categorie["icones"]:
            if icone["id"] == identifiant:
                return icone
    return None


def chemin_icône(valeur):
    """Chemin du PNG d'une icône ``img:<id>``, si le fichier existe."""
    icone = entree_icône(valeur)
    if not icone or not icone["fichier"]:
        return None
    try:
        dossier = DOSSIER_PICTOS.resolve()
        chemin = (dossier / icone["fichier"]).resolve()
        chemin.relative_to(dossier)
        return chemin if chemin.is_file() else None
    except (OSError, ValueError):
        return None


def emoji_icône(valeur):
    """Emoji de secours d'une icône image, puis valeur texte d'origine."""
    icone = entree_icône(valeur)
    if icone and icone.get("emoji"):
        return icone["emoji"]
    return str(valeur or "")

def normaliser_volume(valeur) -> int:
    """Volume audio borné à 0–100 ; 100 si la valeur est invalide."""
    try:
        return max(0, min(100, int(round(float(valeur)))))
    except (TypeError, ValueError):
        return 100


def volume_action(cfg: dict, cle_action=None) -> int:
    """Volume configuré pour une action, ou 100 % par défaut."""
    if not cle_action:
        return 100
    reg = (cfg.get("actions") or {}).get(str(cle_action)) or {}
    return normaliser_volume(reg.get("volume", 100))


def personnaliser(cfg: dict, picto: str, titre: str, cle_action=None) -> dict:
    """Résout la personnalisation D'UNE PASTILLE.

    Priorité à la config PAR ACTION (cfg["actions"][cle_action]) quand une
    clé d'action est fournie ; la config PAR TYPE (cfg["types"][picto],
    historique) sert de valeurs par défaut. Champs : nom (remplace le
    titre de l'événement si non vide), icône (emoji affiché), couleur
    (badge + anneau), taille (remplace l'échelle globale si elle est personnalisée), gif (bool).
    """
    reg = dict((cfg.get("types") or {}).get(picto) or {})
    if cle_action:
        reg.update((cfg.get("actions") or {}).get(str(cle_action)) or {})
    try:
        nom = str(reg.get("nom") or "").strip()
    except Exception:
        nom = ""
    try:
        icone = str(reg.get("icone") or "").strip()
    except Exception:
        icone = ""
    try:
        couleur = str(reg.get("couleur") or "").strip()
    except Exception:
        couleur = ""
    if couleur and not couleur.startswith("#"):
        couleur = ""
    taille_personnalisee = reg.get("taille") is not None
    try:
        taille = float(reg.get("taille", 1.0))
    except (TypeError, ValueError):
        taille = 1.0
    taille = min(2.0, max(0.5, taille))
    position = str(reg.get("position") or "bas").strip()
    if position not in ("bas", "haut", "bas_gauche", "bas_droite"):
        position = "bas"
    return {
        "picto": icone or picto,
        "titre": nom or titre,
        "couleur": couleur or COULEURS_PICTOS.get(picto, "#8b93a7"),
        "taille": taille,
        "taille_personnalisee": taille_personnalisee,
        "gif": bool(reg.get("gif", True)),
        "position": position,
    }


class Surcouche:
    """Point d'entrée : afficher(picto, pourcent, titre) depuis n'importe quel fil."""

    def __init__(self):
        self.file = queue.Queue()
        self.thread = None
        self._cfg = config_lire()
        self._cfg_quand = 0.0
        self._root = None
        self._reveil = None
        self._wake_lock = threading.Lock()
        self._wake_pending = False

    def cfg_fraiche(self) -> dict:
        """Config relue au plus toutes les 0,8 s (changements à chaud)."""
        import time as _time
        if _time.time() - self._cfg_quand > 0.8:
            self._cfg = config_lire()
            self._cfg_quand = _time.time()
        return self._cfg

    def _veiller_tick(self):
        """Demande un tick immédiat, sans bloquer l'appelant.

        Le callback est coalescé : une rafale d'événements ne crée pas une
        cascade de ticks. Si Tk refuse l'appel depuis ce thread, le tick de
        repli à 30 ms traitera la file.
        """
        root = self._root
        reveil = self._reveil
        if root is None or reveil is None:
            return
        with self._wake_lock:
            if self._wake_pending:
                return
            self._wake_pending = True
        try:
            root.after(0, reveil)
        except Exception:
            with self._wake_lock:
                self._wake_pending = False

    def afficher(self, picto, pourcent=None, titre="", cle_action=None):
        cfg = self.cfg_fraiche()
        if not cfg["actif"]:
            return
        # Pastille désactivée individually pour CETTE action ?
        if cle_action:
            actions = cfg.get("actions") or {}
            reg = actions.get(str(cle_action)) or {}
            if reg.get("pastille") is False:
                return
            audio = str(reg.get("audio") or "").strip()
            if audio:
                try:
                    import audio_player
                    audio_player.lancer_fichier(
                        audio, volume=volume_action(cfg, cle_action))
                except Exception:
                    # Un son invalide ne doit jamais empêcher la pastille.
                    pass
        # Ne pas tronquer le titre ici : le wrapping sur 2 lignes max avec
        # ellipse est géré au rendu (voir _wrapper_texte dans _boucle).
        # La file est remplie avant le démarrage : le premier tick la voit
        # immédiatement, même si l'initialisation Tk prend du temps.
        self.file.put((str(picto), pourcent, str(titre)[:200],
                       str(cle_action) if cle_action else None))
        if self.thread is None:
            self.thread = threading.Thread(
                target=_boucle, args=(self,), daemon=True, name="surcouche")
            self.thread.start()
        self._veiller_tick()


def _dessiner_pilule(L: int, H: int, s: float, theme: dict, coul: str):
    """Dessine la pilule en sur-échantillonnage et renvoie l'image finale RGBA.

    La version sur-échantillonnée (sans anneau de progression) est aussi
    renvoyée : l'anneau est tracé par-dessus à chaque image avant réduction,
    pour rester anti-aliasé.
    """
    from PIL import Image, ImageDraw, ImageChops
    ss = SUR_ECH
    fond, contour, texte = theme["fond"], theme["contour"], theme["texte"]
    W, Hh = L * ss, H * ss
    img = Image.new("RGBA", (W, Hh), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    m = 2 * ss                                  # marge pour le liseré
    rayon = (Hh - 2 * m) // 2                   # pilule : coins pleinement ronds
    bbox = [m, m, W - m, Hh - m]

    # Corps de la pilule, opaque, avec son liseré.
    d.rounded_rectangle(bbox, radius=rayon, fill=_rgb(fond),
                        outline=_rgb(_melange(fond, "#ffffff", 0.22)),
                        width=max(1, round(1.5 * s * ss)))

    # Relief de verre : dégradé vertical DANS la pilule (clair en haut,
    # ombré en bas), masqué par la forme exacte de la pilule.
    masque = Image.new("L", (W, Hh), 0)
    ImageDraw.Draw(masque).rounded_rectangle(bbox, radius=rayon, fill=255)
    grad = Image.new("RGBA", (W, Hh), (0, 0, 0, 0))
    gd = ImageDraw.Draw(grad)
    for y in range(m, Hh - m):
        t = (y - m) / max(1, (Hh - 2 * m))
        if t < 0.45:
            a = int(18 * (1 - t / 0.45))
            gd.line([(m, y), (W - m, y)], fill=(255, 255, 255, a))
        else:
            a = int(34 * ((t - 0.45) / 0.55))
            gd.line([(m, y), (W - m, y)], fill=(0, 0, 0, a))
    alpha_masque = ImageChops.multiply(grad.getchannel("A"), masque)
    img = Image.alpha_composite(img, Image.merge(
        "RGBA", (*grad.split()[:3], alpha_masque)))

    d = ImageDraw.Draw(img)

    # Badge circulaire : disque teinté de la couleur de l'action, liseré
    # plus soutenu (couleurs opaques calculées — pas de transparence Tk).
    cx, cy = int(52 * s) * ss, (Hh // 2)
    r = int(30 * s) * ss
    d.ellipse([cx - r, cy - r, cx + r, cy + r],
              fill=_rgb(_melange(fond, coul, 0.30)),
              outline=_rgb(_melange(fond, coul, 0.60)),
              width=max(1, round(1 * s * ss)))
    return img, (cx, cy, r)


def _boucle(surc):
    import tkinter as tk
    from PIL import Image, ImageDraw, ImageTk
    import time as _time

    try:
        import pictos_animes
    except Exception:
        pictos_animes = None
    # Les frames sont coûteuses à dessiner (24 images) mais réutilisables.
    # Le cache et le calcul différé restent dans le thread Tk, sans GIL
    # partagé avec un worker qui ralentirait l'apparition.
    cache_frames = {}
    gif_echecs = set()
    gif_differe = {"cle": None, "quand": 0.0}

    def cle_gif(origine, couleur, logo=None):
        try:
            version = os.path.getmtime(logo) if logo else None
        except OSError:
            version = None
        return (origine, couleur, logo, version)

    def generer_gif_sync(cle):
        """Calcule les frames d'un couple (picto, couleur, logo)."""
        origine, couleur, logo, _version = cle
        if logo:
            data = pictos_animes.gif_depuis_icône(logo)
            if not data:
                return None
            import io as _io
            gif = Image.open(_io.BytesIO(data))
            frames = []
            for fi in range(gif.n_frames):
                gif.seek(fi)
                frames.append(gif.convert("RGBA").copy())
            return frames
        if origine in pictos_animes.PICTOS_ANIMES:
            return pictos_animes.generer_frames(
                pictos_animes.PICTOS_ANIMES[origine], couleur)
        return None

    # Pillow ≥ 9.1 : Image.Resampling.LANCZOS ; alias historique sinon.
    RESAMPLE = getattr(Image, "Resampling", Image).LANCZOS

    def _photo_picta(valeur, taille, master):
        """PhotoImage d'une icône PNG du catalogue, sans fuite de référence."""
        chemin = chemin_icône(valeur)
        if not chemin:
            return None
        try:
            with Image.open(chemin) as source:
                image = source.convert("RGBA")
            image = image.resize((max(1, int(taille)), max(1, int(taille))),
                                 RESAMPLE)
            return ImageTk.PhotoImage(image, master=master)
        except Exception:
            return None

    def _wrapper_texte(titre, taille_police, largeur_max, s):
        """Wrapper un titre sur 1 ou 2 lignes max, avec ellipse si nécessaire.

        Mesure le texte avec Pillow (police Segoe UI bold) pour déterminer
        où couper. Retourne une liste de 1 ou 2 chaînes.
        """
        from tkinter import font as tkfont
        titre = (titre or "").strip()
        if not titre:
            return [""]
        # Mesurer avec la police Tk elle-même : Pillow mesure en pixels alors
        # que Tk dessine en points, ce qui sous-estimait la largeur et
        # tronquait les lignes à l'écran.
        try:
            font_bold = tkfont.Font(family="Segoe UI", size=int(taille_police),
                                    weight="bold")
        except Exception:
            font_bold = tkfont.Font(size=int(taille_police), weight="bold")

        def mesure(texte):
            return font_bold.measure(texte)

        # Si le texte tient sur une ligne, on s'arrête là.
        if mesure(titre) <= largeur_max:
            return [titre]

        # Cherche le meilleur point de coupure (espace le plus proche du milieu
        # qui permette de tenir sur la seconde ligne).
        mots = titre.split()
        if len(mots) < 2:
            # Un seul mot trop long : coupe avec ellipse.
            return [_ellipse_pour(mesure, titre, largeur_max, font_bold)]

        # Essaie de trouver une coupure qui balance les deux lignes.
        meilleure = None
        for i in range(1, len(mots)):
            l1 = " ".join(mots[:i])
            l2 = " ".join(mots[i:])
            if mesure(l1) <= largeur_max and mesure(l2) <= largeur_max:
                # Préfère la coupure qui équilibre les longueurs.
                equilibre = abs(mesure(l1) - mesure(l2))
                if meilleure is None or equilibre < meilleure[0]:
                    meilleure = (equilibre, l1, l2)
        if meilleure:
            return [meilleure[1], meilleure[2]]

        # Aucune coupure ne tient sur 2 lignes : coupe la 1ère ligne à un mot,
        # et ellipse la 2ème.
        l1 = mots[0]
        reste = " ".join(mots[1:])
        if mesure(l1) > largeur_max:
            l1 = _ellipse_pour(mesure, l1, largeur_max, font_bold)
            return [l1, ""]
        l2 = _ellipse_pour(mesure, reste, largeur_max, font_bold)
        return [l1, l2]

    def _ellipse_pour(mesure, texte, largeur_max, font):
        """Tronque un texte avec une ellipse (…) pour tenir dans largeur_max."""
        if mesure(texte) <= largeur_max:
            return texte
        ellipse = "…"
        # Binaire search sur le nombre de caractères.
        lo, hi = 0, len(texte)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            candidat = texte[:mid] + ellipse
            if mesure(candidat) <= largeur_max:
                lo = mid
            else:
                hi = mid - 1
        return texte[:lo] + ellipse if lo > 0 else ellipse

    root = tk.Tk()
    root.overrideredirect(True)          # sans barre ni bord
    root.attributes("-topmost", True)
    root.attributes("-transparentcolor", TRANSPARENCE)
    cv = tk.Canvas(root, bg=TRANSPARENCE, highlightthickness=0, bd=0)
    cv.pack()

    # alpha / montée : fondu d'apparition et glissé vers le haut (12 px).
    etat = {"picto": "", "titre": "", "cible": None, "courant": None,
            "visible": False, "deadline": 0.0, "cle": None,
            "alpha": 0.0, "montee": 12.0, "couleur": "#8b93a7",
            "img_ss": None, "photo": None, "ids": None, "centre": None,
            "taille_type": 1.0,
            "taille_personnalisee": False,
            "gif_frames": None, "gif_idx": 0, "gif_quand": 0.0,
            "gif_actif": False, "gif_picto": None, "picto_origine": "",
            "picto_photo": None, "cle_action": None, "position": "bas",
            "after_id": None}

    def geometrie(cfg, decalage=0.0, nb_lignes=1):
        s = cfg["echelle"]
        # Hauteur dynamique : une ligne de texte supplémentaire ajoute ~22*s px.
        H = int(H_BASE * s) + (nb_lignes - 1) * int(22 * s)
        L = etat.get("largeur") or int(L_BASE * s)
        ec_w = root.winfo_screenwidth()
        ec_h = root.winfo_screenheight()
        pos = etat.get("position", "bas")
        marge = 30
        if pos == "haut":
            x = (ec_w - L) // 2
            y = marge + int(decalage * s)
        elif pos == "bas_gauche":
            x = marge
            y = ec_h - H - marge + int(decalage * s)
        elif pos == "bas_droite":
            x = ec_w - L - marge
            y = ec_h - H - marge + int(decalage * s)
        else:  # "bas" par défaut : bas centre
            x = (ec_w - L) // 2
            y = ec_h - H - 90 + int(decalage * s)
        root.geometry("%dx%d+%d+%d" % (L, H, x, y))
        cv.config(width=L, height=H)
        return L, H

    def construire(cfg):
        """(Re)dessine la pastille pour le thème/l'échelle/la couleur courants."""
        from PIL import Image
        theme = THEMES.get(cfg["theme"], THEMES["Nuit"])
        s = cfg["echelle"]
        # Calcule les lignes du titre pour ajuster la hauteur de la pastille.
        taille_police = max(8, int(16 * s))
        tx = int(100 * s)
        L_base = int(L_BASE * s)
        marge_droite = int(20 * s)
        # Largeur disponible pour le texte : de tx jusqu'à la marge droite.
        largeur_max = L_base - tx - marge_droite
        lignes_titre = _wrapper_texte(etat["titre"], taille_police,
                                      largeur_max, 1.0)
        # Si le titre a encore besoin d'une ellipse (mot très long), élargis
        # la pastille jusqu'à 85 % de l'écran pour afficher le texte entier.
        L_max = int(root.winfo_screenwidth() * 0.85)
        largeur_max_abs = L_max - tx - marge_droite
        while (any(l.endswith("…") for l in lignes_titre)
               and largeur_max < largeur_max_abs):
            largeur_max = min(largeur_max_abs, largeur_max + int(60 * s))
            lignes_titre = _wrapper_texte(etat["titre"], taille_police,
                                          largeur_max, 1.0)
        etat["largeur"] = min(L_max, max(L_base, tx + largeur_max + marge_droite))
        nb_lignes = len([l for l in lignes_titre if l])
        nb_lignes = max(1, min(2, nb_lignes))
        etat["lignes_titre"] = lignes_titre
        etat["nb_lignes"] = nb_lignes
        L, H = geometrie(cfg, nb_lignes=nb_lignes)
        img_ss, centre = _dessiner_pilule(L, H, s, theme, etat["couleur"])
        etat["img_ss"] = img_ss
        etat["centre"] = centre
        etat["cle"] = (cfg["theme"], cfg["echelle"], etat["couleur"])
        # GIF animé du type ou de l'action courante, s'il est activé
        # (réglage "gif", vrai par défaut). Priorité au logo de programme
        # ("logo" dans la config de l'action) : GIF généré avec le vrai
        # logo du programme ; sinon animation générique associée au picto.
        etat["gif_actif"] = False
        etat["gif_frames"] = None
        etat["gif_cache_key"] = None
        etat["gif_en_attente"] = False
        origine = etat.get("picto_origine") or etat["picto"]
        if pictos_animes is not None:
            reg = dict((cfg.get("types") or {}).get(origine, {}) or {})
            cle = etat.get("cle_action")
            if cle:
                reg.update((cfg.get("actions") or {}).get(str(cle)) or {})
            if reg.get("gif", True) and (
                    reg.get("logo")
                    or not str(etat["picto"]).startswith("img:")):
                gif_possible = False
                try:
                    logo = reg.get("logo")
                    gif_possible = bool(logo or origine in pictos_animes.PICTOS_ANIMES)
                    if gif_possible:
                        cle_cache = cle_gif(origine, etat["couleur"], logo)
                        if cle_cache in gif_echecs:
                            # Ne pas boucler sur un GIF illisible : conserver
                            # l'emoji/image de secours.
                            frames = None
                            etat["gif_cache_key"] = None
                        else:
                            etat["gif_cache_key"] = cle_cache
                            frames = cache_frames.get(cle_cache)
                            if frames is None:
                                # Aperçu statique pendant le calcul différé.
                                if gif_differe["cle"] != cle_cache:
                                    gif_differe["cle"] = cle_cache
                                    gif_differe["quand"] = _time.time() + 0.300
                            elif gif_differe["cle"] == cle_cache:
                                gif_differe["cle"] = None
                    else:
                        frames = None
                except Exception as exc:
                    import sys as _sys
                    print("GIF generation impossible pour %s : %r"
                          % (origine, exc), file=_sys.stderr, flush=True)
                    frames = None
                if frames:
                    etat["gif_frames"] = frames
                    etat["gif_actif"] = True
                    etat["gif_idx"] = 0
                    etat["gif_quand"] = _time.time()
                elif gif_possible and etat["gif_cache_key"] is not None:
                    etat["gif_en_attente"] = True
        cv.delete("all")
        etat["photo"] = ImageTk.PhotoImage(
            img_ss.resize((L, H), RESAMPLE), master=root)
        cv.create_image(0, 0, anchor="nw", image=etat["photo"], tags="img")
        cx, cy, r = centre
        # centre est en pixels sur-échantillonnés : tout ramener à l'échelle 1.
        cx, cy, r = cx // SUR_ECH, cy // SUR_ECH, r // SUR_ECH
        fond, texte = theme["fond"], theme["texte"]
        # Icône PNG du catalogue, ou emoji/texte de secours par-dessus le badge.
        etat["picto_photo"] = None
        photo_picta = None
        if not etat["gif_actif"] and str(etat["picto"]).startswith("img:"):
            photo_picta = _photo_picta(
                etat["picto"], max(12, int(42 * s)), root)
        if photo_picta is not None:
            # Conserver la référence PhotoImage jusqu'au prochain redraw.
            etat["picto_photo"] = photo_picta
            picto_id = cv.create_image(cx, cy, image=photo_picta)
        elif etat["gif_actif"] or etat.get("gif_en_attente"):
            # GIF ou aperçu en attente : aucun glyphe emoji à charger.
            # Le GIF sera collé sur le badge dans publier().
            picto_id = cv.create_text(cx, cy, text="",
                                      font=("Segoe UI", 10), fill=texte)
        else:
            picto_id = cv.create_text(
                cx, cy - int(1 * s), text=emoji_icône(etat["picto"]),
                font=("Segoe UI Emoji", max(9, int(26 * s))), fill=texte)
        tx = int(100 * s)
        lignes = etat.get("lignes_titre") or [etat["titre"]]
        nb_lignes = etat.get("nb_lignes", 1)
        police_titre = ("Segoe UI", max(8, int(16 * s)), "bold")
        titre_ids = []
        if nb_lignes == 1:
            # Une seule ligne : centrée verticalement (comme avant).
            titre_ids.append(cv.create_text(
                tx, H // 2 - int(11 * s), text=lignes[0],
                font=police_titre, fill=texte, anchor="w"))
        else:
            # Deux lignes : empilées autour du centre vertical.
            titre_ids.append(cv.create_text(
                tx, H // 2 - int(20 * s), text=lignes[0],
                font=police_titre, fill=texte, anchor="w"))
            titre_ids.append(cv.create_text(
                tx, H // 2 + int(2 * s), text=lignes[1] if len(lignes) > 1 else "",
                font=police_titre, fill=texte, anchor="w"))
        # Le pourcentage est positionné sous le titre (ou sous la 2ème ligne).
        if nb_lignes == 1:
            pct_y = H // 2 + int(13 * s)
        else:
            pct_y = H // 2 + int(24 * s)
        pct_id = cv.create_text(tx, pct_y, text="",
                                font=("Segoe UI", max(8, int(13 * s)), "bold"),
                                fill=etat["couleur"], anchor="w")
        etat["ids"] = (picto_id, titre_ids, pct_id)
        if etat["cible"] is not None and etat["courant"] is not None:
            cv.itemconfig(pct_id, text="%d %%" % round(etat["courant"]))

    def publier(cfg, courant=None):
        """Réduit l'image sur-échantillonnée (avec l'anneau si progression)."""
        from PIL import Image, ImageDraw
        s = cfg["echelle"]
        nb_lignes = etat.get("nb_lignes", 1)
        L = etat.get("largeur") or int(L_BASE * s)
        H = int(H_BASE * s) + (nb_lignes - 1) * int(22 * s)
        img = etat["img_ss"]
        if img is None:
            return
        if courant is not None or etat["gif_actif"]:
            img = img.copy()
        if courant is not None:
            cx, cy, r = etat["centre"]
            rt = r + int(6 * s) * SUR_ECH
            fond = THEMES.get(cfg["theme"], THEMES["Nuit"])["fond"]
            d = ImageDraw.Draw(img)
            d.arc([cx - rt, cy - rt, cx + rt, cy + rt], start=-90, end=270,
                  fill=_rgb(_melange(fond, etat["couleur"], 0.18)),
                  width=max(2, round(5 * s * SUR_ECH)))
            # PIL mesure les angles dans le sens horaire depuis 3 h : -90 = haut.
            d.arc([cx - rt, cy - rt, cx + rt, cy + rt], start=-90,
                  end=-90 + max(0.5, min(100.0, courant)) * 3.6,
                  fill=_rgb(etat["couleur"]),
                  width=max(2, round(5 * s * SUR_ECH)))
        if etat["gif_actif"] and etat["gif_frames"]:
            # Colle la frame courante du GIF animé au centre du badge.
            frame = etat["gif_frames"][etat["gif_idx"] % len(etat["gif_frames"])]
            cx, cy, r = etat["centre"]   # pixels sur-échantillonnés
            diam = int(1.8 * r)
            frame = frame.resize((diam, diam), Image.LANCZOS)
            img.paste(frame, (cx - diam // 2, cy - diam // 2), frame)
        etat["photo"] = ImageTk.PhotoImage(img.resize((L, H), RESAMPLE),
                                           master=root)
        items = cv.find_withtag("img")
        if items:
            cv.itemconfig(items[0], image=etat["photo"])
        else:
            cv.create_image(0, 0, anchor="nw", image=etat["photo"], tags="img")

    def dessine(cfg):
        picto_id, titre_ids, pct_id = etat["ids"]
        s = cfg["echelle"]
        nb_lignes = etat.get("nb_lignes", 1)
        H = int(H_BASE * s) + (nb_lignes - 1) * int(22 * s)
        tx = int(100 * s)
        cible = etat["cible"]
        courant = etat["courant"]
        if cible is not None:
            if courant is None:
                courant = cible
            courant += (cible - courant) * 0.3
            if abs(cible - courant) < 0.6:
                courant = cible
            etat["courant"] = courant
            cv.itemconfig(pct_id, text="%d %%" % round(courant))
        # Gère la visibilité des titres et du pourcentage.
        for item in titre_ids:
            cv.itemconfig(item, state="normal")
        cv.itemconfig(pct_id, state=("normal" if cible is not None else "hidden"))
        # Repositionne les titres selon le nombre de lignes et la présence
        # du pourcentage.
        if nb_lignes == 1:
            y_titre = H // 2 - int(11 * s) if cible is not None else H // 2
            cv.coords(titre_ids[0], tx, y_titre)
            for tid in titre_ids[1:]:
                cv.itemconfig(tid, state="hidden")
        else:
            if cible is not None:
                cv.coords(titre_ids[0], tx, H // 2 - int(20 * s))
                if len(titre_ids) > 1:
                    cv.coords(titre_ids[1], tx, H // 2 + int(2 * s))
                    cv.itemconfig(titre_ids[1], state="normal")
            else:
                # Pas de pourcentage : centre les deux lignes verticalement.
                cv.coords(titre_ids[0], tx, H // 2 - int(14 * s))
                if len(titre_ids) > 1:
                    cv.coords(titre_ids[1], tx, H // 2 + int(8 * s))
                    cv.itemconfig(titre_ids[1], state="normal")
        publier(cfg, courant if cible is not None else None)

    def tick():
        etat["after_id"] = None
        maintenant = _time.time()
        cfg = surc.cfg_fraiche()
        # Échelle effective : taille de l'action si personnalisée, sinon globale.
        cfg_rendu = dict(cfg)
        echelle_action = (etat.get("taille_type", 1.0)
                          if etat.get("taille_personnalisee") else cfg["echelle"])
        cfg_rendu["echelle"] = round(echelle_action, 3)
        gif_change = False
        if gif_differe["cle"] is not None and _time.time() >= gif_differe["quand"]:
            cle_diff = gif_differe["cle"]
            gif_differe["cle"] = None
            try:
                frames_diff = generer_gif_sync(cle_diff)
            except Exception as exc:
                import sys as _sys
                print("GIF generation impossible pour %s : %r"
                      % (cle_diff[0], exc), file=_sys.stderr, flush=True)
                frames_diff = None
            if frames_diff:
                cache_frames[cle_diff] = frames_diff
                gif_echecs.discard(cle_diff)
                if cle_diff == etat.get("gif_cache_key"):
                    gif_change = True
            elif cle_diff == etat.get("gif_cache_key"):
                gif_echecs.add(cle_diff)
                etat["gif_cache_key"] = None
                etat["gif_en_attente"] = False
                gif_change = True
        if gif_change or (cfg_rendu["theme"], cfg_rendu["echelle"],
                          etat["couleur"]) != etat["cle"]:
            construire(cfg_rendu)
        # Vide la file : le dernier evenement gagne.
        dernier = None
        try:
            while True:
                dernier = surc.file.get_nowait()
        except queue.Empty:
            pass
        en_sortie = False
        if dernier is not None:
            picto, pourcent, titre, cle_action = dernier
            # Personnalisation par action (prioritaire) ou par type.
            pers = personnaliser(cfg, picto, titre, cle_action)
            change = False
            if cle_action != etat.get("cle_action"):
                etat["cle_action"] = cle_action
                change = True   # nouvelle action : recharge aussi son GIF
            if picto != etat.get("picto_origine", ""):
                etat["picto_origine"] = picto
                change = True   # nouveau type : recharge aussi son GIF
            if pers["picto"] != etat["picto"]:
                etat["picto"] = pers["picto"]
                # construire() recrée le badge en PNG ou en emoji selon le cas.
                change = True
            if pers["couleur"] != etat["couleur"]:
                etat["couleur"] = pers["couleur"]
                change = True
            if (pers["taille"] != etat.get("taille_type", 1.0)
                    or pers.get("taille_personnalisee", False)
                    != etat.get("taille_personnalisee", False)):
                etat["taille_type"] = pers["taille"]
                etat["taille_personnalisee"] = pers.get("taille_personnalisee", False)
                cfg_rendu = dict(cfg)
                cfg_rendu["echelle"] = round(
                    pers["taille"] if pers.get("taille_personnalisee")
                    else cfg["echelle"], 3)
                change = True
            if pers["titre"] != etat["titre"]:
                etat["titre"] = pers["titre"]
                change = True   # recalcule les lignes + hauteur via construire()
            if pers.get("position") and pers["position"] != etat.get("position", "bas"):
                etat["position"] = pers["position"]
                change = True   # repositionne la fenêtre
            if change:
                construire(cfg_rendu)   # recolore badge + anneau + taille
            etat["cible"] = None if pourcent is None else max(0.0, min(100.0, float(pourcent)))
            if etat["cible"] is not None and etat["courant"] is None:
                etat["courant"] = etat["cible"]  # premier affichage : pas de rattrapage
            elif etat["cible"] is None:
                etat["courant"] = None
            etat["deadline"] = maintenant + cfg["duree"]
            if not etat["visible"]:
                etat["visible"] = True
                # Une seule étape d'incrément jusqu'à l'opacité : le premier
                # tick affiche la pastille à 100 % au lieu d'attendre deux ticks.
                etat["alpha"] = 0.70
                etat["montee"] = 12.0
                root.deiconify()
                root.lift()
            dessine(cfg_rendu)
        elif etat["visible"] and (maintenant >= etat["deadline"] or not cfg["actif"]):
            en_sortie = True
            # Fondu de sortie : l'alpha descend, la fenêtre se retire à 0.
            # 16 ms au lieu de 33 ms : 0.09 conserve approximativement
            # la même durée de fondu de sortie.
            etat["alpha"] -= 0.09
            if etat["alpha"] <= 0.0:
                etat["visible"] = False
                etat["courant"] = None
                etat["alpha"] = 0.0
                root.withdraw()
        # Fondu d'entrée + glissé vers le haut pendant l'apparition.
        if etat["visible"]:
            if not en_sortie and etat["alpha"] < 1.0:
                etat["alpha"] = min(1.0, etat["alpha"] + 0.30)
            try:
                root.attributes("-alpha", round(etat["alpha"], 2))
            except Exception:
                pass
            if etat["montee"] > 0.0:
                etat["montee"] = max(0.0, etat["montee"] - 3.0)
                geometrie(cfg_rendu, etat["montee"],
                          nb_lignes=etat.get("nb_lignes", 1))
        # Avance l'animation GIF du badge, si active et visible.
        if etat["visible"] and etat["gif_actif"] and etat["gif_frames"]:
            if _time.time() - etat["gif_quand"] >= pictos_animes.DUREE_MS / 1000.0:
                etat["gif_idx"] = (etat["gif_idx"] + 1) % len(etat["gif_frames"])
                etat["gif_quand"] = _time.time()
                publier(cfg_rendu,
                        etat["courant"] if etat["cible"] is not None else None)
        etat["after_id"] = root.after(16 if etat["visible"] else 30, tick)

    def reveil():
        """Exécuté dans le thread Tk : annule le tick de repli et traite
        immédiatement la file, sans empiler les callbacks."""
        with surc._wake_lock:
            surc._wake_pending = False
        ident = etat.get("after_id")
        if ident is not None:
            try:
                root.after_cancel(ident)
            except Exception:
                pass
            etat["after_id"] = None
        tick()

    surc._root = root
    surc._reveil = reveil
    root.withdraw()
    # Si l'événement est déjà en file au démarrage, ne pas ajouter les
    # 30 ms d'attente du tick de repos.
    etat["after_id"] = root.after(0 if not surc.file.empty() else 30, tick)
    root.mainloop()
    surc._root = None
    surc._reveil = None


SURCOUCHE = Surcouche()


if __name__ == "__main__":
    # Demonstration : python surcouche.py
    import time as _time
    SURCOUCHE.afficher("💡", 40, "Luminosité")
    _time.sleep(1.8)
    SURCOUCHE.afficher("🎚️", 75, "MASTER")
    _time.sleep(1.8)
    SURCOUCHE.afficher("🎥", None, "Scène Jeu")
    _time.sleep(1.8)
    SURCOUCHE.afficher("💡", 100, "On/Off")
    _time.sleep(2.0)
