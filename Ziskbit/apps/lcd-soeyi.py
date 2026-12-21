# -*- coding: utf-8 -*-
"""Afficheur segmenté du boîtier (module Soeyi/U600, USB HID 0x5131:0x2007).

Ziskbit remplace l'application MARS GAMING (LCD-CS.exe) pour piloter l'écran
du boîtier : un thread écrit une fois par seconde le rapport HID de 65 octets
que l'écran décode (températures, fréquence CPU, puissances). Les mesures
viennent de Core Temp (CPU), de nvidia-smi (GPU) et du WMI Windows natif
(usage CPU, RAM, réseau). Aucune dépendance : accès USB direct via ctypes
(SetupAPI + hid.dll + WriteFile).

Pour que l'écran reste à Ziskbit, l'autostart du logiciel du constructeur
(tâche planifiée « SoeyiAutomaticStartTask » qui lance LCD-CS.exe) doit rester
désactivé : deux contrôleurs écriraient leurs trames en concurrence.

Zones de l'écran (étiquettes en verre fixes) :
    - 2 chiffres du haut     : température CPU (°C)
    - 4 chiffres bas-gauche  : fréquence CPU (MHz)
    - 2 chiffres bas-droite  : température GPU (°C)

Protocole rétro-ingénieré (projet libre « u600-case-display », MIT) :
    [0]=0x00 (report ID), [1]=0x40 (constante), [2]=temp CPU (0-99),
    [3..4]=MHz CPU (u16 petit-boutiste), [6..7]=zone 4 chiffres (u16
    grand-boutiste, 0-9999), [9]=watts CPU, [10]=temp GPU (0-99),
    [11..12]=écho MHz, [17]=watts GPU, le reste à zéro.

Journal : %TEMP%\\ziskbit-lcd-soeyi.log
"""

import ctypes
from ctypes import wintypes
import json
import os
import subprocess
import threading
import time

try:
    from coretemp_lib import lire_infos_coretemp
except ImportError:
    lire_infos_coretemp = None

VID = 0x5131
PID = 0x2007
INTERVALLE_ECRITURE = 2.0
INTERVALLE_MESURES = 10.0
# Vitesse de rafraîchissement choissifiable dans l'interface : bornée pour
# que l'écran supporte le rythme sans clignoter (l'écriture n'a de toute
# façon lieu que si la trame change).
INTERVALLE_MIN = 0.5
INTERVALLE_MAX = 60.0
VITESSE_PRESETS = (
    ("Rapide (500 ms)", INTERVALLE_MIN),
    ("Rapide (1 s)", 1.0),
    ("Normal (3 s)", 3.0),
    ("Normal (5 s)", 5.0),
    ("Calme (10 s)", INTERVALLE_MESURES),
    ("Très calme (20 s)", 20.0),
)

FICHIER_LOG = os.path.join(
    os.environ.get("TEMP", os.path.expanduser("~")), "ziskbit-lcd-soeyi.log"
)
FICHIER_CONFIG = os.path.join(
    os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Ziskbit", "lcd-soeyi.json"
)

# Ce que chaque zone de l'écran peut afficher (choisi dans ecran-boitier_gui.py).
SOURCES_2_CHIFFRES = {
    "cpu_temp": "Température CPU (°C)",
    "gpu_temp": "Température GPU (°C)",
    "cpu_usage": "Utilisation CPU (%)",
    "gpu_usage": "Utilisation GPU (%)",
    "ram_usage": "Utilisation RAM (%)",
}
SOURCES_4_CHIFFRES = {
    "cpu_mhz": "Fréquence CPU (MHz)",
    "gpu_mhz": "Fréquence GPU (MHz)",
    "cpu_w": "Puissance CPU (W)",
    "gpu_w": "Puissance GPU (W)",
    "ram_mo": "RAM utilisée (Mo)",
    "fan_rpm": "Ventilateur (RPM)",
    "net_down": "Réseau descendant (Mb/s)",
    "net_up": "Réseau montant (Mb/s)",
    "heure": "Heure (HH:MM)",
}
CONFIG_DEFAUT = {"actif": True, "haut": "cpu_temp", "quatre": "cpu_mhz", "bas": "gpu_temp",
                 "intervalle_mesures": INTERVALLE_MESURES, "demo_quatre": False,
                 "minuteur_duree": 0, "minuteur_debut": 0}

_stop = threading.Event()
_fil = None
_verrou_relance = threading.Lock()
_verrou_etat = threading.Lock()
_etat = {"connecte": False, "ecriture_ok": True, "derniere": "", "mesures": {},
         "config": dict(CONFIG_DEFAUT), "demo_valeur": 0,
         "minuteur": {"actif": False, "reste": 0, "duree": 0}}


def ecrire_log(message: str) -> None:
    try:
        with open(FICHIER_LOG, "a", encoding="utf-8") as fichier:
            fichier.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n")
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Accès USB HID (ctypes, bibliothèque standard seule)
# ---------------------------------------------------------------------------

class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_ulong),
        ("Data2", ctypes.c_ushort),
        ("Data3", ctypes.c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _InterfaceData(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("InterfaceClassGuid", _GUID),
        ("Flags", wintypes.DWORD),
        ("Reserved", ctypes.c_void_p),
    ]


class _Attributs(ctypes.Structure):
    _fields_ = [
        ("Size", wintypes.ULONG),
        ("VendorID", wintypes.USHORT),
        ("ProductID", wintypes.USHORT),
        ("VersionNumber", wintypes.USHORT),
    ]


_INVALIDE = ctypes.c_void_p(-1).value
_DIGCF_PRESENT = 0x2
_DIGCF_DEVICEINTERFACE = 0x10
_GENERIC_READ = 0x80000000
_GENERIC_WRITE = 0x40000000
_PARTAGE_LECTURE_ECRITURE = 0x3
_OUVRIR_EXISTANT = 3


def _charger_dll_hid():
    # Attention : ctypes.windll.hid peut charger un autre hid.dll (paquet pip
    # « hid » présent dans le PATH) ; on vise explicitement System32.
    dossier = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "System32")
    return ctypes.WinDLL(os.path.join(dossier, "hid.dll"))


def _chemins_hid() -> list[str]:
    """Chemins des interfaces HID présentes (SetupAPI, comme le projet Rust)."""
    hid = _charger_dll_hid()
    setupapi = ctypes.WinDLL("setupapi")
    kernel32 = ctypes.WinDLL("kernel32")

    hid.HidD_GetHidGuid.argtypes = [ctypes.POINTER(_GUID)]
    setupapi.SetupDiGetClassDevsW.argtypes = [
        ctypes.POINTER(_GUID), wintypes.LPCWSTR, wintypes.HWND, wintypes.DWORD,
    ]
    setupapi.SetupDiGetClassDevsW.restype = wintypes.HANDLE
    setupapi.SetupDiEnumDeviceInterfaces.argtypes = [
        wintypes.HANDLE, ctypes.c_void_p, ctypes.POINTER(_GUID),
        wintypes.DWORD, ctypes.POINTER(_InterfaceData),
    ]
    setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(_InterfaceData), ctypes.c_void_p,
        wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
    ]
    setupapi.SetupDiDestroyDeviceInfoList.argtypes = [wintypes.HANDLE]
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    hid.HidD_GetAttributes.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(_Attributs),
    ]

    guid = _GUID()
    hid.HidD_GetHidGuid(ctypes.byref(guid))
    ensemble = setupapi.SetupDiGetClassDevsW(
        ctypes.byref(guid), None, None, _DIGCF_PRESENT | _DIGCF_DEVICEINTERFACE
    )
    if not ensemble or ctypes.c_void_p(ensemble).value == _INVALIDE:
        return []

    chemins = []
    donnees = _InterfaceData()
    donnees.cbSize = ctypes.sizeof(_InterfaceData)
    indice = 0
    while setupapi.SetupDiEnumDeviceInterfaces(
        ensemble, None, ctypes.byref(guid), indice, ctypes.byref(donnees)
    ):
        indice += 1
        taille = wintypes.DWORD(0)
        setupapi.SetupDiGetDeviceInterfaceDetailW(
            ensemble, ctypes.byref(donnees), None, 0, ctypes.byref(taille), None
        )
        if taille.value < 6:
            continue
        # Le tampon commence par le cbSize de la structure détail (8 en 64 bits)
        # suivi du chemin UTF-16 : le projet Rust procède exactement ainsi.
        tampon = (ctypes.c_ubyte * taille.value)()
        ctypes.memset(tampon, 0, taille.value)
        ctypes.memmove(
            tampon, ctypes.byref(ctypes.c_uint32(8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6)), 4
        )
        if not setupapi.SetupDiGetDeviceInterfaceDetailW(
            ensemble, ctypes.byref(donnees), tampon, taille.value, None, None
        ):
            continue
        adresse = ctypes.addressof(tampon) + 4
        try:
            chemins.append(ctypes.wstring_at(adresse))
        except (ValueError, OSError):
            continue
    setupapi.SetupDiDestroyDeviceInfoList(ensemble)
    return chemins


def ouvrir_peripherique():
    """Ouvre l'écran (VID/PID du module Soeyi) en écriture, ou None."""
    kernel32 = ctypes.WinDLL("kernel32")
    hid = _charger_dll_hid()
    kernel32.WriteFile.argtypes = [
        wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
    ]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    for chemin in _chemins_hid():
        handle = kernel32.CreateFileW(
            chemin, _GENERIC_READ | _GENERIC_WRITE,
            _PARTAGE_LECTURE_ECRITURE, None, _OUVRIR_EXISTANT, 0, None,
        )
        if not handle or ctypes.c_void_p(handle).value == _INVALIDE:
            handle = kernel32.CreateFileW(
                chemin, _GENERIC_WRITE,
                _PARTAGE_LECTURE_ECRITURE, None, _OUVRIR_EXISTANT, 0, None,
            )
        if not handle or ctypes.c_void_p(handle).value == _INVALIDE:
            continue
        attributs = _Attributs()
        attributs.Size = ctypes.sizeof(_Attributs)
        if hid.HidD_GetAttributes(handle, ctypes.byref(attributs)):
            if attributs.VendorID == VID and attributs.ProductID == PID:
                return handle
        kernel32.CloseHandle(handle)
    return None


def fermer_peripherique(handle) -> None:
    if handle:
        ctypes.WinDLL("kernel32").CloseHandle(handle)


def ecrire_trame(handle, trame: bytes) -> bool:
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.WriteFile.argtypes = [
        wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
    ]
    ecrits = wintypes.DWORD(0)
    tampon = (ctypes.c_char * len(trame)).from_buffer_copy(trame)
    ok = kernel32.WriteFile(handle, tampon, len(trame), ctypes.byref(ecrits), None)
    return bool(ok) and ecrits.value == len(trame)


# ---------------------------------------------------------------------------
# Mesures (Core Temp + nvidia-smi + WMI Windows natif)
# ---------------------------------------------------------------------------

def _clampler(valeur: int, maximum: int) -> int:
    if valeur < 0:
        return 0
    return min(valeur, maximum)


def _lire_systeme() -> dict:
    """Mesures système de base, sans LibreHardwareMonitor.

    CPU : Core Temp (température max des cœurs, fréquence, puissance).
    GPU : nvidia-smi, appelé dans lire_mesures. Usage CPU, RAM et réseau :
    WMI Windows natif. Renvoie le dictionnaire de mesures de base.
    """
    mesures = {
        "cpu_temp": -1, "cpu_mhz": 0, "cpu_w": 0, "cpu_usage": -1,
        "gpu_temp": -1, "gpu_mhz": 0, "gpu_w": 0, "gpu_usage": -1,
        "ram_usage": -1, "ram_mo": 0, "fan_rpm": 0,
        "net_down": 0.0, "net_up": 0.0,
    }
    # Core Temp : température, fréquence et puissance CPU.
    if lire_infos_coretemp:
        try:
            infos = lire_infos_coretemp()
        except Exception:
            infos = None
        if infos:
            if infos.get("temperature", -1) > 0:
                mesures["cpu_temp"] = infos["temperature"]
            if infos.get("mhz", 0) > 0:
                mesures["cpu_mhz"] = infos["mhz"]
            if infos.get("puissance", 0) > 0:
                mesures["cpu_w"] = infos["puissance"]
    # RAM via GlobalMemoryStatusEx (aussi ram_mo).
    total, utilise = _ram_totale_utilisee_mo()
    if total > 0:
        mesures["ram_mo"] = utilise
        mesures["ram_usage"] = int(round(utilise * 100 / total))
    # WMI Windows natif : usage CPU (_Total) et compteurs réseau.
    requete = (
        "$ErrorActionPreference='SilentlyContinue';"
        "Get-CimInstance -ClassName Win32_PerfFormattedData_PerfOS_Processor "
        "-Filter \"Name='_Total'\" | ForEach-Object { 'CPU|{0}' -f $_.PercentProcessorTime };"
        "Get-CimInstance -ClassName Win32_PerfFormattedData_Tcpip_NetworkInterface | "
        "ForEach-Object { 'NET|{0}|{1}' -f $_.BytesReceivedPersec,$_.BytesSentPersec }"
    )
    try:
        sortie = subprocess.run(
            ["powershell", "-NoProfile", "-Command", requete],
            capture_output=True, text=True, timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
    except Exception:
        sortie = ""
    for ligne in sortie.splitlines():
        morceaux = ligne.split("|")
        if morceaux[0] == "CPU" and len(morceaux) == 2:
            try:
                # PowerShell en locale FR écrit les décimales avec une virgule.
                valeur = float(morceaux[1].replace(",", "."))
                if -1e30 < valeur < 1e30 and valeur >= 0:
                    mesures["cpu_usage"] = int(round(valeur))
            except ValueError:
                pass
        elif morceaux[0] == "NET" and len(morceaux) == 3:
            # NET|octets/s reçus|octets/s envoyés → Mb/s.
            try:
                receptions, envois = float(morceaux[1]), float(morceaux[2])
                mesures["net_down"] = round(receptions * 8 / 1_000_000, 1)
                mesures["net_up"] = round(envois * 8 / 1_000_000, 1)
            except ValueError:
                pass
    return mesures


class _MemoireStatut(ctypes.Structure):
    _fields_ = [
        ("dwLength", wintypes.DWORD),
        ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def _ram_totale_utilisee_mo() -> tuple[int, int]:
    """(total Mo, utilisé Mo) via GlobalMemoryStatusEx (aucune dépendance)."""
    statut = _MemoireStatut()
    statut.dwLength = ctypes.sizeof(_MemoireStatut)
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(statut)):
        total = int(statut.ullTotalPhys / (1024 * 1024))
        utilise = int((statut.ullTotalPhys - statut.ullAvailPhys) / (1024 * 1024))
        return total, utilise
    return 0, 0


def _ram_utilisee_mo() -> int:
    """RAM utilisée en Mo via GlobalMemoryStatusEx (aucune dépendance)."""
    statut = _MemoireStatut()
    statut.dwLength = ctypes.sizeof(_MemoireStatut)
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(statut)):
        return int((statut.ullTotalPhys - statut.ullAvailPhys) / (1024 * 1024))
    return 0


def _lire_nvidia(mesures: dict) -> None:
    """GPU via nvidia-smi (plus fiable et plus frais que le WMI)."""
    try:
        sortie = subprocess.run(
            ["nvidia-smi",
             "--query-gpu=temperature.gpu,utilization.gpu,power.draw,clocks.current.graphics",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=6,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
        parties = sortie.strip().splitlines()[0].split(",")
        if len(parties) == 4:
            temp, utilisation, puissance, frequence = (p.strip() for p in parties)
            temp = int(float(temp))
            if temp > 0:
                mesures["gpu_temp"] = temp
            if utilisation and utilisation not in ("N/A", "[N/A]", "[Not Supported]"):
                mesures["gpu_usage"] = int(float(utilisation))
            if puissance and puissance not in ("N/A", "[N/A]", "[Not Supported]"):
                mesures["gpu_w"] = int(round(float(puissance)))
            if frequence and frequence not in ("N/A", "[N/A]", "[Not Supported]"):
                mesures["gpu_mhz"] = int(float(frequence))
    except Exception:
        pass


def lire_mesures() -> dict:
    """Un relevé complet : Core Temp (CPU), nvidia-smi (GPU), WMI Windows
    natif (usage CPU, RAM, réseau)."""
    mesures = _lire_systeme()
    _lire_nvidia(mesures)
    return mesures


# ---------------------------------------------------------------------------
# Trame + thread
# ---------------------------------------------------------------------------

def charger_config() -> dict:
    """Configuration (zones affichées), avec valeurs par défaut robustes."""
    config = dict(CONFIG_DEFAUT)
    try:
        with open(FICHIER_CONFIG, "r", encoding="utf-8") as fichier:
            donnees = json.load(fichier)
        if isinstance(donnees, dict):
            config.update(donnees)
    except (OSError, ValueError):
        pass
    if config.get("haut") not in SOURCES_2_CHIFFRES:
        config["haut"] = "cpu_temp"
    if config.get("quatre") not in SOURCES_4_CHIFFRES:
        config["quatre"] = "cpu_mhz"
    if config.get("bas") not in SOURCES_2_CHIFFRES:
        config["bas"] = "gpu_temp"
    config["actif"] = bool(config.get("actif", True))
    try:
        intervalle = float(config.get("intervalle_mesures", INTERVALLE_MESURES))
    except (TypeError, ValueError):
        intervalle = INTERVALLE_MESURES
    config["intervalle_mesures"] = min(INTERVALLE_MAX, max(INTERVALLE_MIN, intervalle))
    return config


def valeur_zone(mesures: dict, source: str) -> int:
    """Valeur entière d'une source pour une zone ; -1 si pas de mesure."""
    valeur = mesures.get(source, -1)
    try:
        return int(round(float(valeur)))
    except (TypeError, ValueError):
        return -1


def construire_trame(mesures: dict, config: dict | None = None) -> bytes:
    config = config or CONFIG_DEFAUT
    trame = bytearray(65)
    trame[0] = 0x00  # report ID
    trame[1] = 0x40  # constante du protocole
    haut = valeur_zone(mesures, config["haut"]) if config.get("actif", True) else 0
    quatre = valeur_zone(mesures, config["quatre"]) if config.get("actif", True) else 0
    bas = valeur_zone(mesures, config["bas"]) if config.get("actif", True) else 0
    trame[2] = _clampler(haut, 99)                          # 2 chiffres du haut
    mhz = _clampler(mesures["cpu_mhz"], 9999)
    trame[3] = mhz & 0xFF                                   # u16 petit-boutiste
    trame[4] = (mhz >> 8) & 0xFF
    quatre = _clampler(quatre, 9999)
    trame[6] = (quatre >> 8) & 0xFF                         # u16 grand-boutiste
    trame[7] = quatre & 0xFF
    trame[9] = _clampler(mesures["cpu_w"], 255) if config.get("actif", True) else 0
    trame[10] = _clampler(bas, 99)                          # 2 chiffres bas-droite
    trame[11], trame[12] = trame[3], trame[4]               # écho MHz
    trame[17] = _clampler(mesures["gpu_w"], 255) if config.get("actif", True) else 0
    return bytes(trame)


def construire_trame_test() -> bytes:
    """Trame « 88 / 8888 / 88 » : toutes les zones affichent un 8."""
    mesures = {"cpu_temp": 88, "cpu_mhz": 8888, "gpu_temp": 88, "cpu_w": 0, "gpu_w": 0}
    return construire_trame(mesures, dict(CONFIG_DEFAUT))


def _maj_etat(**champs) -> None:
    with _verrou_etat:
        _etat.update(champs)


def etat() -> dict:
    """État en direct (pour l'interface et l'endpoint /lcd du service)."""
    with _verrou_etat:
        return {
            "connecte": _etat["connecte"],
            "ecriture_ok": _etat["ecriture_ok"],
            "derniere": _etat["derniere"],
            "mesures": dict(_etat["mesures"]),
            "config": dict(_etat["config"]),
            "demo_valeur": _etat["demo_valeur"],
            "minuteur": dict(_etat.get("minuteur") or {}),
        }


# Mesures en arrière-plan pendant un minuteur : lire_mesures() bloque
# ~0,8 s (nvidia-smi + WMI), incompatible avec une animation continue.
_verrou_mesures_fond = threading.Lock()
_mesures_fond = None
_arret_mesures_fond = threading.Event()


def _boucle_mesures_fond() -> None:
    global _mesures_fond
    while not _arret_mesures_fond.is_set() and not _stop.is_set():
        try:
            mesures_nouvelles = lire_mesures()
            with _verrou_mesures_fond:
                _mesures_fond = mesures_nouvelles
        except Exception as exc:
            ecrire_log(f"Mesures minuteur en échec : {exc}")
        _arret_mesures_fond.wait(2.0)


def _boucle() -> None:
    handle = None
    mesures = None
    config = dict(CONFIG_DEFAUT)
    prochaine_mesure = 0.0
    echecs = 0
    derniere_trame = None
    demo_valeur = 1
    demo_sens = 1
    cle_minuteur_active = None
    minuteur_fini = False
    minuteur_fin_debut = None
    minuteur_duree = 0.0
    minuteur_debut = 0.0
    minuteur_zero = 0.0
    thread_mesures = None
    while not _stop.is_set():
        try:
            maintenant = time.time()
            # La config est relue à chaque tour : les changements de
            # l'interface s'appliquent en une seconde, sans redémarrage.
            config = charger_config()
            minuteur_duree = float(config.get("minuteur_duree", 0) or 0)
            minuteur_debut = float(config.get("minuteur_debut", 0) or 0)
            cle_minuteur = (minuteur_duree, minuteur_debut)
            if cle_minuteur != cle_minuteur_active:
                # Nouveau minuteur (ou arrêt) : on repart de zéro.
                cle_minuteur_active = cle_minuteur
                minuteur_fini = False
                minuteur_fin_debut = None
                if thread_mesures is not None:
                    _arret_mesures_fond.set()
                    thread_mesures = None
                # Calage de l'affichage sur minuteur_zero : si le minuteur
                # vient d'être lancé (moins d'une minute), la première trame
                # affichée doit montrer 9999, pas un compte déjà entamé par
                # le délai entre le clic et la première écriture (ou un
                # redémarrage rapide du service). Au-delà, on suppose un
                # minuteur en cours et on garde sa valeur réelle.
                if minuteur_duree and 0 <= maintenant - minuteur_debut < 60:
                    minuteur_zero = maintenant
                else:
                    minuteur_zero = minuteur_debut
                if not minuteur_duree:
                    _maj_etat(minuteur={"actif": False, "reste": 0, "duree": 0})
            if config.get("test_jusqua", 0) > maintenant:
                trame = construire_trame_test()
            else:
                if minuteur_duree and not minuteur_fini:
                    # Minuteur : les mesures tournent dans un thread de fond
                    # (lire_mesures() bloque ~0,8 s, incompatible avec une
                    # animation continue) ; les autres zones restent à jour.
                    if thread_mesures is None:
                        _arret_mesures_fond.clear()
                        thread_mesures = threading.Thread(
                            target=_boucle_mesures_fond, daemon=True)
                        thread_mesures.start()
                    with _verrou_mesures_fond:
                        fond = _mesures_fond
                    if fond is not None:
                        mesures = fond
                    elif mesures is None:
                        mesures = {"cpu_mhz": 0, "cpu_w": 0, "gpu_w": 0}
                    duree = minuteur_duree
                    t = maintenant - minuteur_zero
                    _maj_etat(minuteur={"actif": True, "reste": max(0.0, duree - t),
                                        "duree": duree})
                    valeur = None
                    if t < duree:
                        # Compte à rebours 9999 → 0 sur toute la durée,
                        # calculé sur l'horloge pour tenir la durée quelle
                        # que soit la cadence d'écriture.
                        valeur = int(round(9999 * max(0.0, 1 - t / duree)))
                    else:
                        # Fin : 5 clignotements (0,4 s éteint / 0,4 s allumé)
                        # + pastille « Minuteur terminé » comme les signaux MIDI.
                        if minuteur_fin_debut is None:
                            minuteur_fin_debut = maintenant
                            ecrire_log("Minuteur terminé : 5 clignotements + pastille.")
                            try:
                                import surcouche
                                surcouche.SURCOUCHE.afficher(
                                    "⏰", None, "Minuteur terminé",
                                    cle_action="minuteur/fin")
                            except Exception:
                                pass
                            if thread_mesures is not None:
                                _arret_mesures_fond.set()
                                thread_mesures = None
                        tfin = maintenant - minuteur_fin_debut
                        if tfin >= 4.0:
                            minuteur_fini = True
                            _maj_etat(minuteur={"actif": False, "reste": 0,
                                                "duree": duree})
                        else:
                            valeur = 9999 if (tfin % 0.8) >= 0.4 else 0
                    if valeur is None:
                        # Minuteur terminé : affichage normal.
                        if mesures is None or maintenant >= prochaine_mesure:
                            mesures = lire_mesures()
                            prochaine_mesure = maintenant + config["intervalle_mesures"]
                        mesures_trame = mesures
                        config_trame = config
                    else:
                        mesures_trame = dict(mesures)
                        mesures_trame["_demo_quatre"] = valeur
                        mesures_trame["heure"] = int(time.strftime("%H%M"))
                        config_trame = dict(config)
                        config_trame["quatre"] = "_demo_quatre"
                        _maj_etat(demo_valeur=valeur)
                elif config.get("demo_quatre"):
                    # Défilement continu au plus vite que l'écran suit.
                    if mesures is None:
                        mesures = lire_mesures()
                    demo_valeur += demo_sens
                    if demo_valeur >= 9999:
                        demo_sens = -1
                    elif demo_valeur <= 1:
                        demo_sens = 1
                    mesures_trame = dict(mesures)
                    mesures_trame["_demo_quatre"] = demo_valeur
                    mesures_trame["heure"] = int(time.strftime("%H%M"))
                    config_trame = dict(config)
                    config_trame["quatre"] = "_demo_quatre"
                    _maj_etat(demo_valeur=demo_valeur)
                else:
                    if mesures is None or maintenant >= prochaine_mesure:
                        mesures = lire_mesures()
                        prochaine_mesure = maintenant + config["intervalle_mesures"]
                    mesures["heure"] = int(time.strftime("%H%M"))  # ex. 17:15 → 1715
                    mesures_trame = mesures
                    config_trame = config
                trame = construire_trame(mesures_trame, config_trame)
            _maj_etat(config={k: config[k] for k in
                              ("actif", "haut", "quatre", "bas", "intervalle_mesures",
                               "demo_quatre")})
            if mesures:
                _maj_etat(mesures=mesures)
            if handle is None:
                handle = ouvrir_peripherique()
                _maj_etat(connecte=bool(handle))
                if handle:
                    derniere_trame = None  # forcer une écriture sur le nouveau périphérique
                    ecrire_log("Écran du boîtier connecté (VID 0x5131, PID 0x2007).")
            if handle is not None:
                # N'écrire que si le contenu a changé : réécrire une trame
                # identique fait clignoter le LCD sans raison.
                if trame != derniere_trame:
                    if ecrire_trame(handle, trame):
                        derniere_trame = trame
                        echecs = 0
                        _maj_etat(ecriture_ok=True, derniere=time.strftime("%H:%M:%S"))
                    else:
                        echecs += 1
                        _maj_etat(ecriture_ok=False)
                        if echecs >= 3:
                            fermer_peripherique(handle)
                            handle = None
                            derniere_trame = None
                            ecrire_log("Écritures en échec : reconnexion prévue.")
            elif (mesures and mesures.get("cpu_temp", -1) < 0
                  and mesures.get("gpu_temp", -1) < 0):
                ecrire_log("Aucune mesure disponible (ni Core Temp ni nvidia-smi).")
        except Exception as exc:
            ecrire_log(f"Erreur boucle écran : {exc}")
        if minuteur_duree and not minuteur_fini:
            # Minuteur : ~50 trames/s suffisent (la valeur suit l'horloge).
            _stop.wait(0.02)
        elif config.get("demo_quatre"):
            # Défilement continu : au plus vite que le WriteFile synchrone
            # le permet (~60 trames/s sur ce périphérique).
            _stop.wait(0.001)
        else:
            # L'attente s'adapte à la vitesse choissie : sans cela, la boucle
            # d'attente de 2 s plafonnerait la fréquence de mesure à 2 s.
            _stop.wait(max(0.1, min(INTERVALLE_ECRITURE, config["intervalle_mesures"] / 2)))
    fermer_peripherique(handle)


def demarrer() -> bool:
    """Démarre le thread d'affichage ; False si l'écran n'est pas détecté."""
    global _fil
    handle = ouvrir_peripherique()
    if not handle:
        ecrire_log("Écran du boîtier non détecté (VID 0x5131, PID 0x2007).")
        return False
    fermer_peripherique(handle)
    _maj_etat(config=charger_config())
    _stop.clear()
    _fil = threading.Thread(target=_boucle, name="ziskbit-lcd-soeyi", daemon=True)
    _fil.start()
    return True


def arreter() -> None:
    """Arrête le thread d'affichage et attend sa fin (évite deux écrivains
    en concurrence après un redémarrage du service)."""
    _stop.set()
    fil = _fil
    if fil is not None and fil.is_alive():
        fil.join(timeout=5)


if __name__ == "__main__":
    # Test autonome : python lcd-soeyi.py  (Ctrl+C pour arrêter)
    if demarrer():
        print("Écran du boîtier démarré. Ctrl+C pour arrêter.")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            arreter()
    else:
        print("Écran du boîtier non détecté.")
