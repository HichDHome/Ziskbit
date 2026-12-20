"""Contrôle local et sûr du service Ziskbit C411.

Le panneau de bureau et le volet C411 utilisent ce module plutôt que
PowerShell pour les actions de service. Les appels vont uniquement à
127.0.0.1, sans proxy, et le jeton DPAPI n'est jamais affiché.

- ``on`` reprend un moteur en pause ou démarre le service s'il est hors ligne ;
- ``off`` met le moteur en pause, sans tuer le processus ;
- ``redemarrer`` relance le moteur sans redémarrer le serveur HTTP local.
"""

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


APPS_DIR = Path(__file__).resolve().parent
CONFIG_PATH = (Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
               / "Ziskbit" / "c411-service.json")
ETATS_PAUSE = {"pause", "pause_ratio"}
ETATS_ACTIFS = {"actif", "demarrage", "passage", "tache"}


class ErreurC411(RuntimeError):
    """Erreur locale traduite pour l'utilisateur, sans secret technique."""


class ServiceInjoignable(ErreurC411):
    """Le serveur HTTP local ne répond pas."""


def lire_config():
    """Lit le port et déchiffre le jeton, sans journaliser le secret."""
    try:
        brute = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise ErreurC411(
            "Configuration C411 introuvable ou illisible. "
            "Lance « Configurer C411 ».") from exc
    token = str(brute.get("token") or "")
    if token.startswith("dpapi:"):
        try:
            import securite
            token = securite.dechiffrer_secret(token)
        except Exception as exc:
            raise ErreurC411(
                "Le jeton local C411 ne peut pas être déchiffré pour ce compte Windows. "
                "Relance « Configurer C411 ».") from exc
    if len(token) < 32:
        raise ErreurC411("Jeton local C411 invalide. Relance « Configurer C411 ».")
    try:
        port = int(brute.get("port") or 8412)
    except (TypeError, ValueError) as exc:
        raise ErreurC411("Port C411 invalide dans la configuration.") from exc
    if not 1024 <= port <= 65535:
        raise ErreurC411("Port C411 invalide dans la configuration.")
    racine_brute = str(brute.get("install_dir") or "").strip()
    racine = Path(racine_brute).expanduser() if racine_brute else None
    return {"token": token, "port": port, "root": racine}


def _base(cfg):
    return "http://127.0.0.1:%d" % int(cfg["port"])


def ouvre_local():
    # ProxyHandler({}) désactive explicitement les proxys Windows/env.
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _detail_erreur(brut):
    try:
        data = json.loads(brut.decode("utf-8", "replace"))
        if isinstance(data, dict):
            return str(data.get("error") or data.get("message") or "")[:180]
    except (ValueError, UnicodeDecodeError):
        pass
    return ""


def _requete(cfg, chemin, methode="GET", timeout=4.0, avec_jeton=False):
    headers = {"Accept": "application/json"}
    data = None
    if methode == "POST":
        data = b"{}"
        headers["Content-Type"] = "application/json"
    if avec_jeton:
        headers["X-Ziskbit-Token"] = str(cfg["token"])
    req = urllib.request.Request(_base(cfg) + chemin, data=data,
                                 headers=headers, method=methode)
    try:
        with ouvre_local().open(req, timeout=timeout) as reponse:
            brut = reponse.read()
    except urllib.error.HTTPError as exc:
        brut = exc.read()
        detail = _detail_erreur(brut)
        if exc.code in (401, 403):
            if "local" in detail.lower():
                message = ("C411 refuse les connexions non locales. "
                           "Vérifie que le panneau utilise bien 127.0.0.1.")
            else:
                message = ("C411 a refusé la demande locale : jeton invalide ou service ancien. "
                           "Relance « Configurer C411 », puis réessaie.")
            raise ErreurC411(message) from exc
        if exc.code == 404:
            raise ErreurC411(
                "Le service C411 répond, mais cette version ne connaît pas cette action. "
                "Mets à jour Ziskbit.") from exc
        if exc.code == 409:
            raise ErreurC411(
                "Le moteur C411 n'est pas initialisé. Utilise On pour le relancer.") from exc
        raise ErreurC411(
            "C411 a refusé l'action locale (HTTP %d). %s"
            % (exc.code, detail or "Réessaie dans un instant.")) from exc
    except (urllib.error.URLError, OSError) as exc:
        raise ServiceInjoignable(
            "C411 ne répond pas sur 127.0.0.1:%d." % int(cfg["port"])) from exc
    try:
        data = json.loads(brut.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ErreurC411("C411 a renvoyé une réponse illisible.") from exc
    if not isinstance(data, dict):
        raise ErreurC411("C411 a renvoyé un état inattendu.")
    return data


def etat(cfg=None):
    """Renvoie l'état du service, sans modifier le moteur."""
    cfg = cfg or lire_config()
    return _requete(cfg, "/status", timeout=2.0)


def action_locale(cfg, nom):
    """Exécute une action simple avec le jeton, sans exposer le secret."""
    if nom not in {"arret", "pause", "reprise", "redemarrer"}:
        raise ErreurC411("Action C411 locale non reconnue.")
    return _requete(cfg, "/action/" + nom, "POST", avec_jeton=True)


def _python_disponible(racine):
    candidats = []
    if racine is not None:
        candidats.append(racine / "runtime" / "Python" / "python.exe")
    executable = Path(sys.executable)
    if executable.name.lower() == "pythonw.exe":
        candidats.append(executable.with_name("python.exe"))
    candidats.append(executable)
    candidats.append(Path(os.environ.get("LOCALAPPDATA", ""))
                     / "Programs" / "Python" / "Python312" / "python.exe")
    for candidat in candidats:
        if str(candidat) and candidat.is_file():
            return candidat
    raise ErreurC411("Python 3.12 est introuvable pour démarrer C411.")


def demarrer(cfg=None):
    """Démarre le processus si nécessaire, puis attend son API locale."""
    cfg = cfg or lire_config()
    racine = cfg["root"]
    if racine is None or not (racine / "c411_autodl.py").is_file():
        raise ErreurC411(
            "Installation c411-autodl introuvable. Vérifie « Configurer C411 ».")
    service = APPS_DIR / "c411-service.py"
    if not service.is_file():
        raise ErreurC411("Le service Ziskbit C411 est introuvable.")
    python = _python_disponible(racine)
    try:
        processus = subprocess.Popen(
            [str(python), str(service)], cwd=str(racine), close_fds=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError as exc:
        raise ErreurC411("Le service C411 n'a pas pu être démarré.") from exc
    for _ in range(20):
        time.sleep(0.5)
        try:
            etat(cfg)
            return
        except ServiceInjoignable:
            pass
        if processus.poll() is not None:
            break
    raise ErreurC411(
        "Le service C411 ne répond pas après son démarrage. "
        "Consulte le journal %s." % (Path(os.environ.get("TEMP", ""))
                                     / "ziskbit-c411-service.log"))


def on(cfg=None):
    """Met C411 en marche : reprise, redémarrage du moteur ou démarrage."""
    cfg = cfg or lire_config()
    try:
        state = str(etat(cfg).get("state") or "")
    except ServiceInjoignable:
        demarrer(cfg)
        return "C411 démarré."
    if state in ETATS_PAUSE:
        _requete(cfg, "/action/reprise", "POST", avec_jeton=True)
        return "C411 repris."
    if state in ETATS_ACTIFS:
        return "C411 est déjà actif."
    # Erreur, configuration incomplète ou arrêt : le endpoint redémarre
    # uniquement le moteur, sans tuer le serveur HTTP local.
    _requete(cfg, "/action/redemarrer", "POST", avec_jeton=True)
    return "Moteur C411 relancé."


def off(cfg=None):
    """Met C411 en pause, sans arrêter le processus ni le serveur HTTP."""
    cfg = cfg or lire_config()
    try:
        state = str(etat(cfg).get("state") or "")
    except ServiceInjoignable:
        return "C411 est déjà arrêté."
    if state in ETATS_PAUSE:
        return "C411 est déjà en pause."
    _requete(cfg, "/action/pause", "POST", avec_jeton=True)
    return "C411 mis en pause."


def redemarrer(cfg=None):
    """Relance le moteur sans redémarrer le service HTTP local."""
    cfg = cfg or lire_config()
    try:
        etat(cfg)
    except ServiceInjoignable:
        demarrer(cfg)
        return "C411 démarré."
    _requete(cfg, "/action/redemarrer", "POST", avec_jeton=True)
    return "Moteur C411 relancé ; le service local reste ouvert."


def basculer(cfg=None):
    """Inverse l'état réel : pause si actif, reprise/démarrage sinon."""
    cfg = cfg or lire_config()
    try:
        state = str(etat(cfg).get("state") or "")
    except ServiceInjoignable:
        return on(cfg)
    if state in ETATS_ACTIFS:
        return off(cfg)
    return on(cfg)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 1 or argv[0] not in {"etat", "on", "off", "restart"}:
        print("Usage : c411_control.py [etat|on|off|restart]", file=sys.stderr)
        return 2
    try:
        action = argv[0]
        if action == "etat":
            print(str(etat().get("state") or "inconnu"))
        elif action == "on":
            print(on())
        elif action == "off":
            print(off())
        else:
            print(redemarrer())
        return 0
    except ErreurC411 as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
