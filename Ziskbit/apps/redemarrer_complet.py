# -*- coding: utf-8 -*-
"""redemarrer_complet.py — Redémarre toute l'application Ziskbit.

Modes :
    python redemarrer_complet.py              # redémarrage complet (défaut)
    python redemarrer_complet.py --verifier   # liste les processus Ziskbit et les zombies
    python redemarrer_complet.py --nettoyer   # tue les processus zombies (doublons)

Le redémarrage complet :
  1. Détecte les processus zombies (doublons)
  2. Arrête les services via l'API de contrôle du superviseur
  3. Tue tous les processus clients restants dans UN SEUL taskkill groupé
  4. Relance : services, panneau, lanceur
"""

import os
import re
import shlex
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

# Scripts clients reconnus, y compris les volets et les services séparés.
# Les chemins relatifs sont acceptés : la comparaison porte sur le basename.
SCRIPTS_ZISKBIT = frozenset({
    "configuration_gui.py", "lampe_gui.py", "midi_gui.py", "c411_gui.py",
    "nfc_gui.py", "ecran-boitier_gui.py", "gestionnaire_taches.py",
    "ziskbit-panel.py", "ziskbit-launcher.py", "ziskbit-services.py",
    "surcouche.py", "camera-surveillance.py", "c411-service.py",
    "stockage-service.py", "nfc-serveur.py", "midi-nexus.py",
    "monitoring-lcd-service.py", "telephone-surveillance.py",
    "evenements_systeme.py", "parametres-services.py", "stockage_gui.py",
    "telephone_gui.py", "lampe.py", "ambilight.py", "geometrie_volets.py",
    "launch.py", "redemarrer_complet.py", "interrupteurs-service.py",
    "panneau-serveur.py", "serveur-tray.py", "journal-serveur.py",
    "videosdiscord_serveur.py", "videosdiscord_gui.py", "photos.py",
    "cours.py", "audio_player.py", "button_actions.py", "tuya_buttons.py",
    "lcd-soeyi.py", "nfc-generateur.py", "nfc-biblio.py",
})

# Processus Ziskbit connus et leur rôle (les autres gardent leur nom de script).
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
    "gestionnaire_taches.py": "Gestionnaire des tâches",
    "nfc_gui.py": "Volet NFC",
    "ecran-boitier_gui.py": "Volet écran du boîtier",
    "surcouche.py": "Surcouche",
    "camera-surveillance.py": "Caméra",
}
for _nom_script in SCRIPTS_ZISKBIT:
    PROCESSUS_CONNUS.setdefault(_nom_script, _nom_script)


def journaliser(msg):
    try:
        log = os.path.join(os.environ.get("TEMP", DOSSIER), "ziskbit-redemarrrage.log")
        with open(log, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%H:%M:%S"), msg))
    except OSError:
        pass


def _arguments_commande(commande):
    try:
        return shlex.split(commande, posix=False)
    except ValueError:
        return commande.replace('"', " ").split()


def _nom_script_commande(commande):
    """Extrait un script connu d'une commande absolute ou relative."""
    for argument in _arguments_commande(commande):
        nom = argument.strip().strip('"').replace("\\", "/").rsplit("/", 1)[-1].lower()
        if nom in SCRIPTS_ZISKBIT:
            return nom
    # Repli pour les chemins entre guillemets ou contenant des espaces.
    for connu in SCRIPTS_ZISKBIT:
        motif = r"(?:^|[\s\"\\'])" + re.escape(connu) + r"(?=$|[\s\"'])"
        if re.search(motif, commande, re.IGNORECASE):
            return connu
    return ""


def _est_profil_utilisateur_local(valeur):
    """Reconnaît C:\\Users\\<utilisateur>\\ sans bloquer Python client."""
    texte = str(valeur).strip().strip('"').replace("/", "\\")
    return bool(re.match(r"^[A-Za-z]:\\Users\\[^\\]+\\", texte))


def est_processus_serveur(commande):
    """Protège les chemins serveur sans exclure Python ou ziskbit-services client."""
    if not commande:
        return False
    chemin_complet = commande.replace("/", "\\")
    if ("SERVICES" in commande or
            re.search(r"(?:^|\\)SERVICES(?:\\|$)", chemin_complet, re.IGNORECASE)):
        return True
    # Le Python du client est souvent installé sous C:\\Users\\Hichem.
    # Ce profil local n'est pas un marqueur de serveur ; tout autre chemin
    # HICHEM (partage serveur, camera, interrupteurs…) reste protégé.
    for argument in _arguments_commande(commande):
        if ("HICHEM" in argument.upper()
                and not _est_profil_utilisateur_local(argument)):
            return True
    return False


def lister_processus_ziskbit():
    """Liste les processus Python clients dont le script est reconnu.

    La requête PowerShell ne filtre pas sur « Ziskbit » : les scripts lancés
    avec un chemin relatif sont ainsi détectés. Les commandes serveur sont
    exclues avant tout retour ou action de kill.
    """
    ps_cmd = (
        "powershell -NoProfile -Command \""
        "Get-CimInstance Win32_Process -Filter \\\"Name='python.exe' Or Name='pythonw.exe'\\\" | "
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
        if not isinstance(data, list):
            return []
        processus = []
        for p in data:
            if not isinstance(p, dict):
                continue
            cmd = p.get("CommandLine", "") or ""
            if est_processus_serveur(cmd):
                continue
            nom = _nom_script_commande(cmd)
            if not nom:
                continue
            try:
                pid = int(p.get("ProcessId"))
            except (TypeError, ValueError):
                continue
            processus.append({"pid": pid, "nom": nom, "commande": cmd})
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


def pids_a_tuer(processus):
    """Filtre les PID clients autorisés, sans le script de redémarrage."""
    pid_courant = os.getpid()
    pids = []
    for p in processus:
        try:
            pid = int(p.get("pid"))
        except (AttributeError, TypeError, ValueError):
            continue
        commande = p.get("commande", "") or ""
        if est_processus_serveur(commande):
            continue
        # Le script courant et ses éventuels doublons doivent survivre pour
        # pouvoir relancer les services, le panneau et le lanceur.
        if pid == pid_courant or p.get("nom") == "redemarrer_complet.py":
            continue
        if pid not in pids:
            pids.append(pid)
    return pids


def tuer_processus_groupes(processus):
    """Tue tous les PID clients dans UN SEUL appel taskkill."""
    pids = pids_a_tuer(processus)
    if not pids:
        return True
    commande = ["taskkill", "/F"]
    for pid in pids:
        commande.extend(["/PID", str(pid)])
    try:
        resultat = subprocess.run(commande, capture_output=True, timeout=20)
    except Exception as exc:
        journaliser("Erreur taskkill groupé : %s" % exc)
        return False
    if resultat.returncode != 0:
        journaliser("Erreur taskkill groupé (code %s)" % resultat.returncode)
        return False
    journaliser("Taskkill groupé effectué : %s" % ", ".join(map(str, pids)))
    return True


def tuer_pid(pid):
    """Compatibilité : ne tue que si le PID est encore identifié client."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    for p in lister_processus_ziskbit():
        if p.get("pid") == pid:
            return tuer_processus_groupes([p])
    journaliser("PID non identifié ou protégé : %s" % pid)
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
    """Tue groupément les processus dont la commande contient nom_fichier."""
    cibles = [p for p in lister_processus_ziskbit()
              if nom_fichier in p["commande"]]
    return tuer_processus_groupes(cibles)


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
    tuer_processus_groupes(zombies)
    print("Nettoyage terminé.")
    return 0


def redemarrer_complet():
    """Redémarrage complet avec arrêt simultané de tous les volets clients."""
    journaliser("=== Redémarrage complet demandé ===")
    processus = lister_processus_ziskbit()
    zombies = detecter_zombies(processus)
    for z in zombies:
        journaliser("Zombie inclus dans le groupe : PID %s (%s)" % (z["pid"], z["nom"]))

    # Arrêt gracieux d'abord, puis nouvel inventaire pour inclure les volets
    # ouverts pendant l'attente de l'API.
    arreter_services()
    restants = lister_processus_ziskbit()
    journaliser("Arrêt simultané demandé pour %d PID" % len(pids_a_tuer(restants)))
    tuer_processus_groupes(restants)
    time.sleep(2)  # laisse le port 8420 se libérer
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
