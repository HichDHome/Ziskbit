# -*- coding: utf-8 -*-
"""Ziskbit - MIDI Nexus : écoute résidente des contrôleurs MIDI.

Transforme les pads, faders et knobs des contrôleurs branchés en lanceurs
physiques Ziskbit : un pad peut lancer une disquette (.cfg), un programme
(.exe), un fichier audio (.wav/.mp3) ou un site web, avec profils par application au premier
plan (OBS, FL Studio...), banques A/B/C/D, MIDI Learn et synchronisation
vers le panneau de bureau (http://127.0.0.1:8416/panneau).

Lancé par le volet « MIDI » (midi_gui.py), qui sert aussi d'éditeur.
"""

import ctypes
import base64
import hashlib
import json
import os
import socket
import re
import struct
import subprocess
import sys
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DOSSIER_APPS = Path(__file__).resolve().parent
DOSSIER_LAYOUTS = DOSSIER_APPS / "layouts"
import migration_appdata

APPDATA = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
DOSSIER_DONNEES = APPDATA / "Ziskbit"
FICHIER_DECK = DOSSIER_DONNEES / "midi-deck.json"
FICHIER_LOG = Path(os.environ.get("TEMP", os.path.expanduser("~"))) / "ziskbit-midi-nexus.log"
FICHIER_LEARN = Path(os.environ.get("TEMP", os.path.expanduser("~"))) / "ziskbit_midi_learn.json"

PORT_HTTP = 8416
BANQUES = ("A", "B", "C", "D")
INTERVALLE_REPRISE = 0.4
# Un son ne doit pas être relancé en rafale par un knob fatigué. Le délai est
# propre à chaque fichier et completé par le mutex du processus audio_player.py.
DELAI_AUDIO = 2.0
_AUDIO_DERNIERS = {}
_AUDIO_VERROU = threading.Lock()
SEUIL_CC = 64
# Gigue de potentiometre : les pots uses (ex : knobs 1-2 du Trigger Finger
# Pro) recrachent en continu des variations de +/- 1 ou 2 sans etre touches.
# On n'emet une nouvelle valeur que si l'ecart avec la derniere valeur EMISE
# atteint ce seuil ; une vraie rotation finit toujours par l'atteindre.
SEUIL_GIGUE_CC = 10
# Zone morte des pots usés (ex : Trigger Finger Pro, knobs lumière). Un pot
# « endormi » (aucun mouvement accepté depuis SEJOUR_EVEIL_CC s) doit dériver
# de SEUIL_REVEIL_CC d'un coup pour se réveiller : la gigue et la lente dérive
# des encodeurs fatigués ne déclenchent plus rien, un vrai geste si.
SEJOUR_EVEIL_CC = 4.0
SEUIL_REVEIL_CC = 24
# Les faders et les boutons ne sont pas filtrés : seuils nuls pour préserver
# leur course complète. Les knobs ont leurs propres protections ci-dessous.
SEUIL_GIGUE_FADER = 0
SEUIL_REVEIL_FADER = 0
# Filtre confirmé des knobs qui ont une action mappée. Les knobs non mappés
# conservent les protections advanced et les réglages « Fiabilité knobs ».
SEUIL_GESTE_KNOB = 4
NB_MESSAGES_GESTE_KNOB = 3
FENETRE_GESTE_KNOB = 0.35

# Fiabilité des knobs usés : seuils réglables et protections supplémentaires.
# Réglages dans %LOCALAPPDATA%\Ziskbit\midi-gigue.json (écrits par le volet) :
#   {"seuil": 10, "reveil": 24, "antiretour": true}
# Relu à chaud (au plus toutes les 1 s), sans redémarrage du service.
GIGUE_DEFAUT = {"seuil": SEUIL_GIGUE_CC, "reveil": SEUIL_REVEIL_CC, "antiretour": True}
_GIGUE_CACHE = {"cfg": dict(GIGUE_DEFAUT), "quand": 0.0}


def gigue_config() -> dict:
    """Seuils anti-gigue courants, relu au plus toutes les 1 s (à chaud)."""
    import os as _os
    if time.monotonic() - _GIGUE_CACHE["quand"] > 1.0:
        cfg = dict(GIGUE_DEFAUT)
        try:
            chemin = _os.path.join(
                _os.environ.get("LOCALAPPDATA", _os.path.expanduser("~")),
                "Ziskbit", "midi-gigue.json")
            with open(chemin, "r", encoding="utf-8") as fichier:
                donnees = json.load(fichier)
            if isinstance(donnees, dict):
                if isinstance(donnees.get("seuil"), (int, float)):
                    cfg["seuil"] = max(2, min(60, int(donnees["seuil"])))
                if isinstance(donnees.get("reveil"), (int, float)):
                    cfg["reveil"] = max(4, min(80, int(donnees["reveil"])))
                if cfg["reveil"] < cfg["seuil"] + 4:
                    cfg["reveil"] = min(80, cfg["seuil"] + 4)
                cfg["antiretour"] = bool(donnees.get("antiretour", True))
        except (OSError, ValueError):
            pass
        _GIGUE_CACHE["cfg"] = cfg
        _GIGUE_CACHE["quand"] = time.monotonic()
    return _GIGUE_CACHE["cfg"]


def gigue_config_ecrire(partiel: dict) -> dict:
    """Fusionne et enregistre les réglages anti-gigue (appelé par le volet)."""
    actuel = dict(gigue_config())
    actuel.update(partiel or {})
    if isinstance(actuel.get("seuil"), (int, float)):
        actuel["seuil"] = max(2, min(60, int(actuel["seuil"])))
    if isinstance(actuel.get("reveil"), (int, float)):
        actuel["reveil"] = max(4, min(80, int(actuel["reveil"])))
    if actuel["reveil"] < actuel["seuil"] + 4:
        actuel["reveil"] = min(80, actuel["seuil"] + 4)
    actuel["antiretour"] = bool(actuel.get("antiretour", True))
    try:
        import os as _os
        dossier = _os.path.join(
            _os.environ.get("LOCALAPPDATA", _os.path.expanduser("~")), "Ziskbit")
        _os.makedirs(dossier, exist_ok=True)
        chemin = _os.path.join(dossier, "midi-gigue.json")
        with open(chemin, "w", encoding="utf-8") as fichier:
            json.dump(actuel, fichier, indent=2)
    except OSError:
        pass
    _GIGUE_CACHE["cfg"] = actuel
    _GIGUE_CACHE["quand"] = time.monotonic()
    return dict(actuel)

try:
    import mido
except ImportError:
    mido = None

try:
    import psutil
except ImportError:
    psutil = None


# ---------------------------------------------------------------------------
# Journal et notifications
# ---------------------------------------------------------------------------

_journal = deque(maxlen=60)
_verrou = threading.Lock()


def journaliser(message, niveau="info"):
    ligne = f"{time.strftime('%H:%M:%S')} [{niveau}] {message}"
    with _verrou:
        _journal.append(ligne)
    try:
        with open(FICHIER_LOG, "a", encoding="utf-8") as f:
            f.write(ligne + "\n")
    except OSError:
        pass
    if niveau == "erreur":
        try:
            sys.path.insert(0, str(DOSSIER_APPS))
            import notifications
            notifications.notifier("Ziskbit MIDI", message, erreur=True, service="midi")
        except Exception:
            pass


def etat_journal():
    with _verrou:
        return list(_journal)


# ---------------------------------------------------------------------------
# Deck (mappings) : %LOCALAPPDATA%\Ziskbit\midi-deck.json
# ---------------------------------------------------------------------------

_APPAREILS = {
    "m-audio-trigger-finger-pro": "Trigger Finger Pro",
    "arturia-keylab-essential-49-mk4": "KeyLab Essential 49 MK4",
}


def deck_par_defaut() -> dict:
    return {
        "banque": "A",
        "port_sortie": "",
        "port_sortie_manuel": False,
        "appareils": {
            identifiant: {"actif": True, "banques": {b: {} for b in BANQUES}, "profils": {}, "couleurs": {}}
            for identifiant in _APPAREILS
        },
    }


def charger_deck() -> dict:
    deck = deck_par_defaut()
    try:
        brut = json.loads(FICHIER_DECK.read_text(encoding="utf-8-sig"))
        if isinstance(brut, dict):
            for cle, valeur in brut.items():
                deck[cle] = valeur
    except FileNotFoundError:
        ancien_chemin = Path(r"C:\Ziskbit\midi-deck.json")
        if ancien_chemin.is_file():
            try:
                ancien = json.loads(ancien_chemin.read_text(encoding="utf-8-sig"))
                if importer_ancien_deck(ancien if isinstance(ancien, dict) else {}, deck):
                    enregistrer_deck(deck)
                    journaliser(f"ancien deck importé depuis {ancien_chemin}")
            except Exception as exc:
                journaliser(f"import de l'ancien deck impossible : {erreurs_court(exc)}", "erreur")
    except Exception as exc:
        journaliser(f"deck illisible ({erreurs_court(exc)}) : valeurs par défaut", "erreur")
    deck.setdefault("banque", "A")
    if deck["banque"] not in BANQUES:
        deck["banque"] = "A"
    appareils = deck.setdefault("appareils", {})
    for identifiant in _APPAREILS:
        entree = appareils.setdefault(identifiant, {})
        entree.setdefault("actif", True)
        banques = entree.setdefault("banques", {})
        for b in BANQUES:
            banques.setdefault(b, {})
        entree.setdefault("profils", {})
        entree.setdefault("couleurs", {})
    return deck


def enregistrer_deck(deck: dict) -> None:
    DOSSIER_DONNEES.mkdir(parents=True, exist_ok=True)
    temporaire = FICHIER_DECK.with_suffix(".json.tmp")
    temporaire.write_text(json.dumps(deck, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(temporaire, FICHIER_DECK)


_ANCIEN_TYPES = {"launch_exe": "launch_exe", "launch_cfg": "disquette",
                 "disquette": "disquette", "url": "url", "hotkey": "hotkey", "none": "none"}


def importer_ancien_deck(ancien: dict, deck: dict) -> bool:
    """Reprend un midi-deck.json de l'ancien format (default + profiles)."""
    importes = 0

    def convertir(entry):
        nonlocal importes
        if not isinstance(entry, dict):
            return None
        action = entry.get("action") or {}
        type_action = _ANCIEN_TYPES.get(str(action.get("type", "none")).lower())
        if type_action is None:
            return None
        args = action.get("args", "")
        if isinstance(args, list):
            args = " ".join(str(a) for a in args)
        nouveau = {
            "mapped": bool(entry.get("mapped", True)),
            "titre": str(entry.get("title") or ""),
            "badge": str(entry.get("badge") or ""),
            "type": type_action,
            "cible": str(action.get("path") or action.get("target") or ""),
            "args": str(args or ""),
        }
        if type_action == "hotkey":
            nouveau["cible"] = " ".join(str(k) for k in (action.get("keys") or []))
            nouveau["args"] = ""
        importes += 1
        return nouveau

    for control_id, entry in (ancien.get("default") or {}).items():
        converti = convertir(entry)
        if converti:
            deck["appareils"]["m-audio-trigger-finger-pro"]["banques"]["A"][control_id] = converti
            deck["appareils"]["arturia-keylab-essential-49-mk4"]["banques"]["A"][control_id] = converti
    for profil, mappings in (ancien.get("profiles") or {}).items():
        nom_profil = Path(str(profil)).stem.lower()
        for control_id, entry in (mappings or {}).items():
            converti = convertir(entry)
            if converti:
                deck["appareils"]["m-audio-trigger-finger-pro"]["profils"].setdefault(nom_profil, {})[control_id] = converti
                deck["appareils"]["arturia-keylab-essential-49-mk4"]["profils"].setdefault(nom_profil, {})[control_id] = converti
    return importes > 0


def erreurs_court(exc) -> str:
    try:
        import erreurs
        return erreurs.court(exc)
    except Exception:
        return str(exc)


# ---------------------------------------------------------------------------
# Layouts des contrôleurs (dessin + signatures MIDI)
# ---------------------------------------------------------------------------

MOTS_CLES_PORTS = {
    # « AIR 192 » : l'interface M-Audio AIR 192|6, par laquelle le Trigger
    # Finger Pro peut arriver en MIDI DIN. « MIDIControl » : les ports
    # virtuels d'Arturia MIDI Control Center (KeyLab Essential). Le port
    # « KL Essential ... MIDI » du KeyLab est couvert par l'affectation
    # manuelle, qui survit désormais à la renumérotation Windows (base sans
    # numéro final) — inutile d'ouvrir aussi ALV/DINTHRU/MCU.
    "m-audio-trigger-finger-pro": ("trigger", "m-audio", "air 192"),
    "arturia-keylab-essential-49-mk4": ("keylab", "arturia", "midicontrol"),
}


def charger_layouts() -> dict:
    layouts = {}
    for identifiant in _APPAREILS:
        chemin = DOSSIER_LAYOUTS / f"{identifiant}.json"
        try:
            layouts[identifiant] = json.loads(chemin.read_text(encoding="utf-8-sig"))
        except Exception as exc:
            journaliser(f"layout illisible {chemin.name} : {erreurs_court(exc)}", "erreur")
            layouts[identifiant] = {"device_id": identifiant, "name": _APPAREILS[identifiant], "controls": []}
    return layouts


def _nom_port_base(nom: str) -> str:
    """Nom de port sans le compteur final : « KL Essential 49 mk3 MIDI 3 » et
    « ... MIDI 6 » partagent la même base. Windows renumérote les ports MIDI à
    chaque ré-énumération USB : l'affectation manuelle doit survivre au glissement."""
    return re.sub(r"\s+\d+\s*$", "", nom.strip().lower()).strip()


def _resoudre_sortie(cible: str) -> str:
    """Nom de sortie réel : d'abord le nom exact du deck, puis la base sans
    compteur — la sortie mémorisée (« AIR 192 6 2 ») doit suivre la
    renumérotation Windows (« AIR 192 6 1 ») comme les entrées."""
    _, sorties = _noms_ports_midi()
    if cible in sorties:
        return cible
    base = _nom_port_base(cible)
    for nom in sorties:
        if base and _nom_port_base(nom) == base:
            return nom
    return cible


def appareil_du_port(nom_port: str, deck: dict | None = None) -> str | None:
    bas = nom_port.lower()
    base = _nom_port_base(nom_port)
    # 1) Affectation manuelle (choisie dans la GUI, mémorisée dans le deck) :
    #    d'abord au nom exact, puis à la base sans numéro (le port garde son
    #    identité même quand Windows change le compteur final).
    if deck:
        affectes = deck.get("ports_appareils") or {}
        for identifiant, port_assigne in affectes.items():
            if port_assigne and str(port_assigne).lower() == bas:
                return identifiant
        if base:
            for identifiant, port_assigne in affectes.items():
                if port_assigne and _nom_port_base(str(port_assigne)) == base:
                    return identifiant
    # 2) Mots-clés du nom de port
    for identifiant, mots in MOTS_CLES_PORTS.items():
        if any(mot in bas for mot in mots):
            return identifiant
    return None


def signatures_par_appareil(layouts: dict) -> dict:
    """{identifiant_appareil: {signature: control_id}}, touches du clavier exclues."""
    resultat = {}
    for identifiant, layout in layouts.items():
        table = {}
        for ctrl in layout.get("controls", []):
            groupe = str(ctrl.get("group", ""))
            if groupe.startswith("keys"):
                continue
            signature = (ctrl.get("midi") or {}).get("default_message")
            if signature:
                table.setdefault(signature, ctrl.get("id"))
        resultat[identifiant] = table
    return resultat


# ---------------------------------------------------------------------------
# Fenêtre active (profil automatique)
# ---------------------------------------------------------------------------

_user32 = ctypes.windll.user32 if os.name == "nt" else None
_kernel32 = ctypes.windll.kernel32 if os.name == "nt" else None


def processus_premier_plan() -> str:
    """Nom (sans extension) de l'exécutable de la fenêtre au premier plan."""
    if _user32 is None or psutil is None:
        return ""
    try:
        hwnd = _user32.GetForegroundWindow()
        if not hwnd:
            return ""
        pid = ctypes.c_ulong()
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return ""
        proc = psutil.Process(pid.value)
        return Path(proc.exe() or proc.name() or "").stem.lower()
    except Exception:
        return ""


def profil_actif(deck: dict, layouts: dict) -> str:
    exe = processus_premier_plan()
    if not exe:
        return "global"
    for identifiant in layouts:
        profils = deck["appareils"].get(identifiant, {}).get("profils", {})
        if exe in profils:
            return exe
    return "global"


# ---------------------------------------------------------------------------
# Résolution et exécution des actions
# ---------------------------------------------------------------------------

def entry_valide(entry) -> bool:
    return isinstance(entry, dict) and entry.get("mapped") and str(entry.get("type", "none")) != "none"


def resoudre(deck: dict, identifiant_appareil: str, control_id: str, profil: str):
    """Entry actif pour un contrôle : profil de la fenêtre active, sinon banque."""
    appareil = deck["appareils"].get(identifiant_appareil, {})
    par_profil = appareil.get("profils", {}).get(profil, {})
    if isinstance(par_profil, dict) and control_id in par_profil:
        return par_profil[control_id]
    par_banque = appareil.get("banques", {}).get(deck.get("banque", "A"), {})
    if isinstance(par_banque, dict) and control_id in par_banque:
        return par_banque[control_id]
    return None


_TOUCHES_ENVOI = {"ctrl": "^", "control": "^", "shift": "+", "alt": "%", "enter": "{ENTER}",
                  "esc": "{ESC}", "escape": "{ESC}", "tab": "{TAB}", "space": " "}


def envoyer_raccourci(combine: str):
    """Raccourci clavier au premier plan, via SendKeys (aucune dépendance)."""
    sequence = ""
    for touche in combine.lower().replace("+", " + ").split():
        sequence += _TOUCHES_ENVOI.get(touche, touche if len(touche) == 1 else f"{{{touche.upper()}}}")
    script = (
        "Add-Type -AssemblyName System.Windows.Forms;"
        "[System.Windows.Forms.SendKeys]::SendWait('" + sequence.replace("'", "''") + "')"
    )
    subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True, timeout=6, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


_VM_DLL = None


def voicemeeter_dll():
    """Charge VoicemeeterRemote64.dll (ou 32 bits) une seule fois, sans dépendance."""
    global _VM_DLL
    if _VM_DLL is not None:
        return _VM_DLL
    dossiers = [
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "VB" / "Voicemeeter",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "VB" / "Voicemeeter",
    ]
    for dossier in dossiers:
        for nom in ("VoicemeeterRemote64.dll", "VoicemeeterRemote.dll"):
            chemin = dossier / nom
            if not chemin.is_file():
                continue
            try:
                dll = ctypes.WinDLL(str(chemin))
            except OSError:
                continue
            # Les DLL récentes (install. 2024+) exportent VBVMR_* ; les
            # anciennes gardaient l'alias Voicemeeter_*.
            for prefixe in ("VBVMR", "Voicemeeter"):
                try:
                    login = getattr(dll, prefixe + "_Login")
                    setf = getattr(dll, prefixe + "_SetParameterFloat")
                    getf = getattr(dll, prefixe + "_GetParameterFloat")
                except AttributeError:
                    continue
                login.restype = ctypes.c_long
                setf.argtypes = [ctypes.c_char_p, ctypes.c_float]
                setf.restype = ctypes.c_long
                getf.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_float)]
                getf.restype = ctypes.c_long
                if login() >= 0:
                    # Exposées sous les noms historiques pour le reste du code.
                    dll.Voicemeeter_Login = login
                    dll.Voicemeeter_SetParameterFloat = setf
                    dll.Voicemeeter_GetParameterFloat = getf
                    _VM_DLL = dll
                    return _VM_DLL
    return None


def piloter_voicemeeter(entry, valeur=None):
    """Pilotage Voicemeter : cible = libellé lisible (« Fader 1 — Entrée
    matérielle 1 — Volume (fader/knob) »…) ou paramètre technique
    (Strip[0].Gain, Strip[1].Mute...), les deux marchent.

    Arguments : « toggle » (ou on/off) pour un bouton on/off, une valeur fixe
    (ex : 1), ou vide pour piloter un Gain en continu avec la valeur MIDI
    (0-127 → -60/0 dB).
    """
    dll = voicemeeter_dll()
    if dll is None:
        raise RuntimeError(
            "VoicemeeterRemote.dll introuvable : installe Voicemeter Banana (voicemeeter.com), "
            "lance-le une fois, puis relance le service MIDI."
        )
    # Plusieurs paramètres possibles : sépare-les par « | ». Libellés lisibles
    # (comme remplis par le sélecteur du volet) ou paramètres techniques.
    parametres = [voicemeeter_cible_vers_param(p)
                  for p in str(entry.get("cible") or "").split("|") if p.strip()]
    if not parametres:
        raise RuntimeError(
            "Paramètre Voicemeter manquant : clique « Liste Voicemeter… » dans le volet "
            "pour remplir la Cible (plusieurs faders possibles : coche-les tous)."
        )
    mode = str(entry.get("args") or "").strip().lower()
    if est_toggle(mode):
        etalon = ctypes.c_float(0.0)
        if dll.Voicemeeter_GetParameterFloat(parametres[0].encode("utf-8"), ctypes.byref(etalon)) < 0:
            raise RuntimeError(
                f"Paramètre Voicemeter inconnu : {parametres[0]} — copie son nom exact depuis "
                "Voicemeter (clic droit sur le contrôle → « Append requested parameter »)."
            )
        nouveau = 0.0 if etalon.value > 0.5 else 1.0
        for parametre in parametres:
            dll.Voicemeeter_SetParameterFloat(parametre.encode("utf-8"), ctypes.c_float(nouveau))
        return
    parametre = parametres[0]
    if valeur is None:
        try:
            fixe = float(mode.replace(",", "."))
        except ValueError:
            raise RuntimeError(
                "Pour Voicemeter, mets « toggle » en Arguments (bouton on/off), une valeur fixe "
                "(ex : 1), ou laisse vide pour piloter un Gain avec le fader/knob."
            )
    elif ".gain" in parametre.lower():
        max_0 = max(0, min(127, int(valeur))) / 127.0
        if "eq" in parametre.lower():
            # Gain d'une cellule d'EQ : plage ±12 dB centrée sur 0.
            fixe = -12.0 + max_0 * 24.0
        else:
            # Plage -60 → 0 dB : impossible de saturer le gain par accident
            # (choix assumé — le 0 dB reste le maximum, même si le fader
            # Voicemeter peut visuellement monter jusqu'à +12 dB).
            fixe = -60.0 + max_0 * 60.0
    else:
        fixe = 1.0 if valeur > 0 else 0.0
    for parametre in parametres:
        if dll.Voicemeeter_SetParameterFloat(parametre.encode("utf-8"), ctypes.c_float(fixe)) < 0:
            raise RuntimeError(
                f"Paramètre Voicemeter refusé : {parametre} — rouvre le sélecteur "
                "« Liste Voicemeter… » du volet pour choisir un paramètre valide."
            )
        if valeur is not None and parametre.lower().endswith(".gain") \
                and "eq" not in parametre.lower():
            # Butée basse = vrai silence : -60 dB laisse passer un soupçon
            # de signal, on coupe donc aussi le Mute du strip/bus. Remonter
            # le fader au-dessus de 0 le remet. Échec ignoré : la cible n'a
            # pas forcément de Mute.
            muet = parametre[:-len(".gain")] + ".Mute"
            dll.Voicemeeter_SetParameterFloat(
                muet.encode("utf-8"), ctypes.c_float(1.0 if int(valeur) <= 0 else 0.0))


COMMANDES_OBS = ("scene", "record", "stream", "mute", "volume", "replay")

# Faders Voicemeter utilisés, numérotés comme dans l'interface (1-5 = pistes
# d'entrée, puis bus de sortie ; ex Banana : 6-10 = A1, A2, A3, B1, B2).
# Modifier cette liste si l'usage de Voicemeter change.
FADERS_VOICEMEETER = (1, 4, 6, 7, 9)


def voicemeeter_parametres():
    """Liste COURTE et lisible des paramètres Voicemeter pour le sélecteur :
    uniquement les faders réellement utilisés (FADERS_VOICEMEETER), numérotés
    comme dans l'interface de Voicemeter (1-5 = entrées, puis sorties), avec
    Volume / Mute et l'EQ des sorties. La version (Basic/Banana/Potato) est
    lue dans la DLL ; si elle est inconnue, on retombe sur le sondage complet."""
    dll = voicemeeter_dll()
    if dll is None:
        raise RuntimeError(
            "VoicemeeterRemote.dll introuvable : installe Voicemeter (voicemeeter.com), "
            "lance-le une fois, puis rouvre le volet MIDI."
        )
    type_vm = 0
    get_type = getattr(dll, "VBVMR_GetVoicemeeterType", None) or getattr(
        dll, "Voicemeeter_GetVoicemeeterType", None)
    if get_type:
        get_type.restype = ctypes.c_long
        t = ctypes.c_long(0)
        if get_type(ctypes.byref(t)) == 0:
            type_vm = t.value

    entrees = {1: 3, 2: 5, 3: 8}          # nb de pistes d'entrée par version
    sorties = {1: 2, 2: 5, 3: 8}          # nb de bus de sortie par version
    noms_entree = {
        1: ["Entrée matérielle 1", "Entrée matérielle 2", "Entrée virtuelle 1"],
        2: ["Entrée matérielle 1", "Entrée matérielle 2", "Entrée matérielle 3",
            "Entrée virtuelle 1", "Entrée virtuelle 2"],
        3: ["Entrée matérielle 1", "Entrée matérielle 2", "Entrée matérielle 3",
            "Entrée matérielle 4", "Entrée matérielle 5",
            "Entrée virtuelle 1", "Entrée virtuelle 2", "Entrée virtuelle 3"],
    }
    noms_sortie = {
        1: ["A1", "B1"],
        2: ["A1", "A2", "A3", "B1", "B2"],
        3: ["A1", "A2", "A3", "A4", "A5", "B1", "B2", "B3"],
    }
    if type_vm not in entrees:
        # Version inconnue : on sonde strip par strip comme avant.
        parametres = []
        sondage = ctypes.c_float(0.0)
        for i in range(8):
            if dll.Voicemeeter_GetParameterFloat(f"Strip[{i}].Gain".encode("utf-8"),
                                                 ctypes.byref(sondage)) < 0:
                break
            parametres.append({"param": f"Strip[{i}].Gain",
                               "label": f"Piste d'entrée {i + 1} — Volume (fader/knob)"})
        for i in range(8):
            if dll.Voicemeeter_GetParameterFloat(f"Bus[{i}].Gain".encode("utf-8"),
                                                 ctypes.byref(sondage)) < 0:
                break
            parametres.append({"param": f"Bus[{i}].Gain",
                               "label": f"Bus de sortie {i + 1} — Volume (fader/knob)"})
        if not parametres:
            raise RuntimeError("Voicemeter ne répond pas : lance-le, puis rouvre le sélecteur.")
        return parametres

    parametres = []
    ne, ns = entrees[type_vm], sorties[type_vm]
    for f in FADERS_VOICEMEETER:
        if 1 <= f <= ne:
            i = f - 1
            nom = noms_entree[type_vm][i]
            parametres += [
                {"param": f"Strip[{i}].Gain", "label": f"Fader {f} — {nom} — Volume (fader/knob)"},
                {"param": f"Strip[{i}].Mute", "label": f"Fader {f} — {nom} — Mute"},
            ]
        elif ne < f <= ne + ns:
            i = f - ne - 1
            nom = noms_sortie[type_vm][i]
            parametres += [
                {"param": f"Bus[{i}].Gain", "label": f"Fader {f} — Sortie {nom} — Volume (fader/knob)"},
                {"param": f"Bus[{i}].Mute", "label": f"Fader {f} — Sortie {nom} — Mute"},
                {"param": f"Bus[{i}].EQ.channel[0].cell[0].on",
                 "label": f"Fader {f} — Sortie {nom} — EQ : activer/couper"},
                {"param": f"Bus[{i}].EQ.channel[0].cell[0].gain",
                 "label": f"Fader {f} — Sortie {nom} — EQ : gain (knob, ±12 dB)"},
            ]
    return parametres


_CACHE_PARAMETRES_VM = (0.0, [])


def voicemeeter_parametres_cache(duree: float = 30.0) -> list:
    """voicemeeter_parametres() avec un cache court : la résolution des
    cibles lisibles ne doit pas interroger la DLL à chaque message CC."""
    global _CACHE_PARAMETRES_VM
    maintenant = time.time()
    quand, liste = _CACHE_PARAMETRES_VM
    if liste and maintenant - quand < duree:
        return liste
    liste = voicemeeter_parametres()
    _CACHE_PARAMETRES_VM = (maintenant, liste)
    return liste


def voicemeeter_cible_vers_param(valeur: str) -> str:
    """Cible lisible → paramètre technique.

    La cible peut être écrite en clair — ex « Fader 1 — Entrée matérielle 1 —
    Volume (fader/knob) », tel que proposé par le sélecteur du volet — ou en
    technique (Strip[0].Gain). Les deux marchent ; une valeur inconnue passe
    telle quel (l'application lèvera une erreur parlante).
    """
    v = str(valeur).strip()
    if not v or v.startswith(("Strip[", "Bus[")):
        return v
    try:
        for p in voicemeeter_parametres_cache():
            if p["label"].strip() == v:
                return p["param"]
    except Exception:
        pass
    return v


def est_toggle(mode: str) -> bool:
    """Arguments « bouton on/off » : toggle, on/off, bascule... acceptés."""
    return str(mode).strip().lower() in ("toggle", "on/off", "on-off",
                                         "bascule", "basculer")


def obs_liste(commande: str, cle: str, champ: str) -> dict:
    """Liste nominative OBS (scènes ou sources) pour les sélecteurs de la GUI."""
    reponse = _obs_requete(commande, {}, obs_config())
    return [str(e.get(champ, "")) for e in reponse.get(cle, []) if e.get(champ)]


# --------------------------------------------------------------------------
#  Lampes (type d'action « lampe ») : luminosité de TOUTES les lampes au
#  knob/fader. Une lampe Tuya met 100-300 ms à répondre : impossible de
#  l'envoyer depuis la boucle MIDI (20 ms). Les demandes atterrissent sur un
#  fil dédié qui n'envoie au réseau qu'au plus toutes les 0.5 s, dernière
#  valeur gagnante, avec des connexions réutilisées d'un mouvement au suivant.
# --------------------------------------------------------------------------

INTERVALLE_LAMPE = 0.5
_LAMPE_CIBLE = None            # dernier (paramètre, valeur) demandé ; None = rien
_LAMPE_APPLIQUEE = None        # dernier (paramètre, valeur) réellement envoyé
_LAMPE_CONNEXIONS = {}         # {ip ou nom : appareil} — réutilisés
_LAMPE_VERROU = threading.Lock()
_LAMPE_REVEIL = threading.Event()
_LAMPE_THREAD = None

# Cible du champ « Cible » du mapping → paramètre lampe. Cible vide ou
# inconnue = luminosité (comportement par défaut).
PARAMETRES_LAMPE = ("luminosite", "temperature", "couleur", "saturation", "onoff")


def lampes_selection(entry) -> list:
    """Noms des lampes choisies dans un mapping MIDI.

    La liste vide signifie « toutes les lampes » : c'est aussi le format des
    anciens mappings, qui n'avaient pas encore de sélecteur de lampes.
    """
    brut = entry.get("lampes") if isinstance(entry, dict) else None
    if isinstance(brut, str):
        brut = brut.split("|") if brut.strip() else []
    if not isinstance(brut, (list, tuple)):
        return []
    resultat = []
    for nom in brut:
        if nom is None:
            continue
        texte = str(nom).strip()
        if texte and texte not in resultat:
            resultat.append(texte)
    return resultat


def lampes_disponibles() -> list:
    """Lampes configurées pour le sélecteur MIDI, sans jamais lire de clés.

    Le volet Éclairage peut donner un nom affichable différent du nom technique
    dans lampe_lampes.json. On conserve le nom technique comme identifiant du
    mapping et on utilise le nom affiché uniquement dans la liste.
    """
    import lampe
    configs = lampe.charger_lampes_utilisateur()
    try:
        config = json.loads((Path(lampe.TUYA_DIR) / "lampe_gui_config.json").read_text(
            encoding="utf-8-sig"))
        if not isinstance(config, dict):
            config = {}
    except (OSError, ValueError):
        config = {}
    noms_affiches = config.get("lamp_names") or {}
    disponibles = []
    for lamp in configs:
        if not isinstance(lamp, dict):
            continue
        nom = str(lamp.get("name") or "").strip()
        if not nom:
            continue
        lamp_type = lamp.get("type")
        if lamp_type == "cloud":
            cle = "cloud|{}".format(str(lamp.get("device_id", "")).strip())
        elif lamp_type == "openrgb":
            cle = "openrgb|{}".format(nom)
        else:
            cle = "{}|{}".format(nom, str(lamp.get("ip", "")).strip())
        label = noms_affiches.get(cle, noms_affiches.get(nom, nom))
        disponibles.append({"id": nom, "label": str(label)})
    return disponibles


def parametre_lampe(entry) -> str:
    cible = str(entry.get("cible") or "").strip().lower()
    for p in PARAMETRES_LAMPE:
        if p in cible:
            return p
    return "luminosite"


def _fil_lampe():
    global _LAMPE_APPLIQUEE
    import lampe
    while True:
        _LAMPE_REVEIL.wait()
        _LAMPE_REVEIL.clear()
        while True:
            with _LAMPE_VERROU:
                demande = _LAMPE_CIBLE
            if demande is None or demande == _LAMPE_APPLIQUEE:
                break
            parametre, valeur, selection = demande
            try:
                lampe.appliquer_lumiere(parametre, valeur, connections=_LAMPE_CONNEXIONS,
                                        selection=selection)
            except Exception as exc:
                journaliser(f"lampes : {parametre} {valeur} en échec : {erreurs_court(exc)}", "erreur")
            _LAMPE_APPLIQUEE = demande
            time.sleep(INTERVALLE_LAMPE)


def piloter_lampe(entry, valeur=None):
    """Éclairage depuis un knob/fader, sur les lampes choisies du mapping.

    Cible = luminosite, temperature, couleur (teinte 0-360) ou saturation
    (vide = luminosite). La valeur MIDI 0-127 est ramenée à la plage du
    paramètre. Les envois passent par un fil dédié (une lampe Tuya répond en
    100-300 ms : hors de question de bloquer la boucle MIDI) avec connexions
    réutilisées. Sans liste « lampes », tous les appareils sont ciblés comme
    avant pour compatibilité avec les anciens mappings."""
    global _LAMPE_CIBLE, _LAMPE_THREAD
    args = str(entry.get("args") or "").strip().lower().replace(",", ".")
    parametre = parametre_lampe(entry)
    selection = tuple(lampes_selection(entry))
    if parametre == "onoff" and (est_toggle(args)
                                 or (valeur is None and not args)):
        # Bouton on/off : chaque appui inverse l'etat general des lampes.
        # Un bouton (pad, note MIDI) arrive SANS valeur : Détail vide ou
        # « toggle » veulent dire la même chose — on/off à chaque appui.
        # Un knob/fader, lui, arrive avec une valeur (0-127 → 0-100 %).
        with _LAMPE_VERROU:
            _LAMPE_CIBLE = (parametre, "toggle", selection)
        if _LAMPE_THREAD is None:
            _LAMPE_THREAD = threading.Thread(target=_fil_lampe, daemon=True, name="lampe-knob")
            _LAMPE_THREAD.start()
        _LAMPE_REVEIL.set()
        return
    plafond = 360.0 if parametre == "couleur" else 100.0
    if valeur is None:
        try:
            niveau = max(0, min(int(plafond), int(float(args) * plafond)))
        except ValueError:
            raise RuntimeError(
                f"Pour les lampes avec un knob/fader : Détail vide = réglage direct "
                f"(0-127 → 0-100 %), ou une valeur fixe (0-100, teinte 0-360). "
                f"Pour un bouton « {parametre} », Détail vide ou « toggle » = on/off à chaque appui."
            )
    else:
        niveau = int(round(max(0, min(127, int(valeur))) * plafond / 127.0))
    with _LAMPE_VERROU:
        _LAMPE_CIBLE = (parametre, niveau, selection)
    if _LAMPE_THREAD is None:
        _LAMPE_THREAD = threading.Thread(target=_fil_lampe, daemon=True, name="lampe-knob")
        _LAMPE_THREAD.start()
    _LAMPE_REVEIL.set()

OBS_PAR_DEFAUT = {"hote": "127.0.0.1", "port": 4455, "mot_de_passe": ""}
FICHIER_OBS = DOSSIER_DONNEES / "obs-websocket.json"


def obs_config() -> dict:
    cfg = dict(OBS_PAR_DEFAUT)
    try:
        brut = json.loads(FICHIER_OBS.read_text(encoding="utf-8-sig"))
        if isinstance(brut, dict):
            cfg.update({k: brut[k] for k in OBS_PAR_DEFAUT if k in brut})
    except Exception:
        pass
    try:
        cfg["port"] = int(cfg.get("port") or 4455)
    except (TypeError, ValueError):
        cfg["port"] = 4455
    return cfg


def obs_enregistrer_config(cfg: dict) -> None:
    FICHIER_OBS.parent.mkdir(parents=True, exist_ok=True)
    FICHIER_OBS.write_text(
        json.dumps({k: cfg.get(k, OBS_PAR_DEFAUT[k]) for k in OBS_PAR_DEFAUT},
                   ensure_ascii=False, indent=2), encoding="utf-8")


# ---------------------------------------------------------------------------
# Pastilles (surcouche visuelle) : réglages partagés avec le volet
# ---------------------------------------------------------------------------

def surcouche_config() -> dict:
    """Réglages des pastilles (actif, theme, echelle, duree)."""
    try:
        import surcouche
        return surcouche.config_lire()
    except Exception:
        return {"actif": True, "theme": "Nuit", "echelle": 1.0, "duree": 1.4}


def surcouche_config_ecrire(partiel: dict) -> dict:
    """Enregistre des réglages ; appliqués à chaud par le service."""
    import surcouche
    return surcouche.config_ecrire(partiel)


def surcouche_themes() -> list:
    """Noms des thèmes disponibles pour les pastilles."""
    try:
        import surcouche
        return list(surcouche.THEMES)
    except Exception:
        return ["Nuit"]


def surcouche_themes_couleurs() -> dict:
    """{nom: {fond, contour, accent, texte}} pour l'aperçu du volet."""
    try:
        import surcouche
        return {nom: dict(c) for nom, c in surcouche.THEMES.items()}
    except Exception:
        return {}


def surcouche_tester():
    """Affiche une pastille d'exemple (picto, pourcentage, titre)."""
    import surcouche
    surcouche.SURCOUCHE.afficher("🎚️", 64, "Aperçu pastille")


def piloter_obs(entry, valeur=None, cfg=None):
    """Pilotage natif d'OBS Studio via obs-websocket (v5, port 4455).

    Cible = commande OBS : scene, record, stream, mute, volume ou replay.
    Arguments = nom de la scène (scene) ou de la source audio (mute/volume).
    volume : vide = valeur fixe 0 dB, ou fader/knob (0-127 → -60/+6 dB).
    """
    cfg = cfg or obs_config()
    commande = str(entry.get("cible") or "").strip().lower()
    parametre = str(entry.get("args") or "").strip()
    if commande not in COMMANDES_OBS:
        raise RuntimeError(
            "Commande OBS inconnue : « " + (commande or "vide") + " ». "
            "Mets-en une en Cible : " + ", ".join(COMMANDES_OBS) + "."
        )
    if commande == "scene":
        if not parametre:
            raise RuntimeError(
                "Nom de scène manquant : mets-le en Arguments (ex : « Scène 1 »), "
                "orthographié exactement comme dans OBS."
            )
        _obs_requete("SetCurrentProgramScene", {"sceneName": parametre}, cfg)
        return
    if commande == "record":
        _obs_requete("ToggleRecord", {}, cfg)
        return
    if commande == "stream":
        _obs_requete("ToggleStream", {}, cfg)
        return
    if commande == "replay":
        _obs_requete("SaveReplayBuffer", {}, cfg)
        return
    if not parametre:
        raise RuntimeError(
            "Nom de source manquant : mets-le en Arguments (ex : « Microfone » ou « Bureau »), "
            "orthographié exactement comme dans OBS (Mixer audio)."
        )
    if commande == "mute":
        _obs_requete("ToggleMute", {"inputName": parametre}, cfg)
        return
    if valeur is None:
        db = 0.0
    else:
        db = -60.0 + (max(0, min(127, int(valeur))) / 127.0) * 66.0
    _obs_requete("SetInputVolume", {"inputName": parametre, "inputVolumeDb": round(db, 1)}, cfg)


def obs_tester(cfg: dict = None) -> str:
    infos = _obs_requete("GetVersion", {}, cfg or obs_config())
    return str(infos.get("obsWebSocketVersion") or infos.get("obsVersion") or "OBS")


_obs_sock = None            # connexion WebSocket persistante vers OBS
_obs_rest = b""             # début de trame déjà lu, en attente du reste
_obs_verrou = threading.Lock()   # un seul utilisateur à la fois (boucle MIDI + HTTP)


def _obs_fermer():
    global _obs_sock, _obs_rest
    if _obs_sock is not None:
        try:
            _obs_sock.close()
        except OSError:
            pass
    _obs_sock = None
    _obs_rest = b""


def _obs_lire_trame():
    global _obs_rest
    while len(_obs_rest) < 2:
        morceau = _obs_sock.recv(4096)
        if not morceau:
            raise RuntimeError("Connexion fermée par OBS en pleine lecture.")
        _obs_rest += morceau
    opcode = _obs_rest[0] & 0x0F
    longueur = _obs_rest[1] & 0x7F
    pos = 2
    if longueur == 126:
        while len(_obs_rest) < 4:
            _obs_rest += _obs_sock.recv(4096)
        longueur = struct.unpack(">H", _obs_rest[2:4])[0]
        pos = 4
    elif longueur == 127:
        while len(_obs_rest) < 10:
            _obs_rest += _obs_sock.recv(4096)
        longueur = struct.unpack(">Q", _obs_rest[2:10])[0]
        pos = 10
    while len(_obs_rest) < pos + longueur:
        morceau = _obs_sock.recv(4096)
        if not morceau:
            raise RuntimeError("Connexion fermée par OBS en pleine lecture.")
        _obs_rest += morceau
    charge = _obs_rest[pos:pos + longueur]
    _obs_rest = _obs_rest[pos + longueur:]
    if opcode == 8:
        # Trame Close : OBS ferme la connexion. La charge est BINAIRE
        # (code sur 2 octets, ex : 4010 = authentification refusée) — la
        # décoder comme du JSON donnait « UnicodeDecodeError 0xaa ».
        code = ((charge[0] << 8) | charge[1]) if len(charge) >= 2 else 1005
        raisons = {4009: "mot de passe obs-websocket incorrect",
                   4010: "identification refusée (mot de passe ou challenge invalide)",
                   4002: "non identifié auprès d'OBS",
                   4006: "version RPC non supportée"}
        raison = raisons.get(code, f"code de fermeture {code}")
        raise RuntimeError(
            f"OBS a refusé la connexion ({raison}). "
            "Recopie le mot de passe exact d'OBS : Outils → WebSocket Server Settings."
        )
    return json.loads(charge.decode("utf-8"))


def _obs_envoyer(objet):
    charge = json.dumps(objet).encode("utf-8")
    masque = os.urandom(4)
    entete = bytearray([0x81])
    n = len(charge)
    if n < 126:
        entete.append(0x80 | n)
    elif n < 65536:
        entete.append(0x80 | 126)
        entete += struct.pack(">H", n)
    else:
        entete.append(0x80 | 127)
        entete += struct.pack(">Q", n)
    entete += masque
    entete += bytes(octet ^ masque[i % 4] for i, octet in enumerate(charge))
    _obs_sock.sendall(bytes(entete))


def _obs_connecter(cfg):
    """Ouvre la connexion WebSocket vers OBS : poignée de main HTTP puis
    identification obs-websocket v5 (op 1/2, avec authentification si besoin)."""
    global _obs_sock, _obs_rest
    hote = str(cfg.get("hote") or "127.0.0.1")
    port = int(cfg.get("port") or 4455)
    cle = base64.b64encode(os.urandom(16)).decode("ascii")
    try:
        _obs_sock = socket.create_connection((hote, port), timeout=4)
    except OSError as exc:
        _obs_sock = None
        raise RuntimeError(
            f"Impossible de joindre OBS sur {hote}:{port} ({exc}). "
            "Dans OBS : Outils → WebSocket Server Settings → « Enable WebSocket server », "
            "note le port (4455 par défaut), puis reporte-le dans le volet MIDI."
        )
    _obs_rest = b""
    try:
        _obs_sock.sendall((
            f"GET / HTTP/1.1\r\nHost: {hote}:{port}\r\nUpgrade: websocket\r\n"
            f"Connection: Upgrade\r\nSec-WebSocket-Key: {cle}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        ).encode("ascii"))
        while b"\r\n\r\n" not in _obs_rest:
            morceau = _obs_sock.recv(4096)
            if not morceau:
                raise RuntimeError("Connexion fermée par OBS pendant la poignée de main WebSocket.")
            _obs_rest += morceau
        entetes, _obs_rest = _obs_rest.split(b"\r\n\r\n", 1)
        if b" 101 " not in entetes.split(b"\r\n", 1)[0]:
            raise RuntimeError(
                "OBS a refusé la connexion WebSocket : vérifie que le serveur obs-websocket "
                "est activé (Outils → WebSocket Server Settings) et que le port est bon."
            )
        bonjour = _obs_lire_trame()
        # obs-websocket v5 négocie la version du protocole RPC annoncée par le
        # Hello (1 à ce jour) : répondre 11 fait rejeter l'identification
        # (trame Close 4010) même avec le bon mot de passe.
        identite = {"rpcVersion": int(bonjour.get("d", {}).get("rpcVersion") or 1)}
        auth = (bonjour.get("d") or {}).get("authentication")
        if auth:
            mot_de_passe = str(cfg.get("mot_de_passe") or "")
            if mot_de_passe.startswith("dpapi:"):
                # Chiffré DPAPI par le volet Sécurité (securite.py).
                from securite import dechiffrer_secret
                mot_de_passe = dechiffrer_secret(mot_de_passe)
            if not mot_de_passe:
                raise RuntimeError(
                    "obs-websocket exige un mot de passe : remplis « Mot de passe OBS » "
                    "dans le volet MIDI (celui d'Outils → WebSocket Server Settings) puis réessaie."
                )
            clef = base64.b64encode(hashlib.sha256(
                (mot_de_passe + auth["salt"]).encode("utf-8")).digest()).decode("ascii")
            identite["authentication"] = base64.b64encode(hashlib.sha256(
                (clef + auth["challenge"]).encode("utf-8")).digest()).decode("ascii")
        _obs_envoyer({"op": 1, "d": identite})
        while True:
            message = _obs_lire_trame()
            if message.get("op") == 2:
                return
            if message.get("op") in (3, 9):
                raise RuntimeError(
                    "OBS a refusé l'identification : le mot de passe obs-websocket "
                    "ne correspond pas (Outils → WebSocket Server Settings)."
                )
    except Exception:
        _obs_fermer()
        raise


def _obs_requete(commande: str, donnees: dict, cfg: dict) -> dict:
    """Requête obs-websocket v5 sur une connexion PERSISTANTE.

    Avant, chaque appel refaisait TCP + poignée de main + identification
    (30 à 200 ms) : un fader mappé sur un volume OBS engorgeait la boucle
    MIDI (une connexion complète par message CC !). La connexion reste
    ouverte ; on ne la réouvre qu'en cas d'échec (une seule reprise), et
    les événements OBS (op 5) sont ignorés.
    """
    with _obs_verrou:
        for tentative in range(2):
            try:
                if _obs_sock is None:
                    _obs_connecter(cfg)
                identifiant = f"ziskbit-{time.time() * 1000}"
                _obs_envoyer({"op": 6, "d": {
                    "requestType": commande, "requestId": identifiant,
                    "requestData": donnees or {}}})
                while True:
                    message = _obs_lire_trame()
                    if message.get("op") == 7 and (message.get("d") or {}).get("requestId") == identifiant:
                        statut = message["d"].get("requestStatus") or {}
                        if not statut.get("result"):
                            raise RuntimeError(
                                f"OBS a refusé « {commande} » : {statut.get('comment') or ('code ' + str(statut.get('code')))}. "
                                "Vérifie le nom exact de la scène ou de la source dans OBS."
                            )
                        return message["d"].get("responseData") or {}
                    # op 5 = événements OBS : on les ignore et on continue de lire.
            except Exception:
                _obs_fermer()
                if tentative == 1:
                    raise
def action_continue(entry) -> bool:
    """Vrai si l'action pilote un paramètre en continu (gain/volume avec un
    fader ou un knob) : chaque mouvement CC doit alors être appliqué, montée
    comme descente — au lieu du déclenchement sur franchissement de seuil."""
    if not entry_valide(entry):
        return False
    type_action = str(entry.get("type") or "").strip().lower()
    cible = str(entry.get("cible") or "").strip().lower()
    args = entry.get("args") or ""
    if isinstance(args, list):
        args = " ".join(str(a) for a in args)
    args = str(args).strip().lower()
    if type_action == "voicemeeter":
        gain_lisible = (".gain" in cible or "— volume" in cible
                        or "eq : gain" in cible)
        if not gain_lisible or est_toggle(args):
            return False
        try:
            float(args.replace(",", "."))
            return False  # valeur fixe : comportement bouton
        except ValueError:
            return True
    if type_action == "obs":
        return "volume" in cible
    if type_action == "lampe":
        # valeur fixe en Arguments = bouton ; vide = knob/fader continu
        try:
            float(str(args).replace(",", "."))
            return False
        except ValueError:
            return True
    return False


# Dernier passage journal pour chaque action continue (anti-spam, 2 s).
_DERNIER_JOURNAL_CONTINU = {}


def lancer_audio(cible: str):
    """Lance un WAV/MP3, ou retourne None si l'anti-rebond le bloque.

    La clé est le chemin normalisé : deux mappings vers le même fichier sont
    également protégés. Le processus audio possède en plus un mutex Windows
    par fichier pour couvrir les démarrages simultanés ou un service relancé.
    """
    chemin = Path(cible).expanduser()
    if chemin.suffix.lower() not in (".wav", ".mp3"):
        raise ValueError("Le fichier audio doit être au format .wav ou .mp3.")
    chemin = chemin.resolve()
    if not chemin.is_file():
        raise FileNotFoundError("Fichier audio introuvable : %s" % chemin)
    cle = os.path.normcase(str(chemin))
    with _AUDIO_VERROU:
        maintenant = time.monotonic()
        if maintenant - _AUDIO_DERNIERS.get(cle, 0.0) < DELAI_AUDIO:
            return None
        commande = [
            sys.executable or "pythonw.exe",
            str(DOSSIER_APPS / "audio_player.py"), str(chemin),
        ]
        subprocess.Popen(
            commande, close_fds=True, cwd=str(chemin.parent),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        _AUDIO_DERNIERS[cle] = maintenant
    return True


def executer_action(entry, identifiant_appareil: str, control_id: str, dernier_badge: dict,
                    valeur=None, continu=False):
    if not entry_valide(entry):
        return False
    type_action = str(entry.get("type", "none")).strip().lower()
    cible = str(entry.get("cible") or "").strip()
    args = entry.get("args") or ""
    if isinstance(args, list):
        args = " ".join(str(a) for a in args)
    args = str(args).strip()
    titre = str(entry.get("titre") or control_id)

    try:
        if type_action == "audio" and cible:
            if lancer_audio(cible) is None:
                return None       # anti-rebond : aucune pastille ni notification
        elif type_action == "launch_exe" and cible:
            commande = [cible] + (args.split() if args else [])
            subprocess.Popen(commande, shell=False, cwd=str(Path(cible).parent),
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        elif type_action == "url" and cible:
            os.startfile(cible)
        elif type_action == "disquette" and cible:
            lancer_disquette(Path(cible))
        elif type_action == "hotkey" and cible:
            envoyer_raccourci(cible)
        elif type_action == "commande" and cible:
            subprocess.Popen((cible + " " + args).strip(), shell=True,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        elif type_action == "voicemeeter":
            piloter_voicemeeter(entry, valeur)
        elif type_action == "lampe":
            piloter_lampe(entry, valeur)
        elif type_action == "obs":
            piloter_obs(entry, valeur)
        else:
            return False
    except Exception as exc:
        journaliser(f"action « {titre} » en échec : {erreurs_court(exc)}", "erreur")
        return False

    badge = str(entry.get("badge") or titre)
    dernier_badge.update(badge=badge, titre=titre, quand=time.strftime("%H:%M:%S"))
    # Surcouche visuelle : pastille en bas d'ecran (picto + titre + arc/%).
    try:
        import surcouche
        pourcent = None if valeur is None else int(round(max(0, min(127, int(valeur))) * 100 / 127.0))
        # Pictogramme choisi dans le volet pour CE mapping (champ « picto »),
        # sinon le pictogramme par défaut du type d'action.
        picto = str(entry.get("picto") or "").strip() or \
            surcouche.PICTOS.get(type_action, "🎛️")
        # Clé stable de L'ACTION mappée : permet une pastille personnalisée
        # par action précise (Dofus ≠ Chrome), pas seulement par type.
        cle_action = "%s/%s" % (identifiant_appareil, control_id)
        surcouche.SURCOUCHE.afficher(picto, pourcent, titre,
                                     cle_action=cle_action)
    except Exception:
        pass
    # Action continue (gain/volume suivi de fader) : pas de notification
    # Windows ni de ligne de journal à chaque message CC — un balayage de
    # fader générait des dizaines de toasts et de lignes par seconde.
    if continu:
        maintenant = time.time()
        cle = (identifiant_appareil, control_id)
        if maintenant - _DERNIER_JOURNAL_CONTINU.get(cle, 0.0) < 2.0:
            return True
        _DERNIER_JOURNAL_CONTINU[cle] = maintenant
        journaliser(f"{_APPAREILS.get(identifiant_appareil, identifiant_appareil)} · {control_id} → {titre}")
        return True
    journaliser(f"{_APPAREILS.get(identifiant_appareil, identifiant_appareil)} · {control_id} → {titre}")
    try:
        sys.path.insert(0, str(DOSSIER_APPS))
        import notifications
        notifications.notifier("Ziskbit MIDI", f"{titre} lancé depuis le contrôleur", service="midi")
    except Exception:
        pass
    return True


def lancer_disquette(chemin_cfg: Path):
    """Interprète un launch.cfg (formats exe, url et steam du Lanceur)."""
    if chemin_cfg.is_dir():
        chemin_cfg = chemin_cfg / "launch.cfg"
    if not chemin_cfg.is_file():
        raise FileNotFoundError(f"fichier .cfg introuvable : {chemin_cfg}")
    cfg = {}
    for ligne in chemin_cfg.read_text(encoding="utf-8", errors="replace").splitlines():
        if "=" in ligne and not ligne.strip().startswith("#"):
            cle, _, valeur = ligne.partition("=")
            cfg[cle.strip().lower()] = valeur.split("#", 1)[0].strip()
    racine = chemin_cfg.parent
    type_cfg = cfg.get("type", "exe").lower()
    if type_cfg == "steam":
        appid = cfg.get("appid", "")
        if not appid.isdigit():
            raise ValueError("appid= manquant ou invalide dans le .cfg")
        os.startfile(f"steam://run/{appid}")
    elif type_cfg == "url":
        if "://" not in cfg.get("url", ""):
            raise ValueError("url= manquante ou invalide dans le .cfg")
        os.startfile(cfg["url"])
    else:
        app = cfg.get("app") or cfg.get("path")
        if not app:
            raise ValueError("app= ou path= manquant dans le .cfg")
        if not Path(app).is_absolute():
            app = str(racine / app)
        arguments = cfg.get("args", "")
        subprocess.Popen([app] + (arguments.split() if arguments else []),
                         cwd=str(Path(app).parent),
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


# ---------------------------------------------------------------------------
# MIDI Learn (passe d'armes avec la GUI via un fichier temporaire)
# ---------------------------------------------------------------------------

def apprendre_actif() -> bool:
    try:
        return bool(json.loads(FICHIER_LEARN.read_text(encoding="utf-8")).get("active"))
    except Exception:
        return False


def ecrire_apprentissage(signature: str, port: str):
    try:
        FICHIER_LEARN.write_text(
            json.dumps({"active": False, "captured_signature": signature,
                        "captured_port": port, "captured_at": time.time()}, indent=2),
            encoding="utf-8")
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Boucle résidente
# ---------------------------------------------------------------------------

class MoteurMidi:
    def __init__(self):
        self.layouts = charger_layouts()
        self.signatures = signatures_par_appareil(self.layouts)
        # (identifiant_appareil, control_id) -> genre (« fader », « knob »…),
        # pour adapter la zone morte au type de contrôle.
        self.kinds = {}
        for ident, layout in self.layouts.items():
            for ctrl in layout.get("controls", []):
                cid = ctrl.get("id")
                if cid:
                    self.kinds[(ident, cid)] = str(ctrl.get("kind", "")).lower()
        self.deck = charger_deck()
        self.ports = {}
        self.derniere_valeur_cc = {}
        self.derniere_valeur_cc_quand = {}
        # Anti-gigue renforcé (knobs usés) :
        # - historique_cc : deux dernières valeurs ACCEPTÉES + instants,
        #   pour rejeter les aller-retours parasites (A -> B -> A).
        # - dernier_brut_cc : dernier message brut reçu + instant, pour
        #   rejeter les pointes isolées (un message unique après un long
        #   silence, sans geste autour).
        self.historique_cc = {}
        self.dernier_brut_cc = {}
        # État du filtre confirmé réservé aux knobs mappés.
        self.filtres_knobs = {}
        # Étendue réellement émise par le matériel, par contrôle :
        # (identifiant, control_id) -> {"min": v, "max": v}. Sert à vérifier
        # qu'un fader atteint vraiment 0 et 127 en butée.
        self.etendues = {}
        self.dernier_declenchement = {}
        self.dernier_badge = {"badge": "", "titre": "", "quand": ""}
        self.dernier_message = {"signature": "", "port": "", "quand": 0.0}
        # Tampon des derniers messages bruts (diagnostic/capture des mappings) :
        # « dernier_message » seul est écrasé par les rafales (pads + aftertouch).
        self.messages_recents = deque(maxlen=300)
        self.activite = {}
        # Actions continues (gain/volume) en attente : (identifiant, control_id)
        # -> (entry, dernière valeur CC). La boucle les applique au plus une
        # fois par itération, en écrasant les valeurs intermédiaires.
        self.continu_en_attente = {}
        # Ports dont open_input s'est retrouvé bloqué : nom -> monotonic du
        # dernier essai (nouvelle tentative toutes les 30 s seulement).
        self.ports_bloques = {}
        self.sortie = None
        self.nom_sortie = ""
        self.echec_sortie = 0.0
        self.profil = "global"
        self.arreter = threading.Event()

    # --- gestion des ports -------------------------------------------------

    def appareil_actif(self, identifiant: str) -> bool:
        """Un appareil désactivé (depuis le panneau ou le volet) est ignoré."""
        return bool(self.deck.get("appareils", {}).get(identifiant, {}).get("actif", True))

    def synchro_ports(self):
        if mido is None:
            return
        # Énumération via le sous-processus assistant (cache 2 s) : un appel
        # rtmidi direct peut se bloquer derrière un pilote USB wedge.
        disponibles = set(_noms_ports_midi()[0])
        wedge_ce_cycle = False
        for nom in list(self.ports):
            identifiant = appareil_du_port(nom)
            if nom not in disponibles or (identifiant and not self.appareil_actif(identifiant)):
                try:
                    self.ports[nom].close()
                except Exception:
                    pass
                del self.ports[nom]
                journaliser(f"appareil désactivé, port fermé : {nom}" if identifiant else f"port déconnecté : {nom}")
        for nom in disponibles:
            identifiant = appareil_du_port(nom, self.deck)
            if nom in self.ports or not identifiant or not self.appareil_actif(identifiant):
                continue
            # Un pilote USB MIDI wedge peut bloquer open_input INDÉFINIMENT
            # (constaté : après une renumérotation de ports, la boucle entière
            # restait figée dedans). Ouverture dans un fil satellite avec un
            # délai ; un port bloqué n'est retenté que toutes les 30 s.
            if time.monotonic() - self.ports_bloques.get(nom, 0.0) < 30.0:
                continue
            # Les ouvertures WinMM se sérialisent globalement : tant qu'un
            # port wedge bloque un open, TOUS les opens se bloquent. Inutile
            # de tester les autres ports du cycle après le premier wedge.
            if wedge_ce_cycle:
                self.ports_bloques.setdefault(nom, time.monotonic())
                continue
            port = self._ouvrir_port(nom, timeout=3.0)
            if port is None:
                self.ports_bloques[nom] = time.monotonic()
                wedge_ce_cycle = True
                continue
            self.ports_bloques.pop(nom, None)
            self.ports[nom] = port
            journaliser(f"port connecté : {nom}")

    def _ouvrir_port(self, nom, timeout=3.0):
        """Ouvre une entrée MIDI sans jamais bloquer la boucle. Le test se fait
        dans un sous-processus : si le pilote est wedge, python-rtmidi bloque
        INDÉFINIMENT en gardant le GIL (ni fil satellite ni timeout Python ne
        peuvent l'interrompre) — on tue donc le sous-processus et on retentera
        plus tard. L'ouverture réelle n'a lieu qu'une fois le port prouvé sain."""
        if _assistant_midi(["teste", "entree", nom], timeout) != "ok":
            journaliser(f"port MIDI bloqué par le pilote (USB ?), réessai dans 30 s : {nom}", "erreur")
            return None

        resultat = {}

        def ouvrir():
            try:
                resultat["port"] = mido.open_input(nom)
            except Exception as exc:
                resultat["erreur"] = exc

        fil = threading.Thread(target=ouvrir, daemon=True)
        fil.start()
        fil.join(timeout)
        if fil.is_alive():
            journaliser(f"port MIDI bloqué par le pilote (USB ?), réessai dans 30 s : {nom}", "erreur")
            return None
        port = resultat.get("port")
        if port is None:
            journaliser(f"port injoignable {nom} : {erreurs_court(resultat.get('erreur', '?'))}", "erreur")
            return None
        return port

    # --- messages MIDI -----------------------------------------------------

    @staticmethod
    def signature(msg) -> str | None:
        if msg.type == "note_on" and msg.velocity > 0:
            return f"note_on:{msg.channel + 1}:{msg.note}"
        if msg.type == "control_change":
            return f"cc:{msg.channel + 1}:{msg.control}"
        return None

    def _filtrer_knob(self, cle, valeur: int, maintenant: float):
        """Filtre confirmé des knobs mappés : ``(accepter, ancienne_valeur)``.

        Le premier message calibre la position sans commander. Il faut ensuite
        trois valeurs distinctes dans le même sens dans une courte fenêtre ;
        les doublons, les pics et la lente dérive sont rejetés. Les butées
        peuvent être confirmées avec deux crans distincts.
        """
        etat = self.filtres_knobs.get(cle)
        if etat is None:
            self.filtres_knobs[cle] = {
                "stable": valeur, "brut": valeur, "candidat": None,
            }
            return False, None

        stable = etat["stable"]
        precedent = etat["brut"]
        etat["brut"] = valeur
        if abs(valeur - stable) < SEUIL_GESTE_KNOB:
            etat["candidat"] = None
            return False, None

        sens = 1 if valeur > stable else -1
        candidat = etat["candidat"]
        if candidat is None:
            etat["candidat"] = {
                "sens": sens, "valeur": valeur, "nombre": 1, "debut": maintenant,
            }
            return False, None

        delta_brut = valeur - precedent
        if delta_brut == 0:
            return False, None
        sens_brut = 1 if delta_brut > 0 else -1
        if sens_brut != candidat["sens"] or sens != candidat["sens"]:
            etat["candidat"] = {
                "sens": sens, "valeur": valeur, "nombre": 1, "debut": maintenant,
            }
            return False, None

        if maintenant - candidat["debut"] > FENETRE_GESTE_KNOB:
            etat["candidat"] = None
            return False, None

        candidat["valeur"] = valeur
        candidat["nombre"] += 1
        nombre_requis = 2 if valeur in (0, 127) else NB_MESSAGES_GESTE_KNOB
        if candidat["nombre"] < nombre_requis:
            return False, None

        etat["stable"] = valeur
        etat["candidat"] = None
        return True, stable

    def traiter(self, port: str, msg):
        signature = self.signature(msg)
        if not signature:
            # Messages hors note/cc (sysex MMC du transport, pitch, après-coup…) :
            # on les rend visibles dans le diagnostic pour identifier ce que le
            # matériel envoie vraiment, sans les interpréter.
            try:
                type_brut = str(getattr(msg, "type", type(msg).__name__))
                if msg.type == "sysex" and len(getattr(msg, "data", ())) >= 3:
                    type_brut += f":{list(msg.data[:4])}"
            except Exception:
                type_brut = "inconnu"
            self.dernier_message = {"signature": type_brut, "port": port,
                                    "quand": time.time(), "valeur": getattr(msg, "value", None)}
            self.messages_recents.append({"signature": type_brut, "port": port,
                                          "quand": time.time(), "valeur": getattr(msg, "value", None)})
            return
        self.dernier_message = {"signature": signature, "port": port,
                                "quand": time.time(), "valeur": getattr(msg, "value", None)}
        self.messages_recents.append({"signature": signature, "port": port,
                                      "quand": time.time(), "valeur": getattr(msg, "value", None)})

        if apprendre_actif():
            self.retransmettre(msg)
            ecrire_apprentissage(signature, port)
            journaliser(f"MIDI Learn : {signature} capté ({port})")
            return

        identifiant = appareil_du_port(port, self.deck)
        if identifiant and not self.appareil_actif(identifiant):
            # Ziskbit n'agit pas, mais le DAW continue de recevoir le flux.
            self.retransmettre(msg)
            return
        control_id = None
        if identifiant:
            # Port identifié (mots-clés ou affectation manuelle) : le message
            # appartient à CET appareil uniquement. Sans correspondance, on
            # ignore — un transport Arturia ne doit jamais déclencher les
            # faders d'un autre contrôleur.
            control_id = self.signatures.get(identifiant, {}).get(signature)
        else:
            # Repli : port inconnu. Plusieurs contrôleurs peuvent partager un
            # même port (ex : TFP câblé sur l'interface AIR 192). On identifie
            # alors le contrôle par sa signature dans les tables de tous les
            # appareils, mais seulement si elle est non ambiguë.
            candidats = [(d, t[signature]) for d, t in self.signatures.items()
                         if signature in t]
            if len(candidats) == 1:
                identifiant, control_id = candidats[0]
        if not control_id:
            self.retransmettre(msg)
            return

        entry = resoudre(self.deck, identifiant, control_id, self.profil)
        knob = (msg.type == "control_change"
                and self.kinds.get((identifiant, control_id)) == "knob")
        # Seuls les knobs avec une action valide sont filtrés avant relais.
        # Les knobs non mappés, faders et boutons restent transparents pour le DAW.
        est_knob_mape = knob and entry_valide(entry)
        if not est_knob_mape:
            self.retransmettre(msg)

        if msg.type == "control_change":
            cle = (port, signature)
            maintenant = time.monotonic()
            if est_knob_mape:
                self.dernier_brut_cc[cle] = (msg.value, maintenant)
                accepter, avant = self._filtrer_knob(cle, msg.value, maintenant)
                if not accepter:
                    return
            else:
                if knob:
                    # Seuils réglables à chaud (volet MIDI) + protections renforcées
                    # contre les encodeurs usés (anti-retour, pointes isolées).
                    cfg_gigue = gigue_config()
                    seuil_gigue, seuil_reveil = cfg_gigue["seuil"], cfg_gigue["reveil"]
                    antiretour = cfg_gigue["antiretour"]
                else:
                    # Un vrai fader ne gigue pas : zone morte quasi nulle pour
                    # préserver sa course complète (haut et bas atteignables).
                    seuil_gigue, seuil_reveil = SEUIL_GIGUE_FADER, SEUIL_REVEIL_FADER
                    antiretour = False
                    cfg_gigue = None
                brut_precedent = self.dernier_brut_cc.get(cle)
                self.dernier_brut_cc[cle] = (msg.value, maintenant)
                # Les messages rejetés doivent aussi compter comme activité brute :
                # une rafale ne fait pas passer le knob en mode « réveil ».
                eveille = (brut_precedent is not None
                           and maintenant - brut_precedent[1] < SEJOUR_EVEIL_CC)
                seuil = seuil_gigue if eveille else seuil_reveil
                avant = self.derniere_valeur_cc.get(cle)

                if avant is None and knob:
                    # Première valeur d'un knob : on l'enregistre comme référence
                    # SANS rien exécuter. Sans elle, le premier parasite (ou la
                    # position physique du knob au démarrage du service) déclenche
                    # l'action assignée toute seule.
                    self.derniere_valeur_cc[cle] = msg.value
                    self.derniere_valeur_cc_quand[cle] = maintenant
                    return
                if antiretour and avant is not None:
                    hist = self.historique_cc.get(cle)
                    if (hist and len(hist) >= 2 and msg.value == hist[0][0]
                            and maintenant - hist[0][1] < 1.2):
                        # Aller-retour parasite (A -> B -> A en moins de 1,2 s) :
                        # un vrai geste ne revient pas exactement sur place aussi
                        # vite ; un encodeur usé si. Rien n'est exécuté.
                        return
                # Une butée n'est pas une exception automatique : elle doit
                # prolonger un geste récent dans le même sens. Un pic isolé vers
                # 0 ou 127 est rejeté, même s'il saute de plus de 48 crans.
                butee_confirmee = False
                if knob and msg.value in (0, 127) and avant is not None \
                        and brut_precedent is not None:
                    hist_butee = self.historique_cc.get(cle, [])
                    sens_historique = 0
                    if len(hist_butee) >= 2:
                        sens_historique = hist_butee[-1][0] - hist_butee[-2][0]
                    sens_brut = msg.value - brut_precedent[0]
                    sens_depuis_accepte = brut_precedent[0] - avant
                    butee_confirmee = (
                        maintenant - brut_precedent[1] < 0.6
                        and sens_brut != 0
                        and ((sens_depuis_accepte != 0
                              and sens_brut * sens_depuis_accepte > 0)
                             or (sens_historique != 0
                                 and sens_brut * sens_historique > 0))
                    )
                if knob and msg.value in (0, 127) and not butee_confirmee:
                    return
                if (knob and not eveille and avant is not None
                        and abs(msg.value - avant) >= seuil_reveil):
                    # Pointe isolée : gros écart d'un coup, alors que le contrôle
                    # est endormi et qu'aucun autre message ne l'encadre (pas de
                    # message dans les 0,6 s précédentes, sens contraire). Un vrai
                    # geste produit un flux de messages ; un parasite, un seul.
                    # Les écarts violents (>= 48) restent admis : butée visée
                    # d'un coup de façon délibérée.
                    brut_recent = brut_precedent is not None \
                        and (maintenant - brut_precedent[1]) < 0.6
                    meme_sens = brut_precedent is not None \
                        and (msg.value - avant) * (avant - brut_precedent[0]) > 0
                    if not brut_recent and not meme_sens and abs(msg.value - avant) < 48:
                        return
                if (avant is not None and abs(msg.value - avant) < seuil
                        and not (knob and msg.value in (0, 127) and butee_confirmee)):
                    # Gigue / dérive : variation trop faible par rapport à la
                    # dernière valeur acceptée. Une butée confirmée par un geste
                    # récent reste atteignable ; un pic isolé ne passe pas.
                    return
                if avant is None:
                    # Premier message d'un fader/bouton : une valeur haute peut
                    # franchir le seuil, une valeur basse ne le franchit pas.
                    avant = 0 if msg.value >= SEUIL_CC else SEUIL_CC
            if est_knob_mape:
                # Seule une valeur acceptée repart vers loopMIDI.
                self.retransmettre(msg)
            hist = self.historique_cc.setdefault(cle, [])
            hist.append((msg.value, maintenant))
            if len(hist) > 2:
                del hist[:-2]
            self.derniere_valeur_cc[cle] = msg.value
            self.derniere_valeur_cc_quand[cle] = maintenant
            et = self.etendues.get((identifiant, control_id))
            if et is None:
                self.etendues[(identifiant, control_id)] = {"min": msg.value, "max": msg.value}
            else:
                if msg.value < et["min"]:
                    et["min"] = msg.value
                if msg.value > et["max"]:
                    et["max"] = msg.value
            self.activite[(identifiant, control_id)] = {"valeur": msg.value / 127.0, "quand": time.time()}
            if action_continue(entry):
                # Fader/knob vers un gain ou un volume : on N'exécute PAS ici.
                # Une exécution par message CC engorgeait la boucle dès que
                # l'action coûte cher (volume OBS : une connexion complète par
                # message !). On retient la dernière valeur ; la boucle
                # l'applique au plus toutes les 20 ms, montée comme descente.
                self.continu_en_attente[(identifiant, control_id)] = (entry, msg.value)
                return
            if not (avant < SEUIL_CC <= msg.value):
                return
        else:
            self.activite[(identifiant, control_id)] = {"valeur": 1.0, "quand": time.time()}
            entry = None

        maintenant = time.monotonic()
        if maintenant - self.dernier_declenchement.get((port, control_id), 0.0) < INTERVALLE_REPRISE:
            return
        self.dernier_declenchement[(port, control_id)] = maintenant

        if entry is None:
            entry = resoudre(self.deck, identifiant, control_id, self.profil)
        executer_action(entry, identifiant, control_id, self.dernier_badge)

    def retransmettre(self, msg):
        """Renvoie le message vers la sortie virtuelle (loopMIDI) : FL Studio
        continue de tout recevoir pendant que Ziskbit exécute ses mappings."""
        cible = str(self.deck.get("port_sortie") or "").strip()
        if not cible or mido is None:
            return
        # Suivre la renumérotation Windows : nom exact, sinon base sans numéro.
        cible = _resoudre_sortie(cible)
        # Backoff : le contrôleur envoie des messages en continu ; sans lui,
        # un port absent (loopMIDI fermé, port renommé) déclencherait une
        # erreur (et une notification) à CHAQUE message — des centaines par
        # seconde. On ne retente l'ouverture que toutes les 30 s.
        if self.sortie is None and self.echec_sortie and \
                time.monotonic() - self.echec_sortie < 30.0:
            return
        if self.sortie is None or self.nom_sortie != cible:
            try:
                if self.sortie is not None:
                    self.sortie.close()
            except Exception:
                pass
            try:
                # Même protection que pour les entrées : test dans un
                # sous-processus avant d'appeler rtmidi dans ce processus.
                if _assistant_midi(["teste", "sortie", cible], 3.0) != "ok":
                    raise OSError("port bloqué par le pilote (USB ?)")
                self.sortie = mido.open_output(cible)
                self.nom_sortie = cible
                self.echec_sortie = 0.0
                journaliser(f"sortie MIDI connectée : {cible}")
            except Exception as exc:
                premier = not self.echec_sortie
                self.echec_sortie = time.monotonic()
                if premier:
                    journaliser(f"sortie MIDI injoignable {cible} : {erreurs_court(exc)}", "erreur")
                return
        try:
            self.sortie.send(msg)
        except Exception as exc:
            journaliser(f"envoi MIDI impossible vers {cible} : {erreurs_court(exc)}", "erreur")

    # --- boucle ------------------------------------------------------------

    def boucle(self):
        journaliser("MIDI Nexus démarré" + ("" if mido else " — mido absent, mode veille"))
        derniere_lecture = 0.0
        derniere_synchro = 0.0
        while not self.arreter.is_set():
            if time.monotonic() - derniere_lecture > 1.0:
                self.deck = charger_deck()
                self.profil = profil_actif(self.deck, self.layouts)
                derniere_lecture = time.monotonic()
            # L'énumération des ports MIDI coûte cher : toutes les 500 ms
            # suffit largement pour capter un branchement à chaud.
            if time.monotonic() - derniere_synchro > 0.5:
                self.synchro_ports()
                derniere_synchro = time.monotonic()
            for port in list(self.ports):
                try:
                    for msg in self.ports[port].iter_pending():
                        self.traiter(port, msg)
                except Exception:
                    pass
            # Actions continues : au plus UNE exécution par contrôle et par
            # itération, avec la dernière valeur reçue (les intermédiaires
            # sont écrasées — c'est ce qui déboute un balayage de fader).
            en_attente = self.continu_en_attente
            if en_attente:
                self.continu_en_attente = {}
                for (identifiant, control_id), (entry, valeur) in en_attente.items():
                    executer_action(entry, identifiant, control_id, self.dernier_badge,
                                    valeur=valeur, continu=True)
            # Pause courte (5 ms) : la réactivité geste → action dépend de
            # cette boucle. 20 ms se sentait sur un balayage de fader rapide ;
            # 5 ms garde un CPU négligeable (iter_pending sans message coûte
            # presque rien) et divise la latence de lecture par 4.
            time.sleep(0.005)


# ---------------------------------------------------------------------------
# Service HTTP local (état pour la GUI + panneau de bureau)
# ---------------------------------------------------------------------------

moteur_global: MoteurMidi | None = None


def _etats_appareils(deck: dict) -> dict:
    """État actif/inactif par appareil, pour le panneau de bureau."""
    appareils = (deck or {}).get("appareils", {})
    return {
        identifiant: 1 if bool(appareils.get(identifiant, {}).get("actif", True)) else 0
        for identifiant in _APPAREILS
    }


MAX_PANNEAU = 4  # faders et knobs affichés sur la carte MIDI du panneau


def slots_panneau(deck: dict, profil: str, moteur=None) -> tuple:
    """Faders et knobs assignés (profil actif, sinon banque courante) avec leur
    dernière valeur connue, pour la carte MIDI du panneau de bureau.
    Les molettes (wheels, kind « fader ») sont comptées comme des knobs."""
    faders: list = []
    knobs: list = []
    layouts = moteur.layouts if moteur is not None else charger_layouts()
    for identifiant in _APPAREILS:
        layout = layouts.get(identifiant) or {}
        for ctrl in layout.get("controls", []):
            genre = str(ctrl.get("kind", ""))
            groupe = str(ctrl.get("group", ""))
            est_knob = genre == "knob" or (genre == "fader" and groupe.startswith("wheels"))
            if est_knob:
                cible = knobs
            elif genre == "fader":
                cible = faders
            else:
                continue
            if len(cible) >= MAX_PANNEAU:
                continue
            cid = ctrl.get("id")
            entry = resoudre(deck, identifiant, cid, profil)
            if not entry_valide(entry):
                continue
            info = (moteur.activite.get((identifiant, cid)) if moteur is not None else None) or {}
            try:
                valeur = max(0.0, min(1.0, float(info.get("valeur", 0.0))))
            except (TypeError, ValueError):
                valeur = 0.0
            titre = re.sub(r"[;|=]", " ", str(entry.get("titre") or "")).strip()
            if not titre:
                titre = str(entry.get("type") or "mappé")
            # faders : nom complet sous la barre ; knobs : cellule de 80 px
            limite = 13 if est_knob else 60
            if len(titre) > limite:
                titre = titre[:limite - 1] + "…"
            cible.append((titre, valeur))
    return faders[:MAX_PANNEAU], knobs[:MAX_PANNEAU]


def suffixe_panneau(faders, knobs) -> str:
    """Champs supplémentaires du flux /panneau : pn (total assigné) puis
    titre + valeur par slot (f1..f4 puis k1..k4), vides si non assignés.
    L'ordre DOIT rester calé sur le RegExp du panneau ZiskbitPanel.ini."""
    parties = [f"pn={len(faders) + len(knobs)}"]
    for prefixe, liste in (("f", faders), ("k", knobs)):
        for indice in range(MAX_PANNEAU):
            nom = f"{prefixe}{indice + 1}"
            if indice < len(liste):
                titre, valeur = liste[indice]
                parties.append(f"{nom}t={titre};{nom}v={valeur:.3f}")
            else:
                parties.append(f"{nom}t=;{nom}v=0.000")
    return ";" + ";".join(parties)


def boutons_panneau(deck: dict, profil: str, moteur=None) -> str:
    """État des 4 boutons bleus du Trigger Finger Pro (bouton_bleu_1..4)
    pour la carte MIDI du panneau : b1v..b4v = 1 si le bouton est mappé
    ET vient d'être pressé (< 1,2 s), 0 sinon — boutons non mappés et au
    repos restent gris éteints sur la photo."""
    layouts = moteur.layouts if moteur is not None else None
    if layouts is None:
        try:
            layouts = charger_layouts()
        except Exception:
            layouts = {}
    parties = []
    for indice in range(1, 5):
        cid = "bouton_bleu_%d" % indice
        allume = 0
        titre = ""
        for identifiant in _APPAREILS:
            layout = layouts.get(identifiant) or {}
            if not any(c.get("id") == cid
                       for c in layout.get("controls", [])):
                continue
            entry = resoudre(deck or {}, identifiant, cid, profil)
            if not entry_valide(entry):
                break
            if moteur is not None:
                info = moteur.activite.get((identifiant, cid)) or {}
                if time.time() - info.get("quand", 0.0) < 1.2:
                    allume = 1
            titre = re.sub(r"[;|=]", " ", str(entry.get("titre") or "")).strip()
            if not titre:
                titre = str(entry.get("type") or "mappé")
            if len(titre) > 13:
                titre = titre[:12] + "…"
            break
        parties.append("b%dt=%s;b%dv=%d" % (indice, titre, indice, allume))
    return ";" + ";".join(parties)


def corps_panneau() -> bytes:
    m = moteur_global
    if m is None:
        try:
            deck = charger_deck()
            etats = _etats_appareils(deck)
        except Exception:
            deck = {}
            etats = {identifiant: 1 for identifiant in _APPAREILS}
        try:
            suffixe = suffixe_panneau(*slots_panneau(deck, "global"))
        except Exception:
            suffixe = suffixe_panneau([], [])
        return (f"midi=OFF;banque=;profil=;badge=;maudio={etats['m-audio-trigger-finger-pro']};"
                f"arturia={etats['arturia-keylab-essential-49-mk4']}" + suffixe
                + boutons_panneau(deck, "", None)).encode("utf-8")
    badge = m.dernier_badge.get("badge", "") or "prêt"
    etats = _etats_appareils(m.deck)
    try:
        suffixe = suffixe_panneau(*slots_panneau(m.deck, m.profil, moteur=m))
    except Exception:
        suffixe = suffixe_panneau([], [])
    return (f"midi=ON;banque={m.deck.get('banque', 'A')};profil={m.profil};badge={badge};"
            f"maudio={etats['m-audio-trigger-finger-pro']};"
            f"arturia={etats['arturia-keylab-essential-49-mk4']}" + suffixe
                + boutons_panneau(m.deck, m.profil, moteur=m)).encode("utf-8")


# Cache des noms de ports MIDI pour /etat : l'énumération rtmidi peut se
# bloquer derrière un périphérique USB wedge — /etat doit TOUJOURS répondre
# (on sert la dernière liste connue).
_NOMS_PORTS = {"quand": 0.0, "entrees": [], "sorties": []}
_VERROU_NOMS_PORTS = threading.Lock()

# python-rtmidi peut se bloquer INDÉFINIMENT dans l'énumération comme dans
# open_port (pilote USB MIDI wedge) EN GARDANT LE GIL : ni un fil satellite
# ni un timeout Python ne peuvent l'interrompre, et l'appel en attente
# verrouille WinMM pour tout le système. Tous les appels à risque se font
# donc dans un sous-processus que l'on peut tuer.
_CODE_ASSISTANT = (
    "import sys, json, rtmidi\n"
    "mode, direction = sys.argv[1], sys.argv[2]\n"
    "if mode == 'liste':\n"
    "    e = rtmidi.MidiIn(); s = rtmidi.MidiOut()\n"
    "    print(json.dumps({'entrees': [e.get_port_name(i) for i in range(e.get_port_count())],\n"
    "                      'sorties': [s.get_port_name(i) for i in range(s.get_port_count())]}))\n"
    "else:\n"
    "    nom = sys.argv[3]\n"
    "    r = rtmidi.MidiIn() if direction == 'entree' else rtmidi.MidiOut()\n"
    "    for i in range(r.get_port_count()):\n"
    "        if r.get_port_name(i) == nom:\n"
    "            r.open_port(i)\n"
    "            print('ok')\n"
    "            break\n"
    "    else:\n"
    "        print('absent')\n"
)


def _assistant_midi(arguments: list, timeout: float) -> str | None:
    """Lance l'assistant rtmidi dans un sous-processus, tué au délai.
    Retourne sa sortie standard, ou None en cas de blocage/échec."""
    try:
        r = subprocess.run([sys.executable, "-c", _CODE_ASSISTANT, *arguments],
                           capture_output=True, timeout=timeout)
    except Exception:
        return None
    if r.returncode != 0:
        return None
    return r.stdout.decode("utf-8", "replace").strip()


def _noms_ports_midi(timeout=2.5):
    maintenant = time.time()
    if maintenant - _NOMS_PORTS["quand"] < 2.0:
        return _NOMS_PORTS["entrees"], _NOMS_PORTS["sorties"]
    if not _VERROU_NOMS_PORTS.acquire(blocking=False):
        return _NOMS_PORTS["entrees"], _NOMS_PORTS["sorties"]
    try:
        brut = _assistant_midi(["liste", "entree"], timeout) if mido is not None else None
        if brut:
            try:
                data = json.loads(brut)
                _NOMS_PORTS["quand"] = maintenant
                _NOMS_PORTS["entrees"] = sorted(data.get("entrees", []))
                _NOMS_PORTS["sorties"] = sorted(data.get("sorties", []))
            except Exception:
                pass
    finally:
        _VERROU_NOMS_PORTS.release()
    return _NOMS_PORTS["entrees"], _NOMS_PORTS["sorties"]


def corps_etat() -> bytes:
    m = moteur_global
    activite = {}
    if m:
        maintenant = time.time()
        for cle in list(m.activite):
            info = m.activite[cle]
            if maintenant - info["quand"] > 60.0:
                del m.activite[cle]
                continue
            identifiant, control_id = cle
            activite.setdefault(identifiant, {})[control_id] = {
                "valeur": round(info["valeur"], 3),
                "age": round(maintenant - info["quand"], 2),
            }
    sorties = []
    entrees = []
    etendues = {}
    if m:
        for (identifiant, control_id), et in getattr(m, "etendues", {}).items():
            etendues.setdefault(identifiant, {})[control_id] = {
                "min": et["min"], "max": et["max"]}
    if mido is not None:
        entrees, sorties = _noms_ports_midi()
    dm = (m.dernier_message if m else {}) or {}
    donnees = {
        "actif": m is not None,
        "mido": mido is not None,
        "banque": m.deck.get("banque", "A") if m else "",
        "profil": m.profil if m else "",
        "ports": sorted(m.ports) if m else [],
        "entrees": entrees,
        "ports_appareils": (m.deck.get("ports_appareils", {}) if m else {}) or {},
        "dernier_message": {"signature": dm.get("signature", ""),
                            "port": dm.get("port", ""),
                            "valeur": dm.get("valeur"),
                            "age": round(time.time() - dm["quand"], 2)
                            if dm.get("quand") else 999},
        # Tampon des derniers messages bruts : une capture de mapping reste
        # fiable même en rafale (les pads qui envoient de l'aftertouch ne
        # écrasent plus ce que la capture n'a pas encore lu).
        "messages_recents": [
            {"signature": info.get("signature", ""),
             "port": info.get("port", ""),
             "valeur": info.get("valeur"),
             "age": round(time.time() - info.get("quand", time.time()), 2)}
            for info in list(getattr(m, "messages_recents", ()) or ())[-120:]
        ],
        "dernier": m.dernier_badge if m else {},
        "journal": etat_journal(),
        "apprentissage": apprendre_actif(),
        "activite": activite,
        "etendues": etendues,
        "appareils": _etats_appareils(m.deck if m else None),
        "sorties": sorties,
        "sortie": (m.deck.get("port_sortie", "") if m else ""),
    }
    return json.dumps(donnees, ensure_ascii=False).encode("utf-8")


class ServiceHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def _envoyer(self, corps: bytes, ctype="application/json; charset=utf-8"):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(corps)))
        self.end_headers()
        self.wfile.write(corps)

    def do_GET(self):
        chemin = self.path.split("?")[0]
        if chemin == "/etat":
            self._envoyer(corps_etat())
        elif chemin == "/panneau":
            self._envoyer(corps_panneau(), "text/plain; charset=utf-8")
        elif chemin == "/actualiser":
            if moteur_global:
                moteur_global.synchro_ports()
                journaliser("Matériel MIDI rescanné (demande de la GUI)")
            self._envoyer(corps_etat())
        elif chemin == "/arreter":
            if moteur_global:
                moteur_global.arreter.set()
            self._envoyer(b'{"ok": true}')
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        chemin = self.path.split("?")[0]
        if chemin != "/appareil":
            self.send_response(404)
            self.end_headers()
            return
        try:
            taille = int(self.headers.get("Content-Length", 0))
            donnees = json.loads(self.rfile.read(taille).decode("utf-8")) if taille else {}
        except Exception:
            self.send_response(400)
            self.end_headers()
            return
        identifiant = str(donnees.get("appareil", ""))
        if identifiant not in _APPAREILS:
            self._envoyer(b'{"ok": false, "erreur": "appareil inconnu"}')
            return
        deck = charger_deck()
        entree = deck.setdefault("appareils", {}).setdefault(identifiant, {})
        if "actif" in donnees:
            entree["actif"] = bool(donnees["actif"])
        else:
            entree["actif"] = not entree.get("actif", True)
        enregistrer_deck(deck)
        if moteur_global:
            moteur_global.deck = charger_deck()
        etat = "activé" if entree["actif"] else "désactivé"
        journaliser(f"{_APPAREILS[identifiant]} : {etat} (panneau/volet)")
        self._envoyer(json.dumps({"ok": True, "actif": entree["actif"]}, ensure_ascii=False).encode("utf-8"))


def prioriser_processus():
    """Sous Windows, un processus dont les fenêtres sont en arrière-plan peut
    être écrasé par l'étranglement EcoQoS (économie d'énergie) : la boucle
    MIDI et les actions devenaient alors très lentes dès que l'utilisateur
    quittait la fenêtre. On monte la priorité et on désactive explicitement
    cet étranglement pour CE processus."""
    if sys.platform != "win32":
        return
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.SetPriorityClass(kernel32.GetCurrentProcess(), 0x00000080)  # HIGH_PRIORITY_CLASS

        class EtatEtranglement(ctypes.Structure):
            _fields_ = [("Version", ctypes.c_ulong),
                        ("ControlMask", ctypes.c_ulong),
                        ("StateMask", ctypes.c_ulong)]
        etat = EtatEtranglement()
        etat.Version = 1
        etat.ControlMask = 1  # PROCESS_POWER_THROTTLING_EXECUTION_SPEED
        etat.StateMask = 0    # 0 = étranglement désactivé
        kernel32.SetProcessInformation(
            kernel32.GetCurrentProcess(), 3, ctypes.byref(etat), ctypes.sizeof(etat))
    except Exception:
        pass


def main():
    global moteur_global
    prioriser_processus()
    journaliser("--- MIDI Nexus ---")
    moteur = MoteurMidi()
    moteur_global = moteur
    try:
        serveur = ThreadingHTTPServer(("127.0.0.1", PORT_HTTP), ServiceHandler)
    except OSError as exc:
        journaliser(f"port {PORT_HTTP} déjà utilisé (service déjà lancé ?) : {erreurs_court(exc)}", "erreur")
        return
    fil_http = threading.Thread(target=serveur.serve_forever, daemon=True)
    fil_http.start()
    try:
        moteur.boucle()
    finally:
        serveur.shutdown()
        for port in moteur.ports.values():
            try:
                port.close()
            except Exception:
                pass
        moteur_global = None
        journaliser("MIDI Nexus arrêté")


if __name__ == "__main__":
    main()
