# -*- coding: utf-8 -*-
"""Application zone de notification du serveur Ziskbit.

Icône dans la zone de notification (zone de notification Windows) avec menu :
- Journal          : fenêtre des journaux des services (caméra, interrupteurs)
- Redémarrer       : relance cette application
- Redémarrer caméra : redémarre le service caméra du serveur
- Redémarrer interrupteurs : redémarre le service interrupteurs du serveur
- Quitter          : ferme l'application

Dépendances : pystray + Pillow (inclus dans python\\ du serveur).
"""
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
    """Arrêt propre via le fichier d'arrêt, attente, puis relance."""
    try:
        STOP_CAM.write_text("", encoding="ascii")
    except OSError:
        pass
    pid = lire_pid(LOCK_CAM)
    for _ in range(30):  # jusqu'à 15 s d'arrêt gracieux
        if not pid or not pid_vivant(pid):
            break
        time.sleep(0.5)
    if pid and pid_vivant(pid):
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
        for _ in range(20):  # attendre la fin effective du processus
            if not pid_vivant(pid):
                break
            time.sleep(0.5)
    if pid and pid_vivant(pid):
        return  # ne pas lancer un doublon si l'ancien process résiste
    # Le vieux service consomme le fichier d'arrêt ; s'il est encore là,
    # le nouveau service s'arrêterait immédiatement à son tour.
    try:
        STOP_CAM.unlink()
    except OSError:
        pass
    lancer_script(APPS / "camera-surveillance.py",
                  {"ZISKBIT_CONFIG_DIR": str(SERVICES)})


def redemarrer_interrupteurs():
    """Pas de fichier d'arrêt pour ce service : arrêt forcé du process
    (le verrou PID permet de le retrouver), puis relance."""
    pid = lire_pid(LOCK_BTN)
    if pid and pid_vivant(pid):
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
        for _ in range(20):
            if not pid_vivant(pid):
                break
            time.sleep(0.5)
    if pid and pid_vivant(pid):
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
