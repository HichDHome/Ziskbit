# -*- coding: utf-8 -*-
"""ziskbit-services.py — un seul processus pour les services Ziskbit.

Fusionne les services qui tournaient chacun dans leur propre
interpréteur Python (afin de limiter la RAM utilisée) :

    stockage  -> stockage-service.py      (port 8415, disques et météo)
    monitoring_lcd -> monitoring-lcd-service.py (port 8417, écran du boîtier)
    nfc       -> nfc-serveur.py           (port 48721, tags NFC et QR)
    midi      -> midi-nexus.py            (port 8416, contrôleurs MIDI)
    camera    -> camera-surveillance.py   (clips, sans port HTTP)
    telephone -> telephone-surveillance.py (auto-montage + import auto,
                                             sans port, boucle de 60 s —
                                             remplace le watcher PowerShell
                                             de telephone-disque.ps1)

Chaque service tourne dans son thread, avec son propre HTTP et son propre
journal ; aucun port ni comportement ne change pour les applications et
le panneau. Le superviseur relance un service qui crashe (5 essais
consécutifs), jamais un service qui s'arrête proprement (/arret…).
Le service C411 reste volontairement autonome : il exige le Python
embarqué de son installation (c411_autodl), pas celui-ci.

Usage :
    pythonw ziskbit-services.py              # démarre les services configurés
    pythonw ziskbit-services.py nfc midi     # démarre seulement ceux-là

Si un superviseur tourne déjà (port de contrôle 8420), la commande est
transmise au processus existant et celle-ci s'efface.

Journal : %TEMP%\\ziskbit-services.log
"""

import gc
import importlib.util
import json
import os
import socket
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DOSSIER = os.path.dirname(os.path.abspath(__file__))
if DOSSIER not in sys.path:
    sys.path.insert(0, DOSSIER)

try:
    import ram_globale
except ImportError:
    # Le superviseur doit rester utilisable si le module optionnel est absent.
    ram_globale = None

PORT_CONTROLE = 8420
PORTS = {"stockage": 8415, "monitoring_lcd": 8417,
         "nfc": 48721, "c411": 8412, "midi": 8416}
SERVICES = {
    "stockage": "stockage-service.py",
    "monitoring_lcd": "monitoring-lcd-service.py",
    "nfc": "nfc-serveur.py",
    "midi": "midi-nexus.py",
    "camera": "camera-surveillance.py",
    "telephone": "telephone-surveillance.py",
    "temperature": "evenements_systeme.py",
}
# Services lancés au démarrage quand aucun nom n'est précisé en ligne de
# commande (session Windows, lancement de l'application). NFC est exclu :
# peu utilisé ; la caméra / vidéosurveillance est incluse.
SERVICES_DEMARRAGE = ["stockage", "monitoring_lcd", "midi", "camera",
                      "telephone", "temperature"]

# Fichier de configuration persistante pour les services lancés au démarrage.
# Format : {"services": ["stockage", "midi", ...]}
FICHIER_DEMARRAGE = os.path.join(
    os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
    "Ziskbit", "services-demarrage.json")


def services_demarrage():
    """Liste des services à lancer au démarrage de Ziskbit.

    Lit %LOCALAPPDATA%\\Ziskbit\\services-demarrage.json. Retourne la
    constante SERVICES_DEMARRAGE en cas de fichier absent, illisible,
    ou si un nom ne correspond pas à un service connu.
    """
    try:
        with open(FICHIER_DEMARRAGE, "r", encoding="utf-8") as f:
            data = json.load(f)
        services = data.get("services")
        if not isinstance(services, list):
            return list(SERVICES_DEMARRAGE)
        # Valide que chaque nom est dans SERVICES
        valides = [s for s in services if s in SERVICES]
        if len(valides) != len(services):
            return list(SERVICES_DEMARRAGE)
        return valides
    except (OSError, ValueError, json.JSONDecodeError):
        return list(SERVICES_DEMARRAGE)

ESSAIS_MAX = 5
DELAI_RELANCÉ = 5.0

# Dépendances de la caméra : OpenCV (~100 Mo avec les modèles chargés) se
# décharge et se recharge bien ; numpy NON — son extension C refuse de se
# charger deux fois par processus (« cannot load module more than once »),
# il reste donc résident (~30 Mo) : c'est le compromis.
DÉPENDANCES_DÉCHARGEABLES = ("cv2",)

JOURNAL = os.path.join(
    os.environ.get("TEMP", DOSSIER), "ziskbit-services.log")
_verrou_journal = threading.Lock()


def journaliser(nom, message):
    ligne = "%s [%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), nom, message)
    try:
        with _verrou_journal:
            with open(JOURNAL, "a", encoding="utf-8") as f:
                f.write(ligne + "\n")
    except OSError:
        pass


def port_repond(port, delai=0.4):
    if not port:
        return False
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=delai):
            return True
    except OSError:
        return False


def charger_module(nom):
    """(Re)charge le module du service : états propres à chaque démarrage."""
    nom_module = "ziskbit_service_" + nom.replace("-", "_")
    spec = importlib.util.spec_from_file_location(
        nom_module, os.path.join(DOSSIER, SERVICES[nom]))
    module = importlib.util.module_from_spec(spec)
    sys.modules[nom_module] = module
    spec.loader.exec_module(module)
    return module


_etats = {}           # nom -> "actif" | "arrete" | "crash"
_threads = {}         # nom -> thread de supervision
_verrous = {nom: threading.Lock() for nom in SERVICES}


def _boucle_service(nom):
    """Supervise un service : relance-le s'il crashe, jamais s'il s'arrête
    proprement (/arret, port occupé, désactivé dans la config…)."""
    essais = 0
    while essais < ESSAIS_MAX:
        try:
            module = charger_module(nom)
        except Exception as exc:
            journaliser(nom, "Chargement impossible (%s) : abandon après %d essai(s)."
                        % (exc, essais + 1))
            _etats[nom] = "crash"
            essais += 1
            time.sleep(DELAI_RELANCÉ)
            continue

        resultat = {}

        def cible():
            try:
                module.main()
                resultat["fin"] = "propre"
            except Exception as exc:  # noqa: BLE001 — superviseur : tout intercepter
                resultat["fin"] = "crash"
                resultat["erreur"] = exc

        fil = threading.Thread(target=cible, name="svc-" + nom, daemon=True)
        fil.start()
        fil.join()
        _threads[nom] = None

        if resultat.get("fin") == "propre":
            journaliser(nom, "Service arrêté proprement (plus de supervision).")
            _etats[nom] = "arrete"
            decharger_module(nom)
            return
        essais += 1
        _etats[nom] = "crash"
        journaliser(nom, "CRASH (%r) : relance %d/%d dans %d s."
                    % (resultat.get("erreur"), essais, ESSAIS_MAX, DELAI_RELANCÉ))
        time.sleep(DELAI_RELANCÉ)
    journaliser(nom, "Abandon : %d crashes consécutifs." % ESSAIS_MAX)
    decharger_module(nom)


def decharger_module(nom):
    """Retire le module du service (et ses dépendances lourdes) de la
    mémoire après un arrêt propre : la RAM redescend immédiatement, un
    redémarrage recharge tout frais (charger_module recrée le module)."""
    nom_module = "ziskbit_service_" + nom.replace("-", "_")
    if sys.modules.pop(nom_module, None) is None:
        return
    if nom == "camera":
        for cle in [c for c in list(sys.modules)
                    if c.split(".")[0] in DÉPENDANCES_DÉCHARGEABLES]:
            sys.modules.pop(cle, None)
    gc.collect()
    journaliser(nom, "Module déchargé, mémoire restituée.")


def demarrer_service(nom):
    with _verrous[nom]:
        fil = _threads.get(nom)
        if fil is not None and fil.is_alive():
            return "deja-actif", None
        if nom in ("camera", "nfc"):
            # Un arrêt précédent a pu laisser le fichier d'arrêt derrière
            # lui (écrit après la dernière lecture de l'ancien processus) :
            # le service sortirait aussitôt relancé. La GUI fait pareil.
            nom_stop = ("camera-surveillance.stop" if nom == "camera"
                        else "nfc-serveur.stop")
            stop = os.path.join(
                os.environ.get("LOCALAPPDATA",
                               os.path.expanduser("~")), "Ziskbit",
                nom_stop)
            try:
                if os.path.exists(stop):
                    os.remove(stop)
            except OSError:
                pass
        _etats[nom] = "actif"
        superviseur = threading.Thread(
            target=_boucle_service, name="sup-" + nom, daemon=True, args=(nom,))
        _threads[nom] = superviseur
        superviseur.start()
        journaliser(nom, "Démarrage demandé.")
        return "demarre", None


def arreter_service(nom):
    """Arrêt gracieux, avec la méthode propre à chaque service."""
    if nom == "monitoring_lcd" and port_repond(PORTS["monitoring_lcd"]):
        try:
            urllib.request.urlopen(
                "http://127.0.0.1:%d/arret" % PORTS["monitoring_lcd"], timeout=2).read()
            return "arret-demande"
        except OSError:
            pass
    elif nom == "stockage" and port_repond(PORTS["stockage"]):
        try:
            urllib.request.urlopen("http://127.0.0.1:8415/arret", timeout=2).read()
            return "arret-demande"
        except OSError:
            pass
    elif nom == "midi" and port_repond(PORTS["midi"]):
        try:
            urllib.request.urlopen("http://127.0.0.1:8416/arreter", timeout=2).read()
            return "arret-demande"
        except OSError:
            pass
    elif nom in ("camera", "telephone", "nfc"):
        try:
            module = sys.modules.get("ziskbit_service_" + nom)
            if module is not None and hasattr(module, "demander_arret"):
                module.demander_arret()
                return "arret-demande"
        except Exception:
            pass
    journaliser(nom, "Arrêt demandé mais aucune méthode gracieuse disponible.")
    return "impossible"


def etat_services():
    etat = {}
    for nom in SERVICES:
        fil = _threads.get(nom)
        actif = fil is not None and fil.is_alive()
        etat[nom] = {
            "supervise": actif,
            "etat": _etats.get(nom, "inconnu"),
            "port_repond": port_repond(PORTS.get(nom)),
        }
    return etat


_lanceur_cache = (0.0, 0)


def _lanceur_actif():
    """Le Lanceur tourne en ziskbit-launcher.py (pythonw.exe). psutil
    est optionnel (sinon 0) ; résultat en cache 10 s pour ne pas scanner
    les processus à chaque appel."""
    global _lanceur_cache
    maintenant = time.monotonic()
    if maintenant - _lanceur_cache[0] < 10.0:
        return _lanceur_cache[1]
    actif = 0
    try:
        import psutil
        for proc in psutil.process_iter(["name", "cmdline"]):
            try:
                nom = (proc.info["name"] or "").lower()
                ligne = " ".join(proc.info["cmdline"] or []).lower()
                if "ziskbit-lanceur" in nom or "ziskbit-launcher" in ligne:
                    actif = 1
                    break
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
    except ImportError:
        pass
    _lanceur_cache = (maintenant, actif)
    return actif


def sante_services():
    """État simplifié pour le panneau : texte plat « nom=0|1;… ».
    reseau = le service des disques (stockage-service, port 8415)."""
    return "lanceur=%d;reseau=%d;midi=%d;nfc=%d;c411=%d" % (
        _lanceur_actif(),
        int(port_repond(PORTS["stockage"])),
        int(port_repond(PORTS["midi"])),
        int(port_repond(PORTS["nfc"])),
        int(port_repond(PORTS["c411"])),
    )


class ControleHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _json(self, code, donnees):
        corps = json.dumps(donnees).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(corps)))
        self.end_headers()
        self.wfile.write(corps)

    def do_GET(self):
        chemin = self.path.split("?")[0].strip("/")
        if chemin == "etat":
            self._json(200, etat_services())
            return
        if chemin == "sante":
            corps = sante_services().encode("ascii")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(corps)))
            self.end_headers()
            self.wfile.write(corps)
            return
        parties = chemin.split("/")
        if len(parties) == 2 and parties[0] in ("demarrer", "arreter") \
                and parties[1] in SERVICES:
            nom = parties[1]
            if parties[0] == "demarrer":
                statut, _ = demarrer_service(nom)
                self._json(200, {"service": nom, "resultat": statut})
            else:
                self._json(200, {"service": nom, "resultat": arreter_service(nom)})
            return
        self._json(404, {"erreur": "Introuvable."})


class ServeurControle(ThreadingHTTPServer):
    # HTTPServer active SO_REUSEADDR, qui sur Windows autorise DEUX
    # processus à lier le même port : le perdant de la course « réussit »
    # son bind, logge « Prêt » à tort, ne reçoit jamais aucune connexion
    # et reste en vie sans rien faire. Désactivé : le perdant doit perdre
    # réellement (WinError 10048) pour transmettre sa commande et s'effacer.
    allow_reuse_address = False


def transmettre_commande(args, essais=5, delai=0.5):
    """Transmet la demande au superviseur existant (port de contrôle déjà
    pris). Quelques essais courts : le gagnant vient à peine de démarrer
    et peut ne pas répondre tout de suite. Renvoie True si au moins un
    démarrage a été accepté."""
    cibles = [a for a in args if a in SERVICES] or services_demarrage()
    for _ in range(essais):
        if port_repond(PORT_CONTROLE, 0.3):
            accepte = False
            for nom in cibles:
                try:
                    urllib.request.urlopen(
                        "http://127.0.0.1:%d/demarrer/%s" % (PORT_CONTROLE, nom),
                        timeout=3).read()
                    journaliser(nom, "Démarrage transmis au superviseur existant.")
                    accepte = True
                except OSError as exc:
                    journaliser(nom, "Transmission impossible : %s" % exc)
            if accepte:
                return True
        time.sleep(delai)
    return False


def controler_port_compete(args):
    """Si un superviseur tourne déjà : transmettre la demande et sortir."""
    if not port_repond(PORT_CONTROLE, 0.3):
        return False
    if transmettre_commande(args):
        journaliser("superviseur",
                    "Port %d occupé, commande transmise au superviseur "
                    "existant." % PORT_CONTROLE)
    else:
        journaliser("superviseur",
                    "Port %d occupé, transmission impossible : cet instance "
                    "s'efface quand même." % PORT_CONTROLE)
    return True


def _publication_ram_en_fond():
    """Publie la RAM globale toutes les 2 s, hors boucle watchdog de 60 s."""
    if ram_globale is None:
        return
    while True:
        try:
            ram_globale.publier_ram()
        except Exception:
            # Une mesure ne doit jamais interrompre le superviseur.
            pass
        time.sleep(2)


def main():
    args = [a.lower() for a in sys.argv[1:]]
    inconnus = [a for a in args if a not in SERVICES]
    if inconnus:
        print("Services inconnus : %s (connus : %s)"
              % (", ".join(inconnus), ", ".join(SERVICES)), file=sys.stderr)
        return 1
    if controler_port_compete(args):
        return 0

    journaliser("superviseur", "=== Ziskbit services (%s) ==="
                % (", ".join(args) or "tous"))
    try:
        serveur = ServeurControle(("127.0.0.1", PORT_CONTROLE), ControleHandler)
    except OSError as exc:
        # Course de démarrage : un autre superviseur a pris le port entre
        # notre vérification et le bind. Transmettre puis s'effacer, quoi
        # qu'il arrive — jamais rester en vie sans port de contrôle.
        journaliser("superviseur",
                    "Bind du port %d impossible (%s) : un autre superviseur "
                    "l'a pris." % (PORT_CONTROLE, exc))
        if transmettre_commande(args):
            journaliser("superviseur",
                        "Commande transmise au superviseur existant, cet "
                        "instance s'efface.")
        else:
            journaliser("superviseur",
                        "Transmission impossible au superviseur existant : "
                        "cet instance s'efface quand même.")
        return 0
    fil_controle = threading.Thread(target=serveur.serve_forever, daemon=True,
                                    name="controle")
    fil_controle.start()
    if ram_globale is not None:
        threading.Thread(target=_publication_ram_en_fond, daemon=True,
                         name="ram-globale").start()

    for nom in (args or services_demarrage()):
        demarrer_service(nom)
    journaliser("superviseur", "Prêt. Port de contrôle : %d" % PORT_CONTROLE)
    try:
        while True:
            time.sleep(60)
            # Chien de garde : un superviseur sans port de contrôle (thread
            # de contrôle mort) ni service supervisé n'a plus de raison de
            # vivre — s'effacer au lieu de rester en zombie.
            if not fil_controle.is_alive() and not any(
                    fil is not None and fil.is_alive()
                    for fil in list(_threads.values())):
                journaliser("superviseur",
                            "Plus de port de contrôle ni de service actif : "
                            "arrêt du superviseur.")
                return 0
    except KeyboardInterrupt:
        journaliser("superviseur", "Arrêt du superviseur.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
