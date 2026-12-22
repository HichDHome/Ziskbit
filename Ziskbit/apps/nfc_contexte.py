# -*- coding: utf-8 -*-
"""Contexte lisible des actions NFC : titres, catégories et indices.

Le nom technique de l'action reste utilisé pour les URLs et les dossiers.
Ce module ajoute seulement ce qui permet de l'identifier : nom fourni,
chemin du script, contenu des scripts texte et URLs de lancement.
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

CATEGORIES_SPECIFIQUES = {"cours", "photos", "lumiere", "ecrans", "musique", "plex"}

# Ordre volontaire : les indices les plus spécifiques sont testés d'abord.
_REGLES = (
    ("cours", ("cours", "moodle", "pomodoro", "zotero", "joplin"), "Cours"),
    ("photos", ("photos", "photo", "galerie", "camera"), "Photos"),
    ("lumiere", ("lumiere", "lampe", "tuya", "eclairage"), "Lumière"),
    ("ecrans", ("ecrans", "ecran", "display", "moniteur"), "Écrans"),
    ("musique", ("musique", "music", "audio", "volume"), "Musique"),
    ("plex", ("plex",), "Plex"),
    ("fl-studio", ("fl studio", "fl64", "image line"), "FL Studio"),
    ("youtube", ("youtube", "youtu.be"), "YouTube"),
    ("github", ("github",), "GitHub"),
    ("netflix", ("netflix",), "Netflix"),
    ("spotify", ("spotify",), "Spotify"),
)

_ROMAINS = {"i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x"}
_PETITS_MOTS = {"de", "du", "des", "le", "la", "les", "the", "of", "and", "et", "au", "aux"}
_EXTENSIONS_TEXTE = {".py", ".ps1", ".vbs", ".bat", ".cmd", ".txt", ".md"}


def _normaliser(texte) -> str:
    """Minuscules sans accents ni ponctuation, pour rechercher des indices."""
    texte = unicodedata.normalize("NFKD", str(texte or ""))
    texte = "".join(c for c in texte if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", texte.lower()).strip()


def _texte_recherche(nom_action: str, action: dict | None,
                     avec_contenu: bool = True) -> str:
    """Rassemble les indices sans jamais lancer ni modifier l'action."""
    if not isinstance(action, dict):
        action = {}
    morceaux = [str(nom_action or ""), str(action.get("name") or ""),
                str(action.get("type") or ""), str(action.get("url") or "")]
    run = action.get("run")
    if isinstance(run, list):
        for element in run:
            texte = str(element).strip().strip('"')
            if not texte:
                continue
            morceaux.append(texte)
            chemin = Path(texte)
            if avec_contenu and chemin.suffix.lower() in _EXTENSIONS_TEXTE:
                try:
                    if not chemin.is_file():
                        continue
                    # Les en-têtes de script suffisent souvent à identifier
                    # l'action ; on ne lit qu'un petit bloc borné.
                    with chemin.open("rb") as fh:
                        morceaux.append(fh.read(20000).decode(
                            "utf-8", errors="ignore"))
                except (OSError, ValueError):
                    pass
    return " ".join(morceaux)


def _analyser(nom_action: str, action: dict | None):
    """Renvoie (titre contextuel, catégorie), ou (None, None)."""
    # Le nom, le chemin et l'URL priment : un commentaire de script ne doit
    # pas faire passer un script d'écrans pour une action photos.
    for avec_contenu in (False, True):
        recherche = _normaliser(_texte_recherche(
            nom_action, action, avec_contenu=avec_contenu))
        for categorie, indices, titre in _REGLES:
            for indice in indices:
                if _normaliser(indice) in recherche:
                    return titre, categorie
    return None, None


def _titre_casse(texte: str) -> str:
    """Titre lisible pour un slug : espaces, majuscules et nombres romains."""
    mots = str(texte or "Action").replace("-", " ").replace("_", " ").split()
    if not mots:
        return "Action"
    resultat = []
    for index, mot in enumerate(mots):
        bas = mot.lower()
        if bas in _ROMAINS:
            resultat.append(bas.upper())
        elif index > 0 and bas in _PETITS_MOTS:
            resultat.append(bas)
        elif any(c.isupper() for c in mot):
            resultat.append(mot)
        else:
            resultat.append(mot[:1].upper() + mot[1:])
    return " ".join(resultat)


def titre_action(nom_action: str, action: dict | None = None) -> str:
    """Titre affiché, avec priorité au nom fourni puis au contexte."""
    if isinstance(action, dict):
        nom_complet = str(action.get("name") or "").strip()
        if nom_complet:
            return " ".join(nom_complet.split())
    titre, _categorie = _analyser(nom_action, action)
    return titre or _titre_casse(str(nom_action or "Action"))


def categorie_action(nom_action: str, action: dict | None = None) -> str:
    """Catégorie utilisée pour choisir le picto de la couverture."""
    _titre, categorie = _analyser(nom_action, action)
    if categorie:
        return categorie
    if not isinstance(action, dict):
        action = {}
    type_action = str(action.get("type", "script")).lower()
    if type_action in ("steam", "xbox"):
        return "jeu"
    if type_action == "url":
        url = str(action.get("url", ""))
        return "jeu" if url.startswith("playnite://") else "web"
    return "programme"
