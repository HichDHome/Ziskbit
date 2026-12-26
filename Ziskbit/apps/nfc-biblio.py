#!/usr/bin/env python3
# =====================================================================
#  nfc-biblio.py : bibliotheques de jeux pour le generateur NFC
#
#  Trois sources, fusionnees dans le choix de jeu du generateur :
#    - Steam API (jeux possedes, meme non installes) : necessite une cle
#      API gratuite (steamcommunity.com/dev/apikey) et le SteamID,
#      enregistres dans nfc.json (steam_api_key, steam_id).
#    - Famille Steam + nombre de licences : necessite le jeton de
#      session du navigateur (cookie steamLoginSecure), colle dans
#      nfc.json (steam_session_token). Fragile : a recoller quand il
#      expire (mot de passe change, deconnexion...).
#    - Playnite (s'il est installe) : toutes les bibliotheques qu'il
#      connait (Xbox, Epic, GOG, Amazon, Ubisoft, EA...) avec la
#      classification PEGI qu'il a telechargee.
#
#  Les resultats sont mis en cache dans nfc-biblio-cache.json, a cote
#  du module ; le bouton « Actualiser la bibliotheque » du generateur
#  relance le scan (les nouveaux achats apparaissent alors).
#
#  Journal : %TEMP%\nfc.log
# =====================================================================

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

import nfc_contexte
import nfc_pixabay

try:
    import winreg
except ImportError:
    winreg = None

DOSSIER = Path(__file__).resolve().parent
NFC_CONFIG = DOSSIER / "nfc.json"
CACHE = DOSSIER / "nfc-biblio-cache.json"
LOG_PATH = Path(os.environ.get("TEMP", ".")) / "nfc.log"

DUREE_CACHE = timedelta(hours=24)
MAX_NOMS_FAMILLE = 150          # noms resolves par actualisation (API boutique)
DELAI_ENTRE_REQUETES = 0.3      # secondes, politesse envers la boutique Steam

# Plugins officiels Playnite (quand le jeu n'a pas de bibliotheque/source nommee)
PLUGINS_PLAYNITE = {
    "7e4fbb5e-2ae3-48d4-8ba0-6b30e7a4e287": "Xbox",
    "00000002-dbd1-46c6-b5d0-b1ba559d10e4": "Epic",
    "cb91dfc9-b977-43bf-8e70-55f46e410fab": "Steam",
    "aebe8b7c-6dc3-4a66-af31-e7375c6b5e9e": "GOG",
    "402674cd-4af6-4886-b6ec-0e695bfa0688": "Battle.net",
    "c2f038e5-8b92-4877-91f1-da9094155fc5": "PlayStation",
    "85dd7072-2f20-4e76-a007-41035e390724": "Ubisoft Connect",
}


def log(message: str) -> None:
    try:
        with LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(f"{datetime.now():%H:%M:%S}  [biblio] {message}\n")
    except Exception:
        pass


def _requete(url: str, timeout: int = 20, cookie: str = "") -> bytes:
    """Requete GET simple ; erreur claire en cas de probleme."""
    entetes = {"User-Agent": "Mozilla/5.0 (Ziskbit)"}
    if cookie:
        entetes["Cookie"] = cookie
    demande = urllib.request.Request(url, headers=entetes)
    with urllib.request.urlopen(demande, timeout=timeout) as reponse:
        return reponse.read()


# ---------------------------------------------------------------------
#  Configuration Steam (dans nfc.json)
# ---------------------------------------------------------------------
def lire_config_steam() -> dict:
    try:
        with NFC_CONFIG.open("r", encoding="utf-8-sig") as fh:
            config = json.load(fh)
    except (OSError, json.JSONDecodeError):
        return {}
    return {cle: str(config.get(cle, "") or "") for cle in
            ("steam_api_key", "steam_id", "steam_session_token")}


def sauver_config_steam(valeurs: dict) -> None:
    """Fusionne les cles Steam dans nfc.json (le cree minimal s'il manque)."""
    config: dict = {}
    if NFC_CONFIG.exists():
        try:
            with NFC_CONFIG.open("r", encoding="utf-8-sig") as fh:
                config = json.load(fh)
        except (OSError, json.JSONDecodeError):
            config = {}
    config.update(valeurs)
    with NFC_CONFIG.open("w", encoding="utf-8") as fh:
        json.dump(config, fh, indent=2, ensure_ascii=False)


def steamid_detecte() -> str:
    """SteamID64 du dernier compte connecte sur ce PC (loginusers.vdf)."""
    if winreg is None:
        return ""
    for cle in (r"Software\Valve\Steam", r"SOFTWARE\WOW6432Node\Valve\Steam"):
        try:
            racine = winreg.HKEY_CURRENT_USER if cle.startswith("Software\\Valve") else winreg.HKEY_LOCAL_MACHINE
            with winreg.OpenKey(racine, cle) as k:
                valeur, _t = winreg.QueryValueEx(k, "SteamPath")
            base = Path(valeur)
        except OSError:
            continue
        fichier = base / "config" / "loginusers.vdf"
        if not fichier.is_file():
            continue
        try:
            texte = fichier.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        meilleur, date_max = "", -1
        for bloc in re.findall(r'"(\d{17})"\s*\{(.*?)\n\t\}', texte, re.S):
            m = re.search(r'"Timestamp"\s+"(\d+)"', bloc[1])
            date = int(m.group(1)) if m else 0
            if date >= date_max:
                meilleur, date_max = bloc[0], date
        if meilleur:
            return meilleur
        m = re.search(r'"(\d{17})"', texte)
        if m:
            return m.group(1)
    return ""


# ---------------------------------------------------------------------
#  Steam : jeux possedes (API Web, cle gratuite)
# ---------------------------------------------------------------------
def jeux_possedes_steam(cle_api: str, steam_id: str) -> list[dict]:
    """Jeux possedes via IPlayerService/GetOwnedGames, tri par nom."""
    if not cle_api or not steam_id:
        raise RuntimeError("Il manque la cle API Steam ou le SteamID "
                           "(bouton « Configurer Steam » du generateur).")
    url = ("https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/"
           f"?key={urllib.parse.quote(cle_api)}&steamid={steam_id}"
           "&include_played_free_games=1&include_free_games=1&format=json")
    try:
        donnees = json.loads(_requete(url).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise RuntimeError("La cle API Steam est refusee (403) : "
                               "verifie-la dans « Configurer Steam ».") from exc
        raise RuntimeError(f"L'API Steam a repondu HTTP {exc.code}.") from exc
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise RuntimeError("Steam est injoignable ou a repondu n'importe quoi ; "
                           "reessaie plus tard.") from exc
    jeux = (donnees.get("response") or {}).get("games") or []
    return [{"nom": j.get("name", f"AppID {j.get('appid')}"),
             "appid": str(j.get("appid", "")),
             "minutes": int(j.get("playtime_forever", 0))}
            for j in jeux if j.get("appid")]


# ---------------------------------------------------------------------
#  Steam : famille et licences (jeton de session du navigateur)
# ---------------------------------------------------------------------
def _jeton_api(jeton_session: str) -> str:
    """Extrait le jeton d'acces du cookie steamLoginSecure (id%7C%7Cjeton)."""
    brut = urllib.parse.unquote(jeton_session.strip().strip('"'))
    morceaux = brut.split("||", 1)
    if len(morceaux) == 2 and len(morceaux[1]) > 40:
        return morceaux[1]
    if brut.count(".") == 2 and len(brut) > 60:   # deja un JWT
        return brut
    raise RuntimeError("Le jeton de session colle n'a pas l'allure attendue : "
                       "copie la valeur complete du cookie steamLoginSecure.")


def famille_steam(jeton_session: str) -> tuple[list[str], int | None]:
    """AppIDs partagés par le groupe famille + nombre de licences du compte.

    Renvoie ([appids], licences) ; licences vaut None si inconnu.
    """
    jeton = _jeton_api(jeton_session)
    enc = urllib.parse.quote(jeton)

    url = ("https://api.steampowered.com/IFamilyGroupsService/GetFamilyGroupForUser/v1/"
           f"?access_token={enc}")
    try:
        donnees = json.loads(_requete(url).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError("Steam a refuse le jeton de session (famille) : "
                           "recolle un cookie steamLoginSecure frais dans "
                           "« Configurer Steam ».") from exc
    reponse = donnees.get("response") or {}
    groupes = reponse.get("family_groupids") or []
    if not groupes:
        return [], None

    url = ("https://api.steampowered.com/IFamilyGroupsService/GetSharedLibraryApps/v1/"
           f"?access_token={enc}&family_groupid={groupes[0]}"
           "&include_own=false&include_excluded=false&include_free=true")
    try:
        donnees = json.loads(_requete(url).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError("Steam a refuse la liste des jeux partages : "
                           "recolle un cookie steamLoginSecure frais.") from exc
    apps = (donnees.get("response") or {}).get("apps") or []
    appids = [str(a.get("appid")) for a in apps if a.get("appid")]
    return appids, _nombre_licences(jeton_session)


def _nombre_licences(jeton_session: str) -> int | None:
    """Nombre de licences du compte, page steamcommunity (cookie requis)."""
    cookie = f"steamLoginSecure={jeton_session.strip().strip(chr(34))}"
    try:
        page = _requete("https://steamcommunity.com/my/licenses", timeout=25,
                        cookie=cookie).decode("utf-8", "replace")
    except Exception as exc:
        log(f"page licences inaccessible : {exc}")
        return None
    n = len(re.findall(r'class="license_name"|class="license_delete_line"', page))
    return n or None


def noms_steam(appids: list[str], deja_connu: dict[str, str] | None = None) -> dict[str, str]:
    """Resout des noms de jeux via l'endpoint public de la boutique.

    Une requete par jeu inconnu (l'API n'accepte qu'un appid a la fois) ;
    limite a MAX_NOMS_FAMILLE par appel pour ne pas saturer.
    """
    noms: dict[str, str] = dict(deja_connu or {})
    faites = 0
    for appid in appids:
        if appid in noms:
            continue
        if faites >= MAX_NOMS_FAMILLE:
            break
        faites += 1
        try:
            donnees = json.loads(_requete(
                f"https://store.steampowered.com/api/appdetails?appids={appid}&l=french",
                timeout=15).decode("utf-8"))
            bloc = donnees.get(appid) or {}
            if bloc.get("success") and bloc.get("data"):
                noms[appid] = bloc["data"].get("name", f"AppID {appid}")
        except Exception as exc:
            log(f"nom de {appid} introuvable : {exc}")
        time.sleep(DELAI_ENTRE_REQUETES)
    return noms


def classification_steam(appid: str, cache: dict | None = None) -> dict:
    """Classification de la boutique Steam (PEGI, age, descripteurs), FR."""
    if cache is not None and appid in (cache.get("classifications") or {}):
        return cache["classifications"][appid]
    resultat: dict = {}
    try:
        donnees = json.loads(_requete(
            f"https://store.steampowered.com/api/appdetails?appids={appid}&l=french",
            timeout=15).decode("utf-8"))
        bloc = (donnees.get(appid) or {})
        if bloc.get("success") and bloc.get("data"):
            data = bloc["data"]
            pegi = (data.get("ratings") or {}).get("pegi") or {}
            resultat = {
                "pegi": str(pegi.get("rating", "")) or None,
                "age": data.get("required_age") or 0,
                "descripteurs": (data.get("content_descriptors") or {}).get("notes") or None,
            }
            if cache is not None:
                cache.setdefault("classifications", {})[appid] = resultat
    except Exception as exc:
        log(f"classification de {appid} introuvable : {exc}")
    return resultat


# ---------------------------------------------------------------------
#  Playnite : toutes les bibliotheques qu'il connait
# ---------------------------------------------------------------------
def playnite_disponible() -> bool:
    return (Path(os.environ.get("APPDATA", "")) / "Playnite" / "library" / "games.db").is_file()


def jeux_playnite() -> list[dict]:
    """Jeux connus de Playnite via son export (script PowerShell frere).

    Renvoie [{nom, source, game_id, installe, pegi}] tri par nom ;
    [] si Playnite n'est pas installe.
    """
    if not playnite_disponible():
        return []
    script = DOSSIER / "nfc-playnite-export.ps1"
    if not script.is_file():
        raise RuntimeError(f"Script d'export Playnite introuvable : {script}")
    powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "SysWOW64" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    if not powershell.is_file():
        powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    try:
        resultat = subprocess.run(
            [str(powershell), "-NoProfile", "-ExecutionPolicy", "Bypass",
             "-File", str(script)],
            capture_output=True, timeout=120,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("L'export Playnite a mis trop de temps (plus de 2 min) : "
                           "lance Playnite une fois, puis reessaie.") from exc
    if resultat.returncode != 0:
        detail = resultat.stderr.decode("utf-8", "replace").strip()
        log(f"export Playnite en echec : {detail[:500]}")
        raise RuntimeError("L'export Playnite a echoue : ferme Playnite "
                           "et reessaie (un message detaille est dans le "
                           "journal %TEMP%\\nfc.log).")
    try:
        jeux = json.loads(resultat.stdout.decode("utf-8-sig"))
    except json.JSONDecodeError as exc:
        log(f"export Playnite illisible : {resultat.stdout[:300]!r}")
        raise RuntimeError("L'export Playnite a repondu quelque chose "
                           "d'inattendu.") from exc
    return sorted(jeux, key=lambda j: str(j.get("nom", "")).casefold())


# ---------------------------------------------------------------------
#  Cache + actualisation
# ---------------------------------------------------------------------
def lire_cache() -> dict:
    try:
        with CACHE.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def sauver_cache(cache: dict) -> None:
    try:
        with CACHE.open("w", encoding="utf-8") as fh:
            json.dump(cache, fh, indent=1, ensure_ascii=False)
    except OSError as exc:
        log(f"Cache non sauvegarde : {exc}")


def cache_frais(cache: dict) -> bool:
    horodatage = cache.get("horodatage")
    if not horodatage:
        return False
    try:
        return datetime.fromisoformat(horodatage) > datetime.now() - DUREE_CACHE
    except ValueError:
        return False


def actualiser(avancement=None) -> tuple[str, list[str]]:
    """Relance tous les scans possibles et reecrit le cache.

    Renvoie (resume pour l'utilisateur, liste des problemes).
    """
    config = lire_config_steam()
    cache = lire_cache()
    erreurs: list[str] = []
    resume: list[str] = []

    possedes: list[dict] = []
    try:
        possedes = jeux_possedes_steam(config.get("steam_api_key", ""),
                                       config.get("steam_id", ""))
        resume.append(f"Steam : {len(possedes)} jeux possedes")
    except RuntimeError as exc:
        erreurs.append(str(exc))

    famille_appids: list[str] = []
    licences = cache.get("licences")
    jeton = config.get("steam_session_token", "")
    if jeton:
        try:
            famille_appids, licences = famille_steam(jeton)
            resume.append(f"Famille Steam : {len(famille_appids)} jeux partages")
            if licences:
                resume.append(f"{licences} licences sur le compte Steam")
        except RuntimeError as exc:
            erreurs.append(str(exc))

    try:
        playnite = jeux_playnite()
        if playnite or playnite_disponible():
            resume.append(f"Playnite : {len(playnite)} jeux (toutes bibliotheques)")
    except RuntimeError as exc:
        erreurs.append(str(exc))
        playnite = cache.get("playnite") or []

    # Noms des jeux famille absents des jeux possedes (API boutique, lent)
    connus = {p["appid"]: p["nom"] for p in possedes}
    connus.update({k: v for k, v in (cache.get("noms_famille") or {}).items()})
    inconnus = [a for a in famille_appids if a not in connus]
    noms = noms_steam(inconnus, connus)
    if famille_appids and len(noms) < len(famille_appids):
        reste = len(famille_appids) - len(noms)
        resume.append(f"{reste} noms de jeux famille restent a chercher : "
                      "relance « Actualiser » plus tard.")

    cache.update({
        "horodatage": datetime.now().isoformat(timespec="seconds"),
        "steam_possedes": possedes,
        "steam_famille": [{"appid": a, "nom": noms.get(a, f"AppID {a}")}
                          for a in famille_appids],
        "noms_famille": {a: noms[a] for a in famille_appids if a in noms},
        "licences": licences,
        "playnite": playnite,
    })
    sauver_cache(cache)
    log("Actualisation biblio : " + " | ".join(resume) +
        (" | ERREURS : " + " ; ".join(erreurs) if erreurs else ""))
    return " ; ".join(resume) if resume else "Rien a scanner : configure Steam ou installe Playnite.", erreurs


def jeux_pour_choix() -> list[dict]:
    """Liste fusionnee pour le dialogue de choix du generateur.

    Chaque entree : {nom, source, type_action, appid|aumid|game_id,
    installe, pegi}.
    """
    cache = lire_cache()
    entrees: list[dict] = []
    vus: set[str] = set()

    for p in cache.get("steam_possedes") or []:
        entrees.append({"nom": p.get("nom", ""), "source": "Steam",
                        "type_action": "steam", "appid": p.get("appid", ""),
                        "installe": None, "pegi": ""})
        vus.add(p.get("appid", ""))
    for p in cache.get("steam_famille") or []:
        if p.get("appid") in vus:
            continue
        entrees.append({"nom": p.get("nom", ""), "source": "Famille Steam",
                        "type_action": "steam", "appid": p.get("appid", ""),
                        "installe": None, "pegi": ""})
        vus.add(p.get("appid", ""))

    for j in cache.get("playnite") or []:
        source = j.get("source") or "Playnite"
        game_id = str(j.get("game_id", ""))
        pegi = str(j.get("pegi") or "")
        famille = "Family" in source
        libelle_source = "Famille Steam" if famille else source

        if re.fullmatch(r"\d+", game_id) and source.startswith("Steam"):
            if game_id in vus:
                # deja vu via l'API Steam : on recupere juste installé/PEGI
                for e in entrees:
                    if e.get("appid") == game_id:
                        if j.get("installe"):
                            e["installe"] = True
                        if pegi:
                            e["pegi"] = pegi
                        break
                continue
            entrees.append({"nom": j.get("nom", ""), "source": libelle_source,
                            "type_action": "steam", "appid": game_id,
                            "installe": bool(j.get("installe")), "pegi": pegi})
            vus.add(game_id)
        elif source == "Xbox" or ("_" in game_id and "." in game_id):
            # GameId Playnite Xbox = PFN (Editeur.Jeu_xxxx) -> AUMID = PFN!App
            aumid = f"{game_id}!App" if "!" not in game_id else game_id
            entrees.append({"nom": j.get("nom", ""), "source": source,
                            "type_action": "xbox", "aumid": aumid,
                            "installe": bool(j.get("installe")), "pegi": pegi})
        else:
            entrees.append({"nom": j.get("nom", ""), "source": source,
                            "type_action": "url",
                            "game_id": game_id,
                            "url": f"playnite://playnite/startgame/{game_id}",
                            "installe": bool(j.get("installe")), "pegi": pegi})
    return entrees


# ---------------------------------------------------------------------
#  Jaquettes des jeux (affichees sur la page du telephone)
# ---------------------------------------------------------------------
def _donnees_jaquette_steam(appid: str, timeout: int = 8) -> bytes | None:
    """Image de jaquette d'un jeu Steam connu, ou None.

    Portrait 600x900 (jaquette de bibliotheque), sinon banniere 460x215
    pour les vieux jeux sans portrait.
    """
    if not re.fullmatch(r"\d+", appid or ""):
        return None
    for url in (f"https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/library_600x900.jpg",
                f"https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/header.jpg"):
        try:
            return _requete(url, timeout=timeout)
        except Exception:
            continue
    return None


def _appid_steam_par_nom(nom: str, timeout: int = 8) -> str:
    """Appid du premier resultat d'une recherche du nom sur la boutique Steam."""
    if not nom:
        return ""
    try:
        url = ("https://store.steampowered.com/api/storesearch/?term="
               + urllib.parse.quote(nom) + "&l=french&cc=FR")
        donnees = json.loads(_requete(url, timeout=timeout).decode("utf-8", "replace"))
        items = donnees.get("items") or []
        return str(items[0].get("id", "")) if items else ""
    except Exception:
        return ""


def enregistrer_jaquette(nom_action: str, donnees: bytes) -> Path | None:
    """Ecrit des donnees image comme jaquette de l'action (PNG si Pillow).

    Renvoie le chemin ecrit, ou None. Sans Pillow, les donnees brutes
    sont gardees telles quelles (JPEG Steam, PNG ou ICO) : le
    navigateur du telephone les affiche quand meme.
    """
    dossier = DOSSIER / "disquettes" / nom_action
    try:
        dossier.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        log(f"Jaquette '{nom_action}' : dossier impossible ({exc})")
        return None
    try:
        from PIL import Image
        with Image.open(io.BytesIO(donnees)) as image:
            image.save(dossier / "jaquette.png")
        chemin = dossier / "jaquette.png"
    except Exception:
        chemin = dossier / "jaquette.jpg"
        try:
            chemin.write_bytes(donnees)
        except OSError as exc:
            log(f"Jaquette '{nom_action}' non enregistree : {exc}")
            return None
    log(f"Jaquette enregistree pour '{nom_action}' : {chemin.name}")
    return chemin


def telecharger_jaquette(nom_action: str, nom_jeu: str = "",
                         appid: str = "", timeout: int = 8) -> Path | None:
    """Enregistre la jaquette du jeu dans disquettes/<nom_action>/.

    Sources, dans l'ordre : jaquette Steam de l'appid, sinon premier
    resultat d'une recherche du nom sur la boutique Steam (couvre aussi
    les jeux GOG, Epic, Amazon... passes par Playnite). Convertit en PNG
    avec Pillow ; sans Pillow, garde le JPEG d'origine, que le telephone
    affiche pareil. Renvoie le chemin ecrit, ou None (jamais d'erreur
    bloquante : la jaquette est un plus, pas une condition).
    """
    donnees = _donnees_jaquette_steam(appid, timeout=timeout)
    if donnees is None and nom_jeu:
        donnees = _donnees_jaquette_steam(_appid_steam_par_nom(nom_jeu, timeout=timeout),
                                          timeout=timeout)
    if donnees is None:
        return None
    return enregistrer_jaquette(nom_action, donnees)


# ---------------------------------------------------------------------
#  Pictogrammes des programmes et des liens web
# ---------------------------------------------------------------------
def _icone_exe(chemin_exe: str, taille: int = 256) -> bytes | None:
    """Icone integree d'un programme Windows, en PNG (via l'API Windows).

    PrivateExtractIconsW recupere la grande icone (256 px si le programme
    en embarque une), GetDIBits lit les pixels ; Pillow recompose l'image.
    Renvoie None si le fichier n'a pas d'icone ou si Pillow manque.
    """
    if os.name != "nt" or not chemin_exe:
        return None
    try:
        from PIL import Image
    except Exception:
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class ICONINFO(ctypes.Structure):
            _fields_ = [("fIcon", wintypes.BOOL), ("xHotspot", wintypes.DWORD),
                        ("yHotspot", wintypes.DWORD), ("hbmMask", wintypes.HBITMAP),
                        ("hbmColor", wintypes.HBITMAP)]

        class BITMAP(ctypes.Structure):
            _fields_ = [("bmType", wintypes.LONG), ("bmWidth", wintypes.LONG),
                        ("bmHeight", wintypes.LONG), ("bmWidthBytes", wintypes.LONG),
                        ("bmPlanes", wintypes.WORD), ("bmBitsPixel", wintypes.WORD),
                        ("bmBits", ctypes.c_void_p)]

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
                        ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                        ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                        ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                        ("biClrImportant", wintypes.DWORD)]

        class BITMAPINFO(ctypes.Structure):
            _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]

        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        # Prototypes obligatoires : sans argtypes, ctypes convertit les
        # handles 64 bits (HDC, HBITMAP...) en int 32 bits -> OverflowError.
        user32.GetDC.restype = wintypes.HDC
        user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
        gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT,
                                    wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p,
                                    wintypes.UINT]
        gdi32.GetObjectW.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p]
        gdi32.DeleteObject.argtypes = [wintypes.HANDLE]
        user32.GetIconInfo.argtypes = [wintypes.HICON, ctypes.POINTER(ICONINFO)]
        user32.DestroyIcon.argtypes = [wintypes.HICON]
        user32.PrivateExtractIconsW.argtypes = [wintypes.LPCWSTR, ctypes.c_int,
                                                ctypes.c_int, ctypes.c_int,
                                                ctypes.POINTER(wintypes.HICON),
                                                ctypes.POINTER(wintypes.UINT),
                                                wintypes.UINT, wintypes.UINT]

        hicons = (wintypes.HICON * 1)()
        identifiants = (wintypes.UINT * 1)()
        nombre = user32.PrivateExtractIconsW(str(chemin_exe), 0, taille, taille,
                                             hicons, identifiants, 1, 0)
        if nombre == 0:
            return None
        info = ICONINFO()
        if not user32.GetIconInfo(hicons[0], ctypes.byref(info)):
            user32.DestroyIcon(hicons[0])
            return None
        try:
            if not info.hbmColor:
                return None  # icone monochrome : on laisse tomber
            bmp = BITMAP()
            if not gdi32.GetObjectW(info.hbmColor, ctypes.sizeof(bmp), ctypes.byref(bmp)):
                return None
            largeur, hauteur = bmp.bmWidth, bmp.bmHeight
            entete = BITMAPINFO()
            entete.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            entete.bmiHeader.biWidth = largeur
            entete.bmiHeader.biHeight = -hauteur    # ligne du haut d'abord
            entete.bmiHeader.biPlanes = 1
            entete.bmiHeader.biBitCount = 32
            entete.bmiHeader.biCompression = 0      # BI_RGB
            tampon = ctypes.create_string_buffer(largeur * hauteur * 4)
            hdc = user32.GetDC(None)
            try:
                lues = gdi32.GetDIBits(hdc, info.hbmColor, 0, hauteur,
                                       tampon, ctypes.byref(entete), 0)
            finally:
                user32.ReleaseDC(None, hdc)
            if lues == 0:
                return None
            image = Image.frombytes("RGBA", (largeur, hauteur),
                                    tampon.raw, "raw", "BGRA")
            # Beaucoup d'icones n'ont pas de canal alpha (tout a 0) :
            # l'opacite est alors dans le masque monochrome hbmMask
            # (bit = 0 -> pixel opaque). Sans ca, l'icone ressort vide.
            try:
                if image.getchannel("A").getextrema()[1] == 0 and info.hbmMask:
                    bmp_masque = BITMAP()
                    if gdi32.GetObjectW(info.hbmMask, ctypes.sizeof(bmp_masque),
                                        ctypes.byref(bmp_masque)):
                        mh, mw = bmp_masque.bmHeight, bmp_masque.bmWidth
                        mots = (mw + 31) // 32           # lignes alignees 32 bits
                        entete_m = BITMAPINFOHEADER()
                        entete_m.biSize = ctypes.sizeof(BITMAPINFOHEADER)
                        entete_m.biWidth = mw
                        entete_m.biHeight = -mh
                        entete_m.biPlanes = 1
                        entete_m.biBitCount = 1
                        entete_m.biCompression = 0
                        tampon_m = ctypes.create_string_buffer(mots * 4 * mh)
                        # DC frais : celui de la lecture couleur a deja
                        # ete relache (ReleaseDC), GetDIBits echouerait.
                        hdc_m = user32.GetDC(None)
                        try:
                            lues_m = gdi32.GetDIBits(
                                hdc_m, info.hbmMask, 0, mh, tampon_m,
                                ctypes.byref(entete_m), 0)
                        finally:
                            user32.ReleaseDC(None, hdc_m)
                        if lues_m:
                            points = image.load()
                            for y in range(min(hauteur, mh)):
                                ligne = tampon_m.raw[y * mots * 4:(y + 1) * mots * 4]
                                for x in range(min(largeur, mw)):
                                    if not (ligne[x >> 3] >> (7 - (x & 7))) & 1:
                                        points[x, y] = points[x, y][:3] + (255,)
            except Exception as exc:
                log(f"Masque d'icone de '{chemin_exe}' : {exc}")
            sortie = io.BytesIO()
            image.save(sortie, "PNG")
            return sortie.getvalue()
        finally:
            gdi32.DeleteObject(info.hbmMask)
            gdi32.DeleteObject(info.hbmColor)
            user32.DestroyIcon(hicons[0])
    except Exception as exc:
        log(f"Icône de '{chemin_exe}' impossible : {exc}")
        return None


def _premier_exe(run) -> str:
    """Chemin du premier programme executable d'une action, sinon ''."""
    if not isinstance(run, list):
        return ""
    for element in run:
        candidat = str(element).strip().strip('"')
        if not candidat:
            continue
        chemin = Path(candidat)
        if not chemin.is_absolute():
            chemin = Path(shutil.which(candidat) or "")
        if chemin.suffix.lower() == ".exe" and chemin.is_file():
            return str(chemin)
    return ""


def picto_depuis_favicon(url: str, timeout: int = 8) -> bytes | None:
    """Icone d'un site web (favicon), en bytes, ou None."""
    domaine = urllib.parse.urlparse(url).netloc.split("@")[-1]
    if not domaine:
        return None
    modeles = ("https://www.google.com/s2/favicons?domain={d}&sz=128",
               "https://icons.duckduckgo.com/ip3/{d}.ico")
    for modele in modeles:
        try:
            donnees = _requete(modele.format(d=urllib.parse.quote(domaine)),
                               timeout=timeout)
        except Exception:
            continue
        if not donnees or len(donnees) < 100:
            continue
        try:
            from PIL import Image
            with Image.open(io.BytesIO(donnees)) as image:
                if max(image.size) < 32:
                    continue    # icone par defaut 16 px : pas utile
        except Exception:
            continue
        return donnees
    return None


def _couleur_sombre(couleur, facteur: float):
    """Teinte une couleur RGB en la fonçant pour un fond de couverture."""
    return tuple(max(0, min(255, round(c * facteur))) for c in couleur[:3])


def _fond_couverture(accent, accent_secondaire, source=None, photo=None):
    """Fond 600x900 : photo Pixabay ou dégradé, ambient et halos."""
    from PIL import Image, ImageDraw, ImageFilter
    if photo is not None:
        # Recadrage vertical, couleur renforcée puis voile nuit : le fond
        # reste expressif sans compromettre les pictos et les titres blancs.
        from PIL import ImageEnhance, ImageOps
        toile = ImageOps.fit(photo.convert("RGB"), (600, 900), Image.LANCZOS)
        toile = ImageEnhance.Color(toile).enhance(1.18)
        toile = ImageEnhance.Brightness(toile).enhance(.68)
        toile = toile.filter(ImageFilter.GaussianBlur(1.2))
        voile = Image.new("RGBA", toile.size, (7, 9, 18, 65))
        toile = Image.alpha_composite(toile.convert("RGBA"), voile).convert("RGB")
    else:
        haut = (15, 17, 27)
        bas = _couleur_sombre(accent_secondaire, .30)
        toile = Image.new("RGB", (600, 900))
        dessin = ImageDraw.Draw(toile)
        for y in range(900):
            part = y / 899
            couleur = tuple(round(haut[i] + (bas[i] - haut[i]) * part)
                            for i in range(3))
            dessin.line([(0, y), (600, y)], fill=couleur)
    if source is not None:
        # Ambient issu de l'icône : flou large, assombri puis voilé,
        # pour donner de la profondeur sans nuire à la lisibilité.
        from PIL import ImageEnhance, ImageOps
        source_rgba = source.convert("RGBA")
        fond_source = Image.new("RGBA", source_rgba.size, tuple(accent) + (255,))
        fond_source.alpha_composite(source_rgba)
        ambient = ImageOps.fit(fond_source.convert("RGB"), (600, 900), Image.LANCZOS)
        ambient = ambient.filter(ImageFilter.GaussianBlur(55))
        ambient = ImageEnhance.Brightness(ambient).enhance(.42).convert("RGBA")
        ambient.putalpha(95)
        toile = Image.alpha_composite(toile.convert("RGBA"), ambient)
    # Halo calculé en demi-résolution puis agrandi : doux et peu coûteux.
    halo = Image.new("RGBA", (300, 450), (0, 0, 0, 0))
    dessin_halo = ImageDraw.Draw(halo)
    for cx, cy, rayon, couleur, alpha in (
            (70, 105, 150, accent, 34),
            (250, 335, 170, accent_secondaire, 28),
            (150, 210, 100, accent, 38)):
        dessin_halo.ellipse((cx - rayon, cy - rayon, cx + rayon, cy + rayon),
                            fill=tuple(couleur) + (alpha,))
    halo = halo.filter(ImageFilter.GaussianBlur(45)).resize((600, 900), Image.LANCZOS)
    toile = Image.alpha_composite(toile.convert("RGBA"), halo)
    grille = Image.new("RGBA", toile.size, (0, 0, 0, 0))
    dessin_grille = ImageDraw.Draw(grille)
    for x in range(0, 600, 60):
        dessin_grille.line((x, 0, x, 900), fill=(255, 255, 255, 9), width=1)
    for y in range(0, 900, 60):
        dessin_grille.line((0, y, 600, y), fill=(255, 255, 255, 9), width=1)
    for x in range(-900, 600, 120):
        dessin_grille.line((x, 900, x + 900, 0), fill=(255, 255, 255, 6), width=1)
    return Image.alpha_composite(toile, grille)


_PHOTO_AUTO = object()


def _photo_fond(nom_action: str, categorie: str | None = None,
                variante: int | None = None, chemin=_PHOTO_AUTO):
    """Ouvre un fond déjà en cache, sans réseau sur le chemin NFC synchrone."""
    try:
        if chemin is _PHOTO_AUTO:
            chemin = nfc_pixabay.chemin_fond(
                nom_action, categorie, variante, resau=False)
    except Exception as exc:
        log(f"recherche de fond Pixabay impossible : {exc}")
        return None
    if chemin is None:
        return None
    try:
        from PIL import Image
        with Image.open(chemin) as image:
            return image.convert("RGB")
    except Exception as exc:
        log(f"fond Pixabay illisible : {exc}")
        return None


def _decouper_nom(nom: str, max_car: int = 24):
    """Deux lignes maximum pour le nom sur une couverture."""
    nom = str(nom or "Action").strip().replace("-", " ").replace("_", " ")
    if len(nom) <= max_car:
        return [nom or "Action"]
    if " " in nom:
        milieu = len(nom) // 2
        coupures = [i for i, c in enumerate(nom) if c == " "]
        if coupures:
            coupe = min(coupures, key=lambda i: abs(i - milieu))
            return [nom[:coupe], nom[coupe + 1:]]
    return [nom[:max_car - 1] + "…"]


def _finaliser_couverture(toile, nom_action: str, type_action: str, accent,
                          categorie: str | None = None,
                          credit_pixabay: bool = False):
    """Ajoute la marque, le type et le nom commun à toutes les couvertures."""
    from PIL import Image, ImageDraw
    calque = Image.new("RGBA", toile.size, (0, 0, 0, 0))
    dessin = ImageDraw.Draw(calque)
    dessin.rounded_rectangle((42, 38, 188, 78), radius=20,
                             fill=(255, 255, 255, 20),
                             outline=(255, 255, 255, 42), width=1)
    dessin.text((60, 49), "ZISKBIT", font=_police(20), fill=(255, 255, 255, 220))
    libelles = {"steam": "JEU STEAM", "xbox": "XBOX / STORE",
                "url": "LIEN WEB", "script": "PROGRAMME", "exe": "PROGRAMME"}
    libelles_contexte = {"cours": "COURS", "photos": "PHOTOS",
                         "lumiere": "LUMIÈRE", "ecrans": "ÉCRANS",
                         "musique": "MUSIQUE", "plex": "PLEX"}
    libelle = libelles_contexte.get(categorie) or libelles.get(type_action, "ACTION")
    police_type = _police(20)
    boite = dessin.textbbox((0, 0), libelle, font=police_type)
    dessin.text((558 - (boite[2] - boite[0]), 49), libelle,
                font=police_type, fill=tuple(accent) + (230,))
    lignes = _decouper_nom(nom_action)
    police_nom = _police(42)
    y = 690 if len(lignes) == 1 else 650
    for ligne in lignes:
        boite = dessin.textbbox((0, 0), ligne, font=police_nom)
        x = (600 - (boite[2] - boite[0])) // 2 - boite[0]
        dessin.text((x + 2, y + 3), ligne, font=police_nom, fill=(0, 0, 0, 100))
        dessin.text((x, y), ligne, font=police_nom, fill=(255, 255, 255, 245))
        y += 52
    dessin.line((250, 840, 350, 840), fill=tuple(accent) + (180,), width=3)
    if credit_pixabay:
        police_credit = _police(14)
        boite = dessin.textbbox((0, 0), "Fond : Pixabay", font=police_credit)
        dessin.text((558 - (boite[2] - boite[0]), 858), "Fond : Pixabay",
                    font=police_credit, fill=(255, 255, 255, 135))
    return Image.alpha_composite(toile, calque).convert("RGB")


def _dessiner_symbole(dessin, categorie: str, cx: float, cy: float,
                      taille: float, couleur) -> bool:
    """Dessine un picto vectoriel pour les catégories contextuelles."""
    if categorie not in nfc_contexte.CATEGORIES_SPECIFIQUES:
        return False
    t = taille
    epaisseur = max(3, int(t * .035))
    if categorie == "cours":
        points = [(cx - t * .48, cy - t * .08), (cx, cy - t * .36),
                  (cx + t * .48, cy - t * .08), (cx, cy + t * .20)]
        dessin.line(points + [points[0]], fill=couleur, width=epaisseur, joint="curve")
        dessin.line((cx - t * .25, cy + t * .05, cx - t * .25, cy + t * .30,
                     cx + t * .25, cy + t * .30, cx + t * .25, cy + t * .05),
                    fill=couleur, width=epaisseur)
        dessin.line((cx + t * .48, cy - t * .08, cx + t * .48, cy + t * .25),
                    fill=couleur, width=epaisseur)
    elif categorie == "photos":
        dessin.rounded_rectangle((cx - t * .46, cy - t * .28, cx + t * .46, cy + t * .32),
                                 radius=t * .08, outline=couleur, width=epaisseur)
        dessin.ellipse((cx - t * .22, cy - t * .16, cx + t * .22, cy + t * .28),
                       outline=couleur, width=epaisseur)
        dessin.rounded_rectangle((cx - t * .20, cy - t * .40, cx + t * .10, cy - t * .28),
                                 radius=t * .03, outline=couleur, width=epaisseur)
        dessin.ellipse((cx + t * .28, cy - t * .18, cx + t * .36, cy - t * .10),
                       fill=couleur)
    elif categorie == "lumiere":
        dessin.ellipse((cx - t * .28, cy - t * .42, cx + t * .28, cy + t * .14),
                       outline=couleur, width=epaisseur)
        dessin.line((cx - t * .14, cy + t * .14, cx - t * .14, cy + t * .32,
                     cx + t * .14, cy + t * .32, cx + t * .14, cy + t * .14),
                    fill=couleur, width=epaisseur)
        dessin.line((cx - t * .12, cy + t * .40, cx + t * .12, cy + t * .40),
                    fill=couleur, width=epaisseur)
        for x1, y1, x2, y2 in ((-.42, -.42, -.55, -.55), (.42, -.42, .55, -.55),
                               (-.48, 0, -.62, 0), (.48, 0, .62, 0)):
            dessin.line((cx + x1 * t, cy + y1 * t, cx + x2 * t, cy + y2 * t),
                        fill=couleur, width=epaisseur)
    elif categorie == "ecrans":
        dessin.rounded_rectangle((cx - t * .46, cy - t * .34, cx + t * .46, cy + t * .20),
                                 radius=t * .04, outline=couleur, width=epaisseur)
        dessin.line((cx, cy + t * .20, cx, cy + t * .38), fill=couleur, width=epaisseur)
        dessin.line((cx - t * .22, cy + t * .38, cx + t * .22, cy + t * .38),
                    fill=couleur, width=epaisseur)
    elif categorie == "musique":
        dessin.ellipse((cx - t * .38, cy + t * .12, cx - t * .10, cy + t * .36),
                       outline=couleur, width=epaisseur)
        dessin.ellipse((cx + t * .10, cy + t * .02, cx + t * .38, cy + t * .26),
                       outline=couleur, width=epaisseur)
        dessin.line((cx - t * .10, cy + t * .24, cx - t * .10, cy - t * .30,
                     cx + t * .38, cy - t * .40, cx + t * .38, cy + t * .14),
                    fill=couleur, width=epaisseur)
        dessin.line((cx - t * .10, cy - t * .12, cx + t * .38, cy - t * .22),
                    fill=couleur, width=epaisseur)
    elif categorie == "plex":
        dessin.rounded_rectangle((cx - t * .46, cy - t * .34, cx + t * .46, cy + t * .34),
                                 radius=t * .10, outline=couleur, width=epaisseur)
        dessin.polygon([(cx - t * .12, cy - t * .20), (cx + t * .26, cy),
                        (cx - t * .12, cy + t * .20)], fill=couleur)
    return True


def _composer_picto(donnees: bytes, nom_action: str = "",
                    type_action: str = "programme",
                    categorie: str | None = None, variante: int = 0,
                    photo_chemin=_PHOTO_AUTO) -> bytes | None:
    """Icône sur une couverture nuit arrondie, lisible en petit format.

    La couleur dominante de l'icône colore le halo ; le fond reste sombre
    pour être cohérent avec le panneau de bureau. Le nom et le type sont
    ajoutés quand l'action est connue.
    """
    try:
        from PIL import Image, ImageDraw, ImageFilter
        with Image.open(io.BytesIO(donnees)) as source:
            source.load()
            icone = source.convert("RGBA")
    except Exception as exc:
        log(f"Pictogramme impossible : {exc}")
        return None
    try:
        opaques = [(r, g, b) for r, g, b, a in icone.getdata() if a > 128]
        if not opaques:
            return None
        pas = max(1, len(opaques) // 500)
        echantillon = opaques[::pas]
        accent = tuple(sum(c[i] for c in echantillon) // len(echantillon)
                       for i in range(3))
        if max(accent) < 120:
            facteur = 120 / max(1, max(accent))
            accent = tuple(min(255, round(c * facteur)) for c in accent)
        accent_secondaire = accent
        if variante:
            base = int(hashlib.sha256(
                str(nom_action or "?").lower().encode("utf-8")).hexdigest(), 16)
            accent, accent_secondaire = _PALETTE_COUVERTURES[
                (base + variante) % len(_PALETTE_COUVERTURES)]
        photo = _photo_fond(nom_action, categorie, variante,
                            chemin=photo_chemin)
        toile = _fond_couverture(accent, accent_secondaire, icone, photo=photo)
        if max(icone.size) < 360:
            cote = min(360, max(icone.size) * 3)
            icone = icone.resize((cote, cote), Image.LANCZOS)
        else:
            icone.thumbnail((360, 360), Image.LANCZOS)
        marge = 32
        largeur_tuile = icone.width + marge * 2
        hauteur_tuile = icone.height + marge * 2
        x = (600 - largeur_tuile) // 2
        y = 150 + (420 - hauteur_tuile) // 2
        ombre = Image.new("RGBA", toile.size, (0, 0, 0, 0))
        ImageDraw.Draw(ombre).rounded_rectangle(
            (x + 8, y + 12, x + largeur_tuile + 8, y + hauteur_tuile + 12),
            radius=34, fill=(0, 0, 0, 110))
        ombre = ombre.filter(ImageFilter.GaussianBlur(16))
        toile = Image.alpha_composite(toile, ombre)
        calque = Image.new("RGBA", toile.size, (0, 0, 0, 0))
        dessin = ImageDraw.Draw(calque)
        dessin.rounded_rectangle((x, y, x + largeur_tuile, y + hauteur_tuile),
                                 radius=34, fill=(255, 255, 255, 32),
                                 outline=(255, 255, 255, 75), width=2)
        dessin.line((x + 34, y + 1, x + largeur_tuile - 34, y + 1),
                    fill=(255, 255, 255, 95), width=1)
        toile = Image.alpha_composite(toile, calque)
        toile.alpha_composite(icone, (x + marge, y + marge))
        toile = _finaliser_couverture(
            toile, nom_action, type_action, accent,
            credit_pixabay=photo is not None)
        sortie = io.BytesIO()
        toile.save(sortie, "PNG")
        return sortie.getvalue()
    except Exception as exc:
        log(f"Pictogramme impossible : {exc}")
        return None


# Programmes qui ne disent rien sur l'action : si un script lance
# python/wscript/powershell..., l'icone extraite serait celle de
# l'interpreteur (fenetre Python, cube wscript...) et non de l'action.
# Dans ce cas on genere une couverture lisible a la place.
_EXE_GENERIQUES = {
    "python", "pythonw", "py", "pyw",
    "wscript", "cscript", "cmd", "conhost",
    "powershell", "pwsh", "wt", "bash", "sh",
}


def _exe_generique(chemin_exe: str) -> bool:
    """Vrai si l'exe est un interpreteur/shell dont l'icone est generique."""
    if not chemin_exe:
        return True
    return Path(chemin_exe).stem.lower() in _EXE_GENERIQUES


# Couleurs (halo, seconde teinte) des couvertures generees : choisies
# selon le nom de l'action (stable : le meme nom donne toujours le
# meme visuel).
_PALETTE_COUVERTURES = [
    ((94, 96, 206), (44, 40, 104)),     # indigo
    ((56, 132, 222), (24, 58, 122)),    # bleu
    ((38, 166, 154), (16, 74, 70)),     # turquoise
    ((67, 160, 71), (22, 68, 26)),      # vert
    ((251, 140, 0), (130, 60, 0)),      # orange
    ((235, 77, 61), (120, 24, 16)),     # rouge
    ((236, 64, 122), (110, 22, 56)),    # rose
    ((142, 36, 170), (60, 12, 74)),     # violet
    ((121, 85, 72), (50, 32, 28)),      # brun
    ((69, 90, 100), (26, 36, 42)),      # ardoise
]


def _police(taille: int):
    """Police TrueType de Windows, avec repli sur la police par defaut."""
    from PIL import ImageFont
    for nom in ("segoeuib.ttf", "arialbd.ttf", "arial.ttf"):
        try:
            return ImageFont.truetype(nom, taille)
        except Exception:
            continue
    return ImageFont.load_default()


def _image_trop_sombre(donnees: bytes) -> bool:
    """Vrai si les pixels opaques de l'icône sont quasi noirs."""
    try:
        from PIL import Image
        with Image.open(io.BytesIO(donnees)) as image:
            rgba = image.convert("RGBA")
            opaques = [(r, g, b) for r, g, b, a in rgba.getdata() if a > 128]
        if not opaques:
            return True
        luminance = sum(.2126 * r + .7152 * g + .0722 * b
                        for r, g, b in opaques) / len(opaques)
        return luminance < 28
    except Exception:
        return False


def _couverture_lettre(nom_action: str, type_action: str = "programme",
                       categorie: str | None = None, variante: int = 0,
                       photo_chemin=_PHOTO_AUTO) -> bytes:
    """Couverture 600x900 : ambient, picto contextuel ou monogramme.

    Le même nom donne toujours le même visuel. Les catégories détectées
    ont un pictogramme dessiné ; les autres gardent un monogramme.
    """
    from PIL import Image, ImageDraw, ImageFilter
    nom = str(nom_action or "").strip().replace("-", " ").replace("_", " ")
    categorie = categorie or nfc_contexte.categorie_action(nom, {"type": type_action})
    cle = (nom or "?").lower().encode("utf-8")
    base = int(hashlib.sha256(cle).hexdigest(), 16)
    accent, accent_secondaire = _PALETTE_COUVERTURES[
        (base + variante) % len(_PALETTE_COUVERTURES)]
    photo = _photo_fond(nom, categorie, variante, chemin=photo_chemin)
    toile = _fond_couverture(accent, accent_secondaire, photo=photo)
    if categorie not in nfc_contexte.CATEGORIES_SPECIFIQUES:
        mots = [mot for mot in nom.split() if mot]
        if len(mots) >= 2:
            monogramme = (mots[0][0] + mots[1][0]).upper()
        else:
            monogramme = (nom[:1] or "?").upper()
        taille = 250 if len(monogramme) > 1 else 280
        police = _police(taille)
        dessin_temp = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
        while True:
            boite = dessin_temp.textbbox((0, 0), monogramme, font=police)
            if (boite[2] - boite[0] <= 280 and boite[3] - boite[1] <= 300) or taille <= 140:
                break
            taille -= 10
            police = _police(taille)
        x = 300 - (boite[2] - boite[0]) / 2 - boite[0]
        y = 375 - (boite[3] - boite[1]) / 2 - boite[1]
        # Halo du monogramme, puis tuile translucide et lettrage net.
        lueur = Image.new("RGBA", toile.size, (0, 0, 0, 0))
        ImageDraw.Draw(lueur).text((x, y), monogramme, font=police,
                                   fill=tuple(accent) + (150,))
        lueur = lueur.filter(ImageFilter.GaussianBlur(18))
        toile = Image.alpha_composite(toile, lueur)
    calque = Image.new("RGBA", toile.size, (0, 0, 0, 0))
    dessin = ImageDraw.Draw(calque)
    dessin.rounded_rectangle((142, 202, 458, 548), radius=42,
                             fill=(255, 255, 255, 28),
                             outline=(255, 255, 255, 70), width=2)
    dessin.line((176, 203, 424, 203), fill=(255, 255, 255, 95), width=1)
    if not _dessiner_symbole(dessin, categorie, 300, 375, 220,
                             (255, 255, 255, 245)):
        dessin.text((x + 3, y + 4), monogramme, font=police, fill=(0, 0, 0, 55))
        dessin.text((x, y), monogramme, font=police, fill=(255, 255, 255, 255))
    toile = Image.alpha_composite(toile, calque)
    toile = _finaliser_couverture(
        toile, nom, type_action, accent, categorie,
        credit_pixabay=photo is not None)
    sortie = io.BytesIO()
    toile.save(sortie, "PNG")
    return sortie.getvalue()


def _source_pour_propositions(nom_action: str, action: dict, type_action: str,
                              titre_recherche: str, categorie: str,
                              timeout: int):
    """Charge une seule fois la source commune aux six maquettes."""
    url = str(action.get("url", ""))
    if type_action in ("steam", "xbox") or (
            type_action == "url" and url.startswith("playnite://")):
        appid = str(action.get("appid", "")).strip() if type_action == "steam" else ""
        donnees = _donnees_jaquette_steam(appid, timeout=timeout)
        if donnees is None and titre_recherche:
            donnees = _donnees_jaquette_steam(
                _appid_steam_par_nom(titre_recherche, timeout=timeout),
                timeout=timeout)
        return donnees
    if type_action == "url":
        return picto_depuis_favicon(url, timeout=timeout)
    if categorie not in nfc_contexte.CATEGORIES_SPECIFIQUES:
        chemin_exe = _premier_exe(action.get("run"))
        if chemin_exe and not _exe_generique(chemin_exe):
            return _icone_exe(chemin_exe, taille=256)
    return None


def propositions_jaquettes(nom_action: str, action: dict, nombre: int = 6,
                           timeout: int = 8) -> list[bytes]:
    """Produit ``nombre`` maquettes complètes sans toucher au fichier courant.

    La source (jaquette de jeu, icône ou favicon) est commune ; les fonds
    Pixabay et les palettes changent d'une variante à l'autre. Sans source
    exploitable, six couvertures générées sont produites quand même.
    """
    if nombre <= 0:
        return []
    action = action if isinstance(action, dict) else {}
    type_action = str(action.get("type", "script") or "script").lower()
    titre = _titre_action(nom_action, action)
    categorie = nfc_contexte.categorie_action(nom_action, action)
    titre_recherche = titre.replace("-", " ").replace("_", " ")
    source = _source_pour_propositions(
        nom_action, action, type_action, titre_recherche, categorie, timeout)
    if source is not None and _image_trop_sombre(source):
        source = None
    try:
        photos = nfc_pixabay.propositions_fonds(nom_action, categorie, nombre)
    except Exception as exc:
        log(f"propositions Pixabay impossible : {exc}")
        photos = []
    resultat: list[bytes] = []
    for variante in range(nombre):
        photo_chemin = photos[variante % len(photos)] if photos else None
        donnees = None
        if source is not None:
            try:
                donnees = _composer_picto(
                    source, titre, type_action, categorie,
                    variante=variante, photo_chemin=photo_chemin)
            except Exception as exc:
                log(f"variante {variante + 1} impossible : {exc}")
        if donnees is None:
            donnees = _couverture_lettre(
                titre, type_action, categorie,
                variante=variante, photo_chemin=photo_chemin)
        resultat.append(donnees)
    return resultat


def _titre_action(nom_action: str, action: dict | None = None) -> str:
    """Nom lisible pour une couverture, sans changer l'identifiant technique."""
    return nfc_contexte.titre_action(nom_action, action)


def jaquette_action(nom_action: str, action: dict, timeout: int = 8) -> Path | None:
    """Jaquette ou pictogramme d'une action, selon son type.

    Jeux (steam, xbox, lien Playnite) : jaquette de la boutique Steam
    (appid direct, sinon recherche du nom). Programmes : icone extraite
    du fichier .exe, sauf interpreteur generique ou icone ratee. Liens
    web : favicon compose sur la meme couverture nuit. Si la source est
    indisponible, une couverture generee prend le relais. Le titre visible
    utilise le champ ``name`` lorsqu'il existe, sinon le nom avec espaces.
    Renvoie le chemin ecrit, ou None.
    """
    type_action = str((action or {}).get("type", "script")).lower()
    titre = _titre_action(nom_action, action)
    categorie = nfc_contexte.categorie_action(nom_action, action)
    titre_recherche = titre.replace("-", " ").replace("_", " ")
    if type_action == "steam":
        chemin = telecharger_jaquette(
            nom_action, nom_jeu=titre_recherche,
            appid=str(action.get("appid", "")).strip(), timeout=timeout)
        if chemin:
            return chemin
    elif type_action == "xbox":
        chemin = telecharger_jaquette(
            nom_action, nom_jeu=titre_recherche, timeout=timeout)
        if chemin:
            return chemin
    elif type_action == "url":
        url = str(action.get("url", ""))
        if url.startswith("playnite://"):
            chemin = telecharger_jaquette(nom_action,
                                          nom_jeu=titre_recherche,
                                          timeout=timeout)
            if chemin:
                return chemin
        else:
            donnees = picto_depuis_favicon(url, timeout=timeout)
            picto = None
            if donnees and not _image_trop_sombre(donnees):
                picto = _composer_picto(donnees, titre, "url", categorie)
            if picto is None:
                picto = _couverture_lettre(titre, "url", categorie)
            return enregistrer_jaquette(nom_action, picto)
    else:
        picto = None
        if categorie in nfc_contexte.CATEGORIES_SPECIFIQUES:
            # Le contexte est plus parlant qu'une icône d'interpréteur
            # ou qu'une icône de navigateur générique.
            picto = _couverture_lettre(titre, type_action, categorie)
        else:
            chemin_exe = _premier_exe(
                action.get("run") if isinstance(action, dict) else None)
            if chemin_exe and not _exe_generique(chemin_exe):
                icone = _icone_exe(chemin_exe, taille=256)
                if icone and not _image_trop_sombre(icone):
                    picto = _composer_picto(icone, titre, type_action, categorie)
        if picto is None:
            # Script lancant un interpreteur, exe sans icone ou echec
            # d'extraction : couverture generee.
            picto = _couverture_lettre(titre, type_action, categorie)
        return enregistrer_jaquette(nom_action, picto)
    # Jeu ou lien Playnite introuvable : mieux vaut une couverture
    # generee qu'une page du telephone sans image.
    return enregistrer_jaquette(
        nom_action, _couverture_lettre(titre, type_action, categorie))


if __name__ == "__main__":
    resume, problemes = actualiser()
    print(resume)
    for probleme in problemes:
        print("PROBLEME :", probleme)
