# -*- coding: utf-8 -*-
"""Génération de pictogrammes animés (GIF) pour les pastilles de surcouche.

Chaque type d'action a sa petite animation dessinée avec Pillow en
sur-échantillonnage 4x puis réduite (anti-aliasing), sur fond transparent.
La couleur du badge est passée au générateur : la personnalisation de
couleur d'un type se répercute donc aussi sur son GIF (cache par couple
type/couleur/taille).

Usage : gif_bytes(type_action, couleur) -> bytes d'un GIF animé.
"""
import io
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

S = 96                 # taille de sortie du picto (carré)
SS = 4                 # sur-échantillonnage pour l'anti-aliasing
NB_FRAMES = 24         # frames par boucle
DUREE_MS = 1000 // NB_FRAMES

_CACHE = {}


def _rgb(couleur):
    couleur = couleur.lstrip("#")
    return (int(couleur[0:2], 16), int(couleur[2:4], 16), int(couleur[4:6], 16))


def _melange(c1, c2, t):
    a, b = _rgb(c1), _rgb(c2)
    return tuple(int(round(x + (y - x) * t)) for x, y in zip(a, b))


def _nouveau():
    return Image.new("RGBA", (S * SS, S * SS), (0, 0, 0, 0))


def _easing(t):
    """Sinusoïde lissée 0..1 pour des mouvements doux."""
    return 0.5 - 0.5 * math.cos(2 * math.pi * t)


# --- Dessins par type ----------------------------------------------------

def _frame_volume(t, coul):
    """Equalizer : 4 barres qui dansent en vague."""
    img = _nouveau()
    d = ImageDraw.Draw(img)
    n = 4
    largeur = int(11 * SS)
    ecart = int(6 * SS)
    total = n * largeur + (n - 1) * ecart
    x0 = (S * SS - total) // 2
    base = int(78 * SS)
    haut_max = int(52 * SS)
    for i in range(n):
        phase = (t + i * 0.18) % 1.0
        h = int(haut_max * (0.25 + 0.75 * _easing(phase)))
        x = x0 + i * (largeur + ecart)
        haut = base - h
        d.rounded_rectangle([x, haut, x + largeur, base],
                            radius=largeur // 2,
                            fill=_melange(coul, "#ffffff", 0.15 + 0.35 * (i / n)))
    return img


def _frame_micro(t, coul):
    """Micro stylisé avec ondes sonore qui pulsent."""
    img = _nouveau()
    d = ImageDraw.Draw(img)
    cx, cy = S * SS // 2, int(40 * SS)
    # Tête du micro
    d.rounded_rectangle([cx - int(10 * SS), cy - int(20 * SS),
                         cx + int(10 * SS), cy + int(6 * SS)],
                        radius=int(10 * SS), fill=coul)
    # Arche de maintien
    d.arc([cx - int(18 * SS), cy - int(6 * SS),
           cx + int(18 * SS), cy + int(26 * SS)],
          start=0, end=180, fill=coul, width=int(4 * SS))
    d.line([cx, cy + int(26 * SS), cx, cy + int(36 * SS)], fill=coul,
           width=int(4 * SS))
    # Ondes qui émergent en pulsant
    for k in range(2):
        phase = (t + k * 0.5) % 1.0
        r = int((24 + 16 * phase) * SS)
        alpha = int(200 * (1 - phase))
        teinte = _melange(coul, "#ffffff", 0.2)
        d.arc([cx - r, cy - r, cx + r, cy + r], start=-55, end=55,
              fill=teinte + (alpha,), width=int(3 * SS))
        d.arc([cx - r, cy - r, cx + r, cy + r], start=125, end=235,
              fill=teinte + (alpha,), width=int(3 * SS))
    return img


def _frame_lumiere(t, coul):
    """Ampoule avec halo qui pulse doucement."""
    img = _nouveau()
    pulse = _easing(t)
    cx, cy = S * SS // 2, int(42 * SS)
    # Halo radial
    halo = Image.new("RGBA", img.size, (0, 0, 0, 0))
    hd = ImageDraw.Draw(halo)
    r = int((30 + 8 * pulse) * SS)
    hd.ellipse([cx - r, cy - r, cx + r, cy + r],
               fill=_melange(coul, "#ffffff", 0.55) + (int(90 + 80 * pulse),))
    halo = halo.filter(ImageFilter.GaussianBlur(6 * SS))
    img = Image.alpha_composite(img, halo)
    d = ImageDraw.Draw(img)
    # Ampoule
    r = int(20 * SS)
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=coul)
    d.rectangle([cx - int(8 * SS), cy + int(16 * SS),
                 cx + int(8 * SS), cy + int(28 * SS)], fill=coul)
    # Filet de lumière
    for i in range(3):
        a = -60 + i * 60
        x = cx + int(math.cos(math.radians(a - 90)) * 34 * SS)
        y = cy + int(math.sin(math.radians(a - 90)) * 34 * SS)
        d.ellipse([x - int(2.5 * SS), y - int(2.5 * SS),
                   x + int(2.5 * SS), y + int(2.5 * SS)],
                  fill=_melange(coul, "#ffffff", 0.5))
    return img


def _frame_obs(t, coul):
    """Cercle d'enregistrement qui bat comme un coeur."""
    img = _nouveau()
    d = ImageDraw.Draw(img)
    cx = cy = S * SS // 2
    battement = 1.0 + 0.18 * _easing(t)
    r = int(24 * SS * battement)
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=coul)
    # Anneau exterior discret
    r2 = int(36 * SS)
    d.ellipse([cx - r2, cy - r2, cx + r2, cy + r2],
              outline=_melange(coul, "#ffffff", 0.3), width=int(2 * SS))
    return img


def _frame_minuteur(t, coul):
    """Sablier stylisé : le sable coule de la partie haute vers la basse.

    t = 0..1 : le sable du haut diminue, celui du bas augmente,
    un filet coule en continu au goulot.
    """
    img = _nouveau()
    d = ImageDraw.Draw(img)
    cx = S * SS // 2

    # Dimensions du sablier
    larg = int(28 * SS)           # demi-largeur maximale
    haut_y = int(12 * SS)         # haut
    milieu_y = int(48 * SS)       # goulot
    bas_y = int(84 * SS)          # bas
    goulot_larg = int(3 * SS)     # demi-largeur du goulot
    ep = int(2.5 * SS)            # épaisseur du contour

    contour = _melange(coul, "#ffffff", 0.35)
    sable_couleur = _melange(coul, "#ffd700", 0.45)

    def larg_a_hauteur(y, y_haut, y_bas, larg_haut, larg_bas):
        """Demi-largeur du trapèze à la hauteur y (interpolation linéaire)."""
        if y_bas == y_haut:
            return larg_haut
        ratio = (y - y_haut) / (y_bas - y_haut)
        ratio = max(0.0, min(1.0, ratio))
        return int(larg_haut + (larg_bas - larg_haut) * ratio)

    # Contour du sablier : deux trapèzes (verre)
    d.polygon([(cx - larg, haut_y), (cx + larg, haut_y),
               (cx + goulot_larg, milieu_y), (cx - goulot_larg, milieu_y)],
              outline=contour, width=ep)
    d.polygon([(cx - goulot_larg, milieu_y), (cx + goulot_larg, milieu_y),
               (cx + larg, bas_y), (cx - larg, bas_y)],
              outline=contour, width=ep)
    # Plateaux
    d.line([(cx - larg - int(3 * SS), haut_y), (cx + larg + int(3 * SS), haut_y)],
           fill=contour, width=ep)
    d.line([(cx - larg - int(3 * SS), bas_y), (cx + larg + int(3 * SS), bas_y)],
           fill=contour, width=ep)

    # --- Sable ---
    # Haut : le sable remplit de bas en haut du trapèze supérieur.
    # La surface descend quand t augmente.
    if t < 0.98:
        surface_haut = haut_y + ep + int((milieu_y - haut_y - 2 * ep) * t)
        if surface_haut < milieu_y - ep:
            # Trapèze de sable : de surface_haut jusqu'au goulot
            l_surface = larg_a_hauteur(surface_haut, haut_y + ep, milieu_y - ep,
                                       larg - ep, goulot_larg - ep)
            d.polygon([
                (cx - l_surface, surface_haut),
                (cx + l_surface, surface_haut),
                (cx + goulot_larg - ep, milieu_y - ep),
                (cx - goulot_larg + ep, milieu_y - ep),
            ], fill=sable_couleur)

    # Bas : le sable remplit de haut en bas du trapèze inférieur.
    # La surface monte quand t augmente.
    if t > 0.02:
        surface_bas = bas_y - ep - int((bas_y - milieu_y - 2 * ep) * t)
        if surface_bas > milieu_y + ep:
            # Trapèze de sable : du goulot jusqu'à surface_bas
            l_surface = larg_a_hauteur(surface_bas, milieu_y + ep, bas_y - ep,
                                       goulot_larg - ep, larg - ep)
            d.polygon([
                (cx - goulot_larg + ep, milieu_y + ep),
                (cx + goulot_larg - ep, milieu_y + ep),
                (cx + l_surface, surface_bas),
                (cx - l_surface, surface_bas),
            ], fill=sable_couleur)

    # Filet de sable au goulot
    if 0.02 < t < 0.98:
        pulse = 0.5 + 0.5 * math.sin(2 * math.pi * t * 10)
        fw = int(goulot_larg * 0.5 + pulse * int(1.5 * SS))
        d.rectangle([cx - fw, milieu_y - int(2 * SS),
                     cx + fw, milieu_y + int(8 * SS)], fill=sable_couleur)

    return img


def _frame_notification(t, coul):
    """Cloche qui oscille doucement."""
    img = _nouveau()
    d = ImageDraw.Draw(img)
    cx = S * SS // 2
    angle = math.sin(2 * math.pi * t) * 18  # +-18 degrés
    # On dessine la cloche sur une image séparée puis on la pivote
    cloche = Image.new("RGBA", img.size, (0, 0, 0, 0))
    cd = ImageDraw.Draw(cloche)
    cy = int(44 * SS)
    cd.pieslice([cx - int(22 * SS), cy - int(22 * SS),
                 cx + int(22 * SS), cy + int(22 * SS)],
                start=180, end=360, fill=coul)
    cd.rectangle([cx - int(22 * SS), cy, cx + int(22 * SS), cy + int(14 * SS)],
                 fill=coul)
    cd.ellipse([cx - int(5 * SS), cy + int(14 * SS),
                cx + int(5 * SS), cy + int(24 * SS)], fill=coul)
    pivot = (cx, int(20 * SS))
    cloche = cloche.rotate(angle, resample=Image.BICUBIC, center=pivot)
    return Image.alpha_composite(img, cloche)


DESSINS = {
    "volume": _frame_volume,
    "micro": _frame_micro,
    "lumiere": _frame_lumiere,
    "obs": _frame_obs,
    "minuteur": _frame_minuteur,
    "notification": _frame_notification,
}

# Correspondance pictogramme -> animation
PICTOS_ANIMES = {
    "🎚️": "volume", "🔊": "volume",
    "🎤": "micro",
    "💡": "lumiere",
    "🎥": "obs", "⏺": "obs",
    "⏰": "minuteur",
    "🔔": "notification",
}


def generer_frames(type_action, couleur, taille=S):
    """Liste des frames PIL (RGBA, taille x taille) pour une animation."""
    dessin = DESSINS.get(type_action)
    if dessin is None:
        return None
    frames = []
    for i in range(NB_FRAMES):
        t = i / NB_FRAMES
        img = dessin(t, couleur)
        frames.append(img.resize((taille, taille), Image.LANCZOS))
    return frames


def extraire_icône(chemin, index=0):
    """Extrait l'icône d'un programme en image PIL.

    Gère les fichiers .ico directement (Pillow) et les .exe/.dll via
    l'API Windows ExtractIcon (grande icône). Retourne None si échec.
    """
    from pathlib import Path
    chemin = str(chemin)
    # Sépare l'index optionnel "chemin.exe,0"
    if "," in chemin:
        chemin, idx = chemin.rsplit(",", 1)
        try:
            index = int(idx)
        except ValueError:
            index = 0
    if not Path(chemin).exists():
        return None
    if chemin.lower().endswith(".ico"):
        try:
            return Image.open(chemin).convert("RGBA")
        except Exception:
            return None
    # .exe/.dll : extraction via ExtractIconW
    try:
        import ctypes
        from PIL import Image as I
        user32 = ctypes.windll.user32
        shell32 = ctypes.windll.shell32
        gdi32 = ctypes.windll.gdi32

        class BITMAP(ctypes.Structure):
            _fields_ = [("bmType", ctypes.c_long), ("bmWidth", ctypes.c_long),
                        ("bmHeight", ctypes.c_long), ("bmWidthBytes", ctypes.c_long),
                        ("bmPlanes", ctypes.c_ushort), ("bmBitsPixel", ctypes.c_ushort),
                        ("bmBits", ctypes.c_void_p)]

        hicon = shell32.ExtractIconW(None, chemin, index)
        if not hicon:
            return None
        hdc = user32.GetDC(None)
        mem = gdi32.CreateCompatibleDC(hdc)
        bmp = gdi32.CreateCompatibleBitmap(hdc, 256, 256)
        gdi32.SelectObject(mem, bmp)
        # Dessine l'icône dans le bitmap
        user32.DrawIconEx(mem, 0, 0, hicon, 256, 256, 0, None, 0x0003)
        bitmap = BITMAP()
        gdi32.GetObjectW(bmp, ctypes.sizeof(bitmap), ctypes.byref(bitmap))
        # Lis les pixels via GetDIBits
        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [("biSize", ctypes.c_ulong), ("biWidth", ctypes.c_long),
                        ("biHeight", ctypes.c_long), ("biPlanes", ctypes.c_ushort),
                        ("biBitCount", ctypes.c_ushort), ("biCompression", ctypes.c_ulong),
                        ("biSizeImage", ctypes.c_ulong), ("biXPelsPerMeter", ctypes.c_long),
                        ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", ctypes.c_ulong),
                        ("biClrImportant", ctypes.c_ulong)]
        class BITMAPINFO(ctypes.Structure):
            _fields_ = [("bmiHeader", BITMAPINFOHEADER)]
        bi = BITMAPINFO()
        bi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bi.bmiHeader.biWidth = 256
        bi.bmiHeader.biHeight = -256
        bi.bmiHeader.biPlanes = 1
        bi.bmiHeader.biBitCount = 32
        buf = (ctypes.c_ubyte * (256 * 256 * 4))()
        gdi32.GetDIBits(mem, bmp, 0, 256, buf, ctypes.byref(bi), 0)
        img = I.frombuffer("RGBA", (256, 256), bytes(buf), "raw", "BGRA", 0, 1)
        user32.DestroyIcon(hicon)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mem)
        user32.ReleaseDC(None, hdc)
        return img
    except Exception:
        return None


def gif_depuis_icône(image, taille=S, nb_frames=NB_FRAMES, duree_ms=DUREE_MS):
    """GIF animé à partir d'une icône de programme : pulsation douce du
    logo (zoom va-et-vient léger), anti-aliasing par sur-échantillonnage.
    image : image PIL ou chemin vers un .ico/.exe."""
    if isinstance(image, str):
        image = extraire_icône(image)
    if image is None:
        return None
    base = image.convert("RGBA")
    # Recadre sur le contenu non transparent pour un logo bien centré
    bbox = base.getbbox()
    if bbox:
        base = base.crop(bbox)
    grand = base.resize((taille * SS, taille * SS), Image.LANCZOS)
    frames = []
    for i in range(nb_frames):
        t = i / nb_frames
        scale = 1.0 + 0.07 * _easing(t)       # pulsation douce ±7 %
        alpha = int(200 + 55 * _easing((t + 0.5) % 1.0))  # léger fondu
        w = max(1, int(grand.width * scale))
        h = max(1, int(grand.height * scale))
        frame = grand.resize((w, h), Image.LANCZOS)
        if alpha < 255:
            a = frame.getchannel("A").point(lambda v: v * alpha // 255)
            frame.putalpha(a)
        canvas = Image.new("RGBA", (taille * SS, taille * SS), (0, 0, 0, 0))
        canvas.alpha_composite(frame, ((taille * SS - w) // 2,
                                       (taille * SS - h) // 2))
        frames.append(canvas.resize((taille, taille), Image.LANCZOS))
    flux = io.BytesIO()
    frames[0].save(flux, format="GIF", save_all=True, append_images=frames[1:],
                   duration=duree_ms, loop=0, disposal=2, transparency=0)
    return flux.getvalue()


def gif_bytes(type_action, couleur, taille=S):
    """GIF animé en bytes pour un type et une couleur (avec cache)."""
    cle = (type_action, couleur, taille)
    if cle in _CACHE:
        return _CACHE[cle]
    frames = generer_frames(type_action, couleur, taille)
    if not frames:
        return None
    flux = io.BytesIO()
    frames[0].save(flux, format="GIF", save_all=True,
                   append_images=frames[1:], duration=DUREE_MS,
                   loop=0, disposal=2, transparency=0)
    data = flux.getvalue()
    _CACHE[cle] = data
    return data
