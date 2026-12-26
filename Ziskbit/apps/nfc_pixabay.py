# -*- coding: utf-8 -*-
"""Banque de fonds Pixabay pour les couvertures NFC.

La clé est lue dans ``PIXABAY_API_KEY`` et n'est jamais écrite dans le
cache ou les journaux. Les réponses de recherche sont mises en cache 24 h
et les images sont téléchargées localement : l'application ne fait pas de
hotlinking permanent. Sans clé, ou si Pixabay est injoignable, la fonction
renvoie simplement ``None`` et le générateur utilise son fond procedural.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

_API = "https://pixabay.com/api/"
_RECHERCHE = "abstract colorful background"
_DUREE_RECHERCHE = 24 * 60 * 60
_MAX_REPONSE = 2 * 1024 * 1024
_MAX_IMAGE = 15 * 1024 * 1024
_VERROU = threading.Lock()


def _cle() -> str:
    return os.environ.get("PIXABAY_API_KEY", "").strip()


def _dossier_cache() -> Path:
    perso = os.environ.get("ZISKBIT_PIXABAY_CACHE", "").strip()
    if perso:
        return Path(perso)
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if local:
        return Path(local) / "Ziskbit" / "nfc-pixabay-cache"
    return Path.home() / ".cache" / "ziskbit" / "nfc-pixabay-cache"


def _journal(message: str) -> None:
    """Trace une erreur sans jamais divulguer la clé API."""
    texte = str(message)
    cle = _cle()
    if cle:
        texte = texte.replace(cle, "***")
    try:
        chemin = Path(os.environ.get("TEMP", ".")) / "nfc.log"
        with chemin.open("a", encoding="utf-8") as fh:
            fh.write(f"[pixabay] {texte}\n")
    except OSError:
        pass


def _chemin_temp(chemin: Path) -> Path:
    return chemin.with_name(
        f"{chemin.name}.{os.getpid()}.{threading.get_ident()}.tmp")


def _ecrire_bytes(chemin: Path, donnees: bytes) -> None:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    temporaire = _chemin_temp(chemin)
    try:
        temporaire.write_bytes(donnees)
        temporaire.replace(chemin)
    finally:
        temporaire.unlink(missing_ok=True)


def _ecrire_json(chemin: Path, valeur: dict) -> None:
    _ecrire_bytes(chemin, json.dumps(valeur, ensure_ascii=False).encode("utf-8"))


def _reponse_api(parametres: dict) -> dict:
    parametres = dict(parametres)
    parametres["key"] = _cle()
    url = _API + "?" + urllib.parse.urlencode(parametres)
    demande = urllib.request.Request(
        url, headers={"User-Agent": "Ziskbit-NFC/1.0"})
    with urllib.request.urlopen(demande, timeout=15) as reponse:
        brut = reponse.read(_MAX_REPONSE + 1)
    if len(brut) > _MAX_REPONSE:
        raise ValueError("réponse Pixabay trop volumineuse")
    donnees = json.loads(brut.decode("utf-8"))
    if not isinstance(donnees, dict):
        raise ValueError("réponse Pixabay invalide")
    return donnees


def _recherche(resau: bool = True) -> list[dict]:
    """Renvoie les résultats en cache, ou via l'API si ``resau`` est vrai.

    Les requêtes réseau sont volontairement faites hors de ``_VERROU`` :
    un appel lent ne doit pas bloquer tous les autres services NFC.
    """
    cache = _dossier_cache() / "recherche-abstract-colorful-v1.json"
    with _VERROU:
        try:
            if cache.is_file():
                age = time.time() - cache.stat().st_mtime
                if age <= _DUREE_RECHERCHE:
                    donnees = json.loads(cache.read_text(encoding="utf-8"))
                    if (isinstance(donnees, dict)
                            and isinstance(donnees.get("hits"), list)
                            and donnees["hits"]):
                        return donnees["hits"]
        except (OSError, ValueError, json.JSONDecodeError):
            pass
    if not resau or not _cle():
        return []
    try:
        parametres = {
            "q": _RECHERCHE,
            "image_type": "photo",
            "orientation": "vertical",
            "category": "backgrounds",
            "per_page": 12,
            "safesearch": "true",
        }
        donnees = _reponse_api(parametres)
        if not donnees.get("hits"):
            # Certains fonds verticaux sont rares : on élargit une fois
            # la recherche, puis on recadre l'image en 600x900.
            parametres.pop("orientation")
            parametres["q"] = "abstract background"
            donnees = _reponse_api(parametres)
        hits = []
        for hit in donnees.get("hits") or []:
            if not isinstance(hit, dict):
                continue
            image = hit.get("largeImageURL") or hit.get("webformatURL")
            if not image:
                continue
            hits.append({
                "id": str(hit.get("id") or ""),
                "image": image,
                "page": hit.get("pageURL") or "",
                "auteur": hit.get("user") or "",
            })
        if hits:
            with _VERROU:
                _ecrire_json(cache, {"hits": hits})
        return hits
    except Exception as exc:
        _journal(f"recherche impossible : {exc}")
        return []


def _image_valide(donnees: bytes) -> bool:
    try:
        from PIL import Image
        with Image.open(io.BytesIO(donnees)) as image:
            if image.width < 600 or image.height < 600:
                return False
            image.verify()
        return True
    except Exception:
        return False


def _telecharger(hit: dict, resau: bool = True) -> Path | None:
    identifiant = str(hit.get("id") or "")
    if not identifiant.isdigit():
        return None
    url = str(hit.get("image") or "")
    analyse = urllib.parse.urlparse(url)
    hote_autorise = analyse.hostname in {
        "cdn.pixabay.com", "pixabay.com", "www.pixabay.com"}
    if analyse.scheme != "https" or not hote_autorise:
        return None
    destination = _dossier_cache() / f"pixabay-{identifiant}.img"
    with _VERROU:
        try:
            if destination.is_file() and destination.stat().st_size > 100:
                if _image_valide(destination.read_bytes()):
                    return destination
        except OSError:
            pass
    if not resau:
        return None
    try:
        demande = urllib.request.Request(
            url, headers={"User-Agent": "Ziskbit-NFC/1.0"})
        with urllib.request.urlopen(demande, timeout=20) as reponse:
            donnees = reponse.read(_MAX_IMAGE + 1)
        if len(donnees) > _MAX_IMAGE or not _image_valide(donnees):
            raise ValueError("image Pixabay invalide ou trop volumineuse")
        with _VERROU:
            _ecrire_bytes(destination, donnees)
        return destination
    except Exception as exc:
        _journal(f"image {identifiant} impossible : {exc}")
        return None


def _hits_tries(nom_action: str, categorie: str | None = None,
                variante: int | None = None, resau: bool = True) -> list[dict]:
    """Ordonne les résultats de façon stable pour une action/variante."""
    hits = _recherche(resau=resau)
    hits = sorted((h for h in hits if isinstance(h, dict)
                   and str(h.get("id") or "").isdigit()),
                  key=lambda h: int(h["id"]))
    if not hits:
        return []
    cle = f"{nom_action or ''}|{categorie or ''}".encode("utf-8")
    index = int(hashlib.sha256(cle).hexdigest(), 16) % len(hits)
    if variante is not None:
        index = (index + max(0, int(variante))) % len(hits)
    return hits[index:] + hits[:index]


def chemin_fond(nom_action: str, categorie: str | None = None,
                variante: int | None = None, resau: bool = True) -> Path | None:
    """Choisit un fond stable, sans réseau si ``resau`` est faux."""
    for hit in _hits_tries(nom_action, categorie, variante, resau=resau)[:4]:
        chemin = _telecharger(hit, resau=resau)
        if chemin is not None:
            return chemin
    return None


def propositions_fonds(nom_action: str, categorie: str | None = None,
                       nombre: int = 6) -> list[Path]:
    """Télécharge au plus ``nombre`` fonds distincts pour les aperçus.

    La recherche n'est faite qu'une fois pour toute la série ; les variantes
    sans photo retombent sur le fond procedural du générateur.
    """
    if nombre <= 0:
        return []
    chemins: list[Path] = []
    for hit in _hits_tries(nom_action, categorie):
        chemin = _telecharger(hit)
        if chemin is not None and chemin not in chemins:
            chemins.append(chemin)
        if len(chemins) >= max(1, nombre):
            break
    return chemins
