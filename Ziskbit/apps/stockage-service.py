# -*- coding: utf-8 -*-
"""Service autonome « Gestion réseau » de Ziskbit.

Petit serveur HTTP local (aucune dépendance, bibliothèque standard seule) qui
surveille les disques configurés (partages réseau ou disques locaux) et
alimente le panneau de bureau tkinter. La gestion des disques se fait dans stockage_gui.py. Il n'a aucun lien avec le service C411 : il
tourne seul, sur son propre port.

Points d'accès (127.0.0.1 uniquement) :
    GET  /            → page d'information (la gestion se fait dans stockage_gui.py)
    GET  /donnees     → JSON : disques configurés + valeurs en direct
    GET  /stockage    → format texte à champs : n=..;d1nom=..;d1txt=..;d1calc=..;d1rouge=..;d1ok=..;d1ko=..;d1chemin=..;…
    GET  /status      → JSON d'état
    POST /api/disques → enregistre la liste des disques (JSON) et l'applique à chaud
    POST /arret       → arrête le service

Configuration : %LOCALAPPDATA%\\Ziskbit\\stockage.json
    {"port": 8415, "seuil_alerte": 95, "disques": [{"nom": "Cloud (J)", "chemin": "\\\\SERVEUR\\j"}, …]}
    D'autres clés (wol_mac, wol_broadcast…) peuvent être ajoutées par la GUI et sont préservées.
"""

import html
import json
import os
import re
import shutil
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse
import urllib.request

try:
    from coretemp_lib import lire_temperature_coretemp
except ImportError:
    lire_temperature_coretemp = None

PORT = 8415
DISQUES = [
    {"nom": "Cloud (J)", "chemin": "\\\\SERVEUR\\j"},
    {"nom": "Plex (P)", "chemin": "\\\\SERVEUR\\p"},
]
SLOTS_SKIN = 4
INTERVALLE_CACHE = 10.0
SEUIL_DEFAUT = 95

import migration_appdata

FICHIER_CONFIG = os.path.join(
    os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Ziskbit", "stockage.json"
)
FICHIER_LOG = os.path.join(os.environ.get("TEMP", os.path.expanduser("~")), "ziskbit-stockage-service.log")
FICHIER_METEO = os.path.join(
    os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Ziskbit", "meteo.json"
)
METEO_TTL = 600.0

_meteo_verrou = threading.Lock()
_meteo_cache = {"t": 0.0, "corps": b"txt=;picto="}


def picto_meteo(code: int) -> str:
    code = int(code)
    if code == 0:
        return "\u2600"
    if code in (1, 2):
        return "\U0001F324"
    if code == 3:
        return "\u2601"
    if code in (45, 48):
        return "\U0001F32B"
    if code in (51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82):
        return "\U0001F327"
    if code in (71, 73, 75, 77, 85, 86):
        return "\u2744"
    if code in (95, 96, 99):
        return "\u26C8"
    return "\u2601"


def categorie_meteo(code: int) -> str:
    """Catégorie d'animation du skin : clear, cloud, rain, snow, storm ou fog."""
    code = int(code)
    if code == 0:
        return "clear"
    if code in (1, 2, 3):
        return "cloud"
    if code in (45, 48):
        return "fog"
    if code in (71, 73, 75, 77, 85, 86):
        return "snow"
    if code in (95, 96, 99):
        return "storm"
    if code in (51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82):
        return "rain"
    return "cloud"


def corps_meteo() -> bytes:
    maintenant = time.time()
    with _meteo_verrou:
        if maintenant - _meteo_cache["t"] < METEO_TTL:
            return _meteo_cache["corps"]
    corps = b"txt=;picto=;cond="
    try:
        if os.path.isfile(FICHIER_METEO):
            cfg = json.loads(open(FICHIER_METEO, encoding="utf-8").read())
            if "lat" in cfg and "lon" in cfg:
                url = (
                    "https://api.open-meteo.com/v1/forecast"
                    f"?latitude={cfg['lat']}&longitude={cfg['lon']}"
                    "&current=temperature_2m,weather_code"
                )
                with urllib.request.urlopen(url, timeout=8) as reponse:
                    data = json.loads(reponse.read().decode("utf-8"))
                courant = data.get("current", {})
                temp = float(courant.get("temperature_2m", 0.0))
                code = courant.get("weather_code", 3)
                picto = picto_meteo(code)
                cond = categorie_meteo(code)
                corps = f"txt={temp:.1f} \u00B0C;picto={picto};cond={cond}".encode("utf-8")
    except Exception:
        pass
    with _meteo_verrou:
        _meteo_cache.update(t=maintenant, corps=corps)
    return corps

_verrou = threading.Lock()
_derniere_lecture = 0.0
_dernieres_mesures = []


def normaliser_disque(entree) -> dict | None:
    if isinstance(entree, dict):
        nom = str(entree.get("nom", "")).strip()
        chemin = str(entree.get("chemin", "")).strip()
    else:
        nom, chemin = "", str(entree).strip()
    if not chemin:
        return None
    if not nom:
        nom = chemin
    return {"nom": re.sub(r"[;=]", " ", nom), "chemin": chemin}


def charger_config() -> dict:
    port, disques = PORT, [dict(d) for d in DISQUES]
    seuil = SEUIL_DEFAUT
    try:
        with open(FICHIER_CONFIG, "r", encoding="utf-8") as f:
            data = json.load(f)
        port = int(data.get("port", PORT))
        brut = data.get("disques")
        if isinstance(brut, dict):
            brut = [{"nom": f"{lettre}", "chemin": chemin} for lettre, chemin in brut.items()]
        if isinstance(brut, list):
            propres = [d for d in (normaliser_disque(e) for e in brut) if d]
            if propres:
                disques = propres
        seuil = max(50, min(100, int(data.get("seuil_alerte", SEUIL_DEFAUT))))
    except (OSError, ValueError):
        pass
    return {"port": port, "disques": disques, "seuil_alerte": seuil}


def enregistrer_config(config: dict) -> None:
    """Fusionne avec la config existante : les clés ajoutées par la GUI (WOL…) sont préservées."""
    existant = {}
    try:
        with open(FICHIER_CONFIG, "r", encoding="utf-8") as f:
            existant = json.load(f)
    except (OSError, ValueError):
        pass
    existant["port"] = config["port"]
    existant["disques"] = config["disques"]
    if "seuil_alerte" in config:
        existant["seuil_alerte"] = config["seuil_alerte"]
    os.makedirs(os.path.dirname(FICHIER_CONFIG), exist_ok=True)
    with open(FICHIER_CONFIG, "w", encoding="utf-8") as f:
        json.dump(existant, f, ensure_ascii=False, indent=2)


def ecrire_log(message: str) -> None:
    ligne = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n"
    try:
        with open(FICHIER_LOG, "a", encoding="utf-8") as f:
            f.write(ligne)
    except OSError:
        pass


def nom_universel_lecteur(lettre: str) -> str:
    r"""Destination réelle d'un lecteur mappé (ex : \\IP@8080\dav), via WNetGetConnection."""
    import ctypes
    taille = ctypes.c_uint(1024)
    buf = ctypes.create_unicode_buffer(taille.value)
    try:
        if ctypes.windll.mpr.WNetGetConnectionW(lettre, buf, ctypes.byref(taille)) != 0:
            return ""
    except OSError:
        return ""
    return buf.value or ""


def config_telephone() -> dict:
    """telephone.json du dossier apps (ip, port, partage, lecteur), ou {}."""
    chemin = os.path.join(os.path.dirname(os.path.abspath(__file__)), "telephone.json")
    try:
        with open(chemin, encoding="utf-8-sig") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def webdav_vers_url(remote: str) -> str:
    r"""\\IP@8080\dav (ou http://IP:8080/dav) -> http://IP:8080/dav/

    Le segment « DavWWWRoot » est retiré : c'est le nom que le redirecteur
    WebDAV de Windows donne au partage racine d'un lecteur mappé (T: →
    \\IP@8080\DavWWWRoot), mais ce chemin n'existe pas côté serveur — le
    PROPFIND de quota tombait en 404 et le lecteur restait « quota inconnu ».
    """
    m = re.match(r"^https?://([^/]+)(?:/(.*))?$", remote, re.IGNORECASE)
    if m:
        hote, chemin = m.group(1), (m.group(2) or "")
    else:
        m = re.match(r"^\\\\([^\\@]+)@(\d+)(?:\\(.*))?$", remote)
        if not m:
            return ""
        hote = f"{m.group(1)}:{m.group(2)}"
        chemin = m.group(3) or ""
    segments = [s for s in re.split(r"[\\/]+", chemin) if s and s.lower() != "davwwwroot"]
    return f"http://{hote}/" + ("/".join(segments) + "/" if segments else "")


def quota_webdav(url: str):
    """(libre, total) en octets via PROPFIND (RFC 4331), ou None si le serveur ne dit pas son espace."""
    corps = (b'<?xml version="1.0"?>'
             b'<D:propfind xmlns:D="DAV:"><D:prop>'
             b'<D:quota-available-bytes/><D:quota-used-bytes/>'
             b'</D:prop></D:propfind>')
    try:
        requete = urllib.request.Request(url, data=corps, method="PROPFIND",
                                         headers={"Depth": "0", "Content-Type": "application/xml"})
        with urllib.request.urlopen(requete, timeout=6) as reponse:
            xml = reponse.read().decode("utf-8", "replace")
    except (urllib.error.URLError, OSError, ValueError):
        return None
    dispo = re.search(r"quota-available-bytes[^0-9-]*(-?\d+)", xml)
    utilise = re.search(r"quota-used-bytes[^0-9-]*(-?\d+)", xml)
    if not dispo:
        return None
    libre = int(dispo.group(1))
    if libre < 0:
        return None
    total = libre + (int(utilise.group(1)) if utilise else 0)
    if total <= 0:
        return None
    return libre, total


def infos_disque(chemin: str) -> tuple[str, int]:
    """(texte, pourcentage utilisé) pour un chemin réseau ou local, via shutil.

    Cas WebDAV (téléphone) : Windows renvoie les chiffres du disque LOCAL,
    sans aucun rapport avec le téléphone. On interroge alors le serveur WebDAV
    directement (PROPFIND quota) ; s'il ne communique pas son espace, on
    affiche « connecté » sans jauge plutôt que des valeurs fausses.
    """
    candidats = []
    if "@" in chemin and chemin.startswith("\\\\"):
        candidats.append(chemin)
    else:
        m_lettre = re.match(r"^([A-Za-z]):", chemin)
        if m_lettre:
            lettre = m_lettre.group(1).upper()
            wnet = nom_universel_lecteur(m_lettre.group(1) + ":")
            webdav = bool(wnet and ("@" in wnet or wnet.lower().startswith("http")))
            if webdav:
                # Lecteur WebDAV mappé : shutil renverrait les chiffres du
                # disque LOCAL, seul le quota du serveur est valable.
                candidats.append(wnet)
            # Le lecteur du téléphone (telephone.json) est essayé aussi quand
            # WNetGetConnection a répondu : le nom de partage qu'il renvoie
            # (ex : DavWWWRoot) peut ne pas correspondre au serveur réel.
            cfg_tel = config_telephone()
            if (not wnet or webdav) and cfg_tel.get("ip") and \
                    str(cfg_tel.get("lecteur", "T:")).strip().rstrip(":\\").upper() == lettre:
                port = str(cfg_tel.get("port", "8080")).strip() or "8080"
                partage = str(cfg_tel.get("partage", "")).strip("\\/").strip()
                candidats.append(f"\\\\{cfg_tel['ip']}@{port}" + (f"\\{partage}" if partage else ""))
    for remote in candidats:
        url = webdav_vers_url(remote)
        quota = quota_webdav(url) if url else None
        if quota:
            libre, total = quota
            texte = f"{libre / 1024 ** 3:.1f} Go libres / {total / 1024 ** 3:.0f} Go".replace(".", ",")
            return texte, int(round(100 - 100 * libre / total))
    if candidats:
        return "Connecté (quota inconnu)", 0
    try:
        usage = shutil.disk_usage(chemin)
    except OSError:
        return "Non connecté", 0
    if not usage.total:
        return "Non connecté", 0
    total_go = usage.total / (1024 ** 3)
    libre_go = usage.free / (1024 ** 3)
    texte = f"{libre_go:.1f} Go libres / {total_go:.0f} Go".replace(".", ",")
    return texte, int(round(100 - 100 * usage.free / usage.total))


def mesures(disques: list) -> list:
    """Lecture (avec cache de INTERVALLE_CACHE secondes) de tous les disques."""
    global _derniere_lecture, _dernieres_mesures
    with _verrou:
        if time.monotonic() - _derniere_lecture < INTERVALLE_CACHE and _dernieres_mesures:
            return [dict(m) for m in _dernieres_mesures]
        resultats = []
        for disque in disques:
            texte, calc = infos_disque(disque["chemin"])
            ok = texte != "Non connecté"
            resultats.append(
                {"nom": disque["nom"], "chemin": disque["chemin"], "txt": texte, "calc": calc, "ok": ok}
            )
        _derniere_lecture = time.monotonic()
        _dernieres_mesures = [dict(m) for m in resultats]
        return resultats


def corps_stockage(disques: list, seuil: int = SEUIL_DEFAUT) -> bytes:
    """Format texte, 7 champs par slot : d1nom;d1txt;d1calc;d1rouge;d1ok;d1ko;d1chemin."""
    resultats = mesures(disques)
    morceaux = [f"n={min(len(resultats), SLOTS_SKIN)}"]
    for i in range(SLOTS_SKIN):
        if i < len(resultats):
            m = resultats[i]
            chemin = re.sub(r"[;=]", " ", m["chemin"])
            rouge = m["calc"] if m["calc"] >= seuil else 0
            ok = 100 if m["ok"] else 0
            ko = 0 if m["ok"] else 100
            morceaux.append(
                f"d{i + 1}nom={m['nom']};d{i + 1}txt={m['txt']};d{i + 1}calc={m['calc']};"
                f"d{i + 1}rouge={rouge};d{i + 1}ok={ok};d{i + 1}ko={ko};d{i + 1}chemin={chemin}"
            )
        else:
            morceaux.append(
                f"d{i + 1}nom=;d{i + 1}txt=;d{i + 1}calc=0;d{i + 1}rouge=0;d{i + 1}ok=0;d{i + 1}ko=0;d{i + 1}chemin="
            )
    return ";".join(morceaux).encode("utf-8")


PAGE_ADMIN = """<!doctype html>
<html lang="fr"><head><meta charset="utf-8"><title>Ziskbit · Gestion réseau</title></head>
<body style="font-family:'Segoe UI',sans-serif;background:#f8faff;color:#1c2438;padding:40px">
<div style="max-width:560px;margin:0 auto;background:#fff;border:1px solid #dde4f0;border-radius:16px;padding:28px">
<h1 style="font-size:20px">Gestion réseau</h1>
<p style="color:#7c86a2;font-size:13px">Ce service alimente les jauges de disques du panneau de bureau.
Pour ajouter, renommer, réordonner ou supprimer des disques, ouvre l'application
<strong>Gestion réseau</strong> de Ziskbit (carte du panneau ou <code>stockage_gui.py</code>).</p>
</div></body></html>
"""


_cache_temperatures = {"t": 0.0, "cpu": -1, "gpu": -1, "gpu_util": -1}
_verrou_temperatures = threading.Lock()


def temperatures() -> tuple[int, int]:
    """Températures CPU/GPU sans LibreHardwareMonitor.

    CPU : Core Temp (mémoire partagée), relue À CHAQUE appel — la lecture
    est peu coûteuse et le panneau doit afficher la même température que
    l'écran du boîtier, sans décalage. Repli zones thermiques ACPI (plus
    coûteux) mis en cache 30 s. GPU : nvidia-smi en cache 30 s.
    """
    cpu = -1
    if lire_temperature_coretemp:
        try:
            temp_ct = lire_temperature_coretemp()
        except Exception:
            temp_ct = None
        if temp_ct is not None and temp_ct > 0:
            cpu = temp_ct
    with _verrou_temperatures:
        if time.time() - _cache_temperatures["t"] < 30:
            # Cache encore frais : seul le repli ACPI (ou le GPU) est figé.
            if cpu < 0:
                cpu = _cache_temperatures["cpu"]
            return cpu, _cache_temperatures["gpu"]
        _cache_temperatures["t"] = time.time()
        if cpu < 0:
            # Repli : zones thermiques ACPI (presentes sur la plupart des
            # cartes meres recentes ; valeur approximative du package CPU).
            # Les zones desactivees renvoient 0 : on ne garde qu'une
            # valeur plausible pour un processeur.
            try:
                sortie = subprocess.run(
                    ["powershell", "-NoProfile", "-Command",
                     "(Get-CimInstance -Namespace root/wmi -ClassName "
                     "MSAcpi_ThermalZoneTemperature | "
                     "Measure-Object -Property CurrentTemperature -Maximum).Maximum"],
                    capture_output=True, text=True, timeout=8,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                ).stdout
                dixieme_kelvin = float(sortie.strip())
                celsius = int(round(dixieme_kelvin / 10.0 - 273.15))
                if 10 <= celsius <= 110:
                    cpu = celsius
            except Exception:
                pass
        _cache_temperatures["cpu"] = cpu
        _cache_temperatures["gpu"] = -1
        # nvidia-smi renseigne aussi la temperature GPU dans le cache.
        _cache_temperatures["gpu_util"] = gpu_utilisation_nvidia()
        return _cache_temperatures["cpu"], _cache_temperatures["gpu"]


def gpu_utilisation_nvidia() -> int:
    """Utilisation GPU en % via nvidia-smi (cartes NVIDIA), sinon -1."""
    try:
        sortie = subprocess.run(
            ["nvidia-smi", "--query-gpu=utilization.gpu,temperature.gpu",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=6,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
        parts = sortie.strip().splitlines()[0].split(",")
        # Certaines versions de nvidia-smi renvoient des decimales ("42.20")
        # meme avec --nounits : convertir via float, sinon la valeur est
        # rejetee et le skin reste a 0 %.
        util = int(float(parts[0].strip()))
        _cache_temperatures["gpu"] = int(float(parts[1].strip()))
        return max(0, min(100, util))
    except Exception:
        return -1


class ServiceHandler(BaseHTTPRequestHandler):
    config = {"port": PORT, "disques": [dict(d) for d in DISQUES]}
    serveur = None

    def log_message(self, format, *args):
        pass

    def _local_only(self) -> bool:
        return self.client_address[0] in ("127.0.0.1", "::1")

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, data: dict) -> None:
        self._send(code, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def do_GET(self):
        if not self._local_only():
            self._json(403, {"ok": False, "error": "Accès local uniquement."})
            return
        path = urlparse(self.path).path
        if path == "/":
            self._send(200, PAGE_ADMIN.encode("utf-8"), "text/html; charset=utf-8")
        elif path == "/donnees":
            # Seuil relu à chaque demande : le réglage « Alerte disque »
            # dans Paramètres → Réseau s'applique sans redémarrage
            # (simple lecture d'un petit JSON local).
            try:
                seuil_alerte = charger_config().get(
                    "seuil_alerte", self.config.get("seuil_alerte", SEUIL_DEFAUT))
            except Exception:
                seuil_alerte = self.config.get("seuil_alerte", SEUIL_DEFAUT)
            resultats = mesures(self.config["disques"])
            self._json(
                200,
                {"ok": True, "disques": resultats, "slots": SLOTS_SKIN, "seuil": seuil_alerte},
            )
        elif path == "/stockage":
            self._send(
                200,
                corps_stockage(self.config["disques"], self.config.get("seuil_alerte", SEUIL_DEFAUT)),
                "text/plain; charset=utf-8",
            )
        elif path == "/meteo":
            self._send(200, corps_meteo(), "text/plain; charset=utf-8")
        elif path == "/systeme":
            if time.time() - _cache_temperatures["t"] >= 30:
                # Releve en arriere-plan (PowerShell + nvidia-smi prennent
                # plusieurs secondes) : la reponse reste instantanee.
                threading.Thread(target=temperatures, daemon=True).start()
            cpu = _cache_temperatures["cpu"]
            gpu = _cache_temperatures["gpu"]
            gpu_util = _cache_temperatures.get("gpu_util", -1)
            self._send(200, f"cpu_temp={cpu};gpu_temp={gpu};gpu_util={gpu_util}".encode("utf-8"), "text/plain; charset=utf-8")
        elif path == "/lcd":
            if _module_ecran is None:
                self._json(200, {"connecte": False, "absent": True})
            else:
                self._json(200, _module_ecran.etat())
        elif path == "/status":
            self._json(200, {"service": "stockage", "ok": True, "disques": len(self.config["disques"])})
        elif path == "/arret":
            # Le superviseur appelle /arret en GET ; POST reste supporté.
            self._json(200, {"ok": True, "arret": True})
            ecrire_log("Arrêt demandé via /arret (GET).")
            threading.Thread(target=self.serveur.shutdown, daemon=True).start()
        else:
            self._json(404, {"ok": False, "error": "Introuvable."})

    def do_POST(self):
        if not self._local_only():
            self._json(403, {"ok": False, "error": "Accès local uniquement."})
            return
        path = urlparse(self.path).path
        if path == "/api/disques":
            try:
                taille = int(self.headers.get("Content-Length", 0))
                data = json.loads(self.rfile.read(taille).decode("utf-8"))
                propres = [d for d in (normaliser_disque(e) for e in data.get("disques", [])) if d]
                if len(propres) > 12:
                    self._json(400, {"ok": False, "error": "12 disques maximum."})
                    return
                self.config["disques"] = propres
                try:
                    self.config["seuil_alerte"] = max(50, min(100, int(data.get("seuil_alerte", self.config.get("seuil_alerte", SEUIL_DEFAUT)))))
                except (TypeError, ValueError):
                    pass
                enregistrer_config(self.config)
                reinitialiser_cache()
                ecrire_log(f"Disques mis à jour : {[d['nom'] for d in propres]}")
                self._json(200, {"ok": True, "disques": len(propres), "slots": SLOTS_SKIN})
            except (ValueError, KeyError) as exc:
                self._json(400, {"ok": False, "error": f"Requête invalide : {exc}"})
        elif path == "/arret":
            self._json(200, {"ok": True, "arret": True})
            ecrire_log("Arrêt demandé via /arret.")
            threading.Thread(target=self.serveur.shutdown, daemon=True).start()
        else:
            self._json(404, {"ok": False, "error": "Introuvable."})


def reinitialiser_cache() -> None:
    global _derniere_lecture, _dernieres_mesures
    with _verrou:
        _derniere_lecture = 0.0
        _dernieres_mesures = []


_module_ecran = None


def demarrer_ecran() -> None:
    """Lance (silencieusement) l'affichage de l'écran du boîtier (lcd-soeyi)."""
    global _module_ecran
    try:
        import importlib.util
        chemin = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lcd-soeyi.py")
        spec = importlib.util.spec_from_file_location("ziskbit_lcd_soeyi", chemin)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        if module.demarrer():
            _module_ecran = module
            ecrire_log("Écran du boîtier (lcd-soeyi) démarré.")
        else:
            ecrire_log("Écran du boîtier absent : affichage non démarré.")
    except Exception as exc:
        ecrire_log(f"Écran du boîtier non démarré : {exc}")


def service_deja_actif(port: int) -> bool:
    """True si une instance répond déjà sur le port.

    Garde anti-double-démarrage, autrefois assurée par le wrapper
    stockage-demarrer.vbs (VBScript déprécié par Microsoft) : le service
    se protège désormais tout seul.
    """
    try:
        with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/status", timeout=1) as reponse:
            return reponse.status == 200
    except Exception:
        return False


def main() -> None:
    config = charger_config()
    if service_deja_actif(config["port"]):
        ecrire_log("Service stockage déjà actif sur le port "
                   f"{config['port']} : nouvel instance refusée.")
        return
    ServiceHandler.config = config
    serveur = ThreadingHTTPServer(("127.0.0.1", config["port"]), ServiceHandler)
    ServiceHandler.serveur = serveur
    demarrer_ecran()
    ecrire_log(f"Service stockage démarré sur le port {config['port']} : {[d['nom'] for d in config['disques']]}")
    try:
        serveur.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        serveur.server_close()
        ecrire_log("Service stockage arrêté.")


if __name__ == "__main__":
    main()
