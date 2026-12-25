# -*- coding: utf-8 -*-
"""Mesure de la mémoire vive de tous les processus Ziskbit du client.

Le superviseur publie périodiquement une mesure dans
``%LOCALAPPDATA%\\Ziskbit\\ram_globale.json``.  Le panneau et le lanceur
lisent ce fichier sans avoir besoin d'importer ``psutil``.

``psutil`` n'est importé que lors d'un calcul direct : le lanceur peut donc
utiliser la lecture JSON avec la bibliothèque standard uniquement.
"""

import json
import math
import os
import tempfile
import time
from pathlib import Path


DUREE_FRAICHEUR = 10.0
NOM_FICHIER = "ram_globale.json"

# Les scripts lancés depuis le répertoire courant peuvent ne pas avoir de
# chemin absolu dans leur cmdline.  Les autres scripts sont reconnus par
# leur emplacement dans un dossier Ziskbit.
SCRIPTS_ZISKBIT = frozenset({
    "lampe_gui.py", "midi_gui.py", "c411_gui.py", "configuration_gui.py",
    "nfc_gui.py", "ecran-boitier_gui.py", "surcouche.py",
    "camera-surveillance.py", "ziskbit-panel.py", "ziskbit-services.py",
    "ziskbit-launcher.py", "c411-service.py", "lampe.py", "midi-nexus.py",
    "stockage-service.py", "nfc-serveur.py", "monitoring-lcd-service.py",
    "telephone-surveillance.py", "telephone_gui.py", "stockage_gui.py",
    "parametres-services.py", "evenements_systeme.py", "panneau-serveur.py",
    "serveur-tray.py", "videosdiscord_serveur.py", "videosdiscord_gui.py",
    "launch.py", "redemarrer_complet.py", "interrupteurs-service.py",
})


def chemin_fichier():
    """Retourne le chemin du fichier de mesure du client courant."""
    racine = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(racine) / "Ziskbit" / NOM_FICHIER


def _nom_fichier(valeur):
    texte = str(valeur).strip().strip('"')
    return texte.replace("/", "\\").rsplit("\\", 1)[-1].lower()


def _dans_dossier_ziskbit(valeur):
    """Reconnaît un chemin Ziskbit sans confondre un dossier voisin."""
    texte = str(valeur).strip().strip('"')
    chemin = texte.replace("/", "\\").lower()
    return ("\\ziskbit\\" in chemin or chemin.startswith("ziskbit\\")
            or "/ziskbit/" in texte.lower())


def _est_chemin_isole(valeur):
    """Écarte les longues chaînes de commandes shell des arguments de script."""
    texte = str(valeur).strip().strip('"')
    if not texte or any(caractere in texte for caractere in '<>|;&`'):
        return False
    if ' ' in texte:
        absolu = texte.startswith("\\\\") or (
            len(texte) >= 3 and texte[1] == ':' and texte[2] in "\\/")
        if not absolu:
            return False
    return True


def _est_processus_ziskbit(cmdline):
    """Filtre les processus Python/Ziskbit sans retenir les shells de test."""
    if isinstance(cmdline, str):
        cmdline = [cmdline]
    if not cmdline:
        return False
    arguments = [str(argument) for argument in cmdline if argument]
    if not arguments:
        return False
    if any(_est_chemin_isole(argument)
           and _nom_fichier(argument) in SCRIPTS_ZISKBIT
           for argument in arguments):
        return True

    ligne = " ".join(arguments).lower()
    if "ziskbit" not in ligne:
        return False
    executable = _nom_fichier(arguments[0])
    if "ziskbit" in executable:
        return True
    # Un interpreter ou un wrapper doit avoir un vrai chemin de script/Exe.
    return any(
        _est_chemin_isole(argument)
        and _dans_dossier_ziskbit(argument)
        and _nom_fichier(argument).endswith((".py", ".exe"))
        for argument in arguments[1:]
    )


def ram_totale_mo():
    """Somme les RSS de tous les processus Ziskbit, en Mo.

    Retourne ``None`` si ``psutil`` est absent ou si l'énumération est
    impossible.  Les processus disparus ou inaccessibles sont ignorés.
    """
    try:
        import psutil
    except (ImportError, OSError):
        return None
    try:
        processus = psutil.process_iter(["cmdline"])
        total_octets = 0
        for proc in processus:
            try:
                infos = getattr(proc, "info", None) or {}
                if not _est_processus_ziskbit(infos.get("cmdline")):
                    continue
                total_octets += proc.memory_info().rss
            except Exception:
                # Un processus peut disparaitre ou être inaccessible.
                continue
    except Exception:
        return None
    return int(round(total_octets / 1048576))


def _nombre_valide(valeur):
    return (isinstance(valeur, (int, float)) and not isinstance(valeur, bool)
            and math.isfinite(valeur) and valeur >= 0)


def lire_mesure(max_age=DUREE_FRAICHEUR):
    """Lit ``ram_mo`` si le JSON est frais, sinon retourne ``None``."""
    try:
        with chemin_fichier().open("r", encoding="utf-8-sig") as flux:
            donnees = json.load(flux)
        ram_mo = donnees["ram_mo"]
        quand = float(donnees["quand"])
        if not _nombre_valide(ram_mo) or not math.isfinite(quand):
            return None
        age = time.time() - quand
        if age < 0 or age >= max_age:
            return None
        return int(round(ram_mo))
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
        return None


def lire_ram_globale():
    """Alias explicite utilisé par les interfaces."""
    return lire_mesure()


def publier_ram(ram_mo=None):
    """Publie une mesure atomique et retourne ``True`` en cas de succès."""
    if ram_mo is None:
        ram_mo = ram_totale_mo()
    if not _nombre_valide(ram_mo):
        return False
    chemin = chemin_fichier()
    temporaire = None
    try:
        chemin.parent.mkdir(parents=True, exist_ok=True)
        descripteur, temporaire = tempfile.mkstemp(
            prefix=".ram_globale-", suffix=".tmp", dir=str(chemin.parent))
        with os.fdopen(descripteur, "w", encoding="utf-8") as flux:
            json.dump({"ram_mo": int(round(ram_mo)), "quand": time.time()},
                      flux, ensure_ascii=False)
            flux.flush()
            os.fsync(flux.fileno())
        os.replace(temporaire, chemin)
        temporaire = None
        return True
    except (OSError, ValueError, TypeError):
        return False
    finally:
        if temporaire is not None:
            try:
                os.unlink(temporaire)
            except OSError:
                pass


# Nom alternatif conservé pour les appels qui décrivent l'action d'écriture.
ecrire_mesure = publier_ram
