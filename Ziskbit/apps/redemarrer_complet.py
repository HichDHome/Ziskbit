# -*- coding: utf-8 -*-
"""redemarrer_complet.py — Redémarre toute l'application Ziskbit.

Modes :
    python redemarrer_complet.py              # redémarrage complet (défaut)
    python redemarrer_complet.py --verifier   # liste les processus Ziskbit et les zombies
    python redemarrer_complet.py --nettoyer   # tue les processus zombies (doublons)

Le redémarrage complet :
  1. Détecte et tue les processus zombies (doublons)
  2. Arrête les services via l'API de contrôle du superviseur
  3. Tue les processus restants (panneau, lanceur)
  4. Relance : services, panneau, lanceur
"""

import os
import subprocess
import sys
import time
import urllib.request

DOSSIER = os.path.dirname(os.path.abspath(__file__))
APPS = DOSSIER
LANCEUR = os.path.join(os.path.dirname(DOSSIER), "lanceur", "ziskbit-launcher.py")
PORT_CONTROLE = 8420
# Services arrêtés avant un redémarrage global. NFC reste exclu du démarrage
# par défaut ; la liste persistante est relue par le superviseur au relancement.
SERVICES = ["stockage", "monitoring_lcd", "midi", "camera", "telephone", "temperature"]

# Processus Ziskbit connus et leur rôle
PROCESSUS_CONNUS = {
    "ziskbit-services.py": "Superviseur de services",
    "ziskbit-panel.py": "Panneau du bureau",
    "ziskbit-launcher.py": "Lanceur (icône zone de notification)",
    "c411-service.py": "Service C411",
    "midi_gui.py": "Volet MIDI",
    "configuration_gui.py": "Paramètres",
    "lampe_gui.py": "Volet Éclairage",
    "ambilight.py": "Ambilight",
    "geometrie_volets.py": "Surveillance VLC",
}


def journaliser(msg):
    try:
        log = os.path.join(os.environ.get("TEMP", DOSSIER), "ziskbit-redemarrrage.log")
        with open(log, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%H:%M:%S"), msg))
    except OSError:
        pass


def lister_processus_ziskbit():
    """Liste les processus Python dont la ligne de commande contient 'Ziskbit'.

    Retourne une liste de dicts : {pid, nom, commande}.
    """
    ps_cmd = (
        "powershell -NoProfile -Command \""
        "Get-CimInstance Win32_Process -Filter \\\"Name='python.exe' Or Name='pythonw.exe'\\\" | "
        "Where-Object { $_.CommandLine -match 'Ziskbit' } | "
        "Select-Object ProcessId, Name, CommandLine | "
        "ConvertTo-Json \""
    )
    try:
        result = subprocess.run(ps_cmd, shell=True, capture_output=True,
                                text=True, timeout=15, encoding="utf-8",
                                errors="replace")
        if result.returncode != 0:
            return []
        import json
        data = json.loads(result.stdout.strip() or "[]")
        if isinstance(data, dict):
            data = [data]
        processus = []
        for p in data:
            cmd = p.get("CommandLine", "") or ""
            # Extrait le nom du script
            nom = ""
            for connu in PROCESSUS_CONNUS:
                if connu in cmd:
                    nom = connu
                    break
            if not nom:
                # Nom générique : dernier élément du chemin
                parties = cmd.replace('"', " ").split()
                for part in reversed(parties):
                    if part.endswith(".py"):
                        nom = os.path.basename(part)
                        break
            processus.append({
                "pid": p.get("ProcessId"),
                "nom": nom or "inconnu",
                "commande": cmd[:120],
            })
        return processus
    except Exception as exc:
        journaliser("Erreur listage processus : %s" % exc)
        return []


def detecter_zombies(processus):
    """Détecte les doublons : plusieurs instances du même script.

    Retourne la liste des PID à tuer (tous sauf le plus ancien de chaque
    script dupliqué).
    """
    par_nom = {}
    for p in processus:
        par_nom.setdefault(p["nom"], []).append(p)
    zombies = []
    for nom, instances in par_nom.items():
        if len(instances) > 1:
            # Garde le plus petit PID (plus ancien), tue les autres
            instances_triees = sorted(instances, key=lambda x: x["pid"])
            for inst in instances_triees[1:]:
                zombies.append(inst)
    return zombies


def tuer_pid(pid):
    """Tue un processus par son PID."""
    try:
        subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                       capture_output=True, timeout=5)
        journaliser("Processus %s tué" % pid)
        return True
    except Exception as exc:
        journaliser("Erreur tuer PID %s : %s" % (pid, exc))
        return False


def arreter_services():
    """Demande l'arrêt de chaque service via l'API de contrôle."""
    for svc in SERVICES:
        try:
            urllib.request.urlopen(
                "http://127.0.0.1:%d/arreter/%s" % (PORT_CONTROLE, svc),
                timeout=2).read()
            journaliser("Arrêt demandé : %s" % svc)
        except Exception:
            pass
    time.sleep(2)


def tuer_processus(nom_fichier):
    """Tue les processus Python dont la ligne de commande contient nom_fichier."""
    for p in lister_processus_ziskbit():
        if nom_fichier in p["commande"]:
            tuer_pid(p["pid"])


def obtenir_pythonw():
    """Trouve pythonw.exe à côté de python.exe ou dans le PATH."""
    if getattr(sys, "frozen", False):
        return sys.executable
    voisin = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if os.path.exists(voisin):
        return voisin
    return sys.executable


def relancer():
    """Relance les services, le panneau et le lanceur."""
    pythonw = obtenir_pythonw()

    try:
        # Sans argument, le superviseur respecte services-demarrage.json.
        subprocess.Popen(
            [pythonw, os.path.join(APPS, "ziskbit-services.py")],
            cwd=APPS,
            creationflags=subprocess.CREATE_NO_WINDOW
            if hasattr(subprocess, "CREATE_NO_WINDOW") else 0)
        journaliser("Services relancés")
    except Exception as exc:
        journaliser("Erreur relance services : %s" % exc)

    time.sleep(1)

    try:
        subprocess.Popen([pythonw, os.path.join(APPS, "ziskbit-panel.py")],
                         cwd=APPS)
        journaliser("Panneau relancé")
    except Exception as exc:
        journaliser("Erreur relance panneau : %s" % exc)

    if os.path.exists(LANCEUR):
        try:
            subprocess.Popen([pythonw, LANCEUR], cwd=os.path.dirname(LANCEUR))
            journaliser("Lanceur relancé")
        except Exception as exc:
            journaliser("Erreur relance lanceur : %s" % exc)


def mode_verifier():
    """Affiche les processus Ziskbit et les zombies détectés."""
    processus = lister_processus_ziskbit()
    print("=== Processus Ziskbit actifs ===")
    if not processus:
        print("  (aucun)")
    for p in processus:
        role = PROCESSUS_CONNUS.get(p["nom"], "")
        print("  PID %-6s %-28s %s" % (p["pid"], p["nom"], role))
    zombies = detecter_zombies(processus)
    print("\n=== Zombies détectés (doublons) ===")
    if not zombies:
        print("  (aucun)")
    for z in zombies:
        print("  PID %-6s %s" % (z["pid"], z["nom"]))
    print("\nUtilise --nettoyer pour les tuer, ou sans argument pour redémarrer.")
    return 0


def mode_nettoyer():
    """Tue les processus zombies (doublons)."""
    processus = lister_processus_ziskbit()
    zombies = detecter_zombies(processus)
    if not zombies:
        print("Aucun zombie détecté.")
        return 0
    print("Tuer %d processus zombie(s) :" % len(zombies))
    for z in zombies:
        print("  PID %-6s %s" % (z["pid"], z["nom"]))
        tuer_pid(z["pid"])
    print("Nettoyage terminé.")
    return 0


def redemarrer_complet():
    """Redémarrage complet avec nettoyage des zombies."""
    journaliser("=== Redémarrage complet demandé ===")
    # 1. Nettoie les zombies d'abord
    processus = lister_processus_ziskbit()
    zombies = detecter_zombies(processus)
    for z in zombies:
        journaliser("Zombie tué : PID %s (%s)" % (z["pid"], z["nom"]))
        tuer_pid(z["pid"])
    # 2. Arrête les services proprement via l'API
    arreter_services()
    # 3. Tue le superviseur lui-même (sinon le nouveau détecte le port 8420
    #    occupé et se termine sans relancer les services)
    tuer_processus("ziskbit-services.py")
    time.sleep(2)  # laisse le port 8420 se libérer
    # 4. Tue les processus restants
    tuer_processus("ziskbit-panel.py")
    tuer_processus("ziskbit-launcher.py")
    time.sleep(1)
    # 5. Relance tout
    relancer()
    journaliser("=== Redémarrage terminé ===")
    return 0


def main():
    args = sys.argv[1:]
    if "--verifier" in args:
        return mode_verifier()
    if "--nettoyer" in args:
        return mode_nettoyer()
    return redemarrer_complet()


if __name__ == "__main__":
    sys.exit(main())
