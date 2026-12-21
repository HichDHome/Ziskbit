#!/usr/bin/env python3
"""Service local Ziskbit pour piloter le moteur c411-autodl 2.7.x.

Le dépôt c411-autodl reste installé séparément. Ce module importe son moteur
et expose uniquement une API HTTP sur 127.0.0.1, protégée par un jeton local.
Aucun identifiant c411/qBittorrent n'est copié dans Ziskbit.
"""
from __future__ import annotations

import html
import json
import logging
import re
import os
import sys
import threading
import time
import traceback
import unicodedata
from http.cookiejar import CookieJar
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import build_opener, HTTPCookieProcessor, Request
import urllib.error
import urllib.parse


import migration_appdata

APPDATA = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
CONFIG_PATH = APPDATA / "Ziskbit" / "c411-service.json"
STATUS_PATH = APPDATA / "Ziskbit" / "c411-status.json"
SERVICE_LOG = Path(os.environ.get("TEMP", str(Path.home()))) / "ziskbit-c411-service.log"

ENGINE = None
CFG_ERRORS: list[str] = []
SERVICE_STATE = "demarrage"
LAST_ERROR = ""
STOP_EVENT = threading.Event()
HTTP_SERVER = None
TOKEN = ""
PORT = 8412
C411_ROOT: Path | None = None
LOG = logging.getLogger("ziskbit.c411")


def write_service_log(message: str) -> None:
    line = time.strftime("%Y-%m-%d %H:%M:%S") + " " + message
    try:
        SERVICE_LOG.parent.mkdir(parents=True, exist_ok=True)
        with SERVICE_LOG.open("a", encoding="utf-8") as stream:
            stream.write(line + "\n")
    except OSError:
        pass


def read_config() -> dict:
    if not CONFIG_PATH.is_file():
        raise RuntimeError(
            "Configuration Ziskbit C411 absente. Utilise le menu "
            "« Configurer C411 » pour sélectionner le dossier c411-autodl."
        )
    data = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
    root = Path(str(data.get("install_dir", ""))).expanduser()
    if not root.is_dir() or not (root / "c411_autodl.py").is_file() or not (root / "autodl").is_dir():
        raise RuntimeError("Dossier c411-autodl invalide : vérifie le chemin dans « Configurer C411 ».")
    token = str(data.get("token", ""))
    if token.startswith("dpapi:"):
        # Chiffré DPAPI par le volet Sécurité (securite.py).
        from securite import dechiffrer_secret
        token = dechiffrer_secret(token)
    if len(token) < 32:
        raise RuntimeError("Jeton local invalide. Relance « Configurer C411 ».")
    port = int(data.get("port", 8412))
    if not 1024 <= port <= 65535:
        raise RuntimeError("Port local invalide dans c411-service.json.")
    return {"root": root.resolve(), "token": token, "port": port}


def snapshot() -> dict:
    if ENGINE is None:
        return {
            "service": SERVICE_STATE,
            "state": SERVICE_STATE,
            "version": "—",
            "paused": False,
            "ratio": None,
            "last_pass_at": None,
            "last_added": 0,
            "total_added": 0,
            "errors": 0,
            "last_error": LAST_ERROR or (" ; ".join(CFG_ERRORS) if CFG_ERRORS else ""),
        }
    try:
        data = ENGINE.snapshot()
    except Exception as exc:
        data = {"state": "erreur", "last_error": str(exc)}
    data["service"] = SERVICE_STATE
    if LAST_ERROR and not data.get("last_error"):
        data["last_error"] = LAST_ERROR
    return data


def write_status() -> None:
    STATUS_PATH.parent.mkdir(parents=True, exist_ok=True)
    data = snapshot()
    data["updated_at"] = time.time()
    temp = STATUS_PATH.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(STATUS_PATH)


GROUPES_FILTRES = ("filtres", "qualite", "upload")
REGLAGES_AUTO = ("REGEX_EXCLUSION", "C411_CATEGORIES")
CLE_SURVEILLANCES = "ZISKBIT_SURVEILLANCES"
MAX_SURVEILLANCES = 15

ARBRE_C411 = {
    "Films & Vidéos": {
        # Numéros réels du tracker (README du moteur + sondes API) :
        # 2030 films, 2060 animés films, 2070 documentaires, 2080 spectacles,
        # 2090 concerts, 5000 séries, 5070 animés séries, 5060 sport, 5080 émissions TV.
        "Film": (2030,),
        "Série TV": (5000,),
        "Animation": (2060,),
        "Animation Série": (5070,),
        "Documentaire": (2070,),
        "Série Documentaire": (2070,),
        "Emission TV": (5080,),
        "Concert": (2090,),
        "Spectacle": (2080,),
        "Sport": (5060,),
        "Vidéo-clips": (2000,),
        "Autre": (2000,),
    },
    "Ebook": {
        "Ebooks": (7020,),
        "BDs": (7030,),
        "Comics": (7030,),
        "Magazines": (7010,),
        "Livres audio": (3030,),
    },
    "Musique": {
        "Musique": (3000,),
        "Podcast Radio": (3000,),
        "Samples": (3050,),
    },
    "Logiciel": {
        "Windows": (4000,),
        "Linux": (4000,),
        "Mac": (4000,),
        "Smartphone": (4000,),
        "Formation": (4000,),
        "Autre": (4000,),
    },
    "Jeu Vidéo": {
        "Windows": (4050,),
        "Linux": (4050,),
        "Mac": (4050,),
        "PlayStation": (1080, 1110, 1150),
        "Xbox": (1040, 1050, 1140),
        "Wii": (1030,),
        "NDS / 3DS": (1010,),
        "Autre": (1000, 4050),
    },
    "Émulation": {
        "Émulateurs": (1000,),
        "Roms": (1000,),
    },
    "GPS": {
        "GPS": (4000,),
        "Android": (4000,),
        "Autre": (4000,),
    },
}

CATEGORIES_LEGACY = {
    "c411-film": (2000,),
    "c411-serie": (5000,),
    "c411-ebook": (7020,),
    "c411-bd": (7030,),
    "c411-presse": (7010,),
    "c411-livre-audio": (3030,),
    "c411-musique": (3000,),
    "c411-jeu": (1000, 4050),
}

# Catégories qBittorrent : chaque catégorie c411 (domaine · sous) est rangée
# dans la catégorie qBittorrent indiquée (noms EXACTS, accents compris).
# Si la catégorie n'existe pas encore dans qBittorrent, elle est créée
# automatiquement avec le dossier \\serveur\p\<NOM> (voir DOSSIER_CATEGORIES).
# Une catégorie c411 absente de cette table n'est pas rangée (le torrent reste
# sans catégorie) : ajouter la ligne ici pour la faire correspondre.
CATEGORIES_QBIT = {
    "Films & Vidéos · Film": "FILMS",
    "Films & Vidéos · Série TV": "SERIES",
    "Films & Vidéos · Série Documentaire": "SERIES",
    "Films & Vidéos · Animation": "ANIMATION",
    "Films & Vidéos · Animation Série": "ANIMÉS",
    "Films & Vidéos · Documentaire": "DOCUMENTAIRES",
    "Films & Vidéos · Emission TV": "TV",
    "Films & Vidéos · Sport": "SPORT",
    "Films & Vidéos · Concert": "SPECTACLE",
    "Films & Vidéos · Spectacle": "SPECTACLE",
    "Films & Vidéos · Vidéo-clips": "MUSIQUE",
    "Jeu Vidéo · Windows": "JEUX",
    "Jeu Vidéo · Linux": "JEUX",
    "Jeu Vidéo · Mac": "JEUX",
    "Jeu Vidéo · PlayStation": "JEUX",
    "Jeu Vidéo · Xbox": "JEUX",
    "Jeu Vidéo · Wii": "JEUX",
    "Jeu Vidéo · NDS / 3DS": "JEUX",
    "Jeu Vidéo · Autre": "JEUX",
    "Ebook · Ebooks": "EBOOKS",
    "Ebook · BDs": "EBOOKS",
    "Ebook · Comics": "EBOOKS",
    "Ebook · Magazines": "EBOOKS",
    "Ebook · Livres audio": "LIVRES AUDIOS",
    "Musique · Musique": "MUSIQUE",
    "Musique · Podcast Radio": "MUSIQUE",
    "Musique · Samples": "SAMPLES",
}

# Anciennes surveillances enregistrées avec les noms c411-*.
CATEGORIES_QBIT_LEGACY = {
    "c411-film": "FILMS",
    "c411-serie": "SERIES",
    "c411-ebook": "EBOOKS",
    "c411-bd": "EBOOKS",
    "c411-presse": "EBOOKS",
    "c411-livre-audio": "LIVRES AUDIOS",
    "c411-musique": "MUSIQUE",
    "c411-jeu": "JEUX",
}

# Les catégories qBittorrent et les dossiers ne portent pas toujours le même
# nom. Conserver les dossiers existants de \\HICHEM\P (en majuscules).
DOSSIERS_CATEGORIES = {
    "EBOOKS": "EBOOK",
    "SERIES": "SÉRIES",
}

# Dossier parent où créer le dossier d'une nouvelle catégorie qBittorrent :
# \\HICHEM\P\<NOM DE LA CATEGORIE>. Le partage doit être accessible.
DOSSIER_CATEGORIES = r"\\HICHEM\P"


def _chemin_categorie(nom: str) -> str:
    """Chemin UNC du dossier, avec les alias des dossiers existants."""
    dossier = DOSSIERS_CATEGORIES.get(str(nom), str(nom).upper())
    return (DOSSIER_CATEGORIES.rstrip("/\\") + "/" + dossier).replace("\\", "/")


SEPARATEUR_CATEGORIE = " · "


def categories_torznab(surveillances: list) -> str:
    """Union des catégories Torznab c411 couvertes par les catégories choisies."""
    numeros = set()
    for s in surveillances:
        categorie = str(s.get("categorie", "")).strip()
        if categorie in CATEGORIES_LEGACY:
            numeros.update(CATEGORIES_LEGACY[categorie])
            continue
        domaine, _, sous = categorie.partition(SEPARATEUR_CATEGORIE)
        if sous in ARBRE_C411.get(domaine, {}):
            numeros.update(ARBRE_C411[domaine][sous])
    return ",".join(str(n) for n in sorted(numeros))


def _exclure_tout_si_vide() -> None:
    """Aucune surveillance = aucun téléchargement.

    Si Ziskbit gère les surveillances (clé présente dans la config) et que la
    liste est vide alors qu'aucune exclusion n'est active, pose une exclusion
    totale (regex « .* ») : le moteur ne télécharge plus rien, quel que soit
    le filtre ou la catégorie. Répare les configurations anciennes ou vidées.
    """
    try:
        from autodl.config import BY_ENV
        from autodl.reglages import ConfigStore
    except ImportError:
        return
    try:
        store = ConfigStore()
        valeurs = store.values()
        if CLE_SURVEILLANCES not in valeurs:
            return  # c411-autodl utilisé seul : Ziskbit ne touche à rien
        if lire_surveillances(store):
            return
        if str(valeurs.get("REGEX_EXCLUSION", "") or "").strip():
            return
        valeurs["REGEX_EXCLUSION"] = ".*"
        store.save({**{k: v for k, v in valeurs.items() if k in BY_ENV},
                    CLE_SURVEILLANCES: valeurs.get(CLE_SURVEILLANCES, "[]")},
                   origine="Ziskbit (aucune surveillance : tout exclure)")
        write_service_log("Aucune surveillance enregistrée : exclusion totale posée, "
                          "aucun téléchargement ne démarrera.")
    except Exception as exc:
        write_service_log("Exclusion totale automatique : " + str(exc))


def demarrer_moteur() -> None:
    """Construit et démarre le moteur d'après les réglages actuels."""
    global ENGINE, CFG_ERRORS, SERVICE_STATE, LAST_ERROR
    from autodl.config import build_cfg
    from autodl.contexte import build_context
    from autodl.engine import Engine
    from autodl.reglages import ConfigStore

    ENGINE = None
    CFG_ERRORS = []
    _exclure_tout_si_vide()
    store = ConfigStore()
    cfg, CFG_ERRORS = build_cfg(store.values())
    if CFG_ERRORS:
        SERVICE_STATE = "configuration_incomplete"
        LAST_ERROR = " ; ".join(CFG_ERRORS)
        write_service_log("Configuration incomplète : " + LAST_ERROR)
        return
    _configurer_categories_qbit(cfg)
    interval = max(int(cfg.get("boucle") or 300), 1)
    ENGINE = Engine(cfg, interval=interval, ctx=build_context(cfg))
    ENGINE.start()
    SERVICE_STATE = "actif"
    write_service_log(f"Moteur c411-autodl démarré depuis {C411_ROOT} (intervalle {interval}s).")


def redemarrer_moteur() -> None:
    """Arrête le moteur puis le relance avec les réglages à jour."""
    global SERVICE_STATE, LAST_ERROR
    try:
        if ENGINE is not None:
            ENGINE.stop(timeout=60)
    except Exception as exc:
        write_service_log("Erreur à l'arrêt du moteur (redémarrage) : " + str(exc))
    SERVICE_STATE = "demarrage"
    try:
        demarrer_moteur()
    except Exception as exc:
        SERVICE_STATE = "erreur"
        LAST_ERROR = str(exc)
        write_service_log("Redémarrage impossible : " + LAST_ERROR)
    try:
        write_status()
    except Exception:
        pass


def reglages_payload() -> dict:
    """Schéma et valeurs brutes des réglages exposés au tableau de bord (sans les secrets)."""
    from autodl.config import GROUPS, SETTINGS
    from autodl.reglages import ConfigStore

    store = ConfigStore()
    values = store.values()
    reglages = []
    for groupe in GROUPES_FILTRES:
        for s in SETTINGS:
            if s.group != groupe or s.secret or s.env in REGLAGES_AUTO:
                continue
            reglages.append({
                "env": s.env,
                "label": s.label,
                "aide": s.help,
                "type": s.kind,
                "groupe": s.group,
                "valeur": values.get(s.env, ""),
                "defaut": "" if s.default is None or s.kind in ("list", "words", "profiles") else str(s.default),
                "choix": list(s.choices),
                "minimum": s.minimum,
            })
    groupes = {g: GROUPS[g][0] for g in GROUPES_FILTRES}
    return {
        "ok": True,
        "source": "donnees/config.json" if store.exists() else ".env",
        "groupes": groupes,
        "reglages": reglages,
    }


def _normaliser(texte: str) -> str:
    decompose = unicodedata.normalize("NFKD", str(texte))
    sans_accents = "".join(c for c in decompose if not unicodedata.combining(c))
    return " ".join(re.sub(r"[._\-]+", " ", sans_accents).casefold().split())


def lire_surveillances(store) -> list:
    brut = store.values().get(CLE_SURVEILLANCES, "")
    if not brut:
        return []
    try:
        data = json.loads(brut)
    except ValueError:
        return []
    if not isinstance(data, list):
        return []
    return [s for s in data if isinstance(s, dict) and str(s.get("nom", "")).strip()]


def _mapping_categorie_qbit(categorie: str) -> str:
    return CATEGORIES_QBIT.get(categorie) or CATEGORIES_QBIT_LEGACY.get(categorie, "")


_CACHE_SURVEILLANCES_CATEGORIES: tuple[float, list] = (0.0, [])


def _surveillances_pour_categories() -> list:
    """Surveillances courtes pour le résolveur, sans lecture fichier à chaque torrent."""
    global _CACHE_SURVEILLANCES_CATEGORIES
    maintenant = time.time()
    date, items = _CACHE_SURVEILLANCES_CATEGORIES
    if maintenant - date < 30:
        return list(items)
    try:
        from autodl.reglages import ConfigStore
        items = lire_surveillances(ConfigStore())
    except Exception:
        items = []
    _CACHE_SURVEILLANCES_CATEGORIES = (maintenant, items)
    return list(items)


def _resoudre_categorie_qbit(cfg: dict, kind: str, torznab_category: str, title: str) -> str:
    """Choisit la catégorie existante demandée, sans inventer de nom c411-*."""
    titre = _normaliser(title)
    for surveillance in _surveillances_pour_categories():
        mot = _normaliser(surveillance.get("nom", ""))
        if len(mot) < 3 or mot not in titre:
            continue
        cible = str(surveillance.get("qbit") or "").strip()
        if cible:
            return cible
        cible = _mapping_categorie_qbit(str(surveillance.get("categorie") or "").strip())
        if cible:
            return cible

    numero = str(torznab_category or "").strip()
    for domaine, sous_categories in ARBRE_C411.items():
        for nom, numeros in sous_categories.items():
            if numero in {str(n) for n in numeros}:
                cible = _mapping_categorie_qbit(f"{domaine}{SEPARATEUR_CATEGORIE}{nom}")
                if cible:
                    return cible

    # Repli pour les anciens états et les types sans catégorie Torznab précise.
    par_type = {
        "film": "FILMS", "serie": "SERIES", "animation": "ANIMATION",
        "animation-serie": "ANIMÉS", "ebook": "EBOOKS", "bd": "EBOOKS",
        "presse": "EBOOKS", "livre": "EBOOKS", "livre-audio": "LIVRES AUDIOS",
        "musique": "MUSIQUE", "jeu": "JEUX", "logiciel": "JEUX",
    }
    if kind in par_type:
        return par_type[kind]
    # Ne jamais régénérer les anciens noms c411-*. Une catégorie personnalisée
    # explicite est conservée ; sinon le type devient un dossier UNC en majuscules.
    configuree = str(cfg.get("qbit_category") or "").strip()
    if configuree and not configuree.lower().startswith("c411-"):
        return configuree
    return str(kind or "").upper()


def _configurer_categories_qbit(cfg: dict) -> None:
    """Applique les choix Ziskbit au moteur sans modifier le fichier de config."""
    cfg["qbit_category_root"] = DOSSIER_CATEGORIES
    cfg["qbit_category_folders"] = dict(DOSSIERS_CATEGORIES)
    # Aucun nouveau tag : les trackers du .torrent et les tags existants sont conservés.
    cfg["qbit_tags"] = ""
    cfg["qbit_allow_tags"] = False
    cfg["qbit_category_resolver"] = lambda kind, categorie, titre: _resoudre_categorie_qbit(
        cfg, kind, categorie, titre)


def lister_categories_qbittorrent() -> list:
    """Catégories qBittorrent actuelles (noms triés) ; [] si non configuré ou injoignable."""
    try:
        from autodl.config import build_cfg
        from autodl.reglages import ConfigStore
    except ImportError:
        return []
    try:
        store = ConfigStore()
        cfg, _ = build_cfg(store.values())
        if not cfg.get("qbit_url") or not cfg.get("qbit_user"):
            return []
        base = str(cfg["qbit_url"]).rstrip("/") + "/api/v2"
        ouvrir = _session_qbittorrent(base, cfg)
        cats = json.loads(ouvrir.open(base + "/torrents/categories", timeout=8).read().decode("utf-8"))
        return sorted(str(n) for n in cats)
    except Exception:
        return []


def surveillances_payload() -> dict:
    from autodl.reglages import ConfigStore

    store = ConfigStore()
    return {"ok": True, "surveillances": lire_surveillances(store), "max": MAX_SURVEILLANCES,
            "arbre": ARBRE_C411, "categories_qbit": CATEGORIES_QBIT,
            "qbit_disponibles": lister_categories_qbittorrent()}


def _motif_exclusion(surveillances: list) -> str:
    """Exclut tout titre qui ne contient aucun des titres surveillés (espaces/points/tirets équivalents)."""
    alternatives = []
    for s in surveillances:
        mots = [re.escape(m) for m in _normaliser(s["nom"]).replace(".", " ").split() if m]
        if mots:
            alternatives.append(r"[\s._\-]*".join(mots))
    if not alternatives:
        return ""
    return "^(?!.*(" + "|".join(alternatives) + "))"


def valider_enregistrer_surveillances(liste) -> list:
    from autodl.config import BY_ENV
    from autodl.reglages import ConfigStore

    if not isinstance(liste, list):
        return ["Corps de requête invalide."]
    if len(liste) > MAX_SURVEILLANCES:
        return [f"{MAX_SURVEILLANCES} surveillances maximum (limite du moteur c411)."]
    nettoiees = []
    vus = set()
    for item in liste:
        if not isinstance(item, dict):
            return ["Surveillance invalide."]
        nom = str(item.get("nom", "")).strip()
        categorie = str(item.get("categorie", "")).strip()
        qbit = str(item.get("qbit", "")).strip()
        if not nom:
            return ["Chaque surveillance doit avoir un titre."]
        if len(qbit) > 100 or "/" in qbit or "\\" in qbit:
            return [f"Catégorie qBittorrent invalide : {qbit!r}"]
        cle = _normaliser(nom)
        if cle in vus:
            return [f"Surveillance en double : {nom}"]
        vus.add(cle)
        nettoiees.append({"nom": nom, "categorie": categorie, "qbit": qbit})
    motif = _motif_exclusion(nettoiees)
    if motif:
        try:
            re.compile(motif, re.IGNORECASE)
        except re.error as exc:
            return [f"Exclusion automatique invalide : {exc}"]
    store = ConfigStore()
    valeurs = store.values()
    valeurs[CLE_SURVEILLANCES] = json.dumps(nettoiees, ensure_ascii=False)
    valeurs["FAVORIS"] = ", ".join(s["nom"] for s in nettoiees)
    valeurs["FAVORIS_RECHERCHE"] = "true"
    # Liste vide = aucun téléchargement : on exclut tout (et non une regex
    # vide, qui laissait passer tous les torrents des catégories suivies).
    valeurs["REGEX_EXCLUSION"] = motif if nettoiees else ".*"
    cats = categories_torznab(nettoiees)
    if cats:
        valeurs["C411_CATEGORIES"] = cats
    store.save({**{k: v for k, v in valeurs.items() if k in BY_ENV},
                CLE_SURVEILLANCES: valeurs[CLE_SURVEILLANCES]},
               origine="Surveillance Ziskbit")
    write_service_log(f"Surveillance enregistrées ({len(nettoiees)}) : catégories c411 = {cats or 'inchangées'} ; rien d'autre ne sera téléchargé.")
    return []


class _SessionQBitPartagee:
    """Session WebUI unique, réutilisée par tous les threads du service.

    qBittorrent limite le nombre de sessions simultanées. Créer un opener et
    refaire un login à chaque lecture du panneau finissait par invalider les
    sessions des autres appels (et provoquer des 403). Le verrou évite aussi
    les reconnects simultanés.
    """

    def __init__(self, base: str, cfg: dict):
        self.base = base.rstrip("/")
        self.cfg = dict(cfg or {})
        self.opener = build_opener(HTTPCookieProcessor(CookieJar()))
        self.verrou = threading.RLock()
        self.connectee = False
        with self.verrou:
            self._connecter()

    def _connecter(self) -> None:
        """Ouvre une session, avec repli pour les anciennes versions WebUI."""
        racine = self.base[:-7] if self.base.endswith("/api/v2") else self.base
        identifiants = urllib.parse.urlencode({
            "username": self.cfg.get("qbit_user") or "",
            "password": self.cfg.get("qbit_pass") or "",
        }).encode()
        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "Referer": racine,
            "Origin": racine,
        }
        try:
            with self.opener.open(
                    Request(self.base + "/auth/login", data=identifiants, headers=headers),
                    timeout=8) as reponse:
                corps = reponse.read()
                if reponse.status in (200, 204) and corps.strip() != b"Fails.":
                    self.connectee = True
                    return
        except urllib.error.HTTPError as exc:
            if exc.code not in (401, 404):
                raise RuntimeError(
                    "Connexion qBittorrent refusée (identifiants ou droits WebUI).") from exc
        with self.opener.open(
                Request(self.base + "/login", data=identifiants, headers=headers),
                timeout=8) as reponse:
            if reponse.read().strip() != b"Ok.":
                raise RuntimeError("Connexion qBittorrent refusée.")
        self.connectee = True

    def open(self, requete, timeout=8):
        """Ouvre une requête en réutilisant la session, avec un seul reconnect."""
        with self.verrou:
            if not self.connectee:
                self._connecter()
            try:
                return self.opener.open(requete, timeout=timeout)
            except urllib.error.HTTPError as exc:
                if exc.code not in (401, 403):
                    raise
                exc.close()
                self.connectee = False
                self._connecter()
                return self.opener.open(requete, timeout=timeout)


_SESSION_QBIT = None
_SESSION_QBIT_CLE = None
_SESSION_QBIT_VERROU = threading.Lock()


def _session_qbittorrent(base: str, cfg: dict):
    """Retourne la session WebUI partagée, sans secret dans la clé de cache."""
    global _SESSION_QBIT, _SESSION_QBIT_CLE
    cle = (base, str(cfg.get("qbit_user") or ""))
    with _SESSION_QBIT_VERROU:
        if _SESSION_QBIT is None or cle != _SESSION_QBIT_CLE:
            _SESSION_QBIT = _SessionQBitPartagee(base, cfg)
            _SESSION_QBIT_CLE = cle
        else:
            # Prend en compte un mot de passe modifié sans recréer de session
            # à chaque lecture ; le secret reste uniquement en mémoire.
            with _SESSION_QBIT.verrou:
                _SESSION_QBIT.cfg = dict(cfg or {})
        return _SESSION_QBIT


def _hashes_ajouts_nouveaux() -> set[str]:
    """Infohash des ajouts du nouveau format, sans réinclure l'historique ancien.

    Les entrées créées avant l'ajout de la catégorie Torznab n'ont pas cette
    clé : elles restent exclues du repli par infohash, même si elles sont dans
    l'historique du moteur.
    """
    if ENGINE is None:
        return set()
    try:
        entrees = ENGINE.ctx.get("state", {}).seen
        return {str(h).lower() for h, entree in entrees.items()
                if isinstance(entree, dict) and "category" in entree}
    except Exception:
        return set()


def _nom_categorie_existant(nom: str, categories: dict) -> str:
    """Retrouve une catégorie existante malgré une différence d'accents/casse."""
    if nom in categories:
        return nom
    normalise = _normaliser(nom)
    for candidat in categories:
        if _normaliser(candidat) == normalise:
            return candidat
    return nom


def sync_categories_qbittorrent() -> None:
    """Range les torrents du tag géré dans la catégorie qBittorrent réelle :
    le choix fait dans le volet (champ qbit) prime, sinon le mapping
    automatique CATEGORIES_QBIT. Reprend aussi les torrents encore rangés
    dans une vieille catégorie c411-*. Une catégorie absente est créée avec
    son dossier ; les catégories c411 sans cible ne sont pas rangées."""
    try:
        from autodl.config import build_cfg
        from autodl.reglages import ConfigStore
    except ImportError:
        return
    try:
        store = ConfigStore()
        cfg, _ = build_cfg(store.values())
        # Cible par surveillance : le choix manuel (qbit) prime, sinon le
        # mapping automatique CATEGORIES_QBIT, sinon pas de rangement.
        gerees = []
        for s in lire_surveillances(store):
            mot = _normaliser(s["nom"])
            if len(mot) < 3:
                continue
            cible = str(s.get("qbit", "")).strip() or _mapping_categorie_qbit(str(s["categorie"]).strip())
            if cible:
                gerees.append((cible, mot))
        if not gerees or not cfg.get("qbit_url") or not cfg.get("qbit_user"):
            return
        base = str(cfg["qbit_url"]).rstrip("/") + "/api/v2"
        ouvrir = _session_qbittorrent(base, cfg)
        torrents = json.loads(ouvrir.open(base + "/torrents/info", timeout=8).read().decode("utf-8"))
        existantes = json.loads(ouvrir.open(base + "/torrents/categories", timeout=8).read().decode("utf-8"))
        tag_gere = _normaliser(str(cfg.get("own_tag") or "autodl"))
        # Les nouveaux torrents n'ont plus de tag : l'historique du moteur les
        # identifie par infohash. Les anciens torrents tagués restent inclus.
        managed_hashes = _hashes_ajouts_nouveaux()
        gerees = [(_nom_categorie_existant(cible, existantes), mot) for cible, mot in gerees]
        changees = 0
        for torrent in torrents:
            tags = {_normaliser(t) for t in str(torrent.get("tags", "")).split(",") if t.strip()}
            hash_t = str(torrent.get("hash") or "").lower()
            if tag_gere not in tags and hash_t not in managed_hashes:
                continue
            nom = _normaliser(str(torrent.get("name", "")))
            categorie = str(torrent.get("category") or "")
            # Une vieille catégorie c411-* doit être re-rangée elle aussi.
            if hash_t not in managed_hashes and categorie and not categorie.lower().startswith("c411") \
                    and categorie not in {cible for cible, _ in gerees}:
                continue
            for cible, mot in gerees:
                if mot in nom and categorie != cible:
                    if cible not in existantes:
                        _creer_categorie_qbittorrent(ouvrir, base, cible)
                        existantes[cible] = {"name": cible, "save_path": _chemin_categorie(cible)}
                    elif not existantes[cible].get("save_path"):
                        _creer_categorie_qbittorrent(ouvrir, base, cible, existantes[cible])
                        existantes[cible]["save_path"] = _chemin_categorie(cible)
                    corps = urllib.parse.urlencode({"hashes": torrent.get("hash", ""), "category": cible}).encode()
                    ouvrir.open(Request(base + "/torrents/setCategory", data=corps), timeout=8)
                    write_service_log(f"Catégorie qBittorrent : « {torrent.get('name', '')} » -> {cible}")
                    changees += 1
                    break
        if changees:
            write_service_log(f"{changees} torrent(s) rangé(s) dans leur catégorie.")
    except Exception as exc:
        write_service_log("Sync catégories qBittorrent : " + str(exc))


def _creer_categorie_qbittorrent(ouvrir, base: str, nom: str, existante: dict | None = None) -> None:
    """Réutilise une catégorie ou crée son dossier UNC en majuscules.

    Un chemin personnalisé existant est conservé. Un chemin vide est corrigé
    avec l'alias de dossier éventuel (par exemple EBOOKS -> EBOOK).
    """
    if existante is not None and existante.get("save_path"):
        return
    savepath = _chemin_categorie(nom)
    dossier = Path(savepath.replace("/", "\\"))
    try:
        dossier.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        write_service_log(f"Dossier de catégorie non créé ({dossier}) : {exc}")
    endpoint = "editCategory" if existante is not None else "createCategory"
    corps = urllib.parse.urlencode({"category": nom, "savePath": savepath}).encode()
    try:
        ouvrir.open(Request(base + "/torrents/" + endpoint, data=corps), timeout=8)
        action = "chemin corrigé" if existante is not None else "catégorie créée"
        write_service_log(f"Catégorie qBittorrent {action} : {nom} -> {savepath}")
    except urllib.error.HTTPError as exc:
        if endpoint == "createCategory" and exc.code == 409:
            return
        raise


def boucle_sync_qbittorrent() -> None:
    time.sleep(20)
    while not STOP_EVENT.is_set():
        sync_categories_qbittorrent()
        if STOP_EVENT.wait(300):
            break


INTERVALLE_NOTIFICATIONS = 60
TAILLE_MAX_NOTIFICATION = 3

VUS_NOTIFICATIONS: set[tuple[str, int]] = set()


def _bulle_nouveaux_torrents(nouveaux: list[dict]) -> None:
    """Une bulle pour un seul téléchargement, une seule bulle pour un lot."""
    try:
        import notifications
    except Exception:
        return
    if len(nouveaux) == 1:
        t = nouveaux[0]
        taille = _fmt_taille(int(t.get("taille") or 0))
        notifications.notifier(
            "Ziskbit · C411 — Nouveau téléchargement",
            f"{t.get('nom', '')}\n{taille}" if taille else str(t.get("nom", "")),
            service="c411",
        )
        return
    noms = [str(t.get("nom", "")) for t in nouveaux]
    affiches = noms[:TAILLE_MAX_NOTIFICATION]
    reste = len(noms) - len(affiches)
    message = "\n".join("• " + n for n in affiches)
    if reste > 0:
        message += f"\n… et {reste} autre(s)"
    notifications.notifier(
        "Ziskbit · C411 — Nouveaux téléchargements",
        f"{len(nouveaux)} nouveaux téléchargements\n{message}",
        service="c411",
    )


def _fmt_taille(n) -> str:
    n = float(n or 0)
    if n <= 0:
        return ""
    for unite in ("o", "Ko", "Mo", "Go", "To"):
        if n < 1024 or unite == "To":
            return f"{n:.0f} {unite}" if unite == "o" else f"{n:.1f} {unite}"
        n /= 1024


def verifier_nouveaux_telechargements() -> list[dict]:
    """Compare les torrents qBittorrent aux précédents ; renvoie les nouveaux."""
    resultat = torrents_payload()
    if not resultat.get("ok"):
        return []
    actuels = set()
    nouveaux = []
    for t in resultat.get("torrents", []):
        cle = (str(t.get("nom", "")), int(t.get("ajoute") or 0))
        if cle in VUS_NOTIFICATIONS:
            actuels.add(cle)
            continue
        actuels.add(cle)
        nouveaux.append(t)
    VUS_NOTIFICATIONS.clear()
    VUS_NOTIFICATIONS.update(actuels)
    return nouveaux


def _titre_pastille_c411(nom: str, evenement: str, taille=0) -> str:
    """Titre court avec les informations utiles du torrent."""
    nom = str(nom or "").strip() or "Torrent inconnu"
    taille_texte = _fmt_taille(int(taille or 0)) or "taille inconnue"
    action = "lancé" if evenement == "debut" else "terminé"
    return f"{nom} · {taille_texte} — {action}"


def _pastille_c411(nom: str, evenement: str, taille=0) -> None:
    """Émet une pastille de surcouche pour un événement C411.

    evenement : "debut" (téléchargement lancé) ou "fin" (terminé).
    Ne jamais interférer avec le service : toutes les erreurs sont ignorées.
    """
    try:
        import surcouche
        titre = _titre_pastille_c411(nom, evenement, taille)
        cle = "c411/telechargement/debut" if evenement == "debut" else "c411/telechargement/fin"
        surcouche.SURCOUCHE.afficher("⬇️", None, titre, cle_action=cle)
    except Exception:
        pass


# État des progressions des torrents pour détecter les transitions.
# hash -> progression (0.0 .. 1.0)
_ETAT_PROGRESSIONS: dict[str, float] = {}


def boucle_notifications_qbittorrent() -> None:
    """Bulle Windows + pastille à chaque nouveau téléchargement qBittorrent,
    et pastille quand un téléchargement se termine.

    Premier passage silencieux : les torrents déjà présents au démarrage
    du service ne déclenchent pas de notification (pas de doublon après
    un redémarrage).
    """
    time.sleep(30)
    verifier_nouveaux_telechargements()  # premier tour : mémorise sans prévenir
    # Initialise l'état des progressions sans émettre de pastille
    resultat = torrents_payload()
    if resultat.get("ok"):
        for t in resultat.get("torrents", []):
            _ETAT_PROGRESSIONS[t.get("hash", "")] = float(t.get("progression") or 0)
    write_service_log("Notifications « nouveau téléchargement » actives (qBittorrent).")
    while not STOP_EVENT.is_set():
        if STOP_EVENT.wait(INTERVALLE_NOTIFICATIONS):
            break
        try:
            nouveaux = verifier_nouveaux_telechargements()
            if nouveaux:
                _bulle_nouveaux_torrents(nouveaux)
                write_service_log(
                    "Nouveau(x) téléchargement(s) qBittorrent : "
                    + "; ".join(str(t.get("nom", "")) for t in nouveaux)
                )
                for t in nouveaux:
                    _pastille_c411(str(t.get("nom", "")), "debut", t.get("taille"))

            # Détecte les téléchargements terminés (progression → 1.0)
            resultat = torrents_payload()
            if resultat.get("ok"):
                for t in resultat.get("torrents", []):
                    h = t.get("hash", "")
                    prog = float(t.get("progression") or 0)
                    avant = _ETAT_PROGRESSIONS.get(h)
                    if avant is not None and avant < 1.0 and prog >= 1.0:
                        _pastille_c411(str(t.get("nom", "")), "fin", t.get("taille"))
                        write_service_log(
                            "Téléchargement terminé : %s" % t.get("nom", ""))
                    _ETAT_PROGRESSIONS[h] = prog
                # Nettoie les torrents supprimés
                hashes_actuels = {t.get("hash", "") for t in resultat.get("torrents", [])}
                for h in list(_ETAT_PROGRESSIONS):
                    if h not in hashes_actuels:
                        del _ETAT_PROGRESSIONS[h]
        except Exception as exc:
            write_service_log("Notifications qBittorrent : " + str(exc))


def _fmt_vitesse(n) -> str:
    n = float(n or 0)
    if n < 1024:
        return "—"
    n /= 1024
    for unite in ("Ko/s", "Mo/s", "Go/s"):
        if n < 1024 or unite == "Go/s":
            return f"{n:.1f} {unite}"
        n /= 1024

def torrents_payload() -> dict:
    """Liste détaillée des torrents qBittorrent, la plus récente d'abord."""
    try:
        from autodl.config import build_cfg
        from autodl.reglages import ConfigStore
    except ImportError as exc:
        return {"ok": False, "error": f"Moteur c411-autodl indisponible : {exc}"}
    try:
        store = ConfigStore()
        cfg, _ = build_cfg(store.values())
        if not cfg.get("qbit_url") or not cfg.get("qbit_user"):
            return {"ok": False, "error": "qBittorrent n'est pas configuré dans les réglages."}
        base = str(cfg["qbit_url"]).rstrip("/") + "/api/v2"
        ouvrir = _session_qbittorrent(base, cfg)
        torrents = json.loads(ouvrir.open(base + "/torrents/info", timeout=8).read().decode("utf-8"))
        tag_gere = _normaliser(str(cfg.get("own_tag") or "autodl"))
        managed_hashes = _hashes_ajouts_nouveaux()
        tri = sorted(torrents, key=lambda t: t.get("added_on") or 0, reverse=True)
        return {"ok": True, "tag_gere": tag_gere, "torrents": [{
            "hash": t.get("hash", ""),
            "nom": t.get("name", ""),
            "categorie": t.get("category") or "",
            "tags": t.get("tags", ""),
            "taille": t.get("size", 0),
            "progression": t.get("progress", 0),
            "etat": t.get("state", ""),
            "vitesse_dl": t.get("dlspeed", 0),
            "vitesse_up": t.get("upspeed", 0),
            "ratio": t.get("ratio", 0),
            "ajoute": t.get("added_on", 0),
            "surveille": (tag_gere in {_normaliser(x) for x in str(t.get("tags", "")).split(",") if x.strip()}
                          or str(t.get("hash") or "").lower() in managed_hashes),
        } for t in tri]}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


CATEGORIES_NUMEROS = {str(n) for sous in ARBRE_C411.values()
                      for numeros in sous.values() for n in numeros}


def infos_release(nom: str) -> dict:
    """Résolution et format/source lus dans un nom de release."""
    t = str(nom or "")
    resol = ""
    m = re.search(r"(?i)\b(2160p|1080p|720p|480p|4k|8k|uhd)\b", t)
    if m:
        resol = m.group(1)
    fmt = ""
    m = re.search(r"(?i)\b(blu ?ray|remux|web-?dl|webrip|bdrip|dvdrip|hdlight|hdrip|pdtv|web)\b", t)
    if m:
        fmt = m.group(1).replace(" ", "")
    return {"resolution": resol, "format": fmt}


def extension_principale(fichiers) -> str:
    """Extension du fichier le plus lourd (la vidéo principale d'un torrent)."""
    plus_lourd = None
    for f in fichiers or []:
        if not isinstance(f, dict):
            continue
        chemin = f.get("path") or []
        nom = chemin[-1] if isinstance(chemin, list) and chemin else str(chemin)
        if "." not in nom:
            continue
        if plus_lourd is None or int(f.get("length") or 0) > int(plus_lourd.get("length") or 0):
            plus_lourd = f
    if plus_lourd is None:
        return ""
    nom = plus_lourd["path"][-1] if isinstance(plus_lourd.get("path"), list) else str(plus_lourd.get("path"))
    return nom.rsplit(".", 1)[1].lower()


_RE_HORS_VF = re.compile(r"(?i)(vostfr|vost|\bvo\b)")


def _release_vf(titre: str) -> bool:
    """Uniquement les versions françaises : on écarte VOSTFR, VOST et VO."""
    return not _RE_HORS_VF.search(str(titre or ""))


def _score_resultat(r: dict) -> int:
    """Classement des résultats : seeders + bonus de format demandé
    (mp3, 4K Light / 1080p, jeux Fitgirl et [portable])."""
    titre = str(r.get("titre") or "").lower()
    score = int(r.get("seeders") or 0)
    if ".mp3" in titre or " mp3" in titre:
        score += 30
    if "4klight" in titre or "4k light" in titre:
        score += 40
    elif "1080p" in titre:
        score += 25
    if "fitgirl" in titre:
        score += 50
    if "[portable]" in titre or " portable" in titre or ".portable" in titre:
        score += 50
    return score


def recherche_payload(query: str, toutes_categories: bool = False, cats: str = "") -> dict:
    """Recherche directe sur C411 via le moteur c411-autodl : catégories
    surveillées par défaut, toutes si toutes_categories, ou la catégorie
    choisie (cats = numéros « 2000,5000 ») sinon."""
    if ENGINE is None:
        return {"ok": False, "message": "Le moteur n'est pas démarré : vérifie la configuration C411.",
                "resultats": []}
    try:
        from autodl.ajout import search
    except ImportError as exc:
        return {"ok": False, "message": f"Moteur c411-autodl indisponible : {exc}", "resultats": []}
    try:
        cfg = dict(ENGINE.cfg)
        toutes = toutes_categories and not cats
        if cats:
            cfg["cats"] = cats  # copie de la config : la config du moteur n'est pas touchée
        # Limite haute : le moteur demande 50 par défaut, on veut plus de
        # résultats. Et uniquement des versions françaises (pas de VOSTFR/VO).
        requete = str(query)[:100]
        resultats = ENGINE.exclusive(search, cfg, ENGINE.ctx, requete, toutes, limit=200)
        if toutes:
            # « Tout » : les albums audio monopolisent les 100 premiers
            # résultats alphabétiques. On complète avec une recherche ciblée
            # films/séries/jeux pour que le film Disney, par exemple, remonte.
            cfg_video = dict(cfg)
            cfg_video["cats"] = "2000,5000,4050"
            video = ENGINE.exclusive(search, cfg_video, ENGINE.ctx, requete, False, limit=200)
            vus = {r.get("id") for r in resultats}
            resultats.extend(r for r in video if r.get("id") not in vus)
        resultats = [r for r in resultats if _release_vf(r.get("titre", ""))]
        # Élimination des doublons (même infohash ou même titre).
        vus_ids, vus_titres, uniques = set(), set(), []
        for r in resultats:
            rid = r.get("id")
            titre = str(r.get("titre") or "").strip().lower()
            if rid in vus_ids or titre in vus_titres:
                continue
            vus_ids.add(rid)
            vus_titres.add(titre)
            uniques.append(r)
        resultats = uniques
        # Classement : seeders + bonus de format (mp3, 4K Light/1080p,
        # Fitgirl, [portable]).
        resultats.sort(key=_score_resultat, reverse=True)
        for r in resultats:
            r.update(infos_release(r.get("titre", "")))  # résolution / format pour l'affichage
        _prechauffer_affiches([str(r.get("id") or "") for r in resultats[:48]])
        return {"ok": True, "resultats": resultats}
    except Exception as exc:
        return {"ok": False, "message": f"Recherche impossible : {exc}", "resultats": []}


# (groupe, catégories Torznab, fenêtre en heures, quota) : identifiants réels
# du tracker (films 2030, animation 2060 + séries animées 5070, séries 5000,
# jeux PC 4050). Les jeux PC ont des critères assouplis (30 jours, 25 titres).
GROUPES_TENDANCES = (
    # Quotas augmentés de 30 : mêmes 4 requêtes vers l'API, juste plus de
    # torrents par réponse. Le préchargement des affiches est borné pour ne
    # pas saturer l'API (voir _tendances_reponse).
    ("Films", "2030", 48, 46),
    ("Série TV", "5000", 48, 46),
    ("Animation", "2060,5070", 48, 46),
    ("Jeux PC", "4050", 24 * 30, 55),
)
FENETRE_TENDANCES_H = 48


def _fetch_tendances(masques=frozenset()) -> list:
    """Interroge les 4 flux Torznab séquentiellement (pour ne pas augmenter
    la fréquence des requêtes vers le tracker) et renvoie la liste complète.
    Films/séries/animation : 48 h ; jeux PC : 30 jours. La pubDate est lue
    dans le flux Torznab. Les infohashes masqués sont exclus AVANT les
    quotas, pour qu'un nouveau titre prenne leur place."""
    if ENGINE is None:
        raise RuntimeError("Le moteur n'est pas démarré : vérifie la configuration C411.")
    try:
        import email.utils
        import xml.etree.ElementTree as ET
        c411 = ENGINE.ctx["c411"]
        maintenant = time.time()

        def flux(cat: str, groupe: str, heures: int, quota: int) -> list:
            params = {"t": "search", "cat": cat, "offset": 0, "limit": 200,
                      "apikey": c411.key}
            url = f"{c411.base}/api?{urllib.parse.urlencode(params)}"
            racine = ET.fromstring(c411._get(url))
            depuis = maintenant - heures * 3600
            out = []
            for it in racine.iter("item"):
                attrs = {a.get("name"): a.get("value") for a in it.findall("{*}attr")}
                try:
                    ajoute = email.utils.parsedate_to_datetime(it.findtext("pubDate") or "").timestamp()
                except (TypeError, ValueError):
                    continue  # sans date, on ne peut pas garantir la fenêtre
                if ajoute < depuis:
                    continue
                enclosure = it.find("enclosure")
                taille = attrs.get("size")
                if not taille:
                    taille = enclosure.get("length") if enclosure is not None else "0"
                titre = it.findtext("title") or "?"
                if not _release_vf(titre):
                    continue  # uniquement les versions françaises
                infohash = str(attrs.get("infohash") or "").lower()
                if infohash in masques:
                    continue  # masqué : on le remplace dans le quota
                lien = (enclosure.get("url") if enclosure is not None else None) or it.findtext("link") or ""
                out.append({
                    "id": infohash,
                    "titre": titre,
                    "taille": int(taille) if str(taille).isdigit() else 0,
                    "seeders": int(attrs.get("seeders") or 0),
                    "leechers": int(attrs.get("leechers") or 0),
                    "categorie": attrs.get("category") or "",
                    "groupe": groupe,
                    "ajoute": ajoute,
                    "lien": lien,
                    "page": it.findtext("comments") or it.findtext("link") or "",
                })
            out.sort(key=lambda t: t["seeders"], reverse=True)
            return out[:quota]

        tendance = []
        for groupe, cat, heures, quota in GROUPES_TENDANCES:
            tendance.extend(flux(cat, groupe, heures, quota))
        # Déduplication par infohash : un même torrent peut apparaître dans
        # plusieurs flux ; on garde la release la mieux seedée.
        uniques = {}
        for i, t in enumerate(tendance):
            cle = t["id"] or f"local-{i}"
            if cle not in uniques or int(t.get("seeders") or 0) > int(uniques[cle].get("seeders") or 0):
                uniques[cle] = t
        tendance = sorted(uniques.values(), key=lambda t: int(t.get("seeders") or 0), reverse=True)
        return tendance
    except Exception as exc:
        raise RuntimeError(f"Tendances indisponibles : {exc}") from exc


# Cache des tendencies : réponse instantanée (mémoire 60 s, disque 24 h) avec
# rafraîchissement en arrière-plan. La fréquence des flux vers le tracker
# reste identique à avant (un passage par minute maximum).
TENDANCES_TTL_MEM = 60
TENDANCES_TTL_DISQUE = 24 * 3600
TENDANCES_FICHIER = APPDATA / "Ziskbit" / "c411-cache" / "tendances.json"
_TENDANCES_MEM: tuple[float, list] | None = None
_TENDANCES_MEM_CLE = ""  # tuple trié des infohashes masqués servis en mémoire
_LOCK_TENDANCES = threading.Lock()
_TENDANCES_REFRESH = False


def _tendances_reponse(tendance: list, limite: int) -> dict:
    selection = tendance[:max(1, min(int(limite), 200))]
    # Préchargement borné : le reste charge à la demande via le scroll
    # (chaque affiche non cachée demande une fiche à l'API C411).
    _prechauffer_affiches([t["id"] for t in selection[:48]])
    return {"ok": True, "tendances": selection}


def _ecrire_cache_tendances(date: float, tendance: list):
    try:
        TENDANCES_FICHIER.parent.mkdir(parents=True, exist_ok=True)
        TENDANCES_FICHIER.write_text(
            json.dumps({"date": date, "tendances": tendance}, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _tendances_rafraichir_en_arriere_plan():
    global _TENDANCES_MEM, _TENDANCES_REFRESH, _TENDANCES_MEM_CLE
    try:
        tendance = _fetch_tendances()
    except Exception:
        with _LOCK_TENDANCES:
            _TENDANCES_REFRESH = False
        return
    now = time.time()
    with _LOCK_TENDANCES:
        _TENDANCES_MEM = (now, tendance)
        _TENDANCES_MEM_CLE = ""
        _TENDANCES_REFRESH = False
    _ecrire_cache_tendances(now, tendance)


def tendances_payload(limite: int = 48, masques=frozenset()) -> dict:
    """Tendances C411 servies depuis le cache local : la grille s'affiche
    instantanément, y compris au premier lancement après redémarrage.
    Les masqués sont exclus avant les quotas : un nouveau titre les remplace."""
    global _TENDANCES_MEM, _TENDANCES_REFRESH, _TENDANCES_MEM_CLE
    cles = tuple(sorted(masques or ()))
    now = time.time()
    with _LOCK_TENDANCES:
        mem = _TENDANCES_MEM
        mem_cle = _TENDANCES_MEM_CLE
    if mem and mem_cle == cles and now - mem[0] < TENDANCES_TTL_MEM:
        return _tendances_reponse(mem[1], limite)
    if not cles:
        try:
            if TENDANCES_FICHIER.is_file():
                entree = json.loads(TENDANCES_FICHIER.read_text(encoding="utf-8"))
                date = float(entree.get("date") or 0)
                tendance = entree.get("tendances") or []
                if date and now - date < TENDANCES_TTL_DISQUE and isinstance(tendance, list):
                    with _LOCK_TENDANCES:
                        _TENDANCES_MEM = (date, tendance)
                        _TENDANCES_MEM_CLE = ""
                        a_rafraichir = now - date >= TENDANCES_TTL_MEM and not _TENDANCES_REFRESH
                        if a_rafraichir:
                            _TENDANCES_REFRESH = True
                    if a_rafraichir:
                        threading.Thread(target=_tendances_rafraichir_en_arriere_plan, daemon=True).start()
                    return _tendances_reponse(tendance, limite)
        except (OSError, ValueError, TypeError):
            pass
    try:
        tendance = _fetch_tendances(frozenset(cles))
    except Exception as exc:
        return {"ok": False, "message": str(exc), "tendances": []}
    now = time.time()
    with _LOCK_TENDANCES:
        _TENDANCES_MEM = (now, tendance)
        _TENDANCES_MEM_CLE = cles
    if not cles:
        _ecrire_cache_tendances(now, tendance)
    return _tendances_reponse(tendance, limite)


def _tendance_par_id(result_id: str):
    """Retrouve une tendance par infohash (mémoire ou cache disque) pour
    permettre l'ajout direct depuis la grille des tendances."""
    rid = str(result_id).strip().lower()
    sources = []
    with _LOCK_TENDANCES:
        if _TENDANCES_MEM:
            sources.append(_TENDANCES_MEM[1])
    try:
        if TENDANCES_FICHIER.is_file():
            entree = json.loads(TENDANCES_FICHIER.read_text(encoding="utf-8"))
            sources.append(entree.get("tendances") or [])
    except (OSError, ValueError, TypeError):
        pass
    for tendance in sources:
        for t in tendance:
            if str(t.get("id") or "").lower() == rid:
                if not t.get("lien"):
                    return None
                return {
                    "infohash": rid,
                    "title": t.get("titre") or rid,
                    "link": t.get("lien") or "",
                    "size": int(t.get("taille") or 0),
                    "category": t.get("categorie") or "",
                    "page": t.get("page") or "",
                    "seeders": int(t.get("seeders") or 0),
                    "leechers": int(t.get("leechers") or 0),
                }
    return None


def _categorie_qbit_pour_torznab(numero: str) -> str:
    """Mapped une catégorie Torznab vers la catégorie qBittorrent de
    CATEGORIES_QBIT, via l'arbre C411 (« Films & Vidéos · Film »…)."""
    numero = str(numero or "").strip()
    for domaine, sous in ARBRE_C411.items():
        for nom, nums in sous.items():
            if numero in {str(n) for n in nums}:
                return CATEGORIES_QBIT.get(f"{domaine}{SEPARATEUR_CATEGORIE}{nom}", "")
    return ""


def _ranger_ajout(item: dict) -> str:
    """Après un ajout manuel : range le torrent dans la catégorie qBittorrent
    de CATEGORIES_QBIT et son dossier sous DOSSIER_CATEGORIES. Crée le dossier
    et la catégorie si absents. Retourne le nom de catégorie appliqué."""
    try:
        nom = _categorie_qbit_pour_torznab(item.get("category") or "")
        if ENGINE is not None and ENGINE.cfg.get("qbit_category_resolver"):
            from autodl.contenu import content_type, qbit_category
            nom = qbit_category(content_type(item.get("category") or "", item.get("title") or ""),
                                ENGINE.cfg, item.get("category") or "", item.get("title") or "")
        if not nom or ENGINE is None:
            return ""
        qbit = ENGINE.ctx["qbit"]
        qbit.login(quiet=True)
        savepath = _chemin_categorie(nom)
        if hasattr(qbit, "category_save_path"):
            savepath = qbit.category_save_path(nom, savepath)
        qbit.ensure_category(nom, savepath)
        dossier = Path(savepath.replace("/", "\\"))
        try:
            dossier.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            write_service_log(f"Dossier de rangement non créé ({dossier}) : {exc}")
        titre = str(item.get("title") or "")
        h = ""
        for torrent in qbit.torrents():
            if torrent.get("name") == titre:
                h = torrent.get("hash", "")
                break
        if not h:
            write_service_log(f"Rangement manuel : torrent introuvable ({titre})")
            return ""
        qbit.set_auto_management(h, False)
        qbit.set_category(h, nom)
        qbit._form("torrents/setLocation", {"hashes": h, "location": savepath})
        write_service_log(f"Rangement manuel : {titre} -> {nom} ({savepath})")
        return nom
    except Exception as exc:
        write_service_log(f"Rangement manuel impossible : {exc}")
        return ""


def ajouter_recherche(result_id: str) -> dict:
    """Télécharge un résultat de recherche ou de tendance (protections du
    moteur incluses : doublon, espace disque, ratio, budget du jour)."""
    if ENGINE is None:
        return {"ok": False, "message": "Le moteur n'est pas démarré : vérifie la configuration C411."}
    try:
        from autodl.ajout import cached, manual_add
    except ImportError as exc:
        return {"ok": False, "message": f"Moteur c411-autodl indisponible : {exc}"}
    item = cached(str(result_id)) or _tendance_par_id(str(result_id))
    if item is None:
        return {"ok": False, "message": "Résultat introuvable ou expiré : relance la recherche ou les tendances."}
    try:
        resultat = ENGINE.exclusive(manual_add, ENGINE.cfg, ENGINE.ctx, item, "le volet Ziskbit")
        if resultat.get("ok"):
            write_service_log(f"Ajout manuel depuis le volet : {item.get('title', '')}")
            cible = _ranger_ajout(item)
            if cible:
                resultat["message"] = f"{resultat.get('message', 'Ajouté')} · Rangé dans {cible}"
        return resultat
    except Exception as exc:
        return {"ok": False, "message": f"Ajout impossible : {exc}"}


CACHE_DETAILS: dict[str, tuple[float, dict]] = {}
CACHE_AFFICHES = APPDATA / "Ziskbit" / "c411-cache" / "affiches"
CACHE_DETAILS_DISQUE = APPDATA / "Ziskbit" / "c411-cache" / "details"
DETAILS_TTL_DISQUE = 24 * 3600  # les fiches sont réutilisées 24 h, même après redémarrage
CACHE_TTL_JOURS = 30  # purge des entrées de cache plus vieilles que 30 jours
_PURGE_FAITE = False


def _purger_cache_vieux():
    """Bornage de la croissance du cache disque local."""
    limite = time.time() - CACHE_TTL_JOURS * 86400
    for dossier in (CACHE_AFFICHES, CACHE_DETAILS_DISQUE):
        try:
            fichiers = list(dossier.iterdir())
        except OSError:
            continue
        for fichier in fichiers:
            try:
                if fichier.is_file() and fichier.stat().st_mtime < limite:
                    fichier.unlink()
            except OSError:
                pass
_PREFETCH_EN_COURS: set[str] = set()
_LOCK_PREFETCH = threading.Lock()
_LOCK_DETAILS = threading.Lock()
DETAILS_TTL = 30 * 60


def journal_payload(lignes: int = 40) -> dict:
    """Fin du journal du service (les lignes les plus récentes à la fin)."""
    try:
        with SERVICE_LOG.open("r", encoding="utf-8", errors="replace") as flux:
            extrait = flux.readlines()[-max(1, min(int(lignes), 200)):]
    except OSError:
        return {"ok": True, "lignes": []}
    return {"ok": True, "lignes": [l.rstrip("\n") for l in extrait]}


_UA_AFFICHE = {"User-Agent": "Ziskbit-C411/1.0 (volet de surveillance local; Windows)"}
_OPENER_AFFICHE = build_opener()

BANNIS_AFFICHE = {"flac", "mp3", "aac", "ogg", "web", "epub", "pdf", "mobi", "x264", "x265",
                  "h264", "h265", "hevc", "avc", "bluray", "bdrip", "dvdrip", "webrip", "webdl",
                  "hdr", "hdr10", "dv", "1080p", "720p", "2160p", "480p", "multi", "vff", "vfq",
                  "vostfr", "vost", "truefrench", "french", "eng", "jap", "remastered",
                  "lossless", "dts", "ac3", "eac3", "truehd", "atmos", "10bit", "8bit",
                  "proper", "repack", "internal", "remux", "hybrid"}


def _titre_pour_affiche(nom: str) -> str:
    """Nettoie un nom de release (« Gato.Barbieri.QUE.PASA.1997.FLAC…-PK »)
    pour une recherche de pochette ou d'affiche à l'extérieur."""
    t = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", str(nom))
    t = t.replace(".", " ").replace("_", " ")
    t = re.sub(r"-\s*[A-Za-z0-9]{2,}$", " ", t.strip())  # groupe de release final
    garde = [m for m in t.split() if m
             and m.lower() not in BANNIS_AFFICHE
             and not re.search(r"\d", m)]  # 2010, 1080p, 16bit, 4KLight, 5.1… partent
    return " ".join(garde)[:90]


def _json_http(url: str, timeout: float = 8.0) -> dict:
    brut = _OPENER_AFFICHE.open(Request(url, headers=_UA_AFFICHE), timeout=timeout).read()
    return json.loads(brut.decode("utf-8", "replace"))


def _affiche_deezer(requete: str) -> str:
    data = _json_http("https://api.deezer.com/search/album?q=" + urllib.parse.quote(requete))
    return str((data.get("data") or [{}])[0].get("cover_xl") or "")


def _affiche_itunes_upc(ean: str) -> str:
    data = _json_http(f"https://itunes.apple.com/lookup?upc={urllib.parse.quote(ean)}")
    art = str((data.get("results") or [{}])[0].get("artworkUrl100") or "")
    return art.replace("100x100bb", "600x600bb")


def _affiche_openlibrary(requete: str = "", isbn: str = "") -> str:
    if isbn:
        url = f"https://covers.openlibrary.org/b/isbn/{urllib.parse.quote(isbn)}-L.jpg?default=false"
        try:
            brut = _OPENER_AFFICHE.open(Request(url, headers=_UA_AFFICHE), timeout=8).read()
            if brut[:6].startswith((b"\xff\xd8", b"\x89PNG", b"GIF8")):
                return url
        except Exception:
            pass
    if requete:
        try:
            data = _json_http("https://openlibrary.org/search.json?limit=1&fields=cover_i&q="
                              + urllib.parse.quote(requete))
            docs = data.get("docs") or []
            if docs and docs[0].get("cover_i"):
                return f"https://covers.openlibrary.org/b/id/{docs[0]['cover_i']}-L.jpg"
        except Exception:
            pass
    return ""


def _affiche_wikipedia(requete: str) -> str:
    try:
        data = _json_http("https://fr.wikipedia.org/w/api.php?action=query&format=json"
                          "&prop=pageimages&piprop=thumbnail&pithumbsize=500"
                          "&generator=search&gsrlimit=1&gsrsearch=" + urllib.parse.quote(requete))
        for page in (data.get("query", {}).get("pages") or {}).values():
            source = (page.get("thumbnail") or {}).get("source")
            if source:
                return str(source)
    except Exception:
        pass
    return ""


def _affiche_tvmaze(requete: str) -> str:
    try:
        data = _json_http("https://api.tvmaze.com/search/shows?q=" + urllib.parse.quote(requete))
        return str((((data or [{}])[0].get("show") or {}).get("image") or {}).get("original") or "")
    except Exception:
        return ""


def _affiche_congeneres(c411, nom: str) -> str:
    """Cherche l'affiche dans les autres torrents du même titre : quand une
    release est mal décrite, ses congénères (autre qualité, autre groupe)
    contiennent presque toujours l'affiche TMDB dans leur description.
    Les pages sont récupérées en parallèle (4 à la fois) pour rester rapide."""
    requete = _titre_pour_affiche(nom)
    if len(requete) < 3:
        return ""
    try:
        items = c411.search("", 0, 6, requete)
    except Exception:
        return ""

    def image_de(item):
        infohash = str(item.get("infohash") or "")
        if not infohash:
            return ""
        try:
            brut = c411._get(f"{c411.base}/api/torrents/{infohash}").decode("utf-8", "replace")
            desc = str(json.loads(brut).get("description") or "")
        except Exception:
            return ""
        for source in re.findall(r'<img[^>]+src="([^"]+)"', desc):
            if source.startswith("http") and "/face/" not in source and "flagcdn" not in source:
                return source
        return ""

    import concurrent.futures
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(image_de, item) for item in items]
        for future in concurrent.futures.as_completed(futures):
            try:
                affiche = future.result()
            except Exception:
                continue
            if affiche:
                return affiche
    return ""


def _affiche_externe(data: dict, nom: str, slug_categorie: str, c411) -> str:
    """Affiche de secours quand la description du torrent n'en contient pas :
    EAN → iTunes puis Deezer (musique), ISBN → Open Library (livres),
    films/séries → torrents congénères puis TVMaze puis Wikipédia."""
    identifiants = {str(e.get("kind")): str(e.get("value"))
                    for e in (data.get("externalIds") or []) if isinstance(e, dict)}
    requete = _titre_pour_affiche(nom)
    try:
        if identifiants.get("gtin"):
            affiche = _affiche_itunes_upc(identifiants["gtin"])
            if affiche:
                return affiche
        if identifiants.get("isbn"):
            affiche = _affiche_openlibrary(requete, identifiants["isbn"])
            if affiche:
                return affiche
        if slug_categorie.startswith("audio"):
            return _affiche_deezer(requete)
        if slug_categorie.startswith(("ebook", "livre")):
            return _affiche_openlibrary(requete)
        if any(k == "imdb" or k.startswith("tmdb") for k in identifiants):
            for piste in (_affiche_congeneres(c411, nom), _affiche_tvmaze(requete),
                          _affiche_wikipedia(requete)):
                if piste:
                    return piste
    except Exception:
        pass  # pas d'affiche de secours : la fiche restera sans image
    return ""


def _affiche_steam(desc: str, nom: str) -> str:
    """Jaquette officielle HD Steam (portrait 600x900) pour un jeu PC : l'appid
    est lu dans la description (header.jpg), sinon recherche Steam par titre.
    L'URL n'est rendue que si la jaquette existe vraiment."""
    appid = ""
    m = re.search(r"steam/apps/(\d+)/", desc)
    if m:
        appid = m.group(1)
    if not appid:
        try:
            requete = _titre_pour_affiche(nom) or str(nom)[:80]
            data = _json_http("https://store.steampowered.com/api/storesearch/?"
                              + urllib.parse.urlencode({"term": requete, "l": "fr", "cc": "fr"}))
            items = data.get("items") or []
            if items:
                appid = str(items[0].get("id") or "")
        except Exception:
            return ""
    if not appid:
        return ""
    # Portrait Steam si disponible, avec plusieurs CDN/formats en secours.
    candidats = [
        f"https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/{appid}/library_600x900_2x.jpg",
        f"https://cdn.akamai.steamstatic.com/steam/apps/{appid}/library_600x900_2x.jpg",
        f"https://cdn.akamai.steamstatic.com/steam/apps/{appid}/library_600x900.jpg",
        f"https://cdn.akamai.steamstatic.com/steam/apps/{appid}/capsule_232x454.jpg",
    ]
    for url in candidats:
        try:
            with _OPENER_AFFICHE.open(Request(url, headers=_UA_AFFICHE), timeout=10) as r:
                if r.status == 200 and r.headers.get("Content-Type", "").startswith("image"):
                    return url
        except Exception:
            pass
    return ""


def _type_image(brut: bytes) -> str:
    if brut[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if brut[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if brut[:4] == b"RIFF" and brut[8:12] == b"WEBP":
        return "image/webp"
    if brut[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return "image/jpeg"


def affiche_payload(result_id: str):
    """Image de l'affiche avec **cache disque** : une fois chargée, elle est
    servie quasi instantanément, y compris après redémarrage de l'application.
    Retourne (octets, type MIME) ou None."""
    rid = str(result_id).strip().lower()
    if not re.fullmatch(r"[0-9a-f]{40}", rid):
        return None
    try:
        CACHE_AFFICHES.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    cache = CACHE_AFFICHES / f"{rid}.bin"
    if cache.is_file():
        try:
            brut = cache.read_bytes()
            if brut:
                return brut, _type_image(brut)
        except OSError:
            pass
    infos = details_recherche(rid)
    url = infos.get("affiche") if isinstance(infos, dict) else None
    if not url:
        return None
    # Version allégée des images TMDB : largement suffisante pour les
    # jaquettes et la fiche, et beaucoup plus rapide à télécharger.
    url = re.sub(r"(image\.tmdb\.org/t/p/)[^/]+/", r"\1w500/", url)
    try:
        with _OPENER_AFFICHE.open(Request(url, headers=_UA_AFFICHE), timeout=25) as r:
            brut = r.read()
    except Exception:
        return None
    if not brut:
        return None
    try:
        cache.write_bytes(brut)
    except OSError:
        pass
    return brut, _type_image(brut)


def _prechauffer_affiches(ids: list[str]):
    """Précharge les affiches en arrière-plan (fiches + cache disque) avec un
    nombre borné de workers : le volet les reçoit ensuite quasi instantanément."""
    global _PURGE_FAITE
    if not _PURGE_FAITE:
        _PURGE_FAITE = True
        _purger_cache_vieux()
    with _LOCK_PREFETCH:
        todo = [i for i in ids if i and i not in _PREFETCH_EN_COURS]
        _PREFETCH_EN_COURS.update(todo)
    if not todo:
        return
    import concurrent.futures
    def travail():
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(affiche_payload, todo))
        finally:
            with _LOCK_PREFETCH:
                _PREFETCH_EN_COURS.difference_update(todo)
    threading.Thread(target=travail, daemon=True).start()


def details_recherche(result_id: str) -> dict:
    """Fiche d'un résultat de recherche : affiche (TMDB) et synopsis, lus dans
    la page de détail C411 (cache 30 min — la page est lourde)."""
    rid = str(result_id).strip().lower()
    if not re.fullmatch(r"[0-9a-f]{40}", rid):
        return {"ok": False, "message": "Pas de fiche pour ce résultat."}
    now = time.time()
    with _LOCK_DETAILS:
        entree = CACHE_DETAILS.get(rid)
        if entree and now - entree[0] < DETAILS_TTL:
            return {"ok": True, **entree[1]}
    # Cache disque : une fiche déjà lue est réutilisée 24 h, y compris après
    # redémarrage du service (la page C411 est lourde à re-télécharger).
    fichier = CACHE_DETAILS_DISQUE / f"{rid}.json"
    try:
        if fichier.is_file():
            entree = json.loads(fichier.read_text(encoding="utf-8"))
            date = float(entree.get("date") or 0)
            if date and now - date < DETAILS_TTL_DISQUE:
                with _LOCK_DETAILS:
                    CACHE_DETAILS[rid] = (date, entree["data"])
                return {"ok": True, **entree["data"]}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    if ENGINE is None:
        return {"ok": False, "message": "Le moteur n'est pas démarré : vérifie la configuration C411."}
    try:
        c411 = ENGINE.ctx["c411"]
        data = json.loads(c411._get(f"{c411.base}/api/torrents/{rid}").decode("utf-8"))
    except Exception as exc:
        return {"ok": False, "message": f"Détails indisponibles : {exc}"}
    desc = str(data.get("description") or "")
    # Jeu PC : la description ne montre que des bannières Steam (header.jpg) ;
    # on préfère la vraie jaquette officielle HD en portrait.
    sous = (data.get("metadata") or {}).get("subcategory") or {}
    affiche = ""
    if str(sous.get("slug") or "") == "jv-windows":
        affiche = _affiche_steam(desc, str(data.get("name") or ""))
    # Affiche : 1re image absolue de la description, hors portraits d'acteurs
    # (/face/) et drapeaux (flagcdn). Ça couvre l'affiche TMDB des films/séries
    # et les pochettes des albums (Qobuz, Discogs…).
    images = re.findall(r'<img[^>]+src="([^"]+)"', desc)
    for source in images:
        if affiche:
            break
        if not source.startswith("http"):
            continue  # /uploads/… : captures du téléverseur (tracklist…)
        if "/face/" in source or "flagcdn" in source:
            continue
        affiche = source
        break
    if not affiche:
        slug = str(((data.get("metadata") or {}).get("category") or {}).get("slug") or "")
        affiche = _affiche_externe(data, str(data.get("name") or ""), slug, c411)
    texte = re.sub(r"<br\s*/?>", "\n", desc)
    texte = re.sub(r"<[^>]+>", " ", texte)
    texte = re.sub(r"[ \t]+", " ", texte)
    texte = re.sub(r"\s*\n\s*", "\n", texte).strip()
    texte = html.unescape(texte)
    coupe = texte.find("Qualité :")
    if coupe > 0:
        texte = texte[:coupe].strip()
    if len(texte) > 900:
        texte = texte[:900].rsplit(" ", 1)[0] + "…"
    infos = {"affiche": affiche, "synopsis": texte,
             "extension": extension_principale(data.get("files"))}
    infos.update(infos_release(data.get("name") or ""))
    with _LOCK_DETAILS:
        CACHE_DETAILS[rid] = (now, infos)
    try:
        CACHE_DETAILS_DISQUE.mkdir(parents=True, exist_ok=True)
        (CACHE_DETAILS_DISQUE / f"{rid}.json").write_text(
            json.dumps({"date": now, "data": infos}, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    return {"ok": True, **infos}


def dashboard_html(token: str = "") -> bytes:
    page = r"""<!doctype html>
<html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Ziskbit · C411</title>
<style>
:root{color-scheme:light;--ink:#182742;--muted:#697791;--blue:#4960ee;--teal:#219991;--paper:#f8faff;--line:#dde4f0}
*{box-sizing:border-box}body{margin:0;padding:28px;background:#edf1fa;color:var(--ink);font:15px "Segoe UI",sans-serif}
main{max-width:760px;margin:auto;background:var(--paper);border:1px solid white;border-radius:22px;padding:26px;box-shadow:0 12px 35px #11224820}
h1{margin:0 0 6px;font-size:25px}p{color:var(--muted);margin:0 0 22px}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px}
article{background:white;border:1px solid var(--line);border-radius:15px;padding:16px;min-height:90px}
small{display:block;color:var(--muted);margin-bottom:8px}.value{font-size:20px;font-weight:650;overflow-wrap:anywhere}
#state{color:var(--teal)}#error{white-space:pre-wrap;color:#a33;margin-top:16px}
footer{margin-top:22px;color:var(--muted);font-size:12px}
nav{display:flex;gap:8px;margin-bottom:18px}
.onglet{border:1px solid var(--line);background:white;color:var(--muted);padding:8px 18px;border-radius:999px;font:inherit;font-weight:600;cursor:pointer}
.onglet.actif{background:var(--blue);border-color:var(--blue);color:white}
.ligne{display:flex;gap:8px;flex-wrap:wrap;margin:0 0 10px}
.ligne input[type=text]{flex:1;min-width:170px;padding:9px 11px;border:1px solid var(--line);border-radius:9px;font:inherit;background:white}
.ligne select{padding:9px 11px;border:1px solid var(--line);border-radius:9px;font:inherit;background:white;max-width:210px}
.bouton{background:var(--teal);border:none;color:white;font:inherit;font-weight:650;padding:11px 22px;border-radius:999px;cursor:pointer}
.msg{white-space:pre-wrap;margin:0 0 14px;color:var(--muted);min-height:18px}
.msg.ko{color:#a33}
.surv{display:flex;justify-content:space-between;align-items:center;gap:10px;background:white;border:1px solid var(--line);border-radius:12px;padding:10px 14px;margin:0 0 8px}
.surv .nom{font-weight:600}
.surv .cat{background:#eef1ff;color:var(--blue);border-radius:999px;padding:2px 10px;font-size:12px;font-weight:600;margin-left:8px}
.surv button{border:1px solid var(--line);background:white;border-radius:8px;padding:5px 10px;font:inherit;font-size:12px;cursor:pointer;color:var(--muted)}
.compte{color:var(--muted);font-size:12px;margin:0 0 10px}
.vide{color:var(--muted)}
.groupe{margin:0 0 20px}.groupe h3{margin:0 0 4px;font-size:16px}.groupe>p{margin:0 0 12px;font-size:13px}
.champ{margin:0 0 14px}.champ label{display:block;font-weight:600;margin-bottom:4px}
.champ code{color:var(--muted);font-weight:400;font-size:12px}
.champ input[type=text],.champ input[type=number],.champ select{width:100%;padding:8px 10px;border:1px solid var(--line);border-radius:9px;font:inherit;background:white}
.champ small{margin:4px 0 0}
.case{display:flex;align-items:center;gap:8px;font-weight:400}
</style></head><body><main><h1>Ziskbit / C411</h1>
<nav><button class="onglet actif" id="ong-etat" type="button">État</button>
<button class="onglet" id="ong-surv" type="button">Surveillance</button>
<button class="onglet" id="ong-rech" type="button">Recherche</button>
<button class="onglet" id="ong-avance" type="button">Réglages avancés</button></nav>
<section id="vue-etat">
<p>Le moteur cherche tes surveillances sur C411 et les télécharge tout seul dans qBittorrent · état actualisé toutes les 3 secondes</p>
<div class="grid">
<article><small>État du moteur</small><div class="value" id="state">Connexion…</div></article>
<article><small>Ratio c411</small><div class="value" id="ratio">—</div></article>
<article><small>Dernier passage</small><div class="value" id="last">—</div></article>
<article><small>Ajouts au dernier passage</small><div class="value" id="added">—</div></article>
<article><small>Total ajouté depuis démarrage</small><div class="value" id="total">—</div></article>
<article><small>Erreurs consécutives</small><div class="value" id="errors">—</div></article>
</div><div id="error"></div>
</section>
<section id="vue-surv" hidden>
<p>Tu listes ce que tu attends (série, saison, film, jeu…) : à chaque passage, le moteur le cherche sur C411, télécharge la meilleure release, la range dans <b>ta catégorie qBittorrent</b> (FILMS, SERIES, ANIMES…) et une bulle Windows t'annonce le nouveau téléchargement. <b>Rien d'autre n'est téléchargé.</b></p>
<p style="font-size:13px">Rangement automatique : <span id="surv-map" style="color:var(--blue)"></span></p>
<div class="msg" id="surv-msg"></div>
<div class="ligne">
<input type="text" id="surv-nom" placeholder="Titre, série, saison, jeu… (ex : One Piece T101)">
<select id="surv-domaine"></select>
<select id="surv-sous" disabled></select>
<select id="surv-qbit" title="Catégorie qBittorrent de rangement"></select>
<input type="text" id="surv-libre" hidden placeholder="Ancienne catégorie (à rechoisir de préférence)">
<button class="bouton" id="surv-add" type="button">＋ Ajouter</button>
<button class="onglet" id="surv-annuler" type="button" hidden>Annuler</button>
</div>
<p class="compte"><span id="surv-compte">0 / 15</span></p>
<div id="surv-list" class="chargement">Chargement…</div>
</section>
<section id="vue-rech" hidden>
<p>Cherche un titre sur C411 : télécharge-le tout de suite (mêmes protections que le moteur : doublon, espace disque, ratio, budget) ou transforme-le en surveillance.</p>
<div class="ligne">
<input type="text" id="rech-q" placeholder="Titre, série, saison, film…">
<select id="rech-cat" title="Limiter la recherche à une catégorie C411"></select>
<button class="bouton" id="rech-go" type="button">Chercher</button>
</div>
<div class="msg" id="rech-msg"></div>
<div id="rech-list"></div>
<div id="rech-details" hidden style="display:flex;gap:14px;margin-top:14px;background:white;border:1px solid var(--line);border-radius:12px;padding:12px">
<img id="rech-affiche" alt="" style="width:120px;border-radius:8px" referrerpolicy="no-referrer">
<div id="rech-fiche" style="white-space:pre-line;color:var(--ink);font-size:13px;flex:1"></div>
</div>
</section>
<section id="vue-avance" hidden>
<p>S'appliquent à toutes les surveillances. L'exclusion globale est gérée automatiquement par tes Surveillance.</p>
<div class="msg" id="reg-msg"></div>
<div id="reg-form" class="chargement">Chargement…</div>
<button class="bouton" id="reg-save" type="button" hidden>Enregistrer et redémarrer</button>
</section>
<footer>Interface locale uniquement · aucune commande n'est accessible depuis le réseau.</footer></main>
<script>
const el=id=>document.getElementById(id);
const JETON="__JETON__";
const ARBRE=__ARBRE__;
el("rech-cat").innerHTML='<option value="">Toutes catégories</option>'+Object.entries(ARBRE).map(([d,ss])=>'<optgroup label="'+esc(d)+'">'+Object.entries(ss).map(([s,nums])=>'<option value="'+esc(nums.join(","))+'">'+esc(s)+'</option>').join("")+'</optgroup>').join("");
let REG=[],SURV=[],CATQBIT={},EDITE=-1;
function remplirSous(){const d=el("surv-domaine").value,s=el("surv-sous");s.innerHTML="";
if(!d){s.disabled=true;s.innerHTML='<option value="">—</option>';return}
s.disabled=false;s.innerHTML='<option value=""></option>'+Object.keys(ARBRE[d]).map(x=>'<option>'+esc(x)+'</option>').join("")}
function categorieChoisie(){const d=el("surv-domaine").value,s=el("surv-sous").value;return d&&s?d+" · "+s:""}
function choisirCategorie(v){el("surv-libre").hidden=true;el("surv-libre").value="";
const i=v.indexOf(" · "),d=i>0?v.slice(0,i):"",s=i>0?v.slice(i+3):"";
if(d&&Object.prototype.hasOwnProperty.call(ARBRE,d)&&Object.prototype.hasOwnProperty.call(ARBRE[d],s)){el("surv-domaine").value=d;remplirSous();el("surv-sous").value=s}
else if(v){el("surv-libre").hidden=false;el("surv-libre").value=v}
else{el("surv-domaine").value="";remplirSous()}}
function date(v){if(!v)return "—";try{return new Date(v*1000).toLocaleString("fr-FR")}catch{return "—"}}
function esc(s){return String(s??"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]))}
async function refresh(){try{const r=await fetch("/status",{cache:"no-store"});if(!r.ok)throw Error("Service indisponible");const s=await r.json();
const names={actif:"Actif",demarrage:"Démarrage",pause:"Suspendu",pause_ratio:"Pause ratio",passage:"Passage en cours",tache:"Tâche en cours",panne:"En panne",configuration_incomplete:"Configuration incomplète",arrete:"Arrêté"};
el("state").textContent=names[s.state]||s.state||"—";el("ratio").textContent=s.ratio==null?"—":Number(s.ratio).toFixed(2);
el("last").textContent=date(s.last_pass_at);el("added").textContent=s.last_added??"—";el("total").textContent=s.total_added??"—";el("errors").textContent=s.errors??"—";
el("error").textContent=s.last_error||"";}catch(e){el("state").textContent="Hors ligne";el("error").textContent=e.message}}
function activerOnglet(id){["etat","surv","rech","avance"].forEach(v=>{el("ong-"+v).classList.toggle("actif",v===id);el("vue-"+v).hidden=v!==id});}
el("ong-etat").onclick=()=>activerOnglet("etat");
el("ong-surv").onclick=()=>{activerOnglet("surv");if(!SURV.charge){SURV.charge=true;chargerSurv()}};
el("ong-rech").onclick=()=>activerOnglet("rech");
el("ong-avance").onclick=()=>{activerOnglet("avance");if(!REG.length)chargerReglages()};
function smsg(t,ko){const m=el("surv-msg");m.textContent=t;m.className="msg"+(ko?" ko":"")}
async function chargerSurv(){try{const r=await fetch("/surveillances",{cache:"no-store"});if(!r.ok)throw Error("Service indisponible");const d=await r.json();SURV=d.surveillances||[];CATQBIT=d.categories_qbit||{};
const dq=d.qbit_disponibles||[],sq=el("surv-qbit");sq.innerHTML='<option value="">(automatique)</option>'+dq.map(c=>'<option>'+esc(c)+'</option>').join("");
el("surv-map").textContent=Object.entries(CATQBIT).map(([k,v])=>k.split(" · ")[1]+" → "+v).join(" · ");rendreSurv()}catch(e){el("surv-list").textContent="Surveillance indisponibles : "+e.message}}
function rendreSurv(){
el("surv-compte").textContent=SURV.length+" / 15";
const l=el("surv-list");l.className="";
if(!SURV.length){l.innerHTML='<p class="vide">Aucune surveillance pour l\'instant. Ajoute un titre ci-dessus : série, saison, film, jeu…</p>';return}
l.innerHTML=SURV.map((s,i)=>{const cible=(s.qbit||"").trim()||CATQBIT[s.categorie||""];const source=s.categorie||"";
let cat="";if(cible)cat=(source?esc(source)+' <b>→ '+esc(cible)+'</b>':'<b>→ '+esc(cible)+'</b> (choix manuel)');else if(source)cat=esc(source)+' <i>(sans rangement)</i>';
return '<div class="surv"><div><span class="nom">'+esc(s.nom)+'</span>'+(cat?'<span class="cat">'+cat+'</span>':'')+'</div><div><button type="button" data-a="mod" data-i="'+i+'">Modifier</button> <button type="button" data-a="sup" data-i="'+i+'">Supprimer</button></div></div>'}).join("");}
el("surv-list").addEventListener("click",e=>{
const b=e.target.closest("button");if(!b)return;const i=+b.dataset.i;
if(b.dataset.a==="sup"){SURV.splice(i,1);envoyerSurv();return}
EDITE=i;el("surv-nom").value=SURV[i].nom;choisirCategorie(SURV[i].categorie||"");el("surv-qbit").value=SURV[i].qbit||"";
el("surv-add").textContent="Enregistrer";el("surv-annuler").hidden=false;el("surv-nom").focus();});
el("surv-annuler").onclick=()=>{EDITE=-1;el("surv-add").textContent="＋ Ajouter";el("surv-annuler").hidden=true;el("surv-nom").value="";choisirCategorie("");el("surv-qbit").value="";smsg("")};
el("surv-add").onclick=()=>{
const nom=el("surv-nom").value.trim(),cat=el("surv-libre").hidden?categorieChoisie():el("surv-libre").value.trim(),qbit=el("surv-qbit").value;
if(!nom){smsg("Indique d'abord un titre à surveiller.",true);return}
if(EDITE<0&&SURV.length>=15){smsg("15 surveillances maximum (limite du moteur).",true);return}
if(EDITE>=0){SURV[EDITE]={nom,categorie:cat,qbit};EDITE=-1;el("surv-add").textContent="＋ Ajouter";el("surv-annuler").hidden=true}
else SURV.push({nom,categorie:cat,qbit});
el("surv-nom").value="";el("surv-cat").value="";el("surv-qbit").value="";envoyerSurv();};
async function envoyerSurv(){
smsg("Enregistrement…");
try{const r=await fetch("/surveillances",{method:"POST",cache:"no-store",headers:{"Content-Type":"application/json","X-Ziskbit-Token":JETON},body:JSON.stringify({surveillances:SURV})});
const d=await r.json().catch(()=>({}));
if(!r.ok){smsg((d.erreurs||["Erreur inconnue"]).join("\n"),true);return}
smsg("Enregistré — le moteur redémarre et ne cherchera que tes surveillances…");setTimeout(refresh,2000)}catch(e){smsg("Échec : "+e.message,true)}}
function champ(r){
const id="env-"+r.env;let input;
if(r.type==="bool"){input=`<label class="case"><input type="checkbox" id="${id}" ${/^(1|true|oui|on|yes)$/i.test(r.valeur)?"checked":""}> Activé</label>`;}
else if(r.type==="choice"){input=`<select id="${id}">`+r.choix.map(c=>`<option value="${esc(c)}" ${r.valeur===c?"selected":""}>${esc(c)}</option>`).join("")+`</select>`;}
else if(r.type==="int"||r.type==="float"){input=`<input type="number" id="${id}" value="${esc(r.valeur)}" step="any"${r.minimum!=null?` min="${r.minimum}"`:""}>`;}
else{input=`<input type="text" id="${id}" value="${esc(r.valeur)}" placeholder="${esc(r.defaut||"")}">`;}
return `<div class="champ"><label for="${id}">${esc(r.label)} <code>${esc(r.env)}</code></label>${input}${r.aide?`<small>${esc(r.aide)}</small>`:""}</div>`;}
function rmsg(t,ko){const m=el("reg-msg");m.textContent=t;m.className="msg"+(ko?" ko":"")}
async function chargerReglages(){
try{const r=await fetch("/reglages",{cache:"no-store"});if(!r.ok)throw Error("Service indisponible");
const data=await r.json();REG=data.reglages;
let html="";
for(const g of Object.keys(data.groupes)){
html+=`<div class="groupe"><h3>${esc(data.groupes[g])}</h3>`+REG.filter(x=>x.groupe===g).map(champ).join("")+`</div>`;}
el("reg-form").innerHTML=html;el("reg-save").hidden=false;
}catch(e){el("reg-form").textContent="Réglages indisponibles : "+e.message}}
async function envoyerReglages(){
const valeurs={};
for(const r of REG){const c=document.getElementById("env-"+r.env);
valeurs[r.env]=r.type==="bool"?(c.checked?"true":"false"):c.value.trim();}
rmsg("Enregistrement…");
try{const r=await fetch("/reglages",{method:"POST",cache:"no-store",headers:{"Content-Type":"application/json","X-Ziskbit-Token":JETON},body:JSON.stringify({valeurs})});
const d=await r.json().catch(()=>({}));
if(!r.ok){rmsg((d.erreurs||["Erreur inconnue"]).join("\n"),true);return}
rmsg("Enregistré — le moteur redémarre pour les appliquer…");setTimeout(refresh,2000)}catch(e){rmsg("Échec : "+e.message,true)}}
el("reg-save").onclick=envoyerReglages;
function rmsgRe(t,ko){const m=el("rech-msg");m.textContent=t;m.className="msg"+(ko?" ko":"")}
function fmtTaille(n){n=Number(n||0);if(n<1024)return n+" o";n/=1024;for(const u of["Ko","Mo","Go","To"]){if(n<1024||u==="To")return n.toFixed(1)+" "+u;n/=1024}}
async function chercher(){
const q=el("rech-q").value.trim();
if(q.length<2){rmsgRe("Tape au moins 2 caractères.",true);return}
rmsgRe("Recherche en cours sur C411…");
el("rech-list").innerHTML='<p class="vide">Recherche…</p>';
try{
const cat=el("rech-cat").value;
const r=await fetch("/recherche?q="+encodeURIComponent(q)+(cat?"&cat="+encodeURIComponent(cat):"&tout=1"),{cache:"no-store"});
const d=await r.json();
if(!d.ok){rmsgRe(d.message||"Recherche impossible.",true);el("rech-list").innerHTML="";return}
const res=d.resultats||[];
if(!res.length){rmsgRe("Aucun résultat.");el("rech-list").innerHTML="";return}
rmsgRe(res.length+" résultat(s)");
el("rech-list").innerHTML=res.map(t=>{
const statut=t.present?"<i>déjà présent</i>":"";
return '<div class="surv"><div><span class="nom">'+esc(t.titre)+'</span></div><div style="text-align:right;color:var(--muted);font-size:12px">'+fmtTaille(t.taille)+' · '+esc(String(t.seeders??0))+' seeders'+(t.freeleech?' · <b>freeleech</b>':'')+(statut?' · '+statut:'')+'</div><button type="button" data-a="info" data-id="'+esc(t.id)+'">ℹ</button> <button type="button" data-a="dl" data-id="'+esc(t.id)+'">⬇ Télécharger</button></div>'}).join("");
}catch(e){rmsgRe("Échec : "+e.message,true);el("rech-list").innerHTML=""}}
el("rech-go").onclick=chercher;
el("rech-q").addEventListener("keydown",e=>{if(e.key==="Enter")chercher()});
el("rech-list").addEventListener("click",async e=>{
const b=e.target.closest("button");if(!b)return;
if(b.dataset.a==="info"){return montrerFiche(b.dataset.id,b)}
if(b.dataset.a!=="dl")return;
b.disabled=true;b.textContent="Ajout…";
try{
const r=await fetch("/action/ajout",{method:"POST",cache:"no-store",headers:{"Content-Type":"application/json","X-Ziskbit-Token":JETON},body:JSON.stringify({id:b.dataset.id})});
const d=await r.json().catch(()=>({}));
rmsgRe(d.message||(d.ok?"Ajouté à qBittorrent.":"Ajout refusé."),!d.ok);
if(d.ok){b.textContent="Ajouté"}else{b.disabled=false;b.textContent="⬇ Télécharger"}
}catch(err){rmsgRe("Échec : "+err.message,true);b.disabled=false;b.textContent="⬇ Télécharger"}});
async function montrerFiche(id,b){
const bloc=el("rech-details");bloc.hidden=false;
el("rech-affiche").src="";el("rech-fiche").textContent="Chargement de la fiche…";
if(b)b.disabled=true;
try{
const r=await fetch("/recherche/details?id="+encodeURIComponent(id),{cache:"no-store"});
const d=await r.json();
if(!d.ok){el("rech-fiche").textContent=d.message||"Pas de fiche pour ce torrent.";return}
el("rech-fiche").textContent=d.synopsis||"Pas de synopsis pour ce torrent.";
if(d.affiche){el("rech-affiche").src=d.affiche}else{el("rech-affiche").hidden=true}
}catch(e){el("rech-fiche").textContent="Échec : "+e.message}
finally{if(b)b.disabled=false}}
el("surv-domaine").innerHTML='<option value="">— Sans catégorie —</option>'+Object.keys(ARBRE).map(d=>'<option>'+esc(d)+'</option>').join("");
remplirSous();
refresh();setInterval(refresh,3000);
</script></body></html>"""
    return page.replace("__JETON__", token).replace("__ARBRE__", json.dumps(ARBRE_C411, ensure_ascii=False)).encode("utf-8")


class Handler(BaseHTTPRequestHandler):
    server_version = "ZiskbitC411/1.0"

    def log_message(self, fmt, *args):
        write_service_log("HTTP " + (fmt % args))

    def _send(self, code: int, body: bytes, content_type: str = "application/json; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, data: dict):
        self._send(code, json.dumps(data, ensure_ascii=False).encode("utf-8"))

    def _local_only(self) -> bool:
        return self.client_address[0] in ("127.0.0.1", "::1")

    def _enregistrer_reglages(self) -> None:
        """Valide puis enregistre les filtres envoyés par le tableau de bord, puis redémarre le moteur."""
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"ok": False, "erreurs": ["Corps de requête invalide."]})
            return
        envoyes = body.get("valeurs") if isinstance(body, dict) else None
        if not isinstance(envoyes, dict) or not envoyes:
            self._json(400, {"ok": False, "erreurs": ["Aucune valeur reçue."]})
            return
        try:
            from autodl.config import BY_ENV, parse_value
            from autodl.reglages import ConfigStore
        except ImportError as exc:
            self._json(503, {"ok": False, "erreurs": [f"Moteur c411-autodl indisponible : {exc}"]})
            return
        store = ConfigStore()
        valeurs = store.values()
        erreurs = []
        for nom, brut in envoyes.items():
            setting = BY_ENV.get(str(nom))
            if setting is None or setting.secret or setting.group not in GROUPES_FILTRES:
                erreurs.append(f"Réglage inconnu ou non modifiable ici : {nom}")
                continue
            if setting.env in REGLAGES_AUTO:
                erreurs.append(f"Réglage géré automatiquement par les Surveillance : {nom}")
                continue
            try:
                parse_value(setting, str(brut))
            except ValueError as exc:
                erreurs.append(str(exc))
                continue
            valeurs[setting.env] = str(brut).strip()
        if erreurs:
            self._json(400, {"ok": False, "erreurs": erreurs})
            return
        valeurs = {k: v for k, v in valeurs.items() if k in BY_ENV}
        valeurs.update({k: v for k, v in store.values().items() if k not in BY_ENV})
        store.save(valeurs, origine="Tableau de bord Ziskbit")
        write_service_log(f"Réglages mis à jour depuis le tableau de bord ({len(envoyes)} champ(s)).")
        self._json(202, {"ok": True, "redemarrage": True})
        threading.Thread(target=redemarrer_moteur, name="redemarrage-c411", daemon=True).start()

    def _enregistrer_surveillances(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"ok": False, "erreurs": ["Corps de requête invalide."]})
            return
        liste = body.get("surveillances") if isinstance(body, dict) else None
        try:
            erreurs = valider_enregistrer_surveillances(liste)
        except ImportError as exc:
            self._json(503, {"ok": False, "erreurs": [f"Moteur c411-autodl indisponible : {exc}"]})
            return
        if erreurs:
            self._json(400, {"ok": False, "erreurs": erreurs})
            return
        self._json(202, {"ok": True, "redemarrage": True})
        threading.Thread(target=redemarrer_moteur, name="redemarrage-c411", daemon=True).start()

    def do_GET(self):
        if not self._local_only():
            self._json(403, {"ok": False, "error": "Accès local uniquement."})
            return
        path = urlparse(self.path).path
        if path == "/":
            self._send(200, dashboard_html(TOKEN), "text/html; charset=utf-8")
        elif path == "/status":
            self._json(200, snapshot())
        elif path == "/reglages":
            try:
                self._json(200, reglages_payload())
            except ImportError as exc:
                self._json(503, {"ok": False, "error": f"Moteur c411-autodl indisponible : {exc}"})
        elif path == "/surveillances":
            try:
                self._json(200, surveillances_payload())
            except ImportError as exc:
                self._json(503, {"ok": False, "error": f"Moteur c411-autodl indisponible : {exc}"})
        elif path == "/torrents":
            self._json(200, torrents_payload())
        elif path == "/recherche":
            params = urllib.parse.parse_qs(urlparse(self.path).query)
            q = str(params.get("q", [""])[0])
            tout = str(params.get("tout", ["0"])[0]) in ("1", "true", "oui")
            demandees = [c.strip() for c in str(params.get("cat", [""])[0]).split(",") if c.strip()]
            if demandees and any(c not in CATEGORIES_NUMEROS for c in demandees):
                self._json(400, {"ok": False, "message": "Catégorie inconnue : choisis-la dans la liste du volet.",
                                 "resultats": []})
                return
            self._json(200, recherche_payload(q, tout, ",".join(demandees)))
        elif path == "/recherche/details":
            params = urllib.parse.parse_qs(urlparse(self.path).query)
            self._json(200, details_recherche(str(params.get("id", [""])[0])))
        elif path == "/affiche":
            params = urllib.parse.parse_qs(urlparse(self.path).query)
            resultat = affiche_payload(str(params.get("id", [""])[0]))
            if resultat is None:
                self._json(404, {"ok": False, "message": "Pas d'affiche pour ce torrent."})
            else:
                brut, content_type = resultat
                self._send(200, brut, content_type)
        elif path == "/journal":
            params = urllib.parse.parse_qs(urlparse(self.path).query)
            self._json(200, journal_payload(int(params.get("lignes", ["40"])[0] or 40)))
        elif path == "/tendances":
            params = urllib.parse.parse_qs(urlparse(self.path).query)
            masques = frozenset(c.strip().lower() for c in
                                str(params.get("masques", [""])[0]).split(",") if c.strip())
            self._json(200, tendances_payload(int(params.get("limite", ["24"])[0] or 24), masques))
        elif path == "/panneau":
            s = snapshot()
            state = str(s.get("state", "hors_ligne")).replace(";", " ")
            ratio = "—" if s.get("ratio") is None else f"{float(s['ratio']):.2f}"
            last = "—" if not s.get("last_pass_at") else time.strftime("%d/%m %H:%M", time.localtime(s["last_pass_at"]))
            dlspeed = upspeed = 0
            try:
                torrents = torrents_payload()
                if torrents.get("ok"):
                    dlspeed = sum(int(t.get("vitesse_dl", 0) or 0) for t in torrents.get("torrents", []))
                    upspeed = sum(int(t.get("vitesse_up", 0) or 0) for t in torrents.get("torrents", []))
            except Exception:
                pass
            if dlspeed or upspeed:
                vitetxt = f"\u2193 {_fmt_vitesse(dlspeed)}  \u2191 {_fmt_vitesse(upspeed)}"
            else:
                vitetxt = "Au repos \u2014 aucun transfert en cours"
            body = (f"state={state};ratio={ratio};last={last};dlspeed={dlspeed};upspeed={upspeed}"
                    f";dltxt={_fmt_vitesse(dlspeed)};uptxt={_fmt_vitesse(upspeed)}"
                    f";vitetxt={vitetxt}").encode("utf-8")
            self._send(200, body, "text/plain; charset=utf-8")
        else:
            self._json(404, {"ok": False, "error": "Introuvable."})

    def do_POST(self):
        if not self._local_only():
            self._json(403, {"ok": False, "error": "Accès local uniquement."})
            return
        supplied = self.headers.get("X-Ziskbit-Token", "")
        if not supplied or not __import__("hmac").compare_digest(supplied, TOKEN):
            self._json(403, {"ok": False, "error": "Jeton invalide."})
            return
        path = urlparse(self.path).path
        if path == "/action/arret":
            self._json(202, {"ok": True, "action": "arret"})
            threading.Thread(target=stop_service, name="arret-c411", daemon=True).start()
            return
        if path == "/action/ajout":
            length = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            except (ValueError, UnicodeDecodeError):
                self._json(400, {"ok": False, "message": "Corps de requête invalide."})
                return
            self._json(200, ajouter_recherche(str(body.get("id", "") if isinstance(body, dict) else "")))
            return
        if path == "/action/redemarrer":
            self._json(202, {"ok": True, "action": "redemarrer"})
            threading.Thread(target=redemarrer_moteur, name="redemarrage-c411", daemon=True).start()
            return
        if path == "/reglages":
            self._enregistrer_reglages()
            return
        if path == "/surveillances":
            self._enregistrer_surveillances()
            return
        if ENGINE is None:
            self._json(409, {"ok": False, "error": LAST_ERROR or "Moteur non initialisé."})
            return
        actions = {"/action/pause": "pause", "/action/reprise": "reprise", "/action/passage": "passage"}
        if path in actions:
            ENGINE.submit(actions[path])
            self._json(202, {"ok": True, "action": actions[path]})
            return
        self._json(404, {"ok": False, "error": "Action inconnue."})


def stop_service() -> None:
    global SERVICE_STATE
    SERVICE_STATE = "arret"
    try:
        if ENGINE is not None:
            ENGINE.stop(timeout=60)
    except Exception as exc:
        write_service_log("Erreur à l'arrêt du moteur : " + str(exc))
    try:
        write_status()
    except Exception:
        pass
    STOP_EVENT.set()
    if HTTP_SERVER is not None:
        threading.Thread(target=HTTP_SERVER.shutdown, daemon=True).start()


def main() -> int:
    global ENGINE, CFG_ERRORS, SERVICE_STATE, LAST_ERROR, HTTP_SERVER, TOKEN, PORT, C411_ROOT
    try:
        cfg_file = read_config()
        C411_ROOT, TOKEN, PORT = cfg_file["root"], cfg_file["token"], cfg_file["port"]
        sys.path.insert(0, str(C411_ROOT))
        from autodl.cli import setup_logging

        os.chdir(C411_ROOT)
        # setup_logging crée son fichier dans donnees/ : garantir le dossier avant l'ouverture.
        (C411_ROOT / "donnees").mkdir(parents=True, exist_ok=True)
        setup_logging(False)
        demarrer_moteur()
    except Exception as exc:
        SERVICE_STATE = "erreur"
        LAST_ERROR = str(exc)
        write_service_log("Démarrage impossible : " + LAST_ERROR)
        write_service_log(traceback.format_exc())  # trace complète pour diagnostiquer

    try:
        write_status()
        HTTP_SERVER = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
        HTTP_SERVER.daemon_threads = True
        http_thread = threading.Thread(target=HTTP_SERVER.serve_forever, name="api-c411", daemon=True)
        http_thread.start()
        threading.Thread(target=boucle_sync_qbittorrent, name="sync-qbittorrent", daemon=True).start()
        threading.Thread(target=boucle_notifications_qbittorrent, name="notifications-qbittorrent", daemon=True).start()
        write_service_log(f"API locale disponible sur http://127.0.0.1:{PORT}/")
        while not STOP_EVENT.is_set():
            write_status()
            time.sleep(1)
        return 0
    except OSError as exc:
        LAST_ERROR = str(exc)
        SERVICE_STATE = "erreur"
        write_service_log("Serveur local indisponible : " + LAST_ERROR)
        try:
            write_status()
        except Exception:
            pass
        return 1
    finally:
        if ENGINE is not None and SERVICE_STATE != "arret":
            try:
                ENGINE.stop(timeout=60)
            except Exception:
                pass
        if HTTP_SERVER is not None:
            HTTP_SERVER.server_close()
        try:
            write_status()
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
