# -*- coding: utf-8 -*-
"""Service Monitoring LCD de Ziskbit.

Server HTTP local indépendant de Gestion réseau. Il démarre et arrête le
module ``lcd-soeyi.py`` et expose son état sur le port 8417 :

    GET  /status  -> état du service et de l'écran
    GET  /lcd     -> état en direct du module LCD
    GET/POST /arret -> arrêt gracieux du service et du thread LCD

Le service reste disponible même si le matériel LCD est absent : dans ce
cas ``/lcd`` répond ``{"connecte": false, "absent": true}``.
"""

import importlib.util
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse
import urllib.request

PORT = 8417
DOSSIER = os.path.dirname(os.path.abspath(__file__))
FICHIER_LOG = os.path.join(
    os.environ.get("TEMP", os.path.expanduser("~")), "ziskbit-monitoring-lcd.log")

_module_ecran = None
_ecran_actif = False
_verrou_ecran = threading.Lock()


def journaliser(message):
    try:
        with open(FICHIER_LOG, "a", encoding="utf-8") as flux:
            flux.write(message + "\n")
    except OSError:
        pass


def charger_module_ecran():
    """Charge ``lcd-soeyi.py`` une seule fois dans ce service."""
    global _module_ecran
    if _module_ecran is None:
        chemin = os.path.join(DOSSIER, "lcd-soeyi.py")
        spec = importlib.util.spec_from_file_location(
            "ziskbit_monitoring_lcd_soeyi", chemin)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _module_ecran = module
    return _module_ecran


def demarrer_ecran():
    """Démarre le thread LCD sans bloquer le serveur HTTP."""
    global _ecran_actif
    with _verrou_ecran:
        if _ecran_actif:
            return True
        try:
            module = charger_module_ecran()
            _ecran_actif = bool(module.demarrer())
            if _ecran_actif:
                journaliser("Monitoring LCD : écran démarré.")
            else:
                journaliser("Monitoring LCD : écran non détecté.")
        except Exception as exc:
            _ecran_actif = False
            journaliser("Monitoring LCD : démarrage impossible : %s" % exc)
        return _ecran_actif


def arreter_ecran():
    """Arrête le thread LCD avant la fermeture du serveur HTTP."""
    global _ecran_actif
    with _verrou_ecran:
        if _module_ecran is not None:
            try:
                _module_ecran.arreter()
            except Exception as exc:
                journaliser("Monitoring LCD : arrêt de l'écran impossible : %s" % exc)
        _ecran_actif = False


def etat_ecran():
    if _module_ecran is None or not _ecran_actif:
        return {"connecte": False, "absent": True}
    try:
        return _module_ecran.etat()
    except Exception as exc:
        return {"connecte": False, "absent": False, "erreur": str(exc)}


class ServiceHandler(BaseHTTPRequestHandler):
    serveur = None

    def log_message(self, format, *args):
        pass

    def _local_only(self):
        return self.client_address[0] in ("127.0.0.1", "::1")

    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code, data):
        self._send(code, json.dumps(data, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _arret(self):
        self._json(200, {"ok": True, "arret": True})
        journaliser("Monitoring LCD : arrêt demandé via HTTP.")
        threading.Thread(target=self.serveur.shutdown, daemon=True).start()

    def do_GET(self):
        if not self._local_only():
            self._json(403, {"ok": False, "error": "Accès local uniquement."})
            return
        path = urlparse(self.path).path
        if path == "/status":
            self._json(200, {"service": "monitoring_lcd", "ok": True,
                             "ecran": _ecran_actif})
        elif path == "/lcd":
            self._json(200, etat_ecran())
        elif path == "/arret":
            self._arret()
        else:
            self._json(404, {"ok": False, "error": "Introuvable."})

    def do_POST(self):
        if not self._local_only():
            self._json(403, {"ok": False, "error": "Accès local uniquement."})
            return
        if urlparse(self.path).path == "/arret":
            self._arret()
        else:
            self._json(404, {"ok": False, "error": "Introuvable."})


def service_deja_actif(port=PORT):
    try:
        with urllib.request.urlopen(
                "http://127.0.0.1:%d/status" % port, timeout=1) as reponse:
            return reponse.status == 200
    except Exception:
        return False


def main():
    if service_deja_actif():
        journaliser("Monitoring LCD déjà actif sur le port %d." % PORT)
        return
    serveur = ThreadingHTTPServer(("127.0.0.1", PORT), ServiceHandler)
    ServiceHandler.serveur = serveur
    try:
        demarrer_ecran()
        journaliser("Monitoring LCD démarré sur le port %d." % PORT)
        serveur.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        arreter_ecran()
        serveur.server_close()
        journaliser("Monitoring LCD arrêté.")


if __name__ == "__main__":
    main()
