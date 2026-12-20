# -*- coding: utf-8 -*-
"""launch.py — dispatcher des actions du panneau de bureau Ziskbit.

Appelé par le panneau via lance-silencieux.exe. Actions : lighting,
climate, setup, camera, ziskbit, generateur, nfc, c411, c411-gui,
stockage, configuration, telephone-assistant, photos, log, midi, lanceur,
tutoriels, ecran-boitier, videosurveillance, captures, videosdiscord.
"""


import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
import winreg
import ctypes

CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_CONSOLE = 0x00000010


def message(texte, titre="Ziskbit"):
    """Boîte de message Windows."""
    ctypes.windll.user32.MessageBoxW(0, texte, titre, 0x30)


def informations(texte, titre="Ziskbit"):
    ctypes.windll.user32.MessageBoxW(0, texte, titre, 0x40)


def powershell_cache(arguments):
    subprocess.Popen(
        [os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                      "System32", "WindowsPowerShell", "v1.0", "powershell.exe")]
        + arguments,
        creationflags=CREATE_NO_WINDOW)


def powershell_visible(arguments):
    subprocess.Popen(
        [os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                      "System32", "WindowsPowerShell", "v1.0", "powershell.exe")]
        + arguments,
        creationflags=CREATE_NEW_CONSOLE)


def lancer_visible(programme, arguments=None):
    subprocess.Popen([programme] + (arguments or []))


def est_racine_app(candidate):
    if not candidate:
        return False
    if not os.path.isdir(candidate):
        return False
    essais = [
        os.path.join(candidate, "lanceur", "lance-silencieux.exe"),
        os.path.join(candidate, "apps", "lampe_gui.py"),
        os.path.join(candidate, "apps", "Ziskbit-Eclairage.exe"),
        os.path.join(candidate, "lanceur-disquettes.vbs"),
        os.path.join(candidate, "lampe_gui.py"),
    ]
    return any(os.path.isfile(e) for e in essais)


def racine_depuis_registre():
    """Lit la clé Run de Ziskbit (ou FloppyNexus, ancien nom) et en
    déduit le dossier d'installation."""
    for cle in ("Software\\Microsoft\\Windows\\CurrentVersion\\Run\\Ziskbit",
                "Software\\Microsoft\\Windows\\CurrentVersion\\Run\\FloppyNexus"):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, cle) as k:
                commande = winreg.QueryValueEx(k, "")[0]
        except OSError:
            continue
        for marqueur in ("lanceur-disquettes.vbs", "lance-silencieux.exe"):
            p = commande.lower().find(marqueur)
            if p < 0:
                continue
            script = commande[p:p + len(marqueur)]
            # Remonte le chemin complet : la commande peut citer le script.
            avant = commande[:p]
            debut = max(avant.rfind('"'), avant.rfind(" ")) + 1
            script = commande[debut:p + len(marqueur)]
            candidat = os.path.dirname(script)
            if est_racine_app(candidat):
                return candidat
            candidat = os.path.dirname(candidat)
            if est_racine_app(candidat):
                return candidat
    return ""


def racine_depuis_raccourci():
    """Raccourci du menu Démarrer : l'argument porte le chemin du lanceur.
    Lecture sans dépendance : on cherche le texte du chemin cible dans le
    binaire .lnk (les chemins y sont stockés en clair)."""
    raccourci = os.path.join(
        os.environ.get("APPDATA", ""),
        "Microsoft", "Windows", "Start Menu", "Programs", "Ziskbit", "Ziskbit.lnk")
    if not os.path.isfile(raccourci):
        return ""
    try:
        with open(raccourci, "rb") as f:
            brut = f.read()
    except OSError:
        return ""
    for encodage in ("utf-16-le", "mbcs"):
        try:
            texte = brut.decode(encodage, errors="ignore")
        except Exception:
            continue
        for marqueur in ("lance-silencieux.exe",):
            p = texte.lower().find(marqueur)
            if p < 0:
                continue
            debut = max(texte.rfind('"', 0, p), texte.rfind("\x00", 0, p),
                        texte.rfind(" ", 0, p)) + 1
            candidat = os.path.dirname(texte[debut:p + len(marqueur)])
            if est_racine_app(candidat):
                return candidat
            candidat = os.path.dirname(candidat)
            if est_racine_app(candidat):
                return candidat
    return ""


def trouver_racine():
    via = racine_depuis_raccourci()
    if via:
        return via
    via = racine_depuis_registre()
    if via:
        return via
    candidats = [
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Ziskbit"),
        r"C:\Ziskbit",
        r"C:\Floppy",
        os.path.join(os.environ.get("USERPROFILE", ""), "Ziskbit"),
    ]
    for candidat in candidats:
        if est_racine_app(candidat):
            return candidat
    return ""


def trouver_pythonw():
    candidats = [
        os.path.join(root, "runtime", "Python", "pythonw.exe"),
        r"C:\Ziskbit\runtime\Python\pythonw.exe",
        os.path.join(os.environ.get("LOCALAPPDATA", ""),
                     "Programs", "Python", "Python312", "pythonw.exe"),
    ]
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Python\PythonCore\3.12\InstallPath") as k:
            dossier = winreg.QueryValueEx(k, "")[0]
        if dossier:
            candidats.append(os.path.join(dossier, "pythonw.exe"))
    except OSError:
        pass
    for candidat in candidats:
        if os.path.isfile(candidat):
            return candidat
    return ""


def lancer_module(exe_relatif, py_relatif, args_sup=None):
    """Préfère l'exécutable compilé du module, sinon le script Python."""
    cible = os.path.join(root, exe_relatif)
    if os.path.isfile(cible):
        lancer_visible(cible, args_sup)
        return
    script = os.path.join(root, "apps", py_relatif)
    if not os.path.isfile(script):
        script = os.path.join(root, py_relatif)
    if os.path.isfile(script):
        pythonw = trouver_pythonw()
        if pythonw:
            lancer_visible(pythonw, [script] + (args_sup or []))
            return
    message("Ce module n'est pas présent dans cette installation : " + exe_relatif)


def script_python(relatif):
    script = os.path.join(root, "apps", relatif)
    if not os.path.isfile(script):
        script = os.path.join(root, relatif)
    if not os.path.isfile(script):
        message("Fichier introuvable : " + relatif)
        return ""
    pythonw = trouver_pythonw()
    if not pythonw:
        message("pythonw.exe est introuvable sur ce PC.")
        return ""
    return pythonw, script


def demarrer_python_cache(relatif, arguments=None):
    paire = script_python(relatif)
    if not paire:
        return
    pythonw, script = paire
    subprocess.Popen([pythonw, script] + (arguments or []), cwd=root)


def action_nfc():
    # Démarre les services (processus fusionné ziskbit-services.py, qui
    # transmet au superviseur s'il tourne déjà), puis ouvre le volet
    # tkinter « Tags NFC et QR codes » (plus aucune page web côté PC).
    demarrer_python_cache("ziskbit-services.py", ["nfc"])
    time.sleep(0.9)
    lancer_module(r"apps\Ziskbit-Nfc.exe", "nfc_gui.py")


def action_photos():
    paire = script_python(r"apps\photos.py")
    if not paire:
        return
    pythonw, script = paire
    subprocess.Popen([pythonw, script])


def action_videosdiscord():
    lancer_module(r"apps\Ziskbit-VideosDiscord.exe", "videosdiscord_gui.py")


def action_setup():
    script = os.path.join(root, "apps", "enregistrer-identifiants-camera.ps1")
    if not os.path.isfile(script):
        script = os.path.join(root, "enregistrer-identifiants-camera.ps1")
    if os.path.isfile(script):
        powershell_visible(["-NoProfile", "-ExecutionPolicy", "Bypass",
                            "-File", script])
    else:
        message("enregistrer-identifiants-camera.ps1 est introuvable dans cette installation.")


def action_camera():
    camera = os.path.join(os.path.dirname(os.path.abspath(__file__)), "Camera.ps1")
    powershell_cache(["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", camera,
                      "-InstallRoot", root])


def action_ziskbit():
    # Lanceur Python (tray, disquettes, menu), lancé sans fenêtre via
    # lance-silencieux.exe.
    script_py = os.path.join(root, "lanceur", "ziskbit-launcher.py")
    silencieux = os.path.join(root, "lanceur", "lance-silencieux.exe")
    if os.path.isfile(script_py) and os.path.isfile(silencieux):
        subprocess.Popen([silencieux, script_py],
                         creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        message("Le lanceur de disquettes n'est pas présent dans cette installation.")


def action_log():
    journal = os.path.join(tempfile.gettempdir(), "ziskbit-launcher.log")
    if not os.path.isfile(journal):
        informations("Le journal sera disponible après le premier démarrage du lanceur.")
    else:
        lancer_visible("notepad.exe", [journal])


def action_lanceur():
    script = os.path.join(root, "lanceur", "ziskbit-launcher.ps1")
    if not os.path.isfile(script):
        script = os.path.join(root, "ziskbit-launcher.ps1")
    if os.path.isfile(script):
        powershell_cache(["-STA", "-NoProfile", "-ExecutionPolicy", "Bypass",
                          "-File", script, "-Restart"])
    else:
        message("Le lanceur n'est pas présent dans cette installation.")


def action_tutoriels():
    doc = os.path.join(root, "docs", "TUTORIELS.md")
    if os.path.isfile(doc):
        lancer_visible("notepad.exe", [doc])
    else:
        message("TUTORIELS.md est introuvable dans cette installation.")


def action_c411():
    port = 8412
    cfg = os.path.join(os.environ.get("LOCALAPPDATA", ""),
                       "Ziskbit", "c411-service.json")
    if os.path.isfile(cfg):
        try:
            with open(cfg, "r", encoding="utf-8") as f:
                port = int(json.load(f).get("port", port))
        except Exception:
            port = 8412
    url = "http://127.0.0.1:%d/" % port
    actif = False
    try:
        with urllib.request.urlopen(url + "status", timeout=0.8) as reponse:
            actif = reponse.status == 200
    except Exception:
        actif = False
    if not actif:
        ctrl = os.path.join(root, "apps", "c411-control.ps1")
        if not os.path.isfile(ctrl):
            ctrl = os.path.join(root, "c411-control.ps1")
        if os.path.isfile(ctrl):
            powershell_cache(["-NoProfile", "-ExecutionPolicy", "Bypass",
                              "-File", ctrl, "-Action", "start"])
            time.sleep(1.5)
    os.startfile(url)


def action_captures():
    defaut = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Ziskbit", "camera")
    dossier = ""
    cfg = os.path.join(os.environ.get("LOCALAPPDATA", ""),
                       "Ziskbit", "camera-surveillance.json")
    if os.path.isfile(cfg):
        try:
            with open(cfg, "r", encoding="utf-8") as f:
                dossier = json.load(f).get("dossier", "") or ""
        except Exception:
            dossier = ""
    if not dossier or not os.path.isdir(dossier):
        dossier = defaut
        if not os.path.isdir(dossier):
            try:
                os.makedirs(dossier)
            except OSError:
                pass
    os.startfile(dossier)


ACTIONS = {
    "lighting": lambda: lancer_module(r"apps\Ziskbit-Eclairage.exe", "lampe_gui.py"),
    "climate": lambda: lancer_module(r"apps\Ziskbit-Climat.exe", r"scripts\dashboard\daikin_controller.py"),
    "setup": action_setup,
    "camera": action_camera,
    "ziskbit": action_ziskbit,
    "generateur": lambda: lancer_module(r"apps\Ziskbit-Generateur.exe", "nfc-generateur.py"),
    "nfc": action_nfc,
    "c411": action_c411,
    "c411-gui": lambda: lancer_module(r"apps\Ziskbit-C411.exe", "c411_gui.py"),
    "stockage": lambda: lancer_module(r"apps\Ziskbit-Stockage.exe", "stockage_gui.py"),
    "configuration": lambda: lancer_module(r"apps\Ziskbit-Configuration.exe", "configuration_gui.py"),
    "telephone-assistant": lambda: lancer_module(r"apps\Ziskbit-Telephone.exe", "telephone_gui.py"),
    "photos": action_photos,
    "log": action_log,
    "midi": lambda: lancer_module(r"apps\Ziskbit-Midi.exe", "midi_gui.py"),
    "lanceur": action_lanceur,
    "tutoriels": action_tutoriels,
    "ecran-boitier": lambda: lancer_module(r"apps\Ziskbit-Ecran.exe", "ecran-boitier_gui.py"),
    "videosurveillance": lambda: lancer_module(r"apps\Ziskbit-Configuration.exe", "configuration_gui.py"),
    "captures": action_captures,
    "videosdiscord": action_videosdiscord,
}


def main():
    global root
    module = sys.argv[1].lower() if len(sys.argv) > 1 else ""
    root = trouver_racine()
    if not root:
        message("Ziskbit est introuvable. Vérifie le dossier d'installation.")
        sys.exit(1)
    action = ACTIONS.get(module)
    if action is None:
        message("Action inconnue dans le panneau Ziskbit.")
        sys.exit(1)
    action()


if __name__ == "__main__":
    main()
