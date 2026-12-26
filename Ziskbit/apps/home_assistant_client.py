# -*- coding: utf-8 -*-
"""Client Home Assistant isolé pour Ziskbit.

Le module ne importe aucun moteur Tuya, MIDI ou interface graphique. Il utilise
uniquement la bibliothèque standard et les réponses HTTP de l’API REST HA.
Le jeton reste dans la configuration locale et n’apparaît jamais dans les
messages d’erreur.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path


class HomeAssistantError(RuntimeError):
    """Erreur sûre à présenter à l’utilisateur."""


class HomeAssistantUnavailable(HomeAssistantError):
    """Home Assistant est injoignable ou son circuit est temporairement ouvert."""


class HomeAssistantAuthError(HomeAssistantError):
    """Le jeton ou les droits Home Assistant sont refusés."""


class HomeAssistantAPIError(HomeAssistantError):
    """La réponse ou la ressource Home Assistant est invalide."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class HomeAssistantClient:
    """Client REST minimal, sans état de session et avec reconnexion contrôlée."""

    def __init__(self, base_url, token, timeout=10, opener=None, delai_reconnexion=30):
        parsed = urllib.parse.urlparse(str(base_url or ""))
        if (parsed.scheme not in ("http", "https") or not parsed.netloc
                or parsed.path not in ("", "/") or parsed.username or parsed.password
                or parsed.query or parsed.fragment):
            raise ValueError("URL Home Assistant invalide.")
        if not isinstance(token, str) or not token.strip():
            raise ValueError("Jeton Home Assistant manquant.")
        self.base_url = str(base_url).rstrip("/")
        self.token = token.strip()
        self.timeout = float(timeout)
        self.delai_reconnexion = float(delai_reconnexion)
        if self.timeout <= 0 or self.delai_reconnexion < 0:
            raise ValueError("Délai Home Assistant invalide.")
        # Connexion directe, sans proxy, adaptée à un serveur HA local.
        self._opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self._echecs_consecutifs = 0
        self._circuit_ouvert_jusqu_a = 0.0

    @property
    def circuit_ouvert(self):
        return time.monotonic() < self._circuit_ouvert_jusqu_a

    def _echec_reseau(self):
        self._echecs_consecutifs += 1
        if self._echecs_consecutifs >= 3:
            self._circuit_ouvert_jusqu_a = time.monotonic() + self.delai_reconnexion

    def _reussite(self):
        self._echecs_consecutifs = 0
        self._circuit_ouvert_jusqu_a = 0.0

    def _erreur_http(self, code):
        if code in (502, 503, 504):
            self._echec_reseau()
            raise HomeAssistantUnavailable(
                "Home Assistant indisponible (HTTP {}).".format(code)
            )
        if code in (401, 403):
            raise HomeAssistantAuthError(
                "Authentification Home Assistant refusée (HTTP {}).".format(code)
            )
        raise HomeAssistantAPIError(
            "Erreur Home Assistant (HTTP {}).".format(code), status=code
        )

    def _request(self, methode, chemin, donnees=None, json_reponse=True):
        if self.circuit_ouvert:
            raise HomeAssistantUnavailable(
                "Home Assistant temporairement indisponible ; reconnexion à réessayer."
            )
        url = self.base_url + "/api/" + chemin.lstrip("/")
        entetes = {
            "Accept": "application/json",
            "Authorization": "Bearer " + self.token,
        }
        corps = None
        if donnees is not None:
            if not isinstance(donnees, dict):
                raise ValueError("Les données de service Home Assistant doivent être un objet.")
            corps = json.dumps(donnees, ensure_ascii=False).encode("utf-8")
            entetes["Content-Type"] = "application/json"
        demande = urllib.request.Request(url, data=corps, headers=entetes, method=methode)
        try:
            with self._opener.open(demande, timeout=self.timeout) as reponse:
                statut = getattr(reponse, "status", None)
                if statut is None:
                    statut = reponse.getcode()
                brut = reponse.read()
        except urllib.error.HTTPError as exc:
            self._erreur_http(exc.code)
        except (urllib.error.URLError, TimeoutError, OSError):
            self._echec_reseau()
            raise HomeAssistantUnavailable("Home Assistant injoignable.") from None
        if not 200 <= int(statut) < 300:
            self._erreur_http(int(statut))
        self._reussite()
        if not json_reponse or not brut:
            return None
        if isinstance(brut, str):
            brut = brut.encode("utf-8")
        try:
            return json.loads(brut.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError):
            raise HomeAssistantAPIError("Réponse Home Assistant invalide.") from None

    def disponible(self):
        """Teste l’API sans modifier Home Assistant."""
        self._request("GET", "", json_reponse=False)
        return True

    def reconnect(self):
        """Réinitialise le circuit puis refait un test de disponibilité."""
        self._echecs_consecutifs = 0
        self._circuit_ouvert_jusqu_a = 0.0
        return self.disponible()

    def etats(self):
        """Retourne la liste des états/entities exposés par `/api/states`."""
        resultat = self._request("GET", "states")
        if not isinstance(resultat, list) or not all(isinstance(e, dict) for e in resultat):
            raise HomeAssistantAPIError("Liste d’états Home Assistant invalide.")
        return resultat

    def services(self):
        """Retourne les services exposés par `/api/services`."""
        resultat = self._request("GET", "services")
        if not isinstance(resultat, list) or not all(isinstance(s, dict) for s in resultat):
            raise HomeAssistantAPIError("Liste de services Home Assistant invalide.")
        return resultat

    def capacites(self, entity_id):
        """Expose les capacités génériques sans deviner les capabilities d’un domaine."""
        etat = self.etat(entity_id)
        attributs = etat.get("attributes")
        if not isinstance(attributs, dict):
            raise HomeAssistantAPIError("Attributs Home Assistant invalides.")
        return {
            "entity_id": etat.get("entity_id", entity_id),
            "supported_features": attributs.get("supported_features", 0),
            "attributs": sorted(str(cle) for cle in attributs),
        }

    def etat(self, entity_id):
        """Lit un état sans exposer les attributs techniques dans les erreurs."""
        entity_id = _identifiant(entity_id, "entité")
        resultat = self._request("GET", "states/" + urllib.parse.quote(entity_id, safe=""))
        if not isinstance(resultat, dict):
            raise HomeAssistantAPIError("État Home Assistant invalide.")
        return resultat

    def historique(self, entity_id, heures=24):
        """Lit l’historique d’une entité, sans recopier ses attributs dans les erreurs."""
        entity_id = _identifiant(entity_id, "entité")
        try:
            periode = float(heures)
        except (TypeError, ValueError, OverflowError):
            raise ValueError("Période d’historique Home Assistant invalide.") from None
        if not 0 < periode <= 720:
            raise ValueError("Période d’historique Home Assistant invalide.")
        fin = datetime.now(timezone.utc)
        debut = fin - timedelta(hours=periode)
        parametres = urllib.parse.urlencode({
            "filter_entity_id": entity_id,
            "end_time": fin.isoformat(),
            "minimal_response": "true",
            "significant_changes_only": "true",
        })
        chemin = "history/period/" + urllib.parse.quote(debut.isoformat(), safe="")
        resultat = self._request("GET", chemin + "?" + parametres)
        if (not isinstance(resultat, list)
                or not all(isinstance(groupe, list) for groupe in resultat)):
            raise HomeAssistantAPIError("Historique Home Assistant invalide.")
        return resultat

    @staticmethod
    def _par_domaine(etats, domaine):
        return [
            etat for etat in etats
            if str(etat.get("entity_id", "")).split(".", 1)[0] == domaine
        ]

    def scenes(self):
        return self._par_domaine(self.etats(), "scene")

    def lumieres(self):
        return self._par_domaine(self.etats(), "light")

    def commander_lumiere(self, entity_id, service, donnees=None):
        """Envoie une commande light.* validée, sans toucher aux autres modules."""
        entity_id = _identifiant(entity_id, "lumière")
        if not entity_id.startswith("light."):
            raise ValueError("Seules les entités light.* peuvent être commandées.")
        if service not in ("turn_on", "turn_off", "toggle"):
            raise ValueError("Service de lumière non autorisé.")
        if donnees is not None and not isinstance(donnees, dict):
            raise ValueError("Les données de lumière doivent être un objet JSON.")
        payload = dict(donnees or {})
        payload["entity_id"] = entity_id
        return self.appeler_service("light", service, payload)

    def scripts(self):
        return self._par_domaine(self.etats(), "script")

    def appeler_service(self, domaine, service, donnees=None):
        """Appelle un service HA avec des noms de domaine/service validés."""
        if not re.fullmatch(r"[A-Za-z0-9_]+", str(domaine or "")):
            raise ValueError("Domaine de service Home Assistant invalide.")
        if not re.fullmatch(r"[A-Za-z0-9_]+", str(service or "")):
            raise ValueError("Service Home Assistant invalide.")
        if donnees is None:
            donnees = {}
        if not isinstance(donnees, dict):
            raise ValueError("Les données de service Home Assistant doivent être un objet.")
        chemin = "services/{}/{}".format(domaine, service)
        return self._request("POST", chemin, donnees)

    def declencher_scene(self, scene_id):
        scene_id = _identifiant(scene_id, "scène")
        return self.appeler_service("scene", "turn_on", {"entity_id": scene_id})

    def executer_script(self, script_id, variables=None):
        script_id = _identifiant(script_id, "script")
        if variables is not None and not isinstance(variables, dict):
            raise ValueError("Les variables du script Home Assistant doivent être un objet.")
        donnees = {"entity_id": script_id}
        if variables is not None:
            donnees["variables"] = variables
        return self.appeler_service("script", "turn_on", donnees)


def _identifiant(valeur, label):
    texte = str(valeur or "").strip()
    if not texte or "/" in texte or "\\" in texte:
        raise ValueError("Identifiant Home Assistant {} invalide.".format(label))
    return texte


def chemin_config_par_defaut():
    local = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
    return local / "Ziskbit" / "home-assistant.json"


def _config_pour_ecriture(chemin):
    """Lit une configuration sans jamais exposer son contenu dans une erreur."""
    try:
        brut = chemin.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return {}, False
    except (UnicodeError, json.JSONDecodeError):
        # Une configuration cassée peut être réparée depuis le formulaire ; la
        # copie brute sera conservée avant toute écriture.
        return {}, True
    except OSError:
        raise ValueError("Configuration Home Assistant inaccessible.") from None
    try:
        config = json.loads(brut)
    except json.JSONDecodeError:
        return {}, True
    if not isinstance(config, dict):
        return {}, True
    return config, False


def config_formulaire(chemin=None):
    """Retourne uniquement les champs publics nécessaires au formulaire."""
    chemin = Path(chemin) if chemin is not None else chemin_config_par_defaut()
    config, _reparee = _config_pour_ecriture(chemin)
    return {
        "url": str(config.get("url") or ""),
        "timeout": str(config.get("timeout", 10)),
    }


def _sauvegarder_config(chemin):
    horodatage = time.strftime("%Y%m%d-%H%M%S")
    base = chemin.with_name(chemin.name + ".bak-" + horodatage)
    destination = base
    compteur = 1
    while destination.exists():
        destination = chemin.with_name(base.name + "-" + str(compteur))
        compteur += 1
    try:
        shutil.copy2(chemin, destination)
    except OSError:
        raise ValueError("Sauvegarde Home Assistant impossible.") from None
    return destination


def enregistrer_config(url, token=None, timeout=10, chemin=None):
    """Enregistre la connexion après sauvegarde, sans effacer les réglages MIDI.

    Un jeton vide conserve celui déjà présent. Une configuration JSON cassée
    peut être réparée, mais son contenu est d'abord copié dans un fichier .bak.
    """
    chemin = Path(chemin) if chemin is not None else chemin_config_par_defaut()
    config, _reparee = _config_pour_ecriture(chemin)
    jeton = str(token or "").strip()
    if not jeton:
        jeton = str(config.get("token") or "").strip()
    try:
        client = HomeAssistantClient(str(url or "").strip(), jeton, timeout)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("Configuration Home Assistant invalide.") from None
    if chemin.exists():
        _sauvegarder_config(chemin)
    config.update({
        "url": client.base_url,
        "token": client.token,
        "timeout": client.timeout,
    })
    temporaire = chemin.with_name(chemin.name + ".tmp")
    try:
        chemin.parent.mkdir(parents=True, exist_ok=True)
        temporaire.write_text(
            json.dumps(config, ensure_ascii=False, indent=2) + "\r\n",
            encoding="utf-8",
        )
        os.replace(temporaire, chemin)
    except OSError:
        try:
            temporaire.unlink()
        except OSError:
            pass
        raise ValueError("Écriture de la configuration Home Assistant impossible.") from None
    return chemin


def client_depuis_config(chemin=None):
    """Construit un client depuis `%LOCALAPPDATA%\\Ziskbit\\home-assistant.json`."""
    chemin = Path(chemin) if chemin is not None else chemin_config_par_defaut()
    try:
        config = json.loads(chemin.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise ValueError("Configuration Home Assistant illisible.") from None
    if not isinstance(config, dict):
        raise ValueError("Configuration Home Assistant invalide.")
    try:
        return HomeAssistantClient(
            config.get("url"), config.get("token"), config.get("timeout", 10)
        )
    except (TypeError, ValueError):
        raise ValueError("Configuration Home Assistant invalide.") from None


def main(argv=None):
    analyseur = argparse.ArgumentParser(description="Contrôle le client Home Assistant isolé.")
    analyseur.add_argument("--config", type=Path, default=chemin_config_par_defaut())
    analyseur.add_argument("--action", choices=("check", "scenes", "scripts"), default="check")
    args = analyseur.parse_args(argv)
    try:
        client = client_depuis_config(args.config)
        if args.action == "check":
            client.disponible()
            print("Home Assistant disponible.")
        else:
            elements = client.scenes() if args.action == "scenes" else client.scripts()
            for element in elements:
                print(element.get("entity_id", ""))
        return 0
    except HomeAssistantError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (OSError, ValueError):
        print("Configuration Home Assistant invalide.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
