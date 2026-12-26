"""Cartes et utilitaires locaux pour le panneau Home Assistant.

Ce module ne touche jamais aux configurations Tuya. Il lit le dernier plan
d'import local et conserve les liens HA dans un fichier séparé, avec sauvegarde.
"""

from __future__ import annotations

import colorsys
import json
import os
import shutil
import time
import unicodedata
from pathlib import Path
import tkinter as tk
from tkinter import colorchooser, ttk

try:
    from . import ui_commun as ui
except ImportError:  # Exécution directe depuis apps/
    import ui_commun as ui


FOND = "#10121c"
CARTE = "#232838"
CHAMP = "#2a3145"
TEXTE = "#f2f5ff"
ATTENUE = "#a9b2d0"
ACCENT = "#7c6cff"
FILET = "#343b55"
OMBRE = "#080a12"


def entity_id_lumiere_valide(valeur):
    """Retourne True pour un identifiant HA light.* simple et sûr."""
    texte = str(valeur or "").strip()
    return (
        texte.startswith("light.")
        and len(texte) > len("light.")
        and "/" not in texte
        and "\\" not in texte
        and " " not in texte
    )


def lumieres(etats):
    return [etat for etat in etats if etat.get("entity_id", "").startswith("light.")]


def nom_affiche(etat):
    attrs = etat.get("attributes") or {}
    return str(attrs.get("friendly_name") or etat.get("entity_id") or "Lampe")


def normaliser_nom(valeur):
    """Normalise un nom pour une correspondance conservative, sans réassignation."""
    texte = unicodedata.normalize("NFKD", str(valeur or ""))
    texte = "".join(c for c in texte if not unicodedata.combining(c))
    return " ".join("".join(c if c.isalnum() else " " for c in texte.casefold()).split())


def piece_ha(etat):
    attrs = etat.get("attributes") or {}
    return str(
        attrs.get("area_id") or attrs.get("area") or attrs.get("piece") or "Sans pièce"
    )


def capacites(etat):
    attrs = etat.get("attributes") or {}
    try:
        features = int(attrs.get("supported_features", 0) or 0)
    except (TypeError, ValueError):
        features = 0
    return {
        "brightness": "brightness" in attrs or bool(features & 1),
        "temperature": any(
            cle in attrs for cle in ("color_temp", "color_temp_kelvin")
        )
        or bool(features & 2),
        "color": any(
            cle in attrs
            for cle in ("hs_color", "rgb_color", "rgbw_color", "rgbww_color")
        )
        or bool(features & (16 | 32 | 64 | 128)),
        "features": features,
    }


def _nombre(valeur, defaut):
    try:
        return float(valeur)
    except (TypeError, ValueError):
        return float(defaut)


def pourcentage_luminosite(etat):
    attrs = etat.get("attributes") or {}
    if "brightness" in attrs:
        return max(0, min(100, int(round(_nombre(attrs["brightness"], 0) * 100 / 255))))
    if etat.get("state") == "off":
        return 0
    return None


def commande_luminosite(etat, pourcentage):
    """Retourne (service, données), sans jamais envoyer de valeur invalide."""
    if not capacites(etat)["brightness"]:
        raise ValueError("La luminosité n’est pas exposée par cette entité HA.")
    try:
        valeur = float(pourcentage)
    except (TypeError, ValueError):
        raise ValueError("Luminosité invalide.") from None
    if not 0 <= valeur <= 100:
        raise ValueError("La luminosité doit être comprise entre 0 et 100 %.")
    if valeur == 0:
        return "turn_off", {}
    return "turn_on", {"brightness": max(1, int(round(valeur * 255 / 100)))}


def parametres_temperature(etat):
    """Détecte kelvin ou mired et les limites réellement exposées par HA."""
    if not capacites(etat)["temperature"]:
        return None
    attrs = etat.get("attributes") or {}
    if any(
        cle in attrs
        for cle in ("color_temp_kelvin", "min_color_temp_kelvin", "max_color_temp_kelvin")
    ):
        cle = "color_temp_kelvin"
        minimum = _nombre(attrs.get("min_color_temp_kelvin"), 2000)
        maximum = _nombre(attrs.get("max_color_temp_kelvin"), 6500)
        unité = "K"
    elif any(cle in attrs for cle in ("color_temp", "min_color_temp", "max_color_temp")):
        cle = "color_temp"
        minimum = _nombre(attrs.get("min_color_temp"), 153)
        maximum = _nombre(attrs.get("max_color_temp"), 500)
        unité = "mired"
    elif capacites(etat)["features"] & 2:
        # Les versions récentes de HA exposent kelvin ; mired reste le repli
        # si l’entité ne fournit aucun attribut de limite.
        cle = "color_temp_kelvin"
        minimum, maximum, unité = 2000.0, 6500.0, "K"
    else:
        return None
    if maximum <= minimum:
        minimum, maximum = (153.0, 500.0) if unité == "mired" else (2000.0, 6500.0)
    courant = _nombre(attrs.get(cle), minimum)
    courant = max(minimum, min(maximum, courant))
    return {
        "cle": cle,
        "min": minimum,
        "max": maximum,
        "valeur": courant,
        "unite": unité,
    }


def commande_temperature(etat, valeur):
    params = parametres_temperature(etat)
    if params is None:
        raise ValueError("La température de couleur n’est pas exposée par HA.")
    try:
        nombre = float(valeur)
    except (TypeError, ValueError):
        raise ValueError("Température de couleur invalide.") from None
    if not params["min"] <= nombre <= params["max"]:
        raise ValueError("Température de couleur hors des limites HA.")
    return "turn_on", {params["cle"]: int(round(nombre))}


def couleur_actuelle(etat):
    attrs = etat.get("attributes") or {}
    for cle in ("rgb_color", "rgbw_color", "rgbww_color"):
        valeur = attrs.get(cle)
        if isinstance(valeur, (list, tuple)) and len(valeur) >= 3:
            try:
                return tuple(max(0, min(255, int(round(float(v))))) for v in valeur[:3])
            except (TypeError, ValueError):
                pass
    hs = attrs.get("hs_color")
    if isinstance(hs, (list, tuple)) and len(hs) >= 2:
        try:
            r, g, b = colorsys.hsv_to_rgb(
                float(hs[0]) / 360.0, float(hs[1]) / 100.0, float(hs[2]) / 100.0
            )
            return tuple(int(round(v * 255)) for v in (r, g, b))
        except (TypeError, ValueError):
            pass
    return None


def commande_couleur(etat, rgb):
    """Choisit rgb_color ou hs_color selon les capacités de l’entité."""
    if not capacites(etat)["color"]:
        raise ValueError("La couleur n’est pas exposée par cette entité HA.")
    try:
        valeurs = tuple(int(round(float(v))) for v in rgb)
    except (TypeError, ValueError):
        raise ValueError("Couleur invalide.") from None
    if len(valeurs) != 3 or any(not 0 <= v <= 255 for v in valeurs):
        raise ValueError("La couleur doit contenir trois valeurs entre 0 et 255.")
    attrs = etat.get("attributes") or {}
    features = capacites(etat)["features"]
    if "rgb_color" in attrs or features & (32 | 64 | 128):
        return "turn_on", {"rgb_color": list(valeurs)}
    if "hs_color" in attrs or features & 16:
        h, s, v = colorsys.rgb_to_hsv(*(v / 255.0 for v in valeurs))
        return "turn_on", {"hs_color": [h * 360.0, s * 100.0, v * 100.0]}
    raise ValueError("Aucun format de couleur n’est accepté par HA.")


def construire_modeles(etats_ha, plan=None, liens=None):
    """Fusionne le plan Ziskbit et les lampes HA sans modifier le plan.

    Un lien explicite a la priorité. Toute correspondance automatique exige le
    même nom normalisé et le même identifiant. Les doublons restent « à relier »
    au lieu de permettre deux cartes à commander la même entité.
    """
    liens = liens or {}
    etats_lumieres = lumieres(etats_ha)
    par_id = {etat.get("entity_id"): etat for etat in etats_lumieres}
    appareils = [
        appareil for appareil in ((plan or {}).get("appareils") or [])
        if isinstance(appareil, dict) and appareil.get("id")
    ]

    def nom_conserve(appareil, entity_id):
        return (
            entity_id in par_id
            and normaliser_nom(appareil.get("nom")) == normaliser_nom(
                nom_affiche(par_id[entity_id])
            )
        )

    def candidat_automatique(appareil):
        automatique = str(appareil.get("entity_id_ha") or "").strip()
        suggere = str(appareil.get("entity_id_suggere") or "").strip()
        if nom_conserve(appareil, automatique):
            return automatique, True
        if nom_conserve(appareil, suggere):
            return suggere, True
        return automatique or suggere, False

    comptes_ids = {}
    for appareil in appareils:
        identifiant = str(appareil["id"])
        comptes_ids[identifiant] = comptes_ids.get(identifiant, 0) + 1

    # Les listes indexées par position évitent toute perte d’entrée si le plan
    # contient deux appareils avec le même id.
    explicites = [
        str(liens.get(str(appareil["id"])) or "").strip() for appareil in appareils
    ]
    comptes_explicites = {}
    for entity_id in explicites:
        if entity_id:
            comptes_explicites[entity_id] = comptes_explicites.get(entity_id, 0) + 1

    candidats_automatiques = {}
    for index, appareil in enumerate(appareils):
        if explicites[index]:
            continue
        entity_id, valide = candidat_automatique(appareil)
        if valide:
            candidats_automatiques[index] = entity_id
    comptes_automatiques = {}
    for entity_id in candidats_automatiques.values():
        comptes_automatiques[entity_id] = comptes_automatiques.get(entity_id, 0) + 1

    modeles = []
    utilises = set()
    for index, appareil in enumerate(appareils):
        identifiant = str(appareil["id"])
        suggere = str(appareil.get("entity_id_suggere") or "").strip()
        explicite = explicites[index]
        conflit = comptes_ids[identifiant] > 1
        if conflit:
            entity_id = explicite or candidat_automatique(appareil)[0]
            etat = None
        elif explicite:
            entity_id = explicite
            etat = par_id.get(entity_id)
            if comptes_explicites[entity_id] > 1:
                conflit = True
        else:
            entity_id, valide = candidat_automatique(appareil)
            etat = par_id.get(entity_id) if valide else None
            if valide and entity_id in par_id:
                if entity_id in comptes_explicites or comptes_automatiques.get(entity_id, 0) > 1:
                    conflit = True
        if conflit:
            etat = None
        if entity_id in par_id:
            utilises.add(entity_id)
        modeles.append(
            {
                "ziskbit_id": identifiant,
                "nom": str(appareil.get("nom") or identifiant),
                "piece": str(appareil.get("piece") or "Sans pièce"),
                "entity_id": entity_id,
                "suggere": suggere,
                "etat": etat,
                "explicite": bool(explicite),
                "suggere_existe": suggere in par_id,
                "conflit": conflit,
            }
        )
    for etat in etats_lumieres:
        entity_id = etat.get("entity_id")
        if entity_id in utilises:
            continue
        modeles.append(
            {
                "ziskbit_id": None,
                "nom": nom_affiche(etat),
                "piece": piece_ha(etat),
                "entity_id": entity_id,
                "suggere": entity_id,
                "etat": etat,
                "explicite": False,
                "suggere_existe": False,
                "conflit": False,
            }
        )
    return sorted(
        modeles,
        key=lambda modele: (
            modele["etat"] is None,
            str(modele["piece"]).casefold(), str(modele["nom"]).casefold()
        ),
    )


def charger_dernier_plan(base):
    """Lit le dernier import.json valide, sans écrire aucun fichier."""
    base = Path(base)
    try:
        candidats = list(base.glob("export-*/import.json"))
        candidats.sort(key=lambda chemin: chemin.stat().st_mtime, reverse=True)
    except OSError:
        return None
    for chemin in candidats:
        try:
            with chemin.open("r", encoding="utf-8") as fichier:
                donnees = json.load(fichier)
            if isinstance(donnees, dict) and isinstance(donnees.get("appareils"), list):
                return donnees
        except (OSError, ValueError, TypeError):
            continue
    return None


def charger_liens(chemin):
    chemin = Path(chemin)
    if not chemin.exists():
        return {}
    try:
        with chemin.open("r", encoding="utf-8") as fichier:
            donnees = json.load(fichier)
    except (OSError, ValueError, TypeError):
        raise ValueError("Le fichier de liens des lampes est illisible.") from None
    liens = donnees.get("liens") if isinstance(donnees, dict) else None
    if not isinstance(liens, dict):
        raise ValueError("Le fichier de liens des lampes est invalide.")
    resultat = {}
    for identifiant, entity_id in liens.items():
        if not str(identifiant).strip() or not entity_id_lumiere_valide(entity_id):
            raise ValueError("Le fichier de liens des lampes contient un identifiant invalide.")
        resultat[str(identifiant).strip()] = str(entity_id).strip()
    return resultat


def enregistrer_liens(chemin, liens):
    """Écrit atomiquement les liens et conserve une sauvegarde du précédent."""
    chemin = Path(chemin)
    valide = {}
    for identifiant, entity_id in (liens or {}).items():
        identifiant = str(identifiant).strip()
        if not identifiant or not entity_id_lumiere_valide(entity_id):
            raise ValueError("Un identifiant de lampe est invalide.")
        valide[identifiant] = str(entity_id).strip()
    chemin.parent.mkdir(parents=True, exist_ok=True)
    if chemin.exists():
        horodatage = time.strftime("%Y%m%d-%H%M%S")
        sauvegarde = chemin.with_name(chemin.name + ".bak-" + horodatage)
        compteur = 2
        while sauvegarde.exists():
            sauvegarde = chemin.with_name(
                chemin.name + ".bak-" + horodatage + "-" + str(compteur)
            )
            compteur += 1
        try:
            shutil.copy2(chemin, sauvegarde)
        except OSError:
            raise ValueError("La sauvegarde des liens a échoué.") from None
    temporaire = chemin.with_name(chemin.name + ".tmp")
    try:
        with temporaire.open("w", encoding="utf-8") as fichier:
            json.dump(
                {"version": 1, "liens": valide}, fichier, ensure_ascii=False, indent=2
            )
            fichier.write("\n")
        os.replace(temporaire, chemin)
    except OSError:
        try:
            temporaire.unlink()
        except OSError:
            pass
        raise ValueError("L’enregistrement des liens a échoué.") from None


class CarteLumiere(tk.Frame):
    """Carte de contrôle HA ; les callbacks restent dans le volet parent."""

    def __init__(self, parent, modele, commande, relier=None):
        super().__init__(parent, bg=FOND)
        self.modele = modele
        self.etat = modele.get("etat")
        self.entity_id = str(modele.get("entity_id") or "")
        self.commande = commande
        self.relier = relier
        self._updating = False
        self._minuteries = {}
        surface = ui.GlassPanel(
            self, fill=CARTE, pad=16, radius=22, line=FILET, ombre=OMBRE
        )
        surface.pack(fill="x", padx=4)
        self._corps = surface.content
        corps = self._corps
        entete = tk.Frame(corps, bg=CARTE)
        entete.pack(fill="x")
        icone = tk.Canvas(entete, width=34, height=34, bg=CARTE, bd=0, highlightthickness=0)
        icone.pack(side="left", padx=(0, 8))
        icone.create_oval(5, 5, 29, 29, fill=ACCENT if self.etat else CHAMP, outline="")
        icone.create_text(17, 17, text="✦", fill=TEXTE, font=("Segoe UI", 13))
        titres = tk.Frame(entete, bg=CARTE)
        titres.pack(side="left", fill="x", expand=True)
        tk.Label(
            titres, text=str(modele.get("nom") or "Lampe"), bg=CARTE, fg=TEXTE,
            font=("Segoe UI Semibold", 12), anchor="w",
        ).pack(fill="x")
        tk.Label(
            titres, text=self.entity_id or str(modele.get("suggere") or "Non reliée"),
            bg=CARTE, fg=ATTENUE, font=("Segoe UI", 9), anchor="w",
        ).pack(fill="x")
        tk.Label(
            titres, text="Pièce : {}".format(modele.get("piece") or "Sans pièce"),
            bg=CARTE, fg=ATTENUE, font=("Segoe UI", 9), anchor="w",
        ).pack(fill="x")
        self.etat_var = tk.StringVar()
        tk.Label(
            titres, textvariable=self.etat_var, bg=CARTE, fg=ATTENUE,
            font=("Segoe UI", 9), anchor="w",
        ).pack(fill="x", pady=(2, 0))
        self.message_var = tk.StringVar()
        if self.etat is not None:
            self._remplir_etat()
            ui.GlassButton(
                entete, "Éteindre" if self.etat.get("state") == "on" else "Allumer",
                self._basculer, variant="nuit_accent", height=32,
            ).pack(side="right", padx=(8, 0))
        else:
            self._remplir_non_reliee(corps)

    def _remplir_etat(self):
        etat = self.etat.get("state", "unknown")
        texte = {"on": "Allumée", "off": "Éteinte"}.get(etat, "État inconnu")
        self.etat_var.set("● " + texte)
        corps = self._corps
        if capacites(self.etat)["brightness"]:
            valeur = pourcentage_luminosite(self.etat)
            self._slider(
                "luminosite", "Luminosité", 0, 100, valeur if valeur is not None else 0,
                self._changement_luminosite,
                lambda v: "{:.0f} %".format(v),
            )
        params = parametres_temperature(self.etat)
        if params:
            self._slider(
                "temperature", "Température de couleur", params["min"], params["max"],
                params["valeur"], self._changement_temperature,
                lambda v: "{:.0f} {}".format(v, params["unite"]),
            )
        if capacites(self.etat)["color"]:
            ligne = tk.Frame(corps, bg=CARTE)
            ligne.pack(fill="x", pady=(8, 0))
            rgb = couleur_actuelle(self.etat)
            if rgb:
                apercu = tk.Canvas(
                    ligne, width=24, height=24, bg=CARTE, bd=0, highlightthickness=0
                )
                apercu.pack(side="left", padx=(0, 8))
                apercu.create_oval(2, 2, 22, 22, fill="#%02x%02x%02x" % rgb, outline="")
            ui.GlassButton(
                ligne, "Couleur", self._ouvrir_palette, variant="nuit", height=30
            ).pack(side="left")
        if not any(
            [
                capacites(self.etat)["brightness"],
                bool(parametres_temperature(self.etat)),
                capacites(self.etat)["color"],
            ]
        ):
            tk.Label(
                corps, text="Aucun réglage avancé exposé par cette entité HA.",
                bg=CARTE, fg=ATTENUE, font=("Segoe UI", 9), anchor="w",
            ).pack(fill="x", pady=(8, 0))
        tk.Label(
            corps, textvariable=self.message_var, bg=CARTE, fg="#ff9b9b",
            font=("Segoe UI", 9), anchor="w",
        ).pack(fill="x")

    def _remplir_non_reliee(self, corps):
        self.etat_var.set("○ À relier dans Home Assistant")
        if self.modele.get("conflit"):
            texte_lien = (
                "Cette entité est déjà associée à une autre lampe ou à plusieurs "
                "correspondances. Choisis une autre entité light.*."
            )
        elif self.modele.get("explicite") and self.entity_id:
            texte_lien = (
                "L’entité explicitement reliée est absente de HA. "
                "Choisis une entité light.* existante."
            )
        elif self.modele.get("suggere_existe") and not self.modele.get("explicite"):
            texte_lien = (
                "L’identifiant suggéré existe mais son nom diffère. "
                "Relie-le explicitement pour éviter toute mauvaise affectation."
            )
        else:
            texte_lien = (
                "Lampe Ziskbit non reliée. Choisis une entité light.* déjà présente dans HA."
            )
        tk.Label(
            corps,
            text=texte_lien,
            bg=CARTE, fg=ATTENUE, font=("Segoe UI", 9), wraplength=520,
            justify="left", anchor="w",
        ).pack(fill="x", pady=(8, 0))
        if self.relier:
            ligne = tk.Frame(corps, bg=CARTE)
            ligne.pack(fill="x", pady=(8, 0))
            self.lien_var = tk.StringVar(
                value=self.entity_id or str(self.modele.get("suggere") or "")
            )
            entree = tk.Entry(
                ligne, textvariable=self.lien_var, bg=CHAMP, fg=TEXTE,
                insertbackground=TEXTE, relief="flat", highlightthickness=1,
                highlightbackground=FILET, font=("Segoe UI", 10),
            )
            entree.pack(side="left", fill="x", expand=True, ipady=5)
            ui.GlassButton(
                ligne, "Relier", self._demander_lien, variant="nuit_accent", height=30
            ).pack(side="left", padx=(8, 0))
        tk.Label(
            corps, textvariable=self.message_var, bg=CARTE, fg="#ff9b9b",
            font=("Segoe UI", 9), anchor="w",
        ).pack(fill="x")

    def _slider(self, cle, titre, minimum, maximum, valeur, callback, format_valeur):
        corps = self._corps
        bloc = tk.Frame(corps, bg=CARTE)
        bloc.pack(fill="x", pady=(8, 0))
        ligne = tk.Frame(bloc, bg=CARTE)
        ligne.pack(fill="x")
        tk.Label(
            ligne, text=titre, bg=CARTE, fg=ATTENUE, font=("Segoe UI", 9)
        ).pack(side="left")
        etiquette = tk.Label(
            ligne, bg=CARTE, fg=TEXTE, font=("Segoe UI", 9)
        )
        etiquette.pack(side="right")
        etiquette.configure(text=format_valeur(valeur))

        def changement(texte):
            try:
                nombre = float(texte)
            except (TypeError, ValueError):
                return
            etiquette.configure(text=format_valeur(nombre))
            if self._updating:
                return
            self._planifier(cle, lambda: callback(nombre))

        self._updating = True
        scale = tk.Scale(
            bloc, from_=minimum, to=maximum, resolution=1, orient="horizontal",
            showvalue=False, command=changement, bg=CHAMP, fg=ACCENT,
            troughcolor=FILET, activebackground=ACCENT, relief="flat", bd=0,
            highlightthickness=1, highlightbackground=FILET,
            font=("Segoe UI", 9), length=280,
        )
        scale.set(valeur)
        scale.pack(fill="x", pady=(2, 0))
        self._updating = False

    def _planifier(self, cle, callback):
        ancienne = self._minuteries.pop(cle, None)
        if ancienne:
            try:
                self.after_cancel(ancienne)
            except tk.TclError:
                pass
        self._minuteries[cle] = self.after(450, self._executer_minuterie, cle, callback)

    def _executer_minuterie(self, cle, callback):
        self._minuteries.pop(cle, None)
        callback()

    def _changement_luminosite(self, valeur):
        try:
            service, donnees = commande_luminosite(self.etat, valeur)
        except ValueError as exc:
            self.message_var.set(str(exc))
            return
        self.commande(self.entity_id, service, donnees)

    def _changement_temperature(self, valeur):
        try:
            service, donnees = commande_temperature(self.etat, valeur)
        except ValueError as exc:
            self.message_var.set(str(exc))
            return
        self.commande(self.entity_id, service, donnees)

    def _basculer(self):
        service = "turn_off" if self.etat.get("state") == "on" else "turn_on"
        self.commande(self.entity_id, service, {})

    def _ouvrir_palette(self):
        PaletteCouleur(self, self.etat, self._couleur_choisie)

    def _couleur_choisie(self, rgb):
        try:
            service, donnees = commande_couleur(self.etat, rgb)
        except ValueError as exc:
            self.message_var.set(str(exc))
            return
        self.commande(self.entity_id, service, donnees)

    def _demander_lien(self):
        entity_id = self.lien_var.get().strip()
        if not entity_id_lumiere_valide(entity_id):
            self.message_var.set("Utilise un identifiant light.* valide.")
            return
        self.relier(self.modele.get("ziskbit_id"), entity_id)

    def destroy(self):
        for identifiant in list(self._minuteries):
            try:
                self.after_cancel(self._minuteries.pop(identifiant))
            except tk.TclError:
                pass
        super().destroy()


class PaletteCouleur(tk.Toplevel):
    """Palette HA simple, avec teintes rapides et couleur personnalisée."""

    COULEURS = [
        ("Rouge", (239, 83, 80)),
        ("Orange", (255, 167, 38)),
        ("Jaune", (255, 238, 88)),
        ("Vert", (102, 187, 106)),
        ("Cyan", (38, 198, 218)),
        ("Bleu", (66, 133, 244)),
        ("Violet", (171, 71, 188)),
        ("Blanc", (255, 244, 214)),
    ]

    def __init__(self, parent, etat, callback):
        super().__init__(parent)
        self.etat = etat
        self.callback = callback
        self.title("Ziskbit · Palette couleur")
        self.configure(bg=FOND)
        ui._iconer(self, "ziskbit-home-assistant.ico", "Ziskbit.HomeAssistant.Couleur")
        self.geometry("520x360")
        self.minsize(360, 280)
        self.transient(parent.winfo_toplevel())
        surface = ui.GlassPanel(
            self, fill=CARTE, pad=18, radius=22, line=FILET, ombre=OMBRE
        )
        surface.pack(fill="both", expand=True, padx=14, pady=14)
        corps = surface.content
        tk.Label(
            corps, text="Couleur de la lampe", bg=CARTE, fg=TEXTE,
            font=("Segoe UI Semibold", 13),
        ).pack(anchor="w")
        tk.Label(
            corps, text="Un clic envoie une seule commande Home Assistant.",
            bg=CARTE, fg=ATTENUE, font=("Segoe UI", 9),
        ).pack(anchor="w", pady=(2, 12))
        grille = tk.Frame(corps, bg=CARTE)
        grille.pack(pady=(0, 12))
        for index, (nom, rgb) in enumerate(self.COULEURS):
            cadre = tk.Frame(grille, bg=CARTE)
            cadre.grid(row=index // 4, column=index % 4, padx=8, pady=6)
            canvas = tk.Canvas(
                cadre, width=48, height=48, bg=CARTE, bd=0, highlightthickness=0,
                cursor="hand2",
            )
            canvas.pack()
            canvas.create_oval(3, 3, 45, 45, fill="#%02x%02x%02x" % rgb, outline="")
            tk.Label(
                cadre, text=nom, bg=CARTE, fg=ATTENUE, font=("Segoe UI", 8)
            ).pack()
            canvas.bind("<ButtonRelease-1>", lambda _e, couleur=rgb: self._choisir(couleur))
        boutons = tk.Frame(corps, bg=CARTE)
        boutons.pack(fill="x", pady=(4, 0))
        ui.GlassButton(
            boutons, "Couleur personnalisée…", self._personnalisee,
            variant="nuit", height=32,
        ).pack(side="left")
        ui.GlassButton(
            boutons, "Fermer", self.destroy, variant="nuit", height=32
        ).pack(side="right")

    def _choisir(self, rgb):
        self.callback(tuple(rgb))
        self.destroy()

    def _personnalisee(self):
        rgb = couleur_actuelle(self.etat) or (255, 255, 255)
        couleur = "#%02x%02x%02x" % rgb
        _initial, selection = colorchooser.askcolor(color=couleur, parent=self)
        if not selection:
            return
        try:
            valeurs = self.winfo_rgb(selection)
            self._choisir(tuple(int(round(v / 257)) for v in valeurs[:3]))
        except tk.TclError:
            return
