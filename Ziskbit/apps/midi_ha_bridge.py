# -*- coding: utf-8 -*-
"""Pont MIDI/Home Assistant rétrocompatible et fail-safe.

Le deck MIDI historique n'est pas modifié. Les nouvelles actions HA ont leurs
propres types. Pour les anciennes actions ``lampe``, seule une traduction
discrete on/off ou luminosité est possible, et uniquement avec une correspondance
explicite ``midi.lampes`` dans la configuration Home Assistant locale.

Modes :
- ``legacy`` : exécution historique uniquement ; les nouvelles actions HA sont ignorées.
- ``home_assistant`` : traduction HA si possible, sinon repli legacy. Après l'envoi
  d'une commande HA, aucun second envoi legacy n'est fait pour éviter un double commande.
- ``mirror`` : legacy + HA uniquement si le mapping porte explicitement ``mirror: true``.
  Sans cet accord, ou pour un fader/paramètre non traduit, legacy seul est exécuté.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

try:
    from .home_assistant_client import (
        HomeAssistantError,
        HomeAssistantUnavailable,
        chemin_config_par_defaut,
        client_depuis_config,
    )
except ImportError:  # Exécution depuis Ziskbit/apps
    from home_assistant_client import (
        HomeAssistantError,
        HomeAssistantUnavailable,
        chemin_config_par_defaut,
        client_depuis_config,
    )


TYPES_HA = {
    "home_assistant_scene",
    "home_assistant_script",
    "home_assistant_service",
}
MODES = ("legacy", "home_assistant", "mirror")
_CONFIG_VERROU = threading.Lock()
_CONFIG_CACHE = {"chemin": None, "quand": 0.0, "donnees": {}}
_MIRROR_VERROU = threading.Lock()
_MIRROR_EN_COURS = set()


def _texte(valeur, defaut=""):
    return str(valeur).strip() if valeur is not None else defaut


def _chemin(chemin=None):
    return Path(chemin) if chemin is not None else chemin_config_par_defaut()


def _lire_config(chemin=None):
    chemin = _chemin(chemin)
    maintenant = time.monotonic()
    with _CONFIG_VERROU:
        if (_CONFIG_CACHE["chemin"] == str(chemin)
                and maintenant - _CONFIG_CACHE["quand"] < 2.0):
            return dict(_CONFIG_CACHE["donnees"])
        try:
            donnees = json.loads(chemin.read_text(encoding="utf-8-sig"))
            if not isinstance(donnees, dict):
                donnees = {}
        except (OSError, UnicodeError, json.JSONDecodeError):
            donnees = {}
        _CONFIG_CACHE.update(chemin=str(chemin), quand=maintenant, donnees=donnees)
        return dict(donnees)


def mode_courant(chemin=None):
    midi = _lire_config(chemin).get("midi")
    mode = _texte(_dictionnaire(midi).get("mode"), "legacy").lower()
    return mode if mode in MODES else "legacy"


def _dictionnaire(valeur):
    return valeur if isinstance(valeur, dict) else {}


def definir_mode(mode, chemin=None):
    """Écrit uniquement ``midi.mode`` sans effacer l'URL, le jeton ou les correspondances."""
    if mode not in MODES:
        raise ValueError("Mode MIDI Home Assistant invalide.")
    chemin = _chemin(chemin)
    with _CONFIG_VERROU:
        if chemin.exists():
            try:
                config = json.loads(chemin.read_text(encoding="utf-8-sig"))
            except (OSError, UnicodeError, json.JSONDecodeError):
                raise ValueError("Configuration Home Assistant invalide ; correction manuelle requise.") from None
            if not isinstance(config, dict):
                raise ValueError("Configuration Home Assistant invalide ; correction manuelle requise.")
        else:
            config = {}
        midi = dict(_dictionnaire(config.get("midi")))
        midi["mode"] = mode
        config["midi"] = midi
        chemin.parent.mkdir(parents=True, exist_ok=True)
        temporaire = chemin.with_suffix(chemin.suffix + ".tmp")
        temporaire.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(temporaire, chemin)
        _CONFIG_CACHE.update(chemin=str(chemin), quand=time.monotonic(), donnees=config)


def correspondances_lampes(chemin=None):
    """Retourne les correspondances techniques normalisées, sans jeton ni adresse IP."""
    midi = _dictionnaire(_lire_config(chemin).get("midi"))
    resultat = {}
    for nom, cibles in _dictionnaire(midi.get("lampes")).items():
        if isinstance(cibles, str):
            cibles = [cibles]
        if not isinstance(cibles, list):
            continue
        entitites = []
        for cible in cibles:
            texte = _texte(cible)
            if texte.startswith("light.") and texte not in entitites:
                entitites.append(texte)
        if entitites and _texte(nom):
            resultat[_texte(nom).casefold()] = entitites
    return resultat


def _client(config_path=None, client=None):
    if client is not None:
        return client
    try:
        return client_depuis_config(config_path)
    except (OSError, ValueError):
        raise HomeAssistantUnavailable("Configuration Home Assistant indisponible.") from None


def _journal(callback, message, niveau="info"):
    if callback is not None:
        try:
            callback(message, niveau)
        except TypeError:
            callback(message)
        except Exception:
            pass


def _args_json(entry):
    brut = entry.get("args")
    if brut is None or brut == "":
        return {}
    if isinstance(brut, dict):
        return dict(brut)
    if not isinstance(brut, str):
        raise ValueError("Arguments Home Assistant JSON invalides.")
    try:
        donnees = json.loads(brut)
    except json.JSONDecodeError:
        raise ValueError("Arguments Home Assistant JSON invalides.") from None
    if not isinstance(donnees, dict):
        raise ValueError("Arguments Home Assistant JSON invalides.")
    return donnees


def _selection(entry):
    brut = entry.get("lampes")
    if isinstance(brut, str):
        brut = brut.split("|") if brut.strip() else []
    if not isinstance(brut, (list, tuple)):
        return []
    resultat = []
    for valeur in brut:
        texte = _texte(valeur)
        if texte and texte not in resultat:
            resultat.append(texte)
    return resultat


def _parametre(entry):
    cible = _texte(entry.get("cible")).lower()
    for parametre in ("luminosite", "temperature", "couleur", "saturation", "onoff"):
        if parametre in cible:
            return parametre
    return "luminosite"


def _plan_lampe(entry, valeur, continu, config_path=None):
    """Plan HA discret ou ``None`` pour conserver le comportement legacy."""
    if continu:
        return None
    parametre = _parametre(entry)
    if parametre not in ("onoff", "luminosite"):
        return None
    args = _texte(entry.get("args")).lower().replace(",", ".")
    selection = _selection(entry)
    toggle = False
    if parametre == "onoff" and (args in ("toggle", "on", "off") or (valeur is None and not args)):
        toggle = args == "toggle" or (valeur is None and not args)
        niveau = None if toggle else (0 if args == "off" else 100)
    else:
        plafond = 100
        if valeur is None:
            try:
                niveau = int(round(float(args) * plafond))
            except (TypeError, ValueError):
                return None
        else:
            try:
                niveau = int(round(max(0, min(127, int(valeur))) * plafond / 127.0))
            except (TypeError, ValueError):
                return None
        niveau = max(0, min(100, niveau))

    # Une action globale ou partiellement mappée reste entièrement en legacy :
    # ne jamais abandonner silencieusement une lampe non convertie.
    if not selection:
        return None
    correspondances = correspondances_lampes(config_path)
    entitites = []
    for nom in selection:
        cibles = correspondances.get(_texte(nom).casefold(), [])
        if not cibles:
            return None
        for entitite in cibles:
            if entitite not in entitites:
                entitites.append(entitite)
    if not entitites or (toggle and len(entitites) != 1):
        return None
    return {
        "parametre": parametre,
        "niveau": niveau,
        "toggle": toggle,
        "entity_ids": entitites,
    }


def _executer_plan(client, plan):
    entitites = plan["entity_ids"]
    if plan["parametre"] == "onoff":
        if plan["toggle"]:
            return client.appeler_service("light", "toggle", {"entity_id": entitites})
        service = "turn_on" if int(plan["niveau"] or 0) > 0 else "turn_off"
        return client.appeler_service("light", service, {"entity_id": entitites})
    return client.appeler_service("light", "turn_on", {
        "entity_id": entitites,
        "brightness_pct": max(0, min(100, int(plan["niveau"] or 0))),
    })


def _legacy(executer_legacy):
    if executer_legacy is None:
        return False
    executer_legacy()
    return True


def executer_action_ha(entry, valeur=None, continu=False, cle_action="", client=None,
                       config_path=None, journaliser=None):
    """Exécute une nouvelle action HA ; retourne False si elle est désactivée."""
    type_action = _texte(entry.get("type")).lower()
    if type_action not in TYPES_HA:
        return False
    if mode_courant(config_path) == "legacy":
        _journal(journaliser, "MIDI HA : action ignorée en mode legacy.")
        return False
    client = _client(config_path, client)
    args = _args_json(entry)
    cible = _texte(entry.get("cible"))
    if not cible:
        return False
    if type_action == "home_assistant_scene":
        args["entity_id"] = cible
        client.appeler_service("scene", "turn_on", args)
    elif type_action == "home_assistant_script":
        client.executer_script(cible, variables=args)
    else:
        domaine, separateur, service = cible.partition(".")
        if not separateur or not domaine or not service or "." in service:
            raise ValueError("Service Home Assistant invalide ; utilise domaine.service.")
        client.appeler_service(domaine, service, args)
    return True


def executer_lampe_route(entry, valeur=None, continu=False, cle_action="",
                         executer_legacy=None, client=None, config_path=None,
                         journaliser=None):
    """Route une ancienne action ``lampe`` sans modifier son mapping."""
    mode = mode_courant(config_path)
    if mode == "legacy":
        return _legacy(executer_legacy)
    plan = _plan_lampe(entry, valeur, continu, config_path)

    if mode == "home_assistant":
        if plan is None:
            return _legacy(executer_legacy)
        try:
            client = _client(config_path, client)
            client.disponible()
        except HomeAssistantError:
            _journal(journaliser, "MIDI HA indisponible : repli legacy pour l’action historique.", "erreur")
            return _legacy(executer_legacy)
        # Pas de repli après l'envoi : un échec réseau peut être ambigu et provoqueraient un double commande.
        _executer_plan(client, plan)
        return True

    if mode == "mirror":
        if entry.get("mirror") is not True or plan is None:
            return _legacy(executer_legacy)
        cle = cle_action or str(id(entry))
        with _MIRROR_VERROU:
            if cle in _MIRROR_EN_COURS:
                return True
            _MIRROR_EN_COURS.add(cle)
        try:
            if not _legacy(executer_legacy):
                return False
            try:
                client = _client(config_path, client)
                client.disponible()
                _executer_plan(client, plan)
            except Exception:
                # Legacy a déjà été exécuté : ne jamais le rejouer pour une erreur HA ambiguë.
                _journal(journaliser, "MIDI mirror : HA indisponible, legacy conservé sans nouvelle commande.", "erreur")
            return True
        finally:
            with _MIRROR_VERROU:
                _MIRROR_EN_COURS.discard(cle)
    return False
