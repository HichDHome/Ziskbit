# -*- coding: utf-8 -*-
"""securite.py — moteur d'audit et d'actions de sécurité de Ziskbit.

Un seul endroit qui sait tout ce qui touche à la sécurité du système :
secrets (chiffrés DPAPI ou en clair), services et ports en écoute,
caméra, téléphone, NFC, mises à jour du lanceur, et la sécurité Windows
(pare-feu, Defender, BitLocker, mises à jour, UAC).

L'audit produit une liste de Constat : chacun a une catégorie (Secrets,
Réseau, Services, Système, Windows), une criticité (critique, important,
conseillé, info), un état (ok, attention, danger, inconnu), un détail
lisible et, parfois, une action corrective :
  - 'clic'   : sûre, appliquée d'un bouton dans le volet (chiffrement
               DPAPI d'un secret resté en clair, serrage d'une écoute) ;
  - 'guidee' : Windows, sensible ou nécessitant l'élévation : le volet
               affiche la commande, demande confirmation, puis l'exécute
               (avec UAC quand il le faut) ;
  - 'lien'   : ouvre le réglage Windows correspondant (ms-settings:).

Le volet Configuration affiche le tout classé par catégorie puis par
criticité. Les vérifications Windows (PowerShell) tournent dans des
threads avec délai maximal : l'audit reste rapide et ne bloque jamais
l'interface plus de quelques secondes.

Ce module ne touche à rien sans qu'on lui demande : auditer() est
strictement lecture seule ; ce sont les fonctions appliquer_* qui
modifient, appelées explicitement par le volet après confirmation.
"""

import base64
import ctypes
import json
import os
import subprocess
import threading
import time
from ctypes import byref
from pathlib import Path

DOSSIER_CONFIG = Path(os.environ.get("LOCALAPPDATA",
                                     str(Path.home()))) / "Ziskbit"

# --- Criticités et états ----------------------------------------------------
# L'ordre fait le classement : on trie par catégorie puis par criticité.
CRITICITES = ("critique", "important", "conseillé", "info")
ETATS = ("ok", "attention", "danger", "inconnu")

CATEGORIES = ("Secrets", "Réseau", "Services", "Système", "Windows")

# Ports attendus de l'écosystème Ziskbit et voisin : nom lisible pour
# l'affichage et interface prévue. '0.0.0.0' = écoute LAN voulue (le
# téléphone ou un autre appareil doit joindre le service) ; '127.0.0.1'
# = local uniquement.
PORTS_CONNU = {
    8412: ("C411 (surveillance qBittorrent)", "127.0.0.1"),
    8415: ("Stockage et météo", "127.0.0.1"),
    8416: ("MIDI (midi-nexus)", "127.0.0.1"),
    8420: ("Superviseur des services", "127.0.0.1"),
    48721: ("Serveur NFC (tags du téléphone)", "0.0.0.0"),
    4455: ("OBS WebSocket", "127.0.0.1"),
    6742: ("OpenRGB", "0.0.0.0"),
    8384: ("Syncthing (interface)", "127.0.0.1"),
    22000: ("Syncthing (transferts)", "0.0.0.0"),
    47984: ("Sunshine (streaming)", "0.0.0.0"),
    47989: ("Sunshine (interface)", "0.0.0.0"),
    48010: ("Sunshine (streaming)", "0.0.0.0"),
    47990: ("Sunshine (web HTTPS)", "0.0.0.0"),
    3389: ("Bureau à distance (RDP)", "0.0.0.0"),
}

# Services internes de Windows : ils écoutent sur le LAN par conception
# (SMB, RPC, découverte réseau…) ; les lister serait du bruit.
PORTS_WINDOWS = {135, 137, 138, 139, 445, 2869, 5040, 5355, 5357}

# Au-dessus de ce port : plage éphémère Windows (RPC et services du
# système écoutent là en 0.0.0.0 en permanence) — pas des expositions
# Ziskbit, on ne les signale pas.
PORT_EPHEMERE = 49152

# Clés de configuration connues pour contenir des secrets : (fichier, clé).
# La caméra est volontairement absente : ses identifiants vivent chiffrés
# DPAPI dans %APPDATA%\ZiskbitLauncher (bonne pratique à généraliser).
SECRET_A_SURVEILLER = (
    ("obs-websocket.json", "mot_de_passe", "OBS WebSocket"),
    ("c411-service.json", "token", "qBittorrent (C411)"),
    ("c411-service.json", "mot_de_passe", "qBittorrent (C411)"),
)

PREFIXE_CHIFFRE = "dpapi:"
ENTROPIE = b"Ziskbit-Secret-1"


# --- DPAPI (chiffrement lié au compte Windows) ------------------------------

class _BLOB(ctypes.Structure):
    _fields_ = [("cbDonnees", ctypes.c_ulong),
                ("pbDonnees", ctypes.c_void_p)]


# Prototypes 64 bits, valables pour TOUS les appels du module : sans argtypes,
# ctypes convertit le pointeur en entier 32 bits et lève « int too long to
# convert » dès qu'une adresse dépasse 0x7FFFFFFF (fréquent en 64 bits).
ctypes.windll.kernel32.LocalFree.argtypes = [ctypes.c_void_p]
ctypes.windll.kernel32.LocalFree.restype = ctypes.c_void_p


def _proteger(donnees: bytes, entropie=None, description="Ziskbit") -> bytes:
    """Cœur DPAPI : CryptProtectData sur des octets bruts."""
    entree = _BLOB(len(donnees), ctypes.cast(
        ctypes.create_string_buffer(donnees), ctypes.c_void_p))
    blob_entropie = None
    if entropie:
        blob_entropie = _BLOB(len(entropie), ctypes.cast(
            ctypes.create_string_buffer(entropie), ctypes.c_void_p))
    sortie = _BLOB()
    if not ctypes.windll.crypt32.CryptProtectData(
            byref(entree), description, byref(blob_entropie) if entropie
            else None, None, None, 0, byref(sortie)):
        raise OSError("CryptProtectData a échoué")
    try:
        return ctypes.string_at(sortie.pbDonnees, sortie.cbDonnees)
    finally:
        ctypes.windll.kernel32.LocalFree(sortie.pbDonnees)


def chiffrer_secret(texte: str) -> str:
    """Chiffre pour le compte Windows courant (DPAPI) → 'dpapi:<base64>'."""
    return PREFIXE_CHIFFRE + base64.b64encode(
        _proteger(texte.encode("utf-8"), ENTROPIE)).decode("ascii")


CHEMIN_CREDS_CAMERA = Path(os.environ.get("APPDATA", "")) / \
    "ZiskbitLauncher" / "camera-credentials.xml"


def enregistrer_identifiants_camera(utilisateur: str, mot_de_passe: str) -> Path:
    """Écrit les identifiants RTSP de la caméra au format PSCredential
    (Export-Clixml de PowerShell), exactement comme le script
    enregistrer-identifiants-camera.ps1. Format vérifié contre
    Export-Clixml / Import-Clixml : le mot de passe est chiffré DPAPI
    (sans entropie), encodé en HEXADÉCIMAL dans la balise <SS>, et le
    clair est l'UTF-16LE du mot de passe, sans en-tête. Le fichier est
    écrit en UTF-16 avec BOM, comme Export-Clixml. Renvoie le chemin.
    """
    if not utilisateur.strip():
        raise ValueError("Un nom d'utilisateur est requis.")
    blob = _proteger(mot_de_passe.encode("utf-16-le"), entropie=None,
                     description="")
    xml = (
        '<Objs Version="1.1.0.1" '
        'xmlns="http://schemas.microsoft.com/powershell/2004/04">\n'
        '  <Obj RefId="0">\n'
        '    <TN RefId="0">\n'
        '      <T>System.Management.Automation.PSCredential</T>\n'
        '      <T>System.Object</T>\n'
        '    </TN>\n'
        '    <ToString>System.Management.Automation.PSCredential</ToString>\n'
        '    <Props>\n'
        '      <S N="UserName">%s</S>\n'
        '      <SS N="Password">%s</SS>\n'
        '    </Props>\n'
        '  </Obj>\n'
        '</Objs>\n'
        % (utilisateur.strip().replace("&", "&amp;")
                            .replace("<", "&lt;").replace(">", "&gt;"),
           blob.hex()))
    CHEMIN_CREDS_CAMERA.parent.mkdir(parents=True, exist_ok=True)
    CHEMIN_CREDS_CAMERA.write_text(xml, encoding="utf-16")
    return CHEMIN_CREDS_CAMERA


def dechiffrer_secret(texte: str) -> str:
    """Déchiffre 'dpapi:<base64>' ; renvoie le texte inchangé sinon."""
    if not texte.startswith(PREFIXE_CHIFFRE):
        return texte
    brut = base64.b64decode(texte[len(PREFIXE_CHIFFRE):])
    entree = _BLOB(len(brut), ctypes.cast(
        ctypes.create_string_buffer(brut), ctypes.c_void_p))
    sortie = _BLOB()
    if not ctypes.windll.crypt32.CryptUnprotectData(
            byref(entree), None, byref(_BLOB(len(ENTROPIE),
            ctypes.cast(ctypes.create_string_buffer(ENTROPIE),
                        ctypes.c_void_p))), None, None, 0, byref(sortie)):
        raise OSError("CryptUnprotectData a échoué (compte différent ?)")
    try:
        return ctypes.string_at(sortie.pbDonnees, sortie.cbDonnees).decode("utf-8")
    finally:
        ctypes.windll.kernel32.LocalFree(sortie.pbDonnees)


def est_chiffre(texte: str) -> bool:
    return isinstance(texte, str) and texte.startswith(PREFIXE_CHIFFRE)


# --- Constat ----------------------------------------------------------------

class Constat:
    """Un point d'audit : catégorie, criticité, état, détail, action."""

    def __init__(self, categorie, identifiant, titre, criticite, etat,
                 detail="", action=None):
        self.categorie = categorie        # une de CATEGORIES
        self.identifiant = identifiant    # clé stable (boutons du volet)
        self.titre = titre
        self.criticite = criticite        # une de CRITICITES
        self.etat = etat                  # une de ETATS
        self.detail = detail
        self.action = action              # dict type/type_action/... ou None

    @property
    def tri(self):
        return (CATEGORIES.index(self.categorie),
                CRITICITES.index(self.criticite))


# --- Audit Ziskbit ----------------------------------------------------------

def _lire_json(chemin: Path):
    try:
        return json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _audit_secrets(constats):
    """Secrets restés en clair dans les configs ; caméra déjà DPAPI."""
    en_clair, chiffres = [], []
    for fichier, cle, libelle in SECRET_A_SURVEILLER:
        donnees = _lire_json(DOSSIER_CONFIG / fichier)
        if not donnees or not donnees.get(cle):
            continue
        valeur = str(donnees[cle])
        if est_chiffre(valeur):
            chiffres.append(libelle)
        else:
            en_clair.append((fichier, cle, libelle))
    # Caméra : identifiants RTSP chiffrés côté lanceur ?
    chemin_creds = Path(os.environ.get("APPDATA", "")) / \
        "ZiskbitLauncher" / "camera-credentials.xml"
    if chemin_creds.is_file():
        chiffres.append("Caméra IP (RTSP)")
    if en_clair:
        noms = ", ".join(libelle for _, _, libelle in en_clair)
        constats.append(Constat(
            "Secrets", "secrets_en_clair", "Secrets en clair dans les configs",
            "important", "attention",
            "%s : stocké sans chiffrement dans %%LOCALAPPDATA%%\\Ziskbit. "
            "Un chiffrement DPAPI (compte Windows) est proposé ci-contre." % noms,
            {"type": "clic", "identifiant": "chiffrer_secrets",
             "libelle": "Chiffrer (DPAPI)"}))
    else:
        constats.append(Constat(
            "Secrets", "secrets_en_clair", "Secrets dans les configs",
            "info", "ok",
            "Tous les secrets connus sont chiffrés DPAPI pour ce compte "
            "Windows (%s)." % (" ; ".join(chiffres) if chiffres else
                               "aucun secret déclaré")))


def _ports_autorises():
    """Liste blanche utilisateur (Paramètres → Sécurité) : ports LAN voulus.

    Fichier %LOCALAPPDATA%\\Ziskbit\\securite.json :
    {"ports_lan": [{"port": 8080, "nom": "Mon serveur"}]}
    Un port présent ici et à l'écoute sur le LAN est compté comme voulu
    au lieu de lever un constat « attention ».
    """
    donnees = _lire_json(DOSSIER_CONFIG / "securite.json")
    ports = {}
    if not isinstance(donnees, dict):
        return ports
    for entree in donnees.get("ports_lan") or []:
        try:
            numero = int(entree["port"])
        except (KeyError, TypeError, ValueError):
            continue
        ports[numero] = str(entree.get("nom") or "port %d" % numero)
    return ports


def _audit_ecoutes(constats):
    """Qui écoute, sur quelle interface : 127.0.0.1 = local, 0.0.0.0 = LAN."""
    ecoutes = []          # (port, adresses, pid)
    try:
        import psutil
        for connexion in psutil.net_connections(kind="inet"):
            if connexion.status != psutil.CONN_LISTEN or not connexion.laddr:
                continue
            pid = connexion.pid or 0
            for existante in ecoutes:
                if existante[0] == connexion.laddr.port:
                    existante[1].add(str(connexion.laddr.ip))
                    break
            else:
                ecoutes.append((connexion.laddr.port,
                                {str(connexion.laddr.ip)}, pid))
    except (OSError, Exception):
        constats.append(Constat(
            "Réseau", "ecoutes", "Ports en écoute", "info", "inconnu",
            "Impossible de lire les connexions réseau (psutil)."))
        return
    ouverts_lan, locaux, voulus_lan = [], [], []
    ports_autorises = _ports_autorises()
    for port, adresses, pid in ecoutes:
        noms = ", ".join(sorted(adresses))
        sur_lan = any(a in ("0.0.0.0", "::") for a in adresses)
        local = any(a in ("127.0.0.1", "::1") for a in adresses)
        if not sur_lan and not local:
            continue
        if port >= PORT_EPHEMERE or port in PORTS_WINDOWS:
            continue                       # services internes de Windows
        nom = PORTS_CONNU.get(port, (None, None))[0]
        if sur_lan:
            attendu = PORTS_CONNU.get(port, ("", None))[1]
            if attendu == "0.0.0.0" or port in ports_autorises:
                voulus_lan.append((port, nom or ports_autorises.get(port)
                                   or "port %d" % port))
            else:
                ouverts_lan.append((port, nom or "port inconnu à identifier"))
        else:
            locaux.append((port, nom or "port %d" % port))
    if ouverts_lan:
        detail = "; ".join("%d (%s)" % (p, n) for p, n in ouverts_lan)
        constats.append(Constat(
            "Réseau", "ecoutes_lan", "Services accessibles depuis le réseau",
            "important", "attention",
            "Écoute sur toutes les interfaces sans raison connue : %s. "
            "Vérifie s'il s'agit d'un service voulu ; sinon, resserre-le "
            "sur 127.0.0.1 dans ses réglages." % detail))
    else:
        constats.append(Constat(
            "Réseau", "ecoutes_lan", "Services accessibles depuis le réseau",
            "info", "ok",
            "Seuls les services qui en ont besoin sont joignables du "
            "réseau%s." % (" : " + ", ".join(
                "%d — %s" % (p, n) for p, n in sorted(voulus_lan))
                if voulus_lan else "")))
    locaux_connus = [p for p, _ in locaux if p in PORTS_CONNU]
    constats.append(Constat(
        "Réseau", "ecoutes_local", "Services locaux Ziskbit",
        "info", "ok" if locaux_connus else "inconnu",
        "En écoute locale : %s." % (", ".join(
            "%d — %s" % (p, PORTS_CONNU[p][0])
            for p in sorted(locaux_connus)) or "aucun port Ziskbit détecté")))


def _audit_camera(constats):
    donnees = _lire_json(DOSSIER_CONFIG / "camera-surveillance.json")
    if not donnees or not donnees.get("actif"):
        constats.append(Constat(
            "Services", "camera", "Caméra IP (surveillance)",
            "info", "ok", "Surveillance inactive : rien n'est exposé."))
        return
    url = str(donnees.get("stream_url", ""))
    identifiants_dans_url = "@" in url and "//" in url.split("@")[0]
    creds = Path(os.environ.get("APPDATA", "")) / \
        "ZiskbitLauncher" / "camera-credentials.xml"
    if identifiants_dans_url:
        constats.append(Constat(
            "Secrets", "camera_url", "Identifiants caméra dans l'URL",
            "important", "attention",
            "L'URL du flux contient un couple utilisateur:mot_de_passe en "
            "clair. Enregistre-la avec « Enregistrer les identifiants "
            "caméra » (DPAPI) et retire-la de l'URL."))
    elif creds.is_file():
        constats.append(Constat(
            "Services", "camera", "Caméra IP (surveillance)",
            "info", "ok",
            "Active ; flux %s ; identifiants chiffrés DPAPI pour ce compte "
            "Windows." % url.split("//")[-1].split("/")[0]))
    else:
        constats.append(Constat(
            "Services", "camera", "Caméra IP (surveillance)",
            "conseillé", "attention",
            "Active sur %s, mais aucun identifiant enregistré : si la "
            "caméra en exige, le flux ne peut pas s'ouvrir de façon sûre."
            % url.split("//")[-1].split("/")[0]))


def _audit_maj(constats):
    """L'updater du lanceur vérifie les mises à jour (empreinte, journal)."""
    journal = Path(os.environ.get("TEMP", "")) / "ziskbit-launcher.log"
    derniere = None
    try:
        for ligne in journal.read_text(encoding="utf-8",
                                       errors="replace").splitlines()[-400:]:
            if "NOUVELLE MISE A JOUR" in ligne:
                derniere = ligne.split("  ")[0]
    except OSError:
        pass
    constats.append(Constat(
        "Système", "maj_lanceur", "Mises à jour (updater du lanceur)",
        "info", "ok",
        "L'updater vérifie l'empreinte des fichiers à chaque démarrage%s."
        % (" ; dernière mise à jour appliquée le " + derniere
           if derniere else " ; aucune mise à jour relevée dans le journal")))


def _audit_syncthing(constats):
    """Syncthing (photos du téléphone) : interface d'admin exposée ?"""
    try:
        import psutil
        for connexion in psutil.net_connections(kind="inet"):
            if (connexion.status == psutil.CONN_LISTEN and connexion.laddr
                    and connexion.laddr.port == 8384):
                if str(connexion.laddr.ip) == "127.0.0.1":
                    constats.append(Constat(
                        "Réseau", "syncthing", "Syncthing (photos)",
                        "info", "ok",
                        "Interface d'administration limitée au poste local."))
                else:
                    constats.append(Constat(
                        "Réseau", "syncthing", "Syncthing (photos)",
                        "important", "attention",
                        "L'interface d'administration (port 8384) est "
                        "accessible depuis le réseau : à limiter à 127.0.0.1 "
                        "dans les réglages de Syncthing, ou à protéger par "
                        "utilisateur/mot de passe."))
                return
    except Exception:
        pass
    constats.append(Constat(
        "Réseau", "syncthing", "Syncthing (photos)", "info", "inconnu",
        "Syncthing n'écoute pas actuellement (import des photos à l'arrêt "
        "ou service non lancé)."))


# --- Audit Windows (PowerShell, threads + délai) ----------------------------

_DELAI_PS = 8


def _power_shell(commande, timeout=_DELAI_PS):
    """Résultat stdout d'une commande PowerShell, ou None (échec/délai)."""
    resultat = {"texte": None}

    def cible():
        try:
            fini = subprocess.run(
                ["powershell.exe", "-NoProfile", "-Command", commande],
                capture_output=True, timeout=timeout,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            resultat["texte"] = fini.stdout.decode(
                "utf-8", errors="replace").strip()
        except (OSError, subprocess.TimeoutExpired):
            pass
    fil = threading.Thread(target=cible, daemon=True)
    fil.start()
    fil.join(timeout + 1)
    return resultat["texte"]


def _audit_pare_feu(constats):
    texte = _power_shell(
        "(Get-NetFirewallProfile | Select-Object Name,Enabled | "
        "ConvertTo-Json -Compress)")
    if texte is None:
        constats.append(Constat(
            "Windows", "pare_feu", "Pare-feu Windows", "important", "inconnu",
            "État non déterminable (PowerShell indisponible ou trop lent)."))
        return
    try:
        profils = json.loads(texte)
        if isinstance(profils, dict):
            profils = [profils]
        eteints = [p["Name"] for p in profils if not p.get("Enabled")]
        if eteints:
            constats.append(Constat(
                "Windows", "pare_feu", "Pare-feu Windows", "critique",
                "danger",
                "Profil(s) désactivé(s) : %s. Tout le réseau local peut "
                "joindre le poste sans filtre." % ", ".join(eteints),
                {"type": "guidee", "identifiant": "activer_pare_feu",
                 "libelle": "Réactiver (élévé)",
                 "commande": "Set-NetFirewallProfile -Enabled True",
                 "eleve": True}))
        else:
            constats.append(Constat(
                "Windows", "pare_feu", "Pare-feu Windows", "info", "ok",
                "Actif sur tous les profils (%s)." % ", ".join(
                    p["Name"] for p in profils)))
    except (ValueError, KeyError, TypeError):
        constats.append(Constat(
            "Windows", "pare_feu", "Pare-feu Windows", "important", "inconnu",
            "Réponse illisible de Get-NetFirewallProfile."))


def _audit_defender(constats):
    texte = _power_shell(
        "(Get-MpComputerStatus | Select-Object RealTimeProtectionEnabled,"
        "AntivirusSignatureAge | ConvertTo-Json -Compress)")
    if texte is None:
        constats.append(Constat(
            "Windows", "defender", "Defender (temps réel)", "important",
            "inconnu", "État non déterminable (Defender absent ou PowerShell "
            "indisponible)."))
        return
    try:
        etat = json.loads(texte)
        if not etat.get("RealTimeProtectionEnabled"):
            constats.append(Constat(
                "Windows", "defender", "Defender (temps réel)", "critique",
                "danger", "La protection en temps réel est désactivée.",
                {"type": "lien", "identifiant": "ouvrir_defender",
                 "libelle": "Ouvrir Sécurité Windows",
                 "cible": "windowsdefender:"}))
        else:
            age = etat.get("AntivirusSignatureAge") or 0
            criticite = "info" if age <= 7 else "conseillé"
            constats.append(Constat(
                "Windows", "defender", "Defender (temps réel)",
                criticite, "ok" if age <= 7 else "attention",
                "Protection en temps réel active ; signatures de %d jour(s)."
                % age,
                None if age <= 7 else
                {"type": "lien", "identifiant": "maj_signatures",
                 "libelle": "Ouvrir Windows Update",
                 "cible": "ms-settings:windowsupdate-optionalcontent"}))
    except (ValueError, KeyError, TypeError):
        constats.append(Constat(
            "Windows", "defender", "Defender (temps réel)", "important",
            "inconnu", "Réponse illisible de Get-MpComputerStatus."))


def _audit_bitlocker(constats):
    texte = _power_shell(
        "(Get-BitLockerVolume -MountPoint $env:SystemDrive | "
        "Select-Object VolumeStatus,ProtectionStatus | ConvertTo-Json "
        "-Compress)")
    if texte is None:
        constats.append(Constat(
            "Windows", "bitlocker", "BitLocker (disque système)",
            "conseillé", "inconnu",
            "État non déterminable (édition de Windows sans BitLocker ?)."))
        return
    try:
        etat = json.loads(texte)
        if etat.get("ProtectionStatus") in ("On", 1, "1"):
            constats.append(Constat(
                "Windows", "bitlocker", "BitLocker (disque système)",
                "info", "ok", "Disque système chiffré."))
        else:
            constats.append(Constat(
                "Windows", "bitlocker", "BitLocker (disque système)",
                "conseillé", "attention",
                "Disque système non chiffré : un vol de la machine donne "
                "accès à tous les fichiers, secrets chiffrés DPAPI compris.",
                {"type": "guidee", "identifiant": "activer_bitlocker",
                 "libelle": "Activer (élévé)",
                 "commande": "Enable-BitLocker -MountPoint $env:SystemDrive "
                             "-EncryptionMethod XtsAes256 -UsedSpaceOnly "
                             "-SkipHardwareTest",
                 "eleve": True}))
    except (ValueError, KeyError, TypeError):
        constats.append(Constat(
            "Windows", "bitlocker", "BitLocker (disque système)",
            "conseillé", "inconnu", "Réponse illisible de Get-BitLockerVolume."))


def _audit_uac(constats):
    texte = _power_shell(
        "(Get-ItemProperty 'HKLM:\\SOFTWARE\\Microsoft\\Windows\\"
        "CurrentVersion\\Policies\\System').EnableLUA")
    if texte is None:
        constats.append(Constat(
            "Windows", "uac", "Contrôle de compte utilisateur (UAC)",
            "important", "inconnu", "État non déterminable."))
        return
    if texte.strip() == "0":
        constats.append(Constat(
            "Windows", "uac", "Contrôle de compte utilisateur (UAC)",
            "critique", "danger",
            "UAC désactivé : les programmes élèvent leurs droits sans "
            "aucune demande.",
            {"type": "guidee", "identifiant": "reactiver_uac",
             "libelle": "Réactiver (élévé)",
             "commande": "Set-ItemProperty 'HKLM:\\SOFTWARE\\Microsoft\\"
                         "Windows\\CurrentVersion\\Policies\\System' "
                         "-Name EnableLUA -Value 1",
             "eleve": True}))
    else:
        constats.append(Constat(
            "Windows", "uac", "Contrôle de compte utilisateur (UAC)",
            "info", "ok", "UAC actif."))


# --- Orchestration ----------------------------------------------------------

def auditer(verbose=True):
    """Audit complet, lecture seule. Renvoie (resume, constats_triés).

    resume : dict {total, par_etat, par_criticite, tout_ok}.
    Les vérifications Windows partent en parallèle ; l'audit complet
    revient en ~2-4 s, borné par les délais de _power_shell.
    """
    constats = []
    _audit_secrets(constats)
    _audit_ecoutes(constats)
    _audit_camera(constats)
    _audit_syncthing(constats)
    _audit_maj(constats)
    fils = [threading.Thread(target=f, args=(constats,), daemon=True)
            for f in (_audit_pare_feu, _audit_defender, _audit_bitlocker,
                      _audit_uac)]
    for fil in fils:
        fil.start()
    for fil in fils:
        fil.join(_DELAI_PS + 2)
    constats.sort(key=lambda c: c.tri)
    par_etat = {etat: 0 for etat in ETATS}
    par_criticite = {c: 0 for c in CRITICITES}
    for constat in constats:
        par_etat[constat.etat] = par_etat.get(constat.etat, 0) + 1
        par_criticite[constat.criticite] = \
            par_criticite.get(constat.criticite, 0) + 1
    resume = {
        "total": len(constats),
        "par_etat": par_etat,
        "par_criticite": par_criticite,
        "danger": par_etat["danger"],
        "attention": par_etat["attention"],
        "quand": time.strftime("%H:%M:%S"),
        "tout_ok": par_etat["danger"] == 0 and par_etat["attention"] == 0,
    }
    return resume, constats


# --- Actions correctives ----------------------------------------------------

def chiffrer_secrets_en_clair():
    """Chiffre DPAPI tous les secrets connus restés en clair. Renvoie la
    liste des fichiers modifiés. Les services lisent ces valeurs via
    dechiffrer_secret() (préfixe 'dpapi:'), donc rien ne casse."""
    modifies = []
    for fichier, cle, _libelle in SECRET_A_SURVEILLER:
        chemin = DOSSIER_CONFIG / fichier
        donnees = _lire_json(chemin)
        if not donnees or not donnees.get(cle):
            continue
        if est_chiffre(str(donnees[cle])):
            continue
        donnees[cle] = chiffrer_secret(str(donnees[cle]))
        chemin.write_text(json.dumps(donnees, ensure_ascii=False, indent=2),
                          encoding="utf-8")
        modifies.append("%s (%s)" % (fichier, cle))
    return modifies


def executer_action_guidee(constat):
    """Exécute l'action 'guidee' d'un constat (commande PowerShell),
    avec élévation UAC si le constat l'exige. Renvoie True si lancée.
    C'est le volet qui demande la confirmation AVANT d'appeler."""
    action = constat.action or {}
    commande = action.get("commande")
    if not commande:
        return False
    try:
        if action.get("eleve"):
            subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-Command",
                 "Start-Process powershell.exe -Verb RunAs -Wait -ArgumentList "
                 "'-NoProfile', '-Command', '%s'"
                 % commande.replace("'", "''")],
                creationflags=0x08000000)  # CREATE_NO_WINDOW
        else:
            subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-Command", commande],
                creationflags=0x08000000)
        return True
    except OSError:
        return False


def ouvrir_reglage(cible):
    """Ouvre un réglage Windows (ms-settings:, windowsdefender:...)."""
    try:
        os.startfile(cible)
        return True
    except OSError:
        return False
