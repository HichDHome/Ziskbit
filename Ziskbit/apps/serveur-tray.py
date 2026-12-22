# -*- coding: utf-8 -*-
"""Application zone de notification du serveur Ziskbit.

Icône dans la zone de notification (zone de notification Windows) avec menu :
- Journal          : fenêtre des journaux des services (caméra, interrupteurs)
- Redémarrer       : relance cette application
- Redémarrer caméra : redémarre le service caméra du serveur
- Redémarrer interrupteurs : redémarre le service interrupteurs du serveur
- Quitter          : ferme l'application

Les redémarrages éliminent aussi les processus Python doublons/orphelins qui
exécutent le même script que le service, pas seulement le PID du verrou.

Dépendances : pystray + Pillow (inclus dans python\\ du serveur).
"""
import base64
import ctypes
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

SERVICES = Path(os.environ.get("ZISKBIT_CONFIG_DIR") or r"C:\SERVICES")
APPS = SERVICES / "apps"
TUYA = SERVICES / "tuya"
PYTHONW = SERVICES / "python" / "pythonw.exe"
LOCK_CAM = SERVICES / "camera-surveillance.lock"
LOCK_BTN = TUYA / "interrupteurs-service.lock"
STOP_CAM = SERVICES / "camera-surveillance.stop"
JOURNAL = APPS / "journal-serveur.py"
JOURNAL_CAM = Path(os.environ.get("TEMP", str(SERVICES))) / "ziskbit-camera-surveillance.log"
JOURNAL_BTN = TUYA / "interrupteurs-service.log"
SYSTEM32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
POWERSHELL = SYSTEM32 / "WindowsPowerShell" / "v1.0" / "powershell.exe"
TASKKILL = SYSTEM32 / "taskkill.exe"

# Commande PowerShell exécutée via -EncodedCommand : aucun quoting à gérer.
# Sortie : un PID par ligne. Exclusions : --statut et le processus du tray.
SCRIPT_DETECTION_PS = """
$nomScript = $env:ZISKBIT_SCRIPT_A_DETECTER
$pidExclu = [int]$env:ZISKBIT_PID_A_EXCLURE
$motif = [regex]::Escape($nomScript)
Get-CimInstance Win32_Process -Filter \"Name='python.exe' OR Name='pythonw.exe'\" -ErrorAction Stop |
    Where-Object {
        $_.ProcessId -ne $pidExclu -and
        $null -ne $_.CommandLine -and
        $_.CommandLine -match $motif -and
        $_.CommandLine -notmatch '--statut'
    } |
    ForEach-Object { $_.ProcessId }
"""


def journaliser(message, chemin):
    """Ajoute une ligne au journal du service concerné (visible dans Journal)."""
    ligne = "[{}] {}".format(time.strftime("%Y-%m-%d %H:%M:%S"), message)
    try:
        chemin.parent.mkdir(parents=True, exist_ok=True)
        with chemin.open("a", encoding="utf-8") as f:
            f.write(ligne + "\n")
    except OSError:
        pass


def pid_vivant(pid):
    if pid <= 0:
        return False
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if handle:
            kernel32.CloseHandle(handle)
            return True
        return False
    except Exception:
        return False


def lire_pid(lock):
    try:
        return int(Path(lock).read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return 0


def pid_processus_service(script_nom):
    """PID des python.exe/pythonw.exe exécutant script_nom.

    Exclut les appels « --statut » et le processus du tray lui-même.
    Lève une exception si PowerShell/WMI est indisponible : le redémarrage
    sera alors annulé plutôt que de risquer un doublon.
    """
    if not POWERSHELL.exists():
        raise OSError("PowerShell introuvable : {}".format(POWERSHELL))
    env = dict(os.environ)
    env["ZISKBIT_SCRIPT_A_DETECTER"] = script_nom
    env["ZISKBIT_PID_A_EXCLURE"] = str(os.getpid())
    encode = base64.b64encode(
        SCRIPT_DETECTION_PS.encode("utf-16le")).decode("ascii")
    resultat = subprocess.run(
        [str(POWERSHELL), "-NoProfile", "-NonInteractive",
         "-EncodedCommand", encode],
        env=env, capture_output=True, text=True, errors="replace", timeout=15)
    if resultat.returncode != 0:
        raise RuntimeError("PowerShell a échoué : {}".format(
            resultat.stderr.strip() or "code {}".format(resultat.returncode)))
    pids = []
    for ligne in resultat.stdout.splitlines():
        ligne = ligne.strip()
        if ligne.isdigit():
            pid = int(ligne)
            if pid > 0 and pid != os.getpid() and pid not in pids:
                pids.append(pid)
    return pids


def tuer_et_attendre(pid, journal, secondes=10):
    """Tue un processus et ses enfants, puis attend sa sortie effective."""
    if not pid or not pid_vivant(pid):
        return True
    try:
        subprocess.run([str(TASKKILL), "/F", "/T", "/PID", str(pid)],
                       capture_output=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as exc:
        journaliser("Échec taskkill PID {}: {}".format(pid, exc), journal)
        return False
    for _ in range(secondes * 2):
        if not pid_vivant(pid):
            return True
        time.sleep(0.5)
    return not pid_vivant(pid)


def arreter_doublons(script_nom, journal, exclure=()):
    """Détecte et tue les autres processus du même script que le service.

    Retourne False si la détection échoue ou si un doublon résiste : le
    appelant doit alors annuler la relance pour ne pas créer un doublon.
    """
    try:
        pids = pid_processus_service(script_nom)
    except Exception as exc:
        journaliser("Détection des doublons {} impossible : {}".format(
            script_nom, exc), journal)
        return False
    restants = [pid for pid in pids if pid not in exclure]
    if not restants:
        return True
    journaliser("Doublons/orphelins détectés pour {}: {}".format(
        script_nom, ", ".join(str(pid) for pid in restants)), journal)
    ok = True
    for pid in restants:
        if tuer_et_attendre(pid, journal):
            journaliser("Doublon/orphelin {} arrêté pour {}.".format(
                pid, script_nom), journal)
        else:
            journaliser("Impossible d'arrêter le doublon/orphelin {} pour {}.".format(
                pid, script_nom), journal)
            ok = False
    return ok


def lancer_script(script, env_extra=None):
    script = Path(script)
    if not PYTHONW.exists() or not script.exists():
        return
    env = dict(os.environ)
    if env_extra:
        env.update(env_extra)
    subprocess.Popen([str(PYTHONW), str(script)], env=env, cwd=str(APPS),
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def redemarrer_camera():
    """Arrêt propre, élimination des doublons, puis relance de la caméra."""
    journal = JOURNAL_CAM
    try:
        STOP_CAM.write_text("", encoding="ascii")
    except OSError:
        pass
    pid = lire_pid(LOCK_CAM)
    for _ in range(30):  # jusqu'à 15 s d'arrêt gracieux
        if not pid or not pid_vivant(pid):
            break
        time.sleep(0.5)
    if pid and pid_vivant(pid) and not tuer_et_attendre(pid, journal):
        journaliser("Processus caméra légitime {} résiste : relance annulée.".format(pid),
                    journal)
        return
    if pid and pid_vivant(pid):
        return  # ne pas lancer de doublon si l'ancien process résiste
    if not arreter_doublons("camera-surveillance.py", journal,
                            exclure={pid} if pid else set()):
        journaliser("Relance caméra annulée : doublon détecté non éliminé ou détection impossible.",
                    journal)
        return
    # Le vieux service consomme le fichier d'arrêt ; s'il est encore là,
    # le nouveau service s'arrêterait immédiatement à son tour.
    try:
        STOP_CAM.unlink()
    except OSError:
        pass
    lancer_script(APPS / "camera-surveillance.py",
                  {"ZISKBIT_CONFIG_DIR": str(SERVICES)})


def redemarrer_interrupteurs():
    """Arrêt forcé du PID du verrou, élimination des doublons, puis relance."""
    journal = JOURNAL_BTN
    pid = lire_pid(LOCK_BTN)
    if pid and pid_vivant(pid) and not tuer_et_attendre(pid, journal):
        journaliser("Processus interrupteurs légitime {} résiste : relance annulée.".format(pid),
                    journal)
        return
    if pid and pid_vivant(pid):
        return
    if not arreter_doublons("interrupteurs-service.py", journal,
                            exclure={pid} if pid else set()):
        journaliser("Relance interrupteurs annulée : doublon détecté non éliminé ou détection impossible.",
                    journal)
        return
    lancer_script(APPS / "interrupteurs-service.py",
                  {"ZISKBIT_TUYA_DIR": str(TUYA)})


def main():
    import pystray
    from PIL import Image, ImageDraw

    def image_icon():
        img = Image.new("RGBA", (64, 64), (30, 30, 46, 255))
        d = ImageDraw.Draw(img)
        d.ellipse((6, 6, 58, 58), fill=(139, 92, 246, 255))
        d.rectangle((20, 20, 44, 44), fill=(255, 255, 255, 255))
        return img

    def on_journal(icon, item):
        lancer_script(JOURNAL)

    def on_redemarrer(icon, item):
        if getattr(sys, "frozen", False):
            subprocess.Popen([sys.executable])
        else:
            subprocess.Popen([sys.executable, os.path.abspath(__file__)])
        icon.stop()

    def on_camera(icon, item):
        threading.Thread(target=redemarrer_camera, daemon=True).start()

    def on_interrupteurs(icon, item):
        threading.Thread(target=redemarrer_interrupteurs, daemon=True).start()

    def on_quitter(icon, item):
        icon.stop()

    menu = pystray.Menu(
        pystray.MenuItem("Journal", on_journal),
        pystray.MenuItem("Redémarrer", on_redemarrer),
        pystray.MenuItem("Redémarrer caméra", on_camera),
        pystray.MenuItem("Redémarrer interrupteurs", on_interrupteurs),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quitter", on_quitter),
    )
    pystray.Icon("ziskbit-serveur", image_icon(), "Ziskbit · Serveur", menu).run()


if __name__ == "__main__":
    main()
