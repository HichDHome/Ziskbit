# -*- coding: utf-8 -*-
"""ziskbit-launcher.py — Lanceur de Disquettes (Ziskbit Launcher).

Python 3.12, bibliothèque standard uniquement.

Points clés :
  - icône de tray en ctypes pur (Shell_NotifyIconW + fenêtre cachée +
    boucle GetMessage + menu natif CreatePopupMenu/TrackPopupMenu) :
    aucun framework GUI résident, l'objectif est < 40 Mo de RAM ;
  - tkinter chargé seulement au premier usage (dialogue de nommage d'une
    nouvelle disquette, fenêtre de contrôle caméra IP), chaque fenêtre
    dans son propre thread avec son propre Tk() puis détruite ;
  - le mutex anti-doublon "Local\\ZiskbitLauncher" est le même que celui
    du lanceur PowerShell : les deux versions ne cohabitent jamais ;
  - le journal est %TEMP%\\ziskbit-launcher.log, même format que le PS.

Le journal est écrit dans : %TEMP%\\ziskbit-launcher.log
"""

import base64
import codecs
import ctypes
import ctypes.wintypes as wintypes
import json
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET

from ctypes import (POINTER, Structure, byref, c_ubyte, c_ulong, c_ulonglong,
                    cast, create_string_buffer, create_unicode_buffer,
                    sizeof, string_at)

# ============================================================
#  CHEMINS — tout est résolu par rapport au script :
#  racine = parent de lanceur/
# ============================================================

CHEMIN = os.path.abspath(__file__)
DOSSIER = os.path.dirname(os.path.dirname(CHEMIN))
APPS = os.path.join(DOSSIER, 'apps')

# Géométrie des volets (position + taille), helper partagé avec apps/.
try:
    import importlib.util as _ilu_geo
    _spec_geo = _ilu_geo.spec_from_file_location(
        'geometrie_volets', os.path.join(APPS, 'geometrie_volets.py'))
    geometrie_volets = _ilu_geo.module_from_spec(_spec_geo)
    _spec_geo.loader.exec_module(geometrie_volets)
except Exception:
    geometrie_volets = None

# Mesure RAM globale publiée par le superviseur. Ce module n'importe psutil
# que pour un calcul direct ; la lecture JSON reste bibliothèque standard.
try:
    import importlib.util as _ilu_ram
    _spec_ram = _ilu_ram.spec_from_file_location(
        'ram_globale', os.path.join(APPS, 'ram_globale.py'))
    ram_globale = _ilu_ram.module_from_spec(_spec_ram)
    _spec_ram.loader.exec_module(ram_globale)
except Exception:
    ram_globale = None

FICHIER_JOURNAL = os.path.join(os.environ.get('TEMP', os.environ.get('TMP', '')),
                               'ziskbit-launcher.log')

# Mutex anti-doublon : même nom que le lanceur PowerShell
# (New-Object System.Threading.Mutex($false, "Local\ZiskbitLauncher")).
NOM_MUTEX = 'Local\\ZiskbitLauncher'

# Pointeur de procédure de fenêtre : ctypes.wintypes ne définit pas
# WNDPROC (ni LRESULT) — on les déclare, signature Win32 standard.
LRESULT = ctypes.c_longlong
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT,
                             wintypes.WPARAM, wintypes.LPARAM)

# Fenêtre de messages du tray
WM_APP_TRAY = 0x8000 + 1          # WM_APP+1 : messages de l'icône
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_CONTEXTMENU = 0x007B
WM_QUIT = 0x0012
WM_TIMER = 0x0113
WM_NULL = 0x0000
WM_DESTROY = 0x0002

# Minutiers (identiques au PS)
TIMER_SCAN = 1                    # $timer     : 1000 ms (scan + Check-Floppies)
TIMER_UI = 2                      # $uiTimer   : 500 ms  (RAM + infobulle)
TIMER_LOG = 3                     # $logTimer  : 60000 ms (heartbeat)
TIMER_ALERT = 4                   # $alertTimer: 300000 ms (alertes disques)
TIMER_ICONE = 5                   # animation de l'icône tray (350 ms)

CREATE_NO_WINDOW = 0x08000000

kernel32 = ctypes.windll.kernel32
user32 = ctypes.windll.user32
shell32 = ctypes.windll.shell32
psapi = ctypes.windll.psapi

# Prototypes des fonctions qui échangent des handles ou des WPARAM/LPARAM :
# sans argtypes, ctypes convertit en int 32 bits — OverflowError sur un
# handle 64 bits, ou pire, troncature silencieuse d'un handle invalide.
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE
kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL,
                                  wintypes.LPCWSTR]
kernel32.CreateMutexW.restype = wintypes.HANDLE
kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel32.WaitForSingleObject.restype = wintypes.DWORD
kernel32.ReleaseMutex.argtypes = [wintypes.HANDLE]
kernel32.ReleaseMutex.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL
kernel32.OpenMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.OpenMutexW.restype = wintypes.HANDLE
kernel32.OpenEventW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.OpenEventW.restype = wintypes.HANDLE
kernel32.SetEvent.argtypes = [wintypes.HANDLE]
kernel32.SetEvent.restype = wintypes.BOOL
kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD,
                                 wintypes.DWORD, wintypes.LPVOID,
                                 wintypes.DWORD, wintypes.DWORD,
                                 wintypes.HANDLE]
kernel32.CreateFileW.restype = wintypes.HANDLE
kernel32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                     wintypes.LPVOID, wintypes.DWORD,
                                     wintypes.LPVOID, wintypes.DWORD,
                                     wintypes.LPVOID, wintypes.LPVOID]
kernel32.DeviceIoControl.restype = wintypes.BOOL
gdi32 = ctypes.windll.gdi32  # CreateDIBSection et les objets GDI vivent ici
gdi32.CreateDIBSection.argtypes = [wintypes.HDC, wintypes.LPVOID,
                                      wintypes.UINT, wintypes.LPVOID,
                                      wintypes.HANDLE, wintypes.DWORD]
gdi32.CreateDIBSection.restype = wintypes.HBITMAP
kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
kernel32.LocalFree.restype = wintypes.HLOCAL
kernel32.GetLogicalDriveStringsW.argtypes = [wintypes.DWORD, wintypes.LPWSTR]
kernel32.GetLogicalDriveStringsW.restype = wintypes.DWORD
kernel32.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
kernel32.GetDriveTypeW.restype = wintypes.UINT
kernel32.GetVolumeInformationW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR,
                                           wintypes.DWORD, wintypes.LPVOID,
                                           wintypes.LPVOID, wintypes.LPVOID,
                                           wintypes.LPWSTR, wintypes.DWORD]
kernel32.GetVolumeInformationW.restype = wintypes.BOOL
kernel32.GetDiskFreeSpaceExW.argtypes = [wintypes.LPCWSTR, wintypes.LPVOID,
                                         wintypes.LPVOID, wintypes.LPVOID]
kernel32.GetDiskFreeSpaceExW.restype = wintypes.BOOL
shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, wintypes.LPVOID]
shell32.Shell_NotifyIconW.restype = wintypes.BOOL
shell32.ShellExecuteW.argtypes = [wintypes.HWND, wintypes.LPCWSTR,
                                  wintypes.LPCWSTR, wintypes.LPCWSTR,
                                  wintypes.LPCWSTR, ctypes.c_int]
shell32.ShellExecuteW.restype = wintypes.HINSTANCE
user32.RegisterClassW.argtypes = [wintypes.LPVOID]
user32.RegisterClassW.restype = wintypes.ATOM
user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR,
                                   wintypes.LPCWSTR, wintypes.DWORD,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, wintypes.HWND,
                                   wintypes.HMENU, wintypes.HINSTANCE,
                                   wintypes.LPVOID]
user32.CreateWindowExW.restype = wintypes.HWND
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT,
                                  wintypes.WPARAM, wintypes.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.DestroyWindow.restype = wintypes.BOOL
user32.GetMessageW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT,
                               wintypes.UINT]
user32.GetMessageW.restype = ctypes.c_int
user32.PeekMessageW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT,
                                wintypes.UINT, wintypes.UINT]
user32.PeekMessageW.restype = wintypes.BOOL
user32.TranslateMessage.argtypes = [ctypes.c_void_p]
user32.TranslateMessage.restype = wintypes.BOOL
user32.DispatchMessageW.argtypes = [ctypes.c_void_p]
user32.DispatchMessageW.restype = LRESULT
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT,
                                wintypes.WPARAM, wintypes.LPARAM]
user32.PostMessageW.restype = wintypes.BOOL
user32.PostQuitMessage.argtypes = [ctypes.c_int]
user32.SetTimer.argtypes = [wintypes.HWND, wintypes.WPARAM, wintypes.UINT,
                            wintypes.LPVOID]
user32.SetTimer.restype = wintypes.WPARAM
user32.KillTimer.argtypes = [wintypes.HWND, wintypes.WPARAM]
user32.KillTimer.restype = wintypes.BOOL
user32.CreatePopupMenu.argtypes = []
user32.CreatePopupMenu.restype = wintypes.HMENU
user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT,
                               wintypes.WPARAM, wintypes.LPCWSTR]
user32.AppendMenuW.restype = wintypes.BOOL
user32.EnableMenuItem.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.UINT]
user32.EnableMenuItem.restype = wintypes.BOOL
user32.TrackPopupMenu.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                  wintypes.LPVOID]
user32.TrackPopupMenu.restype = wintypes.BOOL
user32.GetCursorPos.argtypes = [wintypes.LPPOINT]
user32.GetCursorPos.restype = wintypes.BOOL
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.LoadIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
user32.LoadIconW.restype = wintypes.HICON
user32.CreateIconIndirect.argtypes = [wintypes.LPVOID]
user32.CreateIconIndirect.restype = wintypes.HICON
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteObject.restype = wintypes.BOOL
user32.GetDC.argtypes = [wintypes.HWND]
user32.GetDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.ReleaseDC.restype = ctypes.c_int
user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR,
                               wintypes.LPCWSTR, wintypes.UINT]
user32.MessageBoxW.restype = ctypes.c_int
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int
gdi32.CreateBitmap.argtypes = [ctypes.c_int, ctypes.c_int, wintypes.UINT,
                                wintypes.UINT, wintypes.LPVOID]
gdi32.CreateBitmap.restype = wintypes.HBITMAP
kernel32.GetCurrentProcess.restype = wintypes.HANDLE
psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, wintypes.LPVOID,
                                       wintypes.DWORD]
psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
shell32.SetCurrentProcessExplicitAppUserModelID.argtypes = [wintypes.LPCWSTR]
shell32.SetCurrentProcessExplicitAppUserModelID.restype = ctypes.c_long


class POINT(Structure):
    """POINT Win32 (GetCursorPos) — absent de la portée du portage initial :
    chaque ouverture du menu tray levait 'name POINT is not defined' et le
    menu ne s'affichait jamais."""
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


# ============================================================
#  JOURNAL — Write-Log du PS
# ============================================================

def journaliser(message):
    """Écrit une ligne horodatée dans %TEMP%\\ziskbit-launcher.log.

    Même format que Write-Log du PS : "dd/MM/yyyy HH:mm:ss  message".
    """
    try:
        ligne = time.strftime('%d/%m/%Y %H:%M:%S') + '  ' + str(message)
        # Add-Content (PowerShell 5) écrit en ANSI (cp1252 sur cette machine).
        with open(FICHIER_JOURNAL, 'a', encoding='cp1252', errors='replace') as f:
            f.write(ligne + '\n')
    except OSError:
        pass


# ============================================================
#  ÉTAT GLOBAL — équivalent des variables $script: du PS
# ============================================================

etat = {
    'quit': False,               # $script:quit
    'statut': 'En veille',       # $script:status
    'ram': '0 Mo',               # $script:ram_usage
    'ram_globale_t': None,       # dernière lecture JSON (cache 500 ms)
    'derniere_infobulle': '',    # $script:lastTip
    'en_traitement': False,      # garde anti-réentrance de Check-Floppies
    'camera_config': None,       # $script:cameraConfig
    'camera_racine': None,       # $script:cameraRoot
    'camera_demarree': False,    # $script:cameraStarted
    'redemarrage': False,        # paramètre -Restart
}

vues = {}                        # $seen : disquettes déjà traitées
rappels = {}                     # minutiers Python (Start-ZiskbitGui)
compteur_rappels = 100           # ids de minutiers dynamiques (>= 100)

hwnd_principal = None            # fenêtre cachée hôte du menu
menu_handle = None               # HMENU principal
h_mutex = None                   # handle du mutex anti-doublon

etat_scan = {'busy': False, 'drives': None}   # $script:scan (synchronisé)

camera_fenetre = None            # fenêtre de contrôle caméra IP (thread Tk)

alertes_disques = {}             # $script:alertesDisques

_cache_pythonw = None            # $script:pythonwCache


# ============================================================
#  PETITS UTILITAIRES WINDOWS
# ============================================================

MB_OK = 0x0000
MB_YESNO = 0x0004
MB_ICONE_ERREUR = 0x0010
MB_ICONE_QUESTION = 0x0020
MB_ICONE_INFORMATION = 0x0040
IDYES = 6


def boite_message(texte, titre='', boutons=MB_OK, icone=0):
    """MessageBox bloquante (équivalent [System.Windows.Forms.MessageBox]::Show)."""
    user32.MessageBoxW(None, str(texte), titre or 'Ziskbit', boutons | icone)


def shell_lancer(chemin, arguments=None, rep_travail=None):
    """Start-Process du PS (ShellExecuteW) : exe, document ou URI."""
    shell32.ShellExecuteW(None, None, str(chemin), arguments or None,
                          rep_travail or None, 1)  # SW_SHOWNORMAL


class MSG(Structure):
    _fields_ = [('hwnd', wintypes.HWND), ('message', wintypes.UINT),
                ('wParam', wintypes.WPARAM), ('lParam', wintypes.LPARAM),
                ('time', wintypes.DWORD), ('pt', wintypes.POINT)]


def pomper_messages():
    """Traite les messages en attente (équivalent Application.DoEvents)."""
    msg = MSG()
    while user32.PeekMessageW(byref(msg), None, 0, 0, 1):  # PM_REMOVE
        if msg.message == WM_QUIT:
            # WM_QUIT reçu pendant une attente : on le reposte pour la
            # boucle principale.
            user32.PostQuitMessage(msg.wParam)
            return
        user32.TranslateMessage(byref(msg))
        user32.DispatchMessageW(byref(msg))


def attendre_ms(duree_ms):
    """Wait-Ms du PS : statut « En attente », pompe les messages, dort 50 ms.

    Appelée depuis Check-Floppies (mode url) qui tourne sur le fil
    d'interface : on pompe comme le PS avec DoEvents pour garder l'icône
    réactive.
    """
    etat['statut'] = 'En attente'
    maj_infobulle()
    fin = time.monotonic() + duree_ms / 1000.0
    while time.monotonic() < fin and not etat['quit']:
        pomper_messages()
        time.sleep(0.05)


def ram_actuelle():
    """RAM du processus courant, format « N Mo » (uiTimer du PS)."""
    class CompteursMemoire(Structure):
        _fields_ = [('cb', wintypes.DWORD), ('PageFaultCount', wintypes.DWORD),
                    ('PeakWorkingSetSize', ctypes.c_size_t),
                    ('WorkingSetSize', ctypes.c_size_t),
                    ('QuotaPeakPagedPoolUsage', ctypes.c_size_t),
                    ('QuotaPagedPoolUsage', ctypes.c_size_t),
                    ('QuotaPeakNonPagedPoolUsage', ctypes.c_size_t),
                    ('QuotaNonPagedPoolUsage', ctypes.c_size_t),
                    ('PagefileUsage', ctypes.c_size_t),
                    ('PeakPagefileUsage', ctypes.c_size_t)]
    pmc = CompteursMemoire()
    pmc.cb = sizeof(pmc)
    if psapi.GetProcessMemoryInfo(kernel32.GetCurrentProcess(), byref(pmc), sizeof(pmc)):
        return '{0} Mo'.format(round(pmc.WorkingSetSize / (1024 * 1024))).replace(',', ' ')
    return '0 Mo'


class EntreeProcessus(Structure):
    _fields_ = [('dwSize', wintypes.DWORD), ('cntUsage', wintypes.DWORD),
                ('th32ProcessID', wintypes.DWORD),
                ('th32DefaultHeapID', ctypes.POINTER(c_ulong)),
                ('th32ModuleID', wintypes.DWORD), ('cntThreads', wintypes.DWORD),
                ('th32ParentProcessID', wintypes.DWORD),
                ('pcPriClassBase', ctypes.c_long), ('dwFlags', wintypes.DWORD),
                ('szExeFile', ctypes.c_wchar * 260)]


def processus_lances(noms):
    """Get-Process -Name du PS : vrai si un des processus tourne.

    Les noms sont comparés sans extension, sans casse.
    """
    cibles = {n.strip().lower() for n in noms if n and n.strip()}
    if not cibles:
        return False
    TH32CS_SNAPPROCESS = 0x2
    HANDLE_INVALIDE = ctypes.c_void_p(-1).value
    instantane = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if instantane in (None, HANDLE_INVALIDE):
        return False
    try:
        entree = EntreeProcessus()
        entree.dwSize = sizeof(entree)
        ok = kernel32.Process32FirstW(instantane, byref(entree))
        while ok:
            nom = entree.szExeFile
            if nom.lower().endswith('.exe'):
                nom = nom[:-4]
            if nom.lower() in cibles:
                return True
            ok = kernel32.Process32NextW(instantane, byref(entree))
    finally:
        kernel32.CloseHandle(instantane)
    return False


def port_local_occupe(port):
    """Test-PortLocal du PS : un serveur répond-il déjà sur ce port ?"""
    essai = socket.socket()
    essai.settimeout(0.4)
    try:
        essai.connect(('127.0.0.1', port))
        return True
    except OSError:
        return False
    finally:
        essai.close()


def requete_json(url, methode='GET', entetes=None, delai=5):
    """Invoke-RestMethod minimaliste : JSON ou exception."""
    demande = urllib.request.Request(url, method=methode, headers=entetes or {})
    with urllib.request.urlopen(demande, timeout=delai) as reponse:
        return json.loads(reponse.read().decode('utf-8'))


def decoder_comme_ps(brut):
    """Décode des octets comme Get-Content (PowerShell 5) : BOM UTF-8
    pris en compte, sinon ANSI de la machine (cp1252 ici)."""
    if brut.startswith(codecs.BOM_UTF8):
        return brut.decode('utf-8-sig', errors='replace')
    return brut.decode('cp1252', errors='replace')


# ============================================================
#  NOTIFICATIONS (volet Configuration)
# ============================================================

def notifications_actives(service):
    """Test-NotifService du PS : bulles activables par service depuis
    %LOCALAPPDATA%\\Ziskbit\\notifications.json. Clé absente = actif."""
    try:
        fichier = os.path.join(os.environ['LOCALAPPDATA'], 'Ziskbit', 'notifications.json')
        if not os.path.isfile(fichier):
            return True
        with open(fichier, 'rb') as f:
            cfg = json.loads(decoder_comme_ps(f.read()))
        valeur = cfg.get(service)
        if valeur is None:
            return True
        return bool(valeur)
    except Exception:
        return True


# ============================================================
#  EMPREINTE DU DOSSIER — Log-NouvelleMaj
# ============================================================

def empreinte_dossier(chemin):
    """Get-SignatureDossier du PS : « chemin|taille|ticks UTC » par fichier.

    Get-ChildItem (sans -Force) ignore les fichiers cachés : même filtre ici.
    """
    entrees = []
    for racine, sous_dossiers, fichiers in os.walk(chemin):
        for nom in fichiers:
            try:
                complet = os.path.join(racine, nom)
                info = os.stat(complet)
                if getattr(info, 'st_file_attributes', 0) & 0x2:  # caché
                    continue
                relatif = os.path.relpath(complet, chemin).replace('/', '\\')
                ticks = int(info.st_mtime + 62135596800) * 10 ** 7
                entrees.append('{0}|{1}|{2}'.format(relatif, info.st_size, ticks))
            except OSError:
                continue
    entrees.sort()
    return entrees


def journaliser_nouvelle_maj():
    """Log-NouvelleMaj du PS : compare l'empreinte à celle du démarrage
    précédent et journalise fichiers ajoutés, modifiés ou supprimés."""
    try:
        dossier_etat = os.path.join(os.environ['LOCALAPPDATA'], 'Ziskbit')
        fichier_etat = os.path.join(dossier_etat, 'derniere-empreinte.txt')
        actuelle = empreinte_dossier(DOSSIER)
        avant = []
        try:
            with open(fichier_etat, 'rb') as f:
                avant = decoder_comme_ps(f.read()).splitlines()
        except OSError:
            avant = []
        if avant:
            nouveau = [x for x in actuelle if x not in avant]
            disparu = [x for x in avant if x not in actuelle]
            if nouveau or disparu:
                journaliser('NOUVELLE MISE A JOUR detectee : {0} fichier(s) ajoute(s)/modifie(s), {1} supprime(s).'.format(len(nouveau), len(disparu)))
                for n in nouveau[:10]:
                    journaliser('  + ' + n.split('|')[0])
                for n in disparu[:10]:
                    journaliser('  - ' + n.split('|')[0])
                if len(nouveau) > 10 or len(disparu) > 10:
                    journaliser('  (liste tronquee aux 10 premiers)')
            else:
                journaliser('Aucune mise a jour depuis le demarrage precedent.')
        try:
            os.makedirs(dossier_etat, exist_ok=True)
            # Set-Content -Encoding UTF8 (PowerShell 5) : UTF-8 avec BOM.
            with open(fichier_etat, 'wb') as f:
                f.write('\n'.join(actuelle).encode('utf-8-sig'))
        except OSError:
            pass
    except Exception as erreur:
        journaliser('  -> empreinte : ' + str(erreur))


# ============================================================
#  INFOBULLE DU TRAY — Update-Tip
# ============================================================

def _ram_pour_infobulle():
    """RAM globale fraîche, ou RAM du lanceur si le JSON est indisponible."""
    maintenant = time.monotonic()
    precedent = etat.get('ram_globale_t')
    if precedent is not None and maintenant - precedent < 0.5:
        return etat['ram']
    etat['ram_globale_t'] = maintenant
    valeur = None
    if ram_globale is not None:
        try:
            valeur = ram_globale.lire_mesure()
        except Exception:
            valeur = None
    if valeur is not None:
        etat['ram'] = '{0} Mo'.format(round(valeur)).replace(',', ' ')
    else:
        etat['ram'] = ram_actuelle()
    return etat['ram']


def maj_infobulle():
    """Update-Tip du PS : « Statut: X | RAM: Y », tronqué à 63 caractères."""
    try:
        _ram_pour_infobulle()
        texte = 'Statut: {0} | RAM: {1}'.format(etat['statut'], etat['ram'])
        if len(texte) > 63:
            texte = texte[:63]
        if texte != etat['derniere_infobulle']:
            etat['derniere_infobulle'] = texte
            tray.definir_infobulle(texte)
    except Exception:
        pass


# ============================================================
#  RÉSOLUTION DES CHEMINS ET LANCEMENT D'EXÉCUTABLES
# ============================================================

def chemin_migration(p):
    """Get-CheminMigration du PS : compatibilité vieilles disquettes (avant
    la réorganisation des apps et le renommage C:\\Floppy -> C:\\Ziskbit) :
    un ancien chemin dont le fichier n'existe plus est remplacé par son
    emplacement actuel, s'il existe."""
    if not re.match(r'(?i)^[A-Za-z]:\\(?:Ziskbit|Floppy)\\', p):
        return None
    relatif = re.sub(r'(?i)^[A-Za-z]:\\(?:Ziskbit|Floppy)\\', '', p)
    fichier = os.path.basename(relatif.replace('/', '\\'))
    for candidat in (os.path.join('C:\\Ziskbit\\apps', fichier),
                     os.path.join('C:\\Ziskbit', relatif)):
        if os.path.exists(candidat):
            return candidat
    return None


def resoudre_chemin_ziskbit(p, racine):
    """Resolve-ZiskbitPath du PS."""
    p = str(p)
    absolu = os.path.isabs(p) or (len(p) > 1 and p[1] == ':') or p.startswith('\\\\')
    if absolu:
        if not os.path.exists(p):
            nouveau = chemin_migration(p)
            if nouveau:
                journaliser('  -> ancien chemin {0} remplace par {1}'.format(p, nouveau))
                return nouveau
        return p
    return os.path.join(racine, p)


MOTIF_CHEMIN_ANCIEN = re.compile(r'(?i)[A-Za-z]:\\(?:Ziskbit|Floppy)\\[^"\s]+')


def reparer_arguments(arguments):
    """Repair-Arguments du PS : remplace C:\\Ziskbit\\xxx ou C:\\Floppy\\xxx
    par l'emplacement actuel quand l'ancien fichier n'existe plus."""
    if not arguments:
        return arguments

    def remplacer(m):
        valeur = m.group(0)
        if os.path.exists(valeur):
            return valeur
        nouveau = chemin_migration(valeur)
        return nouveau if nouveau else valeur

    return MOTIF_CHEMIN_ANCIEN.sub(remplacer, str(arguments))


def quoter_argument_windows(valeur):
    """Quote-WindowsArgument du PS, porté tel quel (règles de citation
    de la ligne de commande Windows)."""
    morceaux = ['"']
    antislashes = 0
    for caractere in valeur:
        if caractere == '\\':
            antislashes += 1
            continue
        if caractere == '"':
            if antislashes > 0:
                morceaux.append('\\' * (2 * antislashes + 1))
            else:
                morceaux.append('\\')
            morceaux.append('"')
        else:
            if antislashes > 0:
                morceaux.append('\\' * antislashes)
            morceaux.append(caractere)
        antislashes = 0
    if antislashes > 0:
        morceaux.append('\\' * (2 * antislashes))
    morceaux.append('"')
    return ''.join(morceaux)


def lancer_exe(exe, arguments):
    """Start-Exe du PS : ShellExecute de l'exe avec ses arguments,
    répertoire de travail = dossier de l'exe."""
    arguments = reparer_arguments(arguments)
    shell_lancer(exe, arguments, os.path.dirname(exe))


# ============================================================
#  CAMÉRA VLC + IDENTIFIANTS (Export-Clixml / DPAPI)
# ============================================================

def dechiffrer_dpapi(donnees):
    """CryptUnprotectData (utilisateur courant), comme Import-Clixml."""
    class BLOB(Structure):
        _fields_ = [('cbData', wintypes.DWORD), ('pbData', POINTER(c_ubyte))]

    entree = BLOB(len(donnees), cast(create_string_buffer(donnees, len(donnees)),
                                     POINTER(c_ubyte)))
    sortie = BLOB()
    crypt32 = ctypes.windll.crypt32
    if not crypt32.CryptUnprotectData(byref(entree), None, None, None, None, 0,
                                      byref(sortie)):
        raise Exception('Décryptage DPAPI impossible (CryptUnprotectData).')
    try:
        return string_at(sortie.pbData, sortie.cbData)
    finally:
        kernel32.LocalFree(sortie.pbData)


def lire_identifiants_camera(chemin):
    """Lit le PSCredential exporté par Export-Clixml
    (%APPDATA%\\ZiskbitLauncher\\camera-credentials.xml) et renvoie
    (utilisateur, mot_de_passe). Format réel d'Export-Clixml, vérifié
    contre PowerShell : document sous namespace (on compare le nom local
    de balise), mot de passe chiffré DPAPI encodé en HEXADÉCIMAL (pas en
    base64), et le clair est l'UTF-16LE du mot de passe, sans en-tête."""
    arbre = ET.parse(chemin)
    racine = arbre.getroot()

    def propriete(nom, balise):
        for element in racine.iter():
            if element.tag.rsplit('}', 1)[-1] == balise \
                    and element.get('N') == nom:
                return element.text or ''
        return None

    utilisateur = propriete('UserName', 'S')
    blob = propriete('Password', 'SS')
    if utilisateur is None or blob is None:
        raise Exception('Le fichier ne contient pas un objet PSCredential.')
    clair = dechiffrer_dpapi(bytes.fromhex(''.join(blob.split())))
    mot_de_passe = clair.decode('utf-16-le')
    return utilisateur, mot_de_passe


def trouver_vlc():
    """Get-Command vlc.exe puis VideoLAN\\VLC du PS."""
    vlc = shutil.which('vlc.exe')
    if vlc:
        return vlc
    candidats = []
    if 'ProgramFiles' in os.environ:
        candidats.append(os.path.join(os.environ['ProgramFiles'], 'VideoLAN', 'VLC', 'vlc.exe'))
    if 'ProgramFiles(x86)' in os.environ:
        candidats.append(os.path.join(os.environ['ProgramFiles(x86)'], 'VideoLAN', 'VLC', 'vlc.exe'))
    for candidat in candidats:
        if os.path.exists(candidat):
            return candidat
    return None


def demarrer_camera_vlc(chemin_vlc, url_flux):
    """Start-CameraVlc du PS : VLC en une instance, avec --rtsp-user/--rtsp-pwd
    si les identifiants chiffrés sont présents."""
    arguments = ['--one-instance']
    chemin_identifiants = os.path.join(os.environ.get('APPDATA', ''),
                                       'ZiskbitLauncher', 'camera-credentials.xml')
    if os.path.exists(chemin_identifiants):
        try:
            utilisateur, mot_de_passe = lire_identifiants_camera(chemin_identifiants)
            arguments += ['--rtsp-user', utilisateur, '--rtsp-pwd', mot_de_passe]
        except Exception as erreur:
            raise Exception('Identifiants caméra illisibles. '
                            'Relance enregistrer-identifiants-camera.ps1. Détail : ' + str(erreur))
    arguments.append(url_flux)

    ligne = ' '.join(quoter_argument_windows(a) for a in arguments)
    # UseShellExecute = false : CreateProcess simple, répertoire = dossier VLC.
    subprocess.Popen('"{0}" {1}'.format(chemin_vlc, ligne), cwd=os.path.dirname(chemin_vlc))

    # Surveillance de la géométrie de la fenêtre VLC (position + taille
    # mémorisées comme les autres volets).
    try:
        script_geo = os.path.join(APPS, 'geometrie_volets.py')
        if os.path.exists(script_geo):
            pythonw = os.path.join(os.path.dirname(sys.executable), 'pythonw.exe')
            if not os.path.exists(pythonw):
                pythonw = sys.executable
            subprocess.Popen([pythonw, script_geo, '--surveiller-vlc'],
                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except Exception:
        pass

# ============================================================
#  FENÊTRE DE CONTRÔLE CAMÉRA IP (portage de Start-IPCameraWindow)
# ============================================================

_aumid_camera_fait = False


def definir_aumid_camera():
    """Set-ZiskbitCameraAppUserModelId du PS : identité de barre des tâches
    « Ziskbit.CameraIP », non bloquant en cas d'échec."""
    global _aumid_camera_fait
    if _aumid_camera_fait:
        return
    _aumid_camera_fait = True
    try:
        shell32.SetCurrentProcessExplicitAppUserModelID('Ziskbit.CameraIP')
    except Exception:
        pass


def fenetre_camera_vivante():
    """Équivalent de ($script:cameraWindow -and -not IsDisposed)."""
    return camera_fenetre is not None and not camera_fenetre['fermee'].is_set()


def activer_fenetre_camera():
    """Remet la fenêtre caméra au premier plan (WindowState=Normal+Activate)."""
    if fenetre_camera_vivante():
        camera_fenetre['commandes'].put('activer')


def demarrer_fenetre_camera(titre, largeur, hauteur, has_app):
    """Start-IPCameraWindow du PS, en tkinter dans son propre thread :
    fenêtre redimensionnable, bordure rouge d'identification, message
    central, double-clic n'importe où pour fermer."""
    global camera_fenetre
    commandes = queue.Queue()
    fermee = threading.Event()

    def boucle():
        try:
            definir_aumid_camera()
            import tkinter as tk
            fen = tk.Tk()
            titre_fen = titre if titre.startswith('Ziskbit') else 'Ziskbit · ' + titre
            fen.title(titre_fen)
            fen.configure(bg='#222228')
            fen.minsize(336, 230)
            # StartPosition = CenterScreen
            ecran_l = user32.GetSystemMetrics(0)
            ecran_h = user32.GetSystemMetrics(1)
            x = max(0, (ecran_l - largeur) // 2)
            y = max(0, (ecran_h - hauteur) // 2)
            fen.geometry('{0}x{1}+{2}+{3}'.format(largeur, hauteur, x, y))
            if geometrie_volets is not None:
                # Retrouve la position/taille mémorisées à la dernière
                # fermeture (le centrage ne s'applique qu'en première
                # ouverture).
                geometrie_volets.restaurer(fen, 'camera-controle')
            # Icône dédiée Ziskbit/apps/ziskbit-camera.ico, si présente.
            try:
                chemin_ico = os.path.join(APPS, 'ziskbit-camera.ico')
                if os.path.exists(chemin_ico):
                    fen.iconbitmap(chemin_ico)
            except Exception:
                pass

            if has_app:
                texte = ('Caméra IP active.\nLe flux vidéo est affiché par '
                         "l'application lancée à côté.\nDouble-cliquez ici pour "
                         'fermer cette fenêtre.')
            else:
                texte = ('Panneau de test caméra.\nAucun flux vidéo ni application '
                         'configurée.\nDouble-cliquez ici pour fermer cette fenêtre.')

            # Bordure rouge d'identification autour de la zone de vue.
            cadre = tk.Frame(fen, bg='#b4232d', padx=6, pady=6)
            cadre.pack(fill='both', expand=True)
            vue = tk.Frame(cadre, bg='#18191e')
            vue.pack(fill='both', expand=True)
            message = tk.Label(vue, text=texte, bg='#18191e', fg='#dcdcdc',
                               font=('Segoe UI', 12), justify='center')
            message.pack(fill='both', expand=True)

            def fermer(event=None):
                if geometrie_volets is not None:
                    geometrie_volets.sauvegarder(fen, 'camera-controle')
                fen.destroy()

            for widget in (fen, cadre, vue, message):
                widget.bind('<Double-Button-1>', fermer)
            fen.protocol('WM_DELETE_WINDOW', fermer)

            def interroger():
                try:
                    while True:
                        commande = commandes.get_nowait()
                        if commande == 'activer':
                            fen.deiconify()
                            fen.lift()
                            fen.focus_force()
                except queue.Empty:
                    pass
                if not fermee.is_set():
                    fen.after(100, interroger)

            fen.after(100, interroger)
            fen.mainloop()
        except Exception as erreur:
            journaliser('  -> ERREUR fenêtre caméra : ' + str(erreur))
        finally:
            fermee.set()

    fil = threading.Thread(target=boucle, daemon=True)
    camera_fenetre = {'fil': fil, 'commandes': commandes, 'fermee': fermee}
    fil.start()


# ============================================================
#  RUNTIME PYTHON DES VOLETS — Get-PythonW / Test-Tkinter
# ============================================================

def tester_tkinter(python_exe):
    """Test-Tkinter du PS : vrai si ce python sait importer tkinter."""
    journal_test = os.path.join(os.environ.get('TEMP', ''), 'ziskbit-tk-test.log')
    try:
        with open(journal_test, 'wb') as sortie_erreur:
            processus = subprocess.run(
                [python_exe, '-c', 'import tkinter'],
                stdout=subprocess.DEVNULL, stderr=sortie_erreur,
                timeout=8, creationflags=CREATE_NO_WINDOW)
        return processus.returncode == 0
    except Exception:
        return False


def obtenir_pythonw():
    """Get-PythonW du PS : runtime embarqué de l'installeur, Python
    installé, puis le PATH. Ne garde un candidat que s'il sait ouvrir une
    GUI (tkinter), sinon descend au suivant. Résultat mis en cache."""
    global _cache_pythonw
    if _cache_pythonw:
        return _cache_pythonw
    candidats = [
        os.path.join(DOSSIER, 'runtime', 'Python', 'pythonw.exe'),
        os.path.join(os.environ.get('LOCALAPPDATA', ''), 'Programs', 'Python',
                     'Python312', 'pythonw.exe'),
    ]
    depuis_path = shutil.which('pythonw.exe')
    if depuis_path:
        candidats.append(depuis_path)
    sans_tk = None
    for candidat in candidats:
        if not (candidat and os.path.exists(candidat)):
            continue
        if tester_tkinter(candidat):
            _cache_pythonw = candidat
            return candidat
        if not sans_tk:
            sans_tk = candidat
    _cache_pythonw = sans_tk
    return sans_tk


def planifier(delai_ms, fonction):
    """Minutier unique différé (équivalent du Timer WinForms de
    Start-ZiskbitGui) : la fonction tourne sur le fil d'interface."""
    global compteur_rappels
    compteur_rappels += 1
    identifiant = compteur_rappels
    rappels[identifiant] = fonction
    user32.SetTimer(hwnd_principal, identifiant, delai_ms, None)


def demarrer_volet(fichier, titre):
    """Start-ZiskbitGui du PS : lance une interface (pythonw). pythonw
    n'affiche pas les erreurs : si le processus sort dans les 2,5 s, on
    montre pourquoi au lieu de laisser un clic sans effet."""
    pythonw = obtenir_pythonw()
    if not pythonw:
        raise Exception('pythonw.exe est introuvable.')
    journaliser('Ouverture du volet {0} ({1})...'.format(titre, os.path.basename(fichier)))
    nom = os.path.splitext(os.path.basename(fichier))[0]
    journal_erreur = os.path.join(os.environ.get('TEMP', ''),
                                  'ziskbit-gui-{0}.log'.format(nom))
    with open(journal_erreur, 'wb') as sortie_erreur:
        processus = subprocess.Popen([pythonw, fichier], cwd=DOSSIER,
                                     stdout=subprocess.DEVNULL,
                                     stderr=sortie_erreur)

    def surveille():
        try:
            if processus.poll() is not None:
                try:
                    with open(journal_erreur, 'r', encoding='utf-8', errors='replace') as f:
                        detail = '\r\n'.join(ligne.rstrip('\r\n') for ligne in f.readlines()[:6])
                except OSError:
                    detail = ''
                journaliser("  -> ERREUR {0} : ferme des l'ouverture (code {1})".format(
                    titre, processus.returncode))
                if detail:
                    journaliser(detail)
                boite_message("{0} n'a pas pu s'ouvrir.\r\n\r\n{1}".format(titre, detail),
                              titre, MB_OK, MB_ICONE_ERREUR)
            else:
                journaliser('{0} ouvert'.format(titre))
        except Exception:
            pass

    planifier(2500, surveille)


# ============================================================
#  NFC — Read-NfcConfig / Start-NfcServeur / Open-PageNfc
# ============================================================

def lire_config_nfc():
    """Read-NfcConfig du PS : lit nfc.json du dossier apps ; renvoie un
    dict {port, token} ou None."""
    chemin_nfc = os.path.join(APPS, 'nfc.json')
    if not os.path.isfile(chemin_nfc):
        return None
    try:
        with open(chemin_nfc, 'rb') as f:
            cfg = json.loads(decoder_comme_ps(f.read()))
    except Exception:
        return None
    port = 48721
    if cfg.get('port'):
        port = int(cfg['port'])
    return {'port': port, 'token': str(cfg.get('token') or '')}


def demarrer_serveur_nfc():
    """Start-NfcServeur du PS : démarre le service NFC sans fenêtre (via
    le processus fusionné ziskbit-services.py), si ce n'est pas déjà fait."""
    if port_local_occupe(48721):
        return
    cfg = lire_config_nfc()
    port = cfg['port'] if cfg else 48721
    if port_local_occupe(port):
        return
    pythonw = obtenir_pythonw()
    if not pythonw:
        raise Exception('pythonw.exe est introuvable.')
    subprocess.Popen([pythonw, os.path.join(APPS, 'ziskbit-services.py'), 'nfc'],
                     cwd=APPS)


def ouvrir_page_nfc(chemin, titre):
    """Open-PageNfc du PS : ouvre une page du serveur NFC (token géré,
    serveur démarré si besoin)."""
    cfg_nfc = lire_config_nfc()
    if not cfg_nfc or not cfg_nfc['token']:
        raise Exception("nfc.json introuvable ou sans token : lance une fois "
                        "'Serveur NFC' pour le creer.")
    if not port_local_occupe(cfg_nfc['port']):
        demarrer_serveur_nfc()
        time.sleep(0.9)
    shell_lancer('http://127.0.0.1:{0}/{1}?t={2}'.format(
        cfg_nfc['port'], chemin.strip('/'), cfg_nfc['token']))
    journaliser('Page NFC ouverte : {0}'.format(titre))


# ============================================================
#  CONTRÔLE DU SERVICE C411 LOCAL
# ============================================================

C411_CONFIG_PATH = os.path.join(os.environ.get('LOCALAPPDATA', ''),
                                'Ziskbit', 'c411-service.json')
C411_SERVICE_PATH = os.path.join(APPS, 'c411-service.py')
C411_SERVICE_LOG = os.path.join(os.environ.get('TEMP', ''),
                                'ziskbit-c411-service.log')


def module_c411():
    """Charge le contrôleur commun sans dépendre du répertoire courant."""
    if APPS not in sys.path:
        sys.path.insert(0, APPS)
    try:
        import c411_control
        return c411_control
    except Exception as exc:
        raise Exception("Module de contrôle C411 introuvable. Mets à jour Ziskbit.") from exc


def lire_config_c411():
    """Get-C411Config du PS."""
    if not os.path.isfile(C411_CONFIG_PATH):
        raise Exception("C411 n'est pas configuré. Utilise Configurer C411.")
    try:
        with open(C411_CONFIG_PATH, 'rb') as f:
            cfg = json.loads(decoder_comme_ps(f.read()))
    except Exception:
        cfg = {}
    if not cfg.get('token') or not cfg.get('port'):
        raise Exception('Configuration du service C411 invalide.')
    if str(cfg.get('token') or '').startswith('dpapi:'):
        # Ne jamais envoyer le blob DPAPI à l'API locale.
        cfg['token'] = module_c411().lire_config()['token']
    return cfg


def statut_c411(cfg):
    """GET /status local, None si le service ne répond pas."""
    try:
        return module_c411().etat(cfg)
    except Exception:
        return None


def action_c411(cfg, action):
    """POST local avec le jeton déchiffré et sans proxy."""
    if str(cfg.get('token') or '').startswith('dpapi:'):
        cfg = dict(cfg)
        cfg['token'] = module_c411().lire_config()['token']
    return module_c411().action_locale(cfg, action)


def demarrer_service_c411():
    """Start-C411Service du PS."""
    cfg = lire_config_c411()
    existant = statut_c411(cfg)
    if existant:
        journaliser('C411 est déjà démarré (état : {0}).'.format(existant.get('state')))
        return
    if not os.path.isfile(C411_SERVICE_PATH):
        raise Exception('Module de service introuvable : ' + C411_SERVICE_PATH)
    racine = str(cfg.get('install_dir') or '')
    if not os.path.exists(os.path.join(racine, 'c411_autodl.py')):
        raise Exception('Installation c411-autodl introuvable : ' + racine)
    candidats = [os.path.join(racine, 'runtime', 'Python', 'python.exe'),
                 os.path.join(os.environ.get('LOCALAPPDATA', ''), 'Programs',
                              'Python', 'Python312', 'python.exe')]
    python = next((c for c in candidats if os.path.exists(c)), None)
    if not python:
        depuis_path = shutil.which('python.exe')
        if depuis_path:
            python = depuis_path
    if not python:
        raise Exception('Python 3.12 est introuvable. Vérifie son installation.')
    subprocess.Popen([python, C411_SERVICE_PATH], cwd=DOSSIER,
                     creationflags=CREATE_NO_WINDOW)
    pret = False
    for _ in range(15):
        time.sleep(0.5)
        if statut_c411(cfg):
            pret = True
            break
    if not pret:
        raise Exception('Le service C411 ne répond pas. Consulte le journal : '
                        + C411_SERVICE_LOG)
    journaliser('Service C411 démarré.')


def arreter_service_c411():
    """Stop-C411Service du PS."""
    cfg = lire_config_c411()
    statut = statut_c411(cfg)
    if not statut:
        journaliser('Service C411 déjà arrêté.')
        return
    action_c411(cfg, 'arret')
    for _ in range(20):
        time.sleep(0.5)
        if not statut_c411(cfg):
            journaliser('Service C411 arrêté.')
            return
    raise Exception('Le service C411 ne s’est pas arrêté dans le délai prévu.')


def erreur_c411(action, message):
    """Show-C411Error du PS : journal + boîte d'erreur."""
    journaliser('ERREUR C411 ({0}) : {1}'.format(action, message))
    boite_message(message, 'Ziskbit - C411', MB_OK, MB_ICONE_ERREUR)


# ============================================================
#  SCAN DES DISQUES AMOVIBLES, HORS FIL D'INTERFACE
#  (Start-ScanDrives du PS : thread d'arrière-plan + instantané lu
#  par Check-Floppies au tick suivant)
# ============================================================

def lecteur_est_usb(lettre):
    """Vrai si le lecteur est branché en USB (IOCTL_STORAGE_QUERY_PROPERTY,
    BusType = 7). Remplace la requête d'association WMI du PS qui repérait
    les clés USB déclarées comme disques fixes."""
    BUS_USB = 7
    IOCTL_STORAGE_QUERY_PROPERTY = 0x2D1400

    class ProprieteStockage(Structure):
        _fields_ = [('PropertyId', wintypes.DWORD), ('QueryType', wintypes.DWORD)]

    class DescripteurPeripherique(Structure):
        _fields_ = [('Version', wintypes.DWORD), ('Taille', wintypes.DWORD),
                    ('DeviceType', c_ubyte), ('DeviceTypeModifier', c_ubyte),
                    ('RemovableMedia', c_ubyte), ('CommandQueueing', c_ubyte),
                    ('VendorIdOffset', wintypes.DWORD),
                    ('ProductIdOffset', wintypes.DWORD),
                    ('ProductRevisionOffset', wintypes.DWORD),
                    ('SerialNumberOffset', wintypes.DWORD), ('BusType', c_ubyte)]

    peripherique = kernel32.CreateFileW('\\\\.\\' + lettre.rstrip('\\'),
                                        0, 1 | 2, None, 3, 0, None)  # OPEN_EXISTING
    if peripherique in (None, ctypes.c_void_p(-1).value):
        return False
    try:
        requete = ProprieteStockage(0, 0)  # StorageDeviceProperty, Standard
        tampon = create_string_buffer(1024)
        octets = wintypes.DWORD(0)
        if not kernel32.DeviceIoControl(peripherique, IOCTL_STORAGE_QUERY_PROPERTY,
                                        byref(requete), sizeof(requete),
                                        tampon, 1024, byref(octets), None):
            return False
        descripteur = cast(tampon, POINTER(DescripteurPeripherique)).contents
        return descripteur.BusType == BUS_USB
    finally:
        kernel32.CloseHandle(peripherique)


def enumerer_lecteurs_amovibles():
    """Équivalent du script WMI du PS : disques amovibles (DriveType=2)
    + clés USB déclarées comme disques fixes. Renvoie une liste de
    {device, serial, volume}."""
    lecteurs = []
    tampon = create_unicode_buffer(1024)
    longueur = kernel32.GetLogicalDriveStringsW(1023, tampon)
    if not longueur:
        return lecteurs
    for lettre in ctypes.wstring_at(tampon, longueur).split('\x00'):
        if not lettre:
            continue
        type_lecteur = kernel32.GetDriveTypeW(lettre)
        # 2 = DRIVE_REMOVABLE, 3 = DRIVE_FIXED
        if type_lecteur != 2 and not (type_lecteur == 3 and lecteur_est_usb(lettre)):
            continue
        total = c_ulonglong(0)
        if not kernel32.GetDiskFreeSpaceExW(lettre, None, byref(total), None):
            continue
        if total.value <= 0:  # pas de média (équiv. Where Size du PS)
            continue
        nom_volume = create_unicode_buffer(261)
        systeme_fichiers = create_unicode_buffer(261)
        numero_serie = wintypes.DWORD(0)
        serie = ''
        if kernel32.GetVolumeInformationW(lettre, nom_volume, 261,
                                          byref(numero_serie), None, None,
                                          systeme_fichiers, 261):
            serie = '{0:08X}'.format(numero_serie.value)
        lecteurs.append({'device': lettre.rstrip('\\'), 'serial': serie,
                         'volume': nom_volume.value})
    return lecteurs


def _balayer_disques():
    """Corps du runspace du PS : stocke l'instantané dans etat_scan."""
    try:
        etat_scan['drives'] = enumerer_lecteurs_amovibles()
    except Exception:
        etat_scan['drives'] = []
    etat_scan['busy'] = False


def lancer_scan_disques():
    """Start-ScanDrives du PS : si un scan est déjà en cours, on attend ;
    sinon un thread d'arrière-plan raffraîchit l'instantané."""
    if etat_scan['busy']:
        return
    etat_scan['busy'] = True
    threading.Thread(target=_balayer_disques, daemon=True).start()


# ============================================================
#  DISQUETTES — signatures, noms, enregistrement
# ============================================================

REGEX_LIGNE_CFG = re.compile(r'^\s*(\w+)\s*=\s*(.+?)\s*$')
REGEX_COMMENTAIRE = re.compile(r'\s+#.*$')


def lire_cfg_simple(chemin):
    """Lecture de launch.cfg comme le PS : clé=valeur, commentaires
    « # ... » en fin de ligne ignorés, clés en minuscules."""
    cfg = {}
    try:
        with open(chemin, 'rb') as f:
            brut = f.read()
    except OSError:
        return cfg
    for ligne in decoder_comme_ps(brut).splitlines():
        m = REGEX_LIGNE_CFG.match(ligne)
        if m:
            cfg[m.group(1).lower()] = REGEX_COMMENTAIRE.sub('', m.group(2)).strip()
    return cfg


def corriger_launch_cfg(chemin_cfg):
    """Auto-correction des vieilles disquettes (extrait de Check-Floppies) :
    chemins C:\\Floppy -> C:\\Ziskbit et .vbs -> lance-silencieux.exe,
    réécrits directement sur la clé. Renvoie True si le fichier a changé."""
    with open(chemin_cfg, 'rb') as f:
        brut = f.read()
    texte = brut.decode('utf-8-sig', errors='replace')  # Get-Content -Raw -Encoding UTF8
    corrige = texte

    for racine_ancienne in ('C:\\Ziskbit', 'C:\\Floppy'):
        for fichier in ('lampe.py', 'ecrans.vbs', 'musique.vbs', 'photos.vbs'):
            motif = re.escape(racine_ancienne + '\\' + fichier)
            cible = 'C:\\Ziskbit\\apps\\' + fichier
            corrige = re.sub(motif, lambda m, c=cible: c, corrige, flags=re.IGNORECASE)

    corrige = re.sub(re.escape('C:\\Floppy\\'), lambda m: 'C:\\Ziskbit\\',
                     corrige, flags=re.IGNORECASE)

    # Migration VBScript (déprécié par Microsoft) : un launch.cfg qui lance
    # encore un .vbs via wscript.exe est réécrit vers lance-silencieux.exe.
    corrige = re.sub(r'(?im)^path\s*=.*wscript\.exe.*$',
                     lambda m: 'path=C:\\Ziskbit\\lanceur\\lance-silencieux.exe', corrige)
    corrige = re.sub(r'(?i)ecrans\.vbs"', lambda m: 'ecrans.ps1" -Action toggle', corrige)
    corrige = re.sub(r'(?i)musique\.vbs"', lambda m: 'musique.ps1"', corrige)
    corrige = re.sub(r'(?i)photos\.vbs"', lambda m: 'photos.py"', corrige)

    if corrige != texte and (re.search(r'C:\\Floppy', texte, re.IGNORECASE)
                             or re.search(r'\.vbs|wscript', texte, re.IGNORECASE)):
        # Set-Content -Encoding UTF8 -NoNewline (PowerShell 5) : UTF-8 + BOM.
        with open(chemin_cfg, 'wb') as f:
            f.write(corrige.encode('utf-8-sig'))
        journaliser('  -> launch.cfg de la disquette corrige : anciens chemins '
                    'C:\\Floppy / .vbs migres vers lance-silencieux.exe')
        return True
    return False


def signature_cfg(cfg):
    """Get-CfgSignature du PS : empreinte triée « clé=valeur » ; le chemin
    de pythonw.exe est neutralisé (dépend de la machine)."""
    lignes = []
    for cle in sorted(cfg):
        valeur = cfg[cle]
        if cle == 'path' and re.search(r'(?i)pythonw(\.exe)?"?\s*$', valeur):
            valeur = 'PYTHONW'
        lignes.append('{0}={1}'.format(cle, valeur))
    return '\n'.join(lignes)


TABLE_ACCENTS = str.maketrans({'à': 'a', 'á': 'a', 'â': 'a', 'ã': 'a', 'ä': 'a',
                               'é': 'e', 'è': 'e', 'ê': 'e', 'ë': 'e',
                               'î': 'i', 'ï': 'i', 'ô': 'o', 'ö': 'o',
                               'ù': 'u', 'û': 'u', 'ü': 'u', 'ç': 'c'})


def nom_propre(brut, serie):
    """Get-NomPropre du PS : minuscules, sans accents ni espaces ; repli
    « disquette-<serie> » si rien d'exploitable."""
    if not brut:
        brut = 'disquette-' + serie
    brut = brut.lower().translate(TABLE_ACCENTS)
    nom = re.sub(r'[^a-z0-9]+', '-', brut).strip('-')
    if not nom:
        nom = 'disquette-' + serie
    return nom


def nom_disquette(cfg, volume, serie):
    """Get-NomDisquette du PS : champ name=/titre=/title=/label=/nom= du
    cfg, sinon étiquette de la clé, sinon « disquette-<serie> »."""
    for brut in (cfg.get('name'), cfg.get('titre'), cfg.get('title'),
                 cfg.get('label'), cfg.get('nom'), volume):
        if brut:
            return nom_propre(brut, serie)
    return nom_propre('', serie)


def demander_nom_disquette(suggestion, serie):
    """Demander-NomDisquette du PS, en tkinter dans son propre thread :
    boîte de dialogue à l'enregistrement d'une nouvelle disquette. Annuler
    ou champ vide garde le nom proposé par défaut."""
    resultat = [suggestion]
    termine = threading.Event()

    def dialogue():
        try:
            import tkinter as tk
            fen = tk.Tk()
            fen.title('Ziskbit - nouvelle disquette')
            fen.geometry('510x210')
            fen.resizable(False, False)
            fen.attributes('-topmost', True)
            ecran_l = user32.GetSystemMetrics(0)
            ecran_h = user32.GetSystemMetrics(1)
            fen.geometry('+{0}+{1}'.format(max(0, (ecran_l - 510) // 2),
                                           max(0, (ecran_h - 210) // 2)))

            def valider(event=None):
                resultat[0] = nom_propre(champ.get(), serie)
                fen.destroy()

            def annuler(event=None):
                fen.destroy()

            texte = tk.Label(fen, text='Nouvelle disquette détectée ! Son nom '
                                       'sert de sous-dossier, de tag NFC et de QR code.',
                             wraplength=470, justify='left')
            texte.place(x=14, y=14, width=470, height=36)

            champ = tk.Entry(fen)
            champ.insert(0, suggestion)
            champ.place(x=14, y=62, width=300, height=26)

            bouton_ok = tk.Button(fen, text='Enregistrer', command=valider,
                                  default='active')
            bouton_ok.place(x=330, y=60, width=150, height=30)

            note = tk.Label(fen, text='Annuler : garde le nom proposé. '
                                      'Minuscules, chiffres et tirets.',
                            wraplength=310, justify='left')
            note.place(x=14, y=106, width=310, height=40)

            bouton_annuler = tk.Button(fen, text='Annuler', command=annuler)
            bouton_annuler.place(x=330, y=104, width=150, height=30)

            fen.bind('<Return>', valider)
            fen.bind('<Escape>', annuler)
            champ.focus_set()
            fen.mainloop()
        except Exception as erreur:
            journaliser('  -> boite de nommage indisponible : ' + str(erreur))
        finally:
            termine.set()

    threading.Thread(target=dialogue, daemon=True).start()
    # Le PS affiche une boîte modale qui pompe les messages : ici le fil
    # d'interface pompe le tray tant que la boîte tkinter est ouverte.
    while not termine.is_set():
        termine.wait(0.05)
        pomper_messages()
    return resultat[0]


def enregistrer_nouvelle_disquette(chemin_cfg, cfg, device, serie, volume):
    """Enregistrer-NouvelleDisquette du PS : une clé USB vient de présenter
    un launch.cfg inconnu : copie conservée dans disquettes\\<nom>\\ et
    action NFC + QR code générés (nfc-generateur.py, sans interface)."""
    if not cfg:
        return
    dossier_disquettes = os.path.join(DOSSIER, 'disquettes')
    signature = signature_cfg(cfg)
    try:
        dossiers = sorted(os.listdir(dossier_disquettes))
    except OSError:
        dossiers = []
    for nom_dossier in dossiers:
        dossier = os.path.join(dossier_disquettes, nom_dossier)
        if not os.path.isdir(dossier):
            continue
        cfg_existant = os.path.join(dossier, 'launch.cfg')
        if not os.path.isfile(cfg_existant):
            continue
        cfg_lu = lire_cfg_simple(cfg_existant)
        if signature_cfg(cfg_lu) == signature:
            journaliser('  -> disquette deja connue : ' + nom_dossier)
            return

    nom = nom_disquette(cfg, volume, serie)
    nom = demander_nom_disquette(nom, serie)
    journaliser('  -> nom de la nouvelle disquette : ' + nom)
    cible = os.path.join(dossier_disquettes, nom)
    i = 2
    while os.path.exists(cible):
        cible = os.path.join(dossier_disquettes, '{0}-{1}'.format(nom, i))
        i += 1
    nom = os.path.basename(cible)
    os.makedirs(cible, exist_ok=True)
    shutil.copyfile(chemin_cfg, os.path.join(cible, 'launch.cfg'))
    journaliser('  -> nouvelle disquette enregistree : ' + cible)

    if tray is not None and notifications_actives('lanceur'):
        try:
            tray.afficher_ballon('Ziskbit - Disquette enregistree',
                                 '{0} : launch.cfg conserve + tag NFC / QR code '
                                 'generes.'.format(nom))
        except Exception:
            pass

    pythonw = obtenir_pythonw()
    generateur = os.path.join(APPS, 'nfc-generateur.py')
    if pythonw and os.path.exists(generateur):
        subprocess.Popen([pythonw, generateur, '--enregistrer-disquette', nom,
                          '--cfg', chemin_cfg, '--racine', device])
    else:
        journaliser('  -> pythonw ou nfc-generateur.py introuvable : NFC/QR non '
                    'generes pour ' + nom)


# ============================================================
#  Check-Floppies — le cœur du lanceur
# ============================================================

def chercher_aumid_par_nom(nom):
    """Équivalent Get-StartApps du PS (mode xbox, sans aumid) : demande à
    PowerShell le premier AppID du menu Démarrer qui matche le nom.
    Chemin rare (une seule fois par insertion)."""
    script = ('Get-StartApps | Where-Object {{ $_.Name -like "*{0}*" '
              "-and $_.AppID -match '!' }} | Select-Object -First 1 "
              '-ExpandProperty AppID').format(nom.replace('"', ''))
    try:
        encode = base64.b64encode(script.encode('utf-16-le')).decode('ascii')
        processus = subprocess.run(['powershell.exe', '-NoProfile',
                                    '-EncodedCommand', encode],
                                   capture_output=True, timeout=20,
                                   creationflags=CREATE_NO_WINDOW)
        texte = processus.stdout.decode('utf-8', errors='replace').strip()
        return texte.splitlines()[0].strip() if texte else ''
    except Exception:
        return ''


def package_appx_installe(famille):
    """Get-AppxPackage du PS (mode xbox) : vérifie qu'un paquet de cette
    famille est installé via le registre (équivalent, sans module Appx)."""
    import winreg
    cle = (r'Software\Classes\Local Settings\Software\Microsoft\Windows'
           r'\CurrentVersion\AppModel\Repository\Packages')
    morceaux = famille.rsplit('_', 1)
    if len(morceaux) != 2:
        return False
    nom_paquet = morceaux[0].lower()
    empreinte_editeur = morceaux[1].lower()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, cle) as k:
            index = 0
            while True:
                try:
                    sous_cle = winreg.EnumKey(k, index)
                except OSError:
                    return False
                bas = sous_cle.lower()
                if bas.startswith(nom_paquet + '_') and bas.endswith('_' + empreinte_editeur):
                    return True
                index += 1
    except Exception:
        # Module Appx absent dans le PS : présence via le menu Démarrer.
        return bool(chercher_aumid_par_nom(famille.split('_')[0]))


def verifier_disquettes():
    """Check-Floppies du PS, porté ligne par ligne. Appelé au tick
    (1000 ms) et au démarrage ; la détection d'insertion reste par
    scrutation périodique."""
    if etat['quit']:
        return

    etat['statut'] = 'En veille'
    maj_infobulle()

    # Le scan tourne hors du fil d'interface (lancer_scan_disques) : ici on
    # ne lit que le dernier instantané, jamais un appel bloquant.
    if etat_scan['drives'] is None:
        return
    lecteurs = etat_scan['drives']
    presents = ['{0}|{1}'.format(d['device'], d['serial']) for d in lecteurs]

    for cle in list(vues.keys()):
        if cle not in presents:
            vues.pop(cle, None)
            journaliser('Disquette retiree ({0})'.format(cle))

    for d in lecteurs:
        cle = '{0}|{1}'.format(d['device'], d['serial'])
        if cle in vues:
            continue
        vues[cle] = True
        journaliser('Disquette detectee dans ' + d['device'])

        racine = d['device'] + '\\'

        # --- Recherche de launch.cfg : d'abord racine, puis "CAM IP" ---
        chemin_cfg = os.path.join(racine, 'launch.cfg')
        if not os.path.exists(chemin_cfg):
            chemin_cam_ip = os.path.join(racine, 'CAM IP', 'launch.cfg')
            if os.path.exists(chemin_cam_ip):
                chemin_cfg = chemin_cam_ip
                # Le PS journalise $d.DeviceID (vide sur l'objet projeté) :
                # message reproduit à l'identique.
                journaliser('  -> launch.cfg trouvé dans CAM IP/')
            else:
                journaliser('  -> pas de launch.cfg a la racine ni dans CAM IP '
                            "(verifie qu'il ne s'appelle pas launch.cfg.txt)")
                continue

        try:
            cfg = lire_cfg_simple(chemin_cfg)

            # Vieilles disquettes : correction C:\Floppy / .vbs sur la clé.
            try:
                if corriger_launch_cfg(chemin_cfg):
                    cfg = lire_cfg_simple(chemin_cfg)
            except Exception as erreur:
                journaliser('  -> correction du launch.cfg impossible : ' + str(erreur))

            # Type de disquette : steam, xbox, url, ipcamera ou exe (défaut)
            type_disquette = (cfg.get('type') or 'exe').lower()

            # --- launch.cfg inconnu ? conserve une copie + génère NFC/QR ---
            try:
                enregistrer_nouvelle_disquette(chemin_cfg, cfg, d['device'],
                                               d['serial'], d['volume'])
            except Exception as erreur:
                journaliser('  -> enregistrement disquette : ' + str(erreur))

            if notifications_actives('lanceur'):
                try:
                    libelle = d['volume'] or d['device']
                    tray.afficher_ballon(
                        'Ziskbit - Disquette',
                        'Disquette « {0} » insérée : lancement du mode {1}.'.format(
                            libelle, type_disquette))
                except Exception:
                    pass

            # =======================================================
            #  MODE STEAM : type=steam et appid=...
            # =======================================================
            if type_disquette == 'steam':
                import winreg
                ident = cfg.get('appid') or ''
                if not re.fullmatch(r'\d+', ident):
                    journaliser('  -> appid manquant ou invalide dans launch.cfg')
                    continue

                installe = False
                try:
                    with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                        r'Software\Valve\Steam\Apps\%s' % ident) as k:
                        installe = winreg.QueryValueEx(k, 'Installed')[0] == 1
                except OSError:
                    installe = False

                if installe:
                    shell_lancer('steam://run/{0}'.format(ident))
                    journaliser('  -> jeu Steam {0} lance'.format(ident))
                elif cfg.get('page') == 'store':
                    shell_lancer('steam://store/{0}'.format(ident))
                    journaliser('  -> jeu Steam {0} non installe, ouverture de la page boutique'.format(ident))
                else:
                    shell_lancer('steam://nav/games/details/{0}'.format(ident))
                    journaliser('  -> jeu Steam {0} non installe, ouverture de la page bibliotheque'.format(ident))
                continue

            # =======================================================
            #  MODE XBOX : type=xbox
            # =======================================================
            if type_disquette == 'xbox':
                aumid = cfg.get('aumid') or ''
                if not aumid and cfg.get('name'):
                    aumid = chercher_aumid_par_nom(cfg['name'])

                installe = False
                if re.fullmatch(r'[\w.\-]+![\w.\-]+', aumid or ''):
                    famille = aumid.split('!')[0]
                    installe = package_appx_installe(famille)

                if installe:
                    shell_lancer('explorer.exe', 'shell:AppsFolder\\' + aumid)
                    journaliser('  -> jeu Xbox lance ({0})'.format(aumid))
                elif re.fullmatch(r'[A-Za-z0-9]{12}', cfg.get('productid') or ''):
                    if cfg.get('page') == 'store':
                        shell_lancer('ms-windows-store://pdp/?productid={0}'.format(cfg['productid']))
                        journaliser('  -> jeu Xbox non installe, ouverture de sa page Microsoft Store')
                    else:
                        shell_lancer('msxbox://game/?productId={0}'.format(cfg['productid']))
                        journaliser("  -> jeu Xbox non installe, ouverture de sa page dans l'application Xbox")
                elif cfg.get('name'):
                    from urllib.parse import quote
                    shell_lancer('ms-windows-store://search/?query=' + quote(cfg['name']))
                    journaliser('  -> jeu Xbox non installe, recherche dans le Store')
                else:
                    journaliser('  -> launch.cfg incomplet : ajoute name= ou aumid=')
                continue

            # =======================================================
            #  MODE LIEN : type=url et url=...
            # =======================================================
            if type_disquette == 'url':
                if not re.match(r'^[A-Za-z][A-Za-z0-9+.\-]*://', cfg.get('url') or ''):
                    journaliser('  -> url manquante ou invalide dans launch.cfg')
                    continue

                if cfg.get('launcher') and cfg.get('launcher_process'):
                    noms = re.split(r'\s*,\s*', cfg['launcher_process'])
                    en_cours = processus_lances(noms)

                    if en_cours:
                        journaliser('  -> lanceur deja lance')
                    else:
                        chemin_lanceur = resoudre_chemin_ziskbit(cfg['launcher'], racine)
                        if os.path.exists(chemin_lanceur):
                            shell_lancer(chemin_lanceur)
                            t = 0
                            while t < 60 and not etat['quit'] and not processus_lances(noms):
                                attendre_ms(1000)
                                t += 1
                            w = 20
                            if re.fullmatch(r'\d+', cfg.get('wait') or ''):
                                w = int(cfg['wait'])
                            attendre_ms(w * 1000)
                        else:
                            journaliser('  -> lanceur introuvable : ' + chemin_lanceur)

                if etat['quit']:
                    journaliser('  -> arret demande, lien non ouvert')
                    continue
                shell_lancer(cfg['url'])
                journaliser('  -> lien ouvert : ' + cfg['url'])
                continue

            # =======================================================
            #  MODE IPCAMERA : type=ipcamera
            # =======================================================
            if type_disquette == 'ipcamera':
                titre = cfg.get('window_title') or 'IP Camera'
                largeur = 800
                if re.fullmatch(r'\d+', cfg.get('width') or ''):
                    largeur = int(cfg['width'])
                hauteur = 600
                if re.fullmatch(r'\d+', cfg.get('height') or ''):
                    hauteur = int(cfg['height'])
                largeur = max(largeur, 320)
                hauteur = max(hauteur, 192)

                # app= est facultatif : sans lui, le flux RTSP va à VLC.
                if cfg.get('app'):
                    application = resoudre_chemin_ziskbit(cfg['app'], racine)
                    if not os.path.isfile(application):
                        raise Exception('Application caméra introuvable : ' + application)
                    if os.path.splitext(application)[1].lower() != '.exe':
                        raise Exception('app= doit pointer vers un exécutable '
                                        'Windows (.exe) : ' + application)
                    shell_lancer(application, cfg.get('args'),
                                 os.path.dirname(application))

                elif cfg.get('stream_url'):
                    if not re.fullmatch(r'rtsps?://[^\s]+', cfg['stream_url']):
                        raise Exception('stream_url invalide : indique une adresse '
                                        'RTSP complète.')
                    chemin_vlc = trouver_vlc()
                    if not chemin_vlc:
                        raise Exception('VLC est introuvable. Ajoute '
                                        'app=chemin\\vers\\vlc.exe dans launch.cfg.')
                    demarrer_camera_vlc(chemin_vlc, cfg['stream_url'])

                etat['camera_config'] = {
                    'Title': titre, 'Width': largeur, 'Height': hauteur,
                    'HasApp': bool(cfg.get('app') or cfg.get('stream_url')),
                    'StreamUrl': cfg.get('stream_url'), 'App': cfg.get('app'),
                    'Args': cfg.get('args')}
                etat['camera_racine'] = racine
                etat['camera_demarree'] = bool(cfg.get('app') or cfg.get('stream_url'))
                menu_activer_camera()
                if cfg.get('stream_url'):
                    journaliser('  -> flux RTSP transmis a VLC')
                    continue
                if fenetre_camera_vivante():
                    activer_fenetre_camera()
                else:
                    demarrer_fenetre_camera(titre, largeur, hauteur,
                                            etat['camera_config']['HasApp'])
                journaliser('  -> fenêtre caméra ouverte : {0} ({1}x{2})'.format(
                    titre, largeur, hauteur))
                continue

            # =======================================================
            #  MODE EXÉCUTABLE (par défaut) : path=...
            # =======================================================
            if not cfg.get('path'):
                journaliser("  -> ligne 'path=' absente de launch.cfg")
                continue

            exe = resoudre_chemin_ziskbit(cfg['path'], racine)
            journaliser('  -> programme vise : ' + exe)

            # pythonw.exe du runtime embarqué absent (Python installé à la
            # place) : on retombe sur le pythonw disponible plutôt que d'échouer.
            if (not os.path.exists(exe)
                    and re.search(r'(?i)pythonw(\.exe)?"?\s*$', cfg['path'])):
                repli_pythonw = obtenir_pythonw()
                if repli_pythonw:
                    exe = repli_pythonw
                    journaliser('  -> pythonw du runtime absent, repli : ' + exe)

            if os.path.exists(exe):
                etat['statut'] = 'Traitement'
                maj_infobulle()
                lancer_exe(exe, cfg.get('args'))
                journaliser('  -> lance')
            elif cfg.get('installer'):
                installeur = resoudre_chemin_ziskbit(cfg['installer'], racine)
                journaliser('  -> programme introuvable, installeur : ' + installeur)
                if os.path.exists(installeur):
                    reponse = user32.MessageBoxW(
                        None, "Ce programme n'est pas installe. Lancer l'installation ?",
                        'Disquette detectee', MB_YESNO | MB_ICONE_QUESTION)
                    if reponse == IDYES:
                        shell_lancer(installeur, None, os.path.dirname(installeur))
                else:
                    boite_message('Installeur introuvable : ' + installeur)
            elif cfg.get('fallback'):
                journaliser('  -> programme introuvable, ouverture de : ' + cfg['fallback'])
                if re.match(r'^[A-Za-z][A-Za-z0-9+.\-]*://', cfg['fallback']):
                    shell_lancer(cfg['fallback'])
                else:
                    chemin_fb = resoudre_chemin_ziskbit(cfg['fallback'], racine)
                    if os.path.exists(chemin_fb):
                        shell_lancer(chemin_fb, None, os.path.dirname(chemin_fb))
                    else:
                        boite_message('Introuvable : ' + chemin_fb)
            else:
                journaliser('  -> programme introuvable')
                boite_message('Introuvable : ' + exe)

        except Exception as erreur:
            journaliser('  -> ERREUR : ' + str(erreur))


# ============================================================
#  ICÔNE DE LA ZONE DE NOTIFICATION (ctypes pur)
# ============================================================

class IconeInfo(Structure):
    _fields_ = [('fIcon', wintypes.BOOL), ('xHotspot', wintypes.DWORD),
                ('yHotspot', wintypes.DWORD), ('hbmMask', wintypes.HBITMAP),
                ('hbmColor', wintypes.HBITMAP)]


class InfoIconeNotification(Structure):
    _fields_ = [('cbSize', wintypes.DWORD), ('hWnd', wintypes.HWND),
                ('uID', wintypes.UINT), ('uFlags', wintypes.UINT),
                ('uCallbackMessage', wintypes.UINT), ('hIcon', wintypes.HICON),
                ('szTip', ctypes.c_wchar * 128), ('dwState', wintypes.DWORD),
                ('dwStateMask', wintypes.DWORD), ('szInfo', ctypes.c_wchar * 256),
                ('uVersion', wintypes.UINT), ('szInfoTitle', ctypes.c_wchar * 64),
                ('dwInfoFlags', wintypes.DWORD)]


# États de l'icône tray : couleur de la LED d'état et nombre d'images
# d'animation (1 = icône fixe, aucune mémoire ni travail du minutier).
ETATS_ICONE = {
    'En veille':   ((76, 196, 120), 1),   # vert fixe
    'En attente':  ((255, 184, 66), 6),   # ambre pulsant (disquette lue)
    'Traitement':  ((80, 200, 255), 8),   # cyan, comète qui court (action)
    'Erreur':      ((235, 80, 90), 2),    # rouge clignotant lent
}
ETAT_ICONE_DEFAUT = ((76, 196, 120), 1)

_cache_icones = {}


def _melanger(c1, c2, t):
    """Interpolation linéaire entre deux couleurs (r, g, b)."""
    return tuple(int(a + (b - a) * t) for a, b in zip(c1, c2))


def dessiner_disquette(statut, phase=0):
    """Disquette 32x32 en BGRA (fond alpha) : corps bleu dégradé à coins
    arrondis, volet métallique avec reflet, étiquette à trois lignes, et
    une LED d'état lisible de loin : bandeau sous la disquette + fente du
    volet teintée. Animations : veille fixe, attente = pulsation ambre,
    traitement = comète cyan qui court sur le bandeau, erreur = clignote."""
    import math
    couleur_etat, nb_images = ETATS_ICONE.get(statut, ETAT_ICONE_DEFAUT)
    intensite = 1.0
    tete = None
    if statut == 'En attente' and nb_images > 1:
        intensite = 0.45 + 0.55 * abs(math.sin(2 * math.pi * phase / nb_images))
    elif statut == 'Traitement' and nb_images > 1:
        tete = phase % nb_images
    elif statut == 'Erreur' and nb_images > 1:
        intensite = 1.0 if phase % 2 == 0 else 0.35
    led = tuple(int(c * intensite) for c in couleur_etat)

    pixels = bytearray(32 * 32 * 4)

    def ecrire(x, y, couleur, alpha=255):
        if 0 <= x < 32 and 0 <= y < 32:
            i = (y * 32 + x) * 4
            pixels[i] = couleur[2]
            pixels[i + 1] = couleur[1]
            pixels[i + 2] = couleur[0]
            pixels[i + 3] = alpha

    # Corps : coins arrondis (découpé + anti-aliasé) et dégradé vertical.
    bleu_haut, bleu_bas, bord = (34, 56, 128), (66, 98, 190), (18, 30, 72)
    for y in range(2, 30):
        c = _melanger(bleu_haut, bleu_bas, (y - 2) / 27.0)
        for x in range(2, 30):
            dx = min(x - 2, 29 - x)
            dy = min(y - 2, 29 - y)
            if dx + dy < 2:
                continue                       # hors du coin arrondi
            if dx + dy == 2:
                ecrire(x, y, c, 140)           # anti-aliasing du coin
                continue
            if x in (2, 29) or y in (2, 29):
                ecrire(x, y, bord)             # liseré
            else:
                ecrire(x, y, c)

    # Volet métallique avec reflet diagonal.
    for y in range(3, 13):
        m = _melanger((210, 216, 230), (168, 176, 194), (y - 3) / 9.0)
        for x in range(6, 26):
            ecrire(x, y, (96, 102, 118) if (x in (6, 25) or y in (3, 12)) else m)
    for i in range(7):
        ecrire(8 + i, 4 + i, (236, 240, 248))

    # Fente du volet, teintée en permanence de la couleur d'état.
    fente = _melanger((24, 38, 92), led, 0.85)
    for y in range(5, 11):
        for x in range(17, 22):
            ecrire(x, y, fente)

    # Étiquette blanche à coins arrondis, trois lignes qui raccourcissent.
    for y in range(16, 28):
        for x in range(4, 28):
            ddx = min(x - 4, 27 - x)
            ddy = min(y - 16, 27 - y)
            if ddx + ddy >= 2:
                ecrire(x, y, (243, 245, 250))
    for x in range(7, 25):
        ecrire(x, 20, (148, 154, 168))
    for x in range(7, 22):
        ecrire(x, 23, (148, 154, 168))
    for x in range(7, 19):
        ecrire(x, 26, (148, 154, 168))

    # Bandeau d'état sous la disquette.
    if tete is None:
        for x in range(3, 29):
            ecrire(x, 29, led)
            ecrire(x, 30, led, 170 if x in (3, 28) else 235)
    else:
        # Traitement : une comète parcourt le bandeau, traîne derrière elle.
        largeur = 26
        tete_x = int(tete / nb_images * largeur)
        for i in range(largeur):
            d = (i - tete_x) % largeur
            if d == 0:
                ecrire(3 + i, 29, couleur_etat)
                ecrire(3 + i, 30, couleur_etat, 235)
            elif d < 8:
                a = 255 - d * 28
                ecrire(3 + i, 29, couleur_etat, a)
                ecrire(3 + i, 30, couleur_etat, int(a * 0.9))
            else:
                ecrire(3 + i, 29, couleur_etat, 45)
                ecrire(3 + i, 30, couleur_etat, 40)
    return pixels


def creer_icone_ziskbit(statut='En veille', phase=0):
    """Dessine la disquette pour (statut, phase) et la convertit en HICON.
    Résultats mis en cache : chaque image n'est rendue qu'une fois, le
    minutier ne coûte rien tant que l'état ne change pas."""
    cle = (statut, phase)
    if cle in _cache_icones:
        return _cache_icones[cle]
    pixels = dessiner_disquette(statut, phase)

    class BitmapInfoHeader(Structure):
        _fields_ = [('biSize', wintypes.DWORD), ('biWidth', ctypes.c_long),
                    ('biHeight', ctypes.c_long), ('biPlanes', wintypes.WORD),
                    ('biBitCount', wintypes.WORD), ('biCompression', wintypes.DWORD),
                    ('biSizeImage', wintypes.DWORD), ('biXPelsPerMeter', ctypes.c_long),
                    ('biYPelsPerMeter', ctypes.c_long), ('biClrUsed', wintypes.DWORD),
                    ('biClrImportant', wintypes.DWORD)]

    class BitmapInfo(Structure):
        _fields_ = [('bmiHeader', BitmapInfoHeader), ('bmiColors', wintypes.DWORD * 3)]

    bmi = BitmapInfo()
    bmi.bmiHeader.biSize = sizeof(BitmapInfoHeader)
    bmi.bmiHeader.biWidth = 32
    bmi.bmiHeader.biHeight = -32  # top-down
    bmi.bmiHeader.biPlanes = 1
    bmi.bmiHeader.biBitCount = 32
    bmi.bmiHeader.biCompression = 0  # BI_RGB

    hdc_ecran = user32.GetDC(None)
    bits = ctypes.c_void_p()
    hbm_couleur = gdi32.CreateDIBSection(hdc_ecran, byref(bmi), 0,  # DIB_RGB_COLORS
                                            byref(bits), None, 0)
    user32.ReleaseDC(None, hdc_ecran)
    if not hbm_couleur or not bits:
        return None
    ctypes.memmove(bits, bytes(pixels), len(pixels))

    hbm_masque = gdi32.CreateBitmap(32, 32, 1, 1, None)  # tout opaque : alpha décide
    info = IconeInfo(fIcon=True, xHotspot=0, yHotspot=0,
                     hbmMask=hbm_masque, hbmColor=hbm_couleur)
    hicon = user32.CreateIconIndirect(byref(info))
    gdi32.DeleteObject(hbm_couleur)
    gdi32.DeleteObject(hbm_masque)
    _cache_icones[cle] = hicon
    return hicon


_phase_icone = 0
_cle_icone_appliquee = None


def tick_icone():
    """Minutier d'animation de l'icône tray : avance d'une image si l'état
    courant est animé et pousse l'icône au tray quand elle change. État
    fixe (veille) : un simple test, aucun travail GDI répété."""
    global _phase_icone, _cle_icone_appliquee
    statut = etat['statut']
    nb_images = ETATS_ICONE.get(statut, ETAT_ICONE_DEFAUT)[1]
    _phase_icone = (_phase_icone + 1) % nb_images if nb_images > 1 else 0
    cle = (statut, _phase_icone)
    if cle == _cle_icone_appliquee or tray is None or not tray.visible:
        return
    hicon = creer_icone_ziskbit(statut, _phase_icone)
    if hicon:
        tray.definir_icone(hicon)
        _cle_icone_appliquee = cle

class IconeTray:
    """NotifyIcon du PS : Shell_NotifyIconW + infobulle + bulles."""

    def __init__(self, hwnd, hicon, identifiant=1):
        self.hwnd = hwnd
        self.hicon = hicon
        self.id = identifiant
        self.visible = False

    def _donnees(self):
        donnees = InfoIconeNotification()
        donnees.cbSize = sizeof(InfoIconeNotification)
        donnees.hWnd = self.hwnd
        donnees.uID = self.id
        donnees.uCallbackMessage = WM_APP_TRAY
        donnees.hIcon = self.hicon
        return donnees

    def ajouter(self):
        donnees = self._donnees()
        donnees.uFlags = 0x1 | 0x2 | 0x4  # NIF_MESSAGE | NIF_ICON | NIF_TIP
        donnees.szTip = etat['derniere_infobulle'] or 'Lanceur de disquettes'
        if not shell32.Shell_NotifyIconW(0, byref(donnees)):  # NIM_ADD
            raise Exception('Shell_NotifyIconW (NIM_ADD) a échoué')
        self.visible = True

    def definir_infobulle(self, texte):
        if not self.visible:
            return
        donnees = self._donnees()
        donnees.uFlags = 0x4  # NIF_TIP
        donnees.szTip = texte[:127]
        shell32.Shell_NotifyIconW(1, byref(donnees))  # NIM_MODIFY

    def definir_icone(self, hicon):
        if not self.visible:
            return
        self.hicon = hicon
        donnees = self._donnees()
        donnees.uFlags = 0x2  # NIF_ICON
        shell32.Shell_NotifyIconW(1, byref(donnees))  # NIM_MODIFY

    def afficher_ballon(self, titre, texte):
        if not self.visible:
            return
        donnees = self._donnees()
        donnees.uFlags = 0x10  # NIF_INFO
        donnees.szInfo = texte[:255]
        donnees.szInfoTitle = titre[:63]
        donnees.dwInfoFlags = 0x1  # NIIF_INFO
        shell32.Shell_NotifyIconW(1, byref(donnees))  # NIM_MODIFY

    def supprimer(self):
        if not self.visible:
            return
        donnees = self._donnees()
        shell32.Shell_NotifyIconW(2, byref(donnees))  # NIM_DELETE
        self.visible = False


tray = None


# ============================================================
#  MENU DU TRAY (CreatePopupMenu / TrackPopupMenu natifs)
# ============================================================

MF_STRING = 0x0000
MF_POPUP = 0x0010
MF_GRAYED = 0x0001
MF_ENABLED = 0x0000
MF_SEPARATOR = 0x0800
MF_BYCOMMAND = 0x0000

# Identifiants de commandes du menu
(ID_CAMERA, ID_ECLAIRAGE, ID_CLIMAT, ID_MIDI, ID_COURS, ID_ECRANS,
 ID_C411, ID_GESTION_RESEAU, ID_NFC, ID_CONFIGURATION, ID_REDEMARRER,
 ID_QUITTER, ID_JOURNAL) = range(101, 114)
ID_PANNEAU = 114          # panneau du bureau (ziskbit-panel.py)
ID_GESTIONNAIRE = 115     # gestionnaire des tâches (RAM)

(ID_C411_DEMARRER, ID_C411_ARRETER, ID_C411_PAUSE, ID_C411_REPRISE,
 ID_C411_RESTART, ID_C411_GUI, ID_C411_CONFIG, ID_C411_DASHBOARD,
 ID_C411_JOURNAUX) = range(201, 210)

(ID_STOCKAGE, ID_TEL_CONNECTER, ID_TEL_DECONNECTER, ID_TEL_STATUT,
 ID_PHOTOS_IMPORT, ID_TEL_PARTAGE, ID_TEL_ASSISTANT) = range(301, 308)

(ID_NFC_SERVEUR, ID_NFC_TAGS, ID_NFC_ECRIRE, ID_NFC_GENERATEUR) = range(401, 405)


def ajouter_menu(pere, texte, identifiant=None, sous_menu=None, grise=False):
    """AppendMenuW : chaîne, séparateur ou sous-menu."""
    if texte == '-':
        user32.AppendMenuW(pere, MF_SEPARATOR, 0, None)
        return
    drapeaux = MF_POPUP if sous_menu else MF_STRING
    if grise:
        drapeaux |= MF_GRAYED
    user32.AppendMenuW(pere, drapeaux,
                       sous_menu if sous_menu else identifiant, texte)


def construire_menu():
    """Reproduit exactement la structure du ContextMenuStrip du PS, dans
    le même ordre, avec les mêmes libellés."""
    global menu_handle

    def nouveau_sous_menu():
        return user32.CreatePopupMenu()

    # --- C411 (surveillance) ---
    sous_c411 = nouveau_sous_menu()
    ajouter_menu(sous_c411, 'Démarrer', ID_C411_DEMARRER)
    ajouter_menu(sous_c411, 'Arrêter', ID_C411_ARRETER)
    ajouter_menu(sous_c411, 'Suspendre la surveillance', ID_C411_PAUSE)
    ajouter_menu(sous_c411, 'Reprendre la surveillance', ID_C411_REPRISE)
    ajouter_menu(sous_c411, 'Redémarrer le service', ID_C411_RESTART)
    ajouter_menu(sous_c411, '-')
    ajouter_menu(sous_c411, 'Fenêtre de bureau', ID_C411_GUI)
    ajouter_menu(sous_c411, 'Configurer C411', ID_C411_CONFIG)
    ajouter_menu(sous_c411, 'Tableau de bord', ID_C411_DASHBOARD)
    ajouter_menu(sous_c411, 'Journaux', ID_C411_JOURNAUX)

    # --- Gestion réseau ---
    sous_gestion = nouveau_sous_menu()
    ajouter_menu(sous_gestion, 'Disques (volet)', ID_STOCKAGE)
    ajouter_menu(sous_gestion, '-')
    ajouter_menu(sous_gestion, 'Connecter le téléphone', ID_TEL_CONNECTER)
    ajouter_menu(sous_gestion, 'Déconnecter le téléphone', ID_TEL_DECONNECTER)
    ajouter_menu(sous_gestion, 'Statut du téléphone', ID_TEL_STATUT)
    ajouter_menu(sous_gestion, 'Importer les photos (Syncthing)', ID_PHOTOS_IMPORT)
    ajouter_menu(sous_gestion, '-')
    ajouter_menu(sous_gestion, 'Partager la Photothèque (PC)', ID_TEL_PARTAGE)
    ajouter_menu(sous_gestion, "Assistant d'installation (QR codes)", ID_TEL_ASSISTANT)

    # --- NFC et QR code ---
    sous_nfc = nouveau_sous_menu()
    ajouter_menu(sous_nfc, 'Serveur NFC', ID_NFC_SERVEUR)
    ajouter_menu(sous_nfc, 'Tags NFC et QR codes (volet)', ID_NFC_TAGS)
    ajouter_menu(sous_nfc, 'Ecrire une puce NFC', ID_NFC_ECRIRE)
    ajouter_menu(sous_nfc, 'Générateur de lancements', ID_NFC_GENERATEUR)

    menu_handle = user32.CreatePopupMenu()
    # Caméra IP : visible toujours, désactivée si pas de disquette IP active.
    ajouter_menu(menu_handle, 'Caméra IP', ID_CAMERA, grise=True)
    ajouter_menu(menu_handle, 'Éclairage...', ID_ECLAIRAGE)
    ajouter_menu(menu_handle, 'Climat', ID_CLIMAT)
    ajouter_menu(menu_handle, 'MIDI (contrôleurs)', ID_MIDI)
    ajouter_menu(menu_handle, 'Mode cours', ID_COURS)
    ajouter_menu(menu_handle, 'Écrans (3 écrans / WQHD)', ID_ECRANS)
    ajouter_menu(menu_handle, 'C411 (surveillance)', sous_menu=sous_c411)
    ajouter_menu(menu_handle, 'Gestion réseau', sous_menu=sous_gestion)
    ajouter_menu(menu_handle, 'NFC et QR code', sous_menu=sous_nfc)
    ajouter_menu(menu_handle, '-')
    ajouter_menu(menu_handle, 'Configuration', ID_CONFIGURATION)
    ajouter_menu(menu_handle, 'Panneau du bureau', ID_PANNEAU)
    ajouter_menu(menu_handle, 'Gestionnaire des tâches (RAM)', ID_GESTIONNAIRE)
    ajouter_menu(menu_handle, '-')
    ajouter_menu(menu_handle, 'Redémarrer', ID_REDEMARRER)
    ajouter_menu(menu_handle, 'Quitter', ID_QUITTER)
    ajouter_menu(menu_handle, '-')
    ajouter_menu(menu_handle, 'Ouvrir le journal', ID_JOURNAL)


def menu_activer_camera():
    """$itemCamera.Enabled = $true du PS."""
    user32.EnableMenuItem(menu_handle, ID_CAMERA, MF_BYCOMMAND | MF_ENABLED)


def montrer_menu():
    """Clic gauche sur l'icône du PS : SetForegroundWindow sur la fenêtre
    hôte (sans lui, le menu ne répond pas aux clics) puis menu au curseur."""
    try:
        user32.SetForegroundWindow(hwnd_principal)
        point = wintypes.POINT()
        user32.GetCursorPos(byref(point))
        commande = user32.TrackPopupMenu(
            menu_handle,
            0x0002 | 0x0100 | 0x0080,  # TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY
            point.x, point.y, 0, hwnd_principal, None)
        user32.PostMessageW(hwnd_principal, WM_NULL, 0, 0)
        if commande:
            executer_commande_menu(commande)
    except Exception as erreur:
        journaliser('  -> ERREUR menu : ' + str(erreur))


# ============================================================
#  ACTIONS TÉLÉPHONE (restent en PowerShell, comme le PS)
# ============================================================

def telephone_disque(action):
    """Invoke-TelephoneDisque du PS : lance telephone-disque.ps1 en
    PowerShell caché avec -Action <action> (action interactive)."""
    script = os.path.join(APPS, 'telephone-disque.ps1')
    if not os.path.isfile(script):
        boite_message('telephone-disque.ps1 introuvable : ' + script,
                      'Ziskbit - Telephone', MB_OK, MB_ICONE_ERREUR)
        return
    subprocess.Popen(['powershell.exe', '-WindowStyle', 'Hidden', '-NoProfile',
                      '-ExecutionPolicy', 'Bypass', '-File', script,
                      '-Action', action], creationflags=CREATE_NO_WINDOW)


# ============================================================
#  GESTIONNAIRES DE MENU — mêmes actions déléguées que le PS
# ============================================================

def ouvrir_volet(chemin_fournir, titre, message_erreur, titre_boite):
    """Gabarit commun des volets « ..._gui.py » (Start-ZiskbitGui + erreurs
    journalisées et boîte d'erreur, comme dans chaque Add_Click du PS)."""
    try:
        gui = chemin_fournir()
        if not os.path.isfile(gui):
            raise Exception('Interface introuvable : ' + gui)
        demarrer_volet(gui, titre)
    except Exception as erreur:
        journaliser(message_erreur + str(erreur))
        boite_message(str(erreur), titre_boite, MB_OK, MB_ICONE_ERREUR)


def handler_eclairage():
    ouvrir_volet(lambda: os.path.join(APPS, 'lampe_gui.py'), 'Eclairage',
                 '  -> ERREUR interface lumiere : ', 'Eclairage')


def handler_climat():
    ouvrir_volet(lambda: os.path.join(DOSSIER, 'scripts', 'dashboard',
                                      'daikin_controller.py'), 'Climat',
                 '  -> ERREUR interface Daikin : ', 'Climatisation')


def handler_midi():
    ouvrir_volet(lambda: os.path.join(APPS, 'midi_gui.py'), 'MIDI',
                 '  -> ERREUR interface midi : ', 'MIDI')


def handler_cours():
    ouvrir_volet(lambda: os.path.join(APPS, 'cours.py'), 'Mode cours',
                 '  -> ERREUR mode cours : ', 'Mode cours')


def handler_ecrans():
    try:
        script = os.path.join(APPS, 'ecrans.ps1')
        if not os.path.isfile(script):
            raise Exception('Script introuvable : ' + script)
        subprocess.Popen(['powershell.exe', '-WindowStyle', 'Hidden', '-NoProfile',
                          '-ExecutionPolicy', 'Bypass', '-File', script,
                          '-Action', 'toggle'], creationflags=CREATE_NO_WINDOW)
        journaliser('Bascule des ecrans demandee (3 ecrans / WQHD).')
    except Exception as erreur:
        journaliser('  -> ERREUR ecrans : ' + str(erreur))
        boite_message(str(erreur), 'Ecrans', MB_OK, MB_ICONE_ERREUR)


def handler_stockage():
    ouvrir_volet(lambda: os.path.join(APPS, 'stockage_gui.py'), 'Gestion réseau',
                 '  -> ERREUR interface gestion reseau : ', 'Gestion réseau')


def handler_photos_import():
    ouvrir_volet(lambda: os.path.join(APPS, 'photos.py'), 'Import photos',
                 '  -> ERREUR import photos : ', 'Import photos')


def handler_camera():
    """$itemCamera.Add_Click du PS : relance le flux (VLC ou app) ou
    ramène la fenêtre de contrôle au premier plan."""
    config = etat['camera_config']
    if not config:
        return
    try:
        if config['StreamUrl']:
            chemin_vlc = trouver_vlc()
            if not chemin_vlc:
                raise Exception('VLC est introuvable.')
            demarrer_camera_vlc(chemin_vlc, config['StreamUrl'])
            etat['camera_demarree'] = True
            return
        if not etat['camera_demarree']:
            if config['App']:
                application = resoudre_chemin_ziskbit(config['App'],
                                                      etat['camera_racine'])
                if not os.path.isfile(application) or \
                        os.path.splitext(application)[1].lower() != '.exe':
                    raise Exception('Application caméra introuvable ou invalide : '
                                    + application)
                shell_lancer(application, config['Args'],
                             os.path.dirname(application))
                etat['camera_demarree'] = True
            elif config['StreamUrl']:
                chemin_vlc = trouver_vlc()
                if not chemin_vlc:
                    raise Exception('VLC est introuvable.')
                demarrer_camera_vlc(chemin_vlc, config['StreamUrl'])
                etat['camera_demarree'] = True
        if fenetre_camera_vivante():
            activer_fenetre_camera()
        else:
            demarrer_fenetre_camera(config['Title'], config['Width'],
                                    config['Height'], config['HasApp'])
    except Exception as erreur:
        journaliser('  -> ERREUR caméra : ' + str(erreur))
        boite_message(str(erreur), 'Caméra IP', MB_OK, MB_ICONE_ERREUR)


def handler_nfc_serveur():
    """$itemNfc.Add_Click du PS."""
    try:
        cfg_nfc = lire_config_nfc()
        port_nfc = cfg_nfc['port'] if cfg_nfc else 48721
        if port_local_occupe(port_nfc):
            boite_message('Le serveur NFC tourne deja sur le port {0}.'.format(port_nfc),
                          'Serveur NFC', MB_OK, MB_ICONE_INFORMATION)
            return
        demarrer_serveur_nfc()
        journaliser('Serveur NFC demarre')
    except Exception as erreur:
        journaliser('  -> ERREUR serveur NFC : ' + str(erreur))
        boite_message(str(erreur), 'Serveur NFC', MB_OK, MB_ICONE_ERREUR)


def handler_tags_nfc():
    ouvrir_volet(lambda: os.path.join(APPS, 'nfc_gui.py'), 'Tags NFC et QR codes',
                 '  -> ERREUR volet tags NFC : ', 'Tags NFC et QR codes')


def handler_ecrire_nfc():
    try:
        ouvrir_page_nfc('ecriture', 'ecriture puce NFC')
    except Exception as erreur:
        journaliser('  -> ERREUR ecriture NFC : ' + str(erreur))
        boite_message(str(erreur), 'Ecrire une puce NFC', MB_OK, MB_ICONE_ERREUR)


def handler_generateur():
    ouvrir_volet(lambda: os.path.join(APPS, 'nfc-generateur.py'),
                 'Générateur de lancements',
                 '  -> ERREUR générateur : ', 'Lancements')


def handler_tel_assistant():
    try:
        gui = os.path.join(APPS, 'telephone_gui.py')
        if not os.path.isfile(gui):
            raise Exception('Assistant introuvable : ' + gui)
        demarrer_volet(gui, 'Assistant telephone')
    except Exception as erreur:
        boite_message(str(erreur), 'Ziskbit - Telephone', MB_OK, MB_ICONE_ERREUR)


def handler_configuration():
    ouvrir_volet(lambda: os.path.join(APPS, 'configuration_gui.py'), 'Configuration',
                 '  -> ERREUR interface configuration : ', 'Configuration')


def handler_gestionnaire_taches():
    ouvrir_volet(lambda: os.path.join(APPS, 'gestionnaire_taches.py'),
                 'Gestionnaire des tâches (RAM)',
                 '  -> ERREUR gestionnaire des tâches : ',
                 'Gestionnaire des tâches')


def handler_panneau():
    """Ouvre le panneau du bureau. S'il tourne déjà (mutex
    Local\\ZiskbitPanel), on ne relance rien : on signale au panneau,
    via l'événement Local\\ZiskbitPanelAfficher, de venir au premier
    plan — c'est le seul moyen visible d'« ouvrir » le widget, posé
    par défaut au fond du bureau."""
    try:
        h = kernel32.OpenMutexW(0x00100000, False, 'Local\\ZiskbitPanel')  # MUTEX_ALL_ACCESS
        if h:
            kernel32.CloseHandle(h)
            try:
                he = kernel32.OpenEventW(0x0002, False,  # EVENT_MODIFY_STATE
                                         'Local\\ZiskbitPanelAfficher')
                if he:
                    kernel32.SetEvent(he)
                    kernel32.CloseHandle(he)
                    if tray:
                        tray.afficher_ballon('Ziskbit', 'Panneau du bureau affiché.')
                    return
            except Exception as erreur:
                journaliser('  -> signal panneau : ' + str(erreur))
            journaliser('Panneau du bureau deja affiche.')
            return
    except Exception as erreur:
        journaliser('  -> test panneau deja lance : ' + str(erreur))
    ouvrir_volet(lambda: os.path.join(APPS, 'ziskbit-panel.py'),
                 'Panneau du bureau',
                 '  -> ERREUR panneau du bureau : ', 'Panneau du bureau')


def handler_c411_gui():
    try:
        gui = os.path.join(APPS, 'c411_gui.py')
        if not os.path.isfile(gui):
            raise Exception('Interface introuvable : ' + gui)
        demarrer_volet(gui, 'C411')
    except Exception as erreur:
        erreur_c411('fenêtre de bureau', str(erreur))


def handler_c411_demarrer():
    try:
        demarrer_service_c411()
    except Exception as erreur:
        erreur_c411('démarrage', str(erreur))


def handler_c411_arreter():
    try:
        arreter_service_c411()
    except Exception as erreur:
        erreur_c411('arrêt', str(erreur))


def handler_c411_pause():
    try:
        action_c411(lire_config_c411(), 'pause')
        journaliser('Surveillance C411 suspendue.')
    except Exception as erreur:
        erreur_c411('pause', str(erreur))


def handler_c411_reprise():
    try:
        action_c411(lire_config_c411(), 'reprise')
        journaliser('Surveillance C411 reprise.')
    except Exception as erreur:
        erreur_c411('reprise', str(erreur))


def handler_c411_restart():
    try:
        module_c411().redemarrer()
        journaliser('Moteur C411 relancé sans redémarrer le serveur HTTP.')
    except Exception as erreur:
        erreur_c411('redémarrage', str(erreur))


def handler_c411_config():
    try:
        script = os.path.join(APPS, 'c411-configurer.ps1')
        if not os.path.isfile(script):
            raise Exception('Configurateur introuvable : ' + script)
        subprocess.Popen(['powershell.exe', '-NoProfile', '-ExecutionPolicy',
                          'Bypass', '-STA', '-File', script])
    except Exception as erreur:
        erreur_c411('configuration', str(erreur))


def handler_c411_dashboard():
    try:
        cfg = lire_config_c411()
        shell_lancer('http://127.0.0.1:{0}/'.format(cfg['port']))
    except Exception as erreur:
        erreur_c411('tableau de bord', str(erreur))


def handler_c411_journaux():
    try:
        if os.path.isfile(C411_SERVICE_LOG):
            subprocess.Popen(['notepad.exe', C411_SERVICE_LOG])
        else:
            boite_message('Aucun journal C411 disponible pour le moment.',
                          'Ziskbit - C411', MB_OK, MB_ICONE_INFORMATION)
    except Exception as erreur:
        erreur_c411('journaux', str(erreur))


def ouvrir_journal():
    """$itemJournal.Add_Click et double-clic : notepad sur le journal."""
    subprocess.Popen(['notepad.exe', FICHIER_JOURNAL])


def handler_quitter():
    """$itemQuit.Add_Click du PS."""
    try:
        journaliser("Arret demande depuis l'icone")
        etat['quit'] = True
        arreter_minutiers()
        tray.supprimer()
    except Exception as erreur:
        journaliser("  -> ERREUR a l'arret : " + str(erreur))
    finally:
        user32.PostQuitMessage(0)


def handler_redemarrer():
    """Redémarrage complet : arrête les services, le panneau et le lanceur,
    puis relance tout via redemarrer_complet.py."""
    try:
        journaliser("Redemarrage complet demande depuis l'icone")
        etat['quit'] = True
        arreter_minutiers()
        tray.supprimer()
        try:
            kernel32.ReleaseMutex(h_mutex)
        except Exception:
            pass
        # Lance le script de redémarrage complet en arrière-plan
        script_redem = os.path.join(APPS, 'redemarrer_complet.py')
        if os.path.exists(script_redem):
            pythonw = obtenir_pythonw()
            subprocess.Popen([pythonw, script_redem],
                             creationflags=subprocess.CREATE_NO_WINDOW
                             if hasattr(subprocess, 'CREATE_NO_WINDOW') else 0)
        else:
            # Fallback : redémarrage du lanceur uniquement
            lance_silencieux = os.path.join(DOSSIER, 'lanceur', 'lance-silencieux.exe')
            if os.path.exists(lance_silencieux):
                subprocess.Popen([lance_silencieux, CHEMIN, '-Restart'])
            else:
                pythonw = obtenir_pythonw()
                if pythonw:
                    subprocess.Popen([pythonw, CHEMIN, '-Restart'])
        journaliser('Script de redemarrage lance')
    except Exception as erreur:
        journaliser('  -> ERREUR au redemarrage : ' + str(erreur))
    finally:
        user32.PostQuitMessage(0)


GESTIONNAIRES_MENU = {
    ID_CAMERA: handler_camera,
    ID_ECLAIRAGE: handler_eclairage,
    ID_CLIMAT: handler_climat,
    ID_MIDI: handler_midi,
    ID_COURS: handler_cours,
    ID_ECRANS: handler_ecrans,
    ID_C411_DEMARRER: handler_c411_demarrer,
    ID_C411_ARRETER: handler_c411_arreter,
    ID_C411_PAUSE: handler_c411_pause,
    ID_C411_REPRISE: handler_c411_reprise,
    ID_C411_RESTART: handler_c411_restart,
    ID_C411_GUI: handler_c411_gui,
    ID_C411_CONFIG: handler_c411_config,
    ID_C411_DASHBOARD: handler_c411_dashboard,
    ID_C411_JOURNAUX: handler_c411_journaux,
    ID_STOCKAGE: handler_stockage,
    ID_TEL_CONNECTER: lambda: telephone_disque('connecter'),
    ID_TEL_DECONNECTER: lambda: telephone_disque('deconnecter'),
    ID_TEL_STATUT: lambda: telephone_disque('statut'),
    ID_TEL_PARTAGE: lambda: telephone_disque('partager'),
    ID_PHOTOS_IMPORT: handler_photos_import,
    ID_TEL_ASSISTANT: handler_tel_assistant,
    ID_NFC_SERVEUR: handler_nfc_serveur,
    ID_NFC_TAGS: handler_tags_nfc,
    ID_NFC_ECRIRE: handler_ecrire_nfc,
    ID_NFC_GENERATEUR: handler_generateur,
    ID_CONFIGURATION: handler_configuration,
    ID_PANNEAU: handler_panneau,
    ID_GESTIONNAIRE: handler_gestionnaire_taches,
    ID_REDEMARRER: handler_redemarrer,
    ID_QUITTER: handler_quitter,
    ID_JOURNAL: ouvrir_journal,
}


def executer_commande_menu(identifiant):
    gestionnaire = GESTIONNAIRES_MENU.get(identifiant)
    if gestionnaire:
        gestionnaire()


# ============================================================
#  FENÊTRE CACHÉE, MINUTIERS ET BOUCLE DE MESSAGES
# ============================================================

def arreter_minutiers():
    """Équivalent des .Stop() de l'arrêt du PS."""
    for identifiant in (TIMER_SCAN, TIMER_UI, TIMER_LOG, TIMER_ALERT, TIMER_ICONE):
        user32.KillTimer(hwnd_principal, identifiant)
    for identifiant in list(rappels.keys()):
        user32.KillTimer(hwnd_principal, identifiant)
    rappels.clear()


def gerer_minutier(identifiant):
    if identifiant == TIMER_SCAN:
        # $timer.Add_Tick : Start-ScanDrives + Check-Floppies
        try:
            lancer_scan_disques()
            if not etat['en_traitement']:
                etat['en_traitement'] = True
                try:
                    verifier_disquettes()
                finally:
                    etat['en_traitement'] = False
        except Exception as erreur:
            journaliser('  -> ERREUR scan : ' + str(erreur))
    elif identifiant == TIMER_UI:
        # $uiTimer.Add_Tick : RAM globale + infobulle (lecture JSON à 500 ms)
        try:
            maj_infobulle()
        except Exception:
            pass
    elif identifiant == TIMER_ICONE:
        try:
            tick_icone()
        except Exception:
            pass

    elif identifiant == TIMER_LOG:
        # $logTimer.Add_Tick : heartbeat 60 s
        journaliser('Heartbeat | statut: {0} | RAM: {1}'.format(
            etat['statut'], etat['ram']))
    elif identifiant == TIMER_ALERT:
        tick_alertes_disques()
    elif identifiant in rappels:
        user32.KillTimer(hwnd_principal, identifiant)
        fonction = rappels.pop(identifiant, None)
        if fonction:
            fonction()


def tick_alertes_disques():
    """$alertTimer.Add_Tick du PS : alertes disques du service stockage
    (http://127.0.0.1:8415/donnees), seuil configurable, une alerte par
    disque."""
    try:
        donnees = requete_json('http://127.0.0.1:8415/donnees', delai=5)
        seuil_alerte = 95
        if donnees.get('seuil'):
            seuil_alerte = int(donnees['seuil'])
        for disque in donnees.get('disques', []):
            if int(disque['calc']) >= seuil_alerte and disque['chemin'] not in alertes_disques:
                alertes_disques[disque['chemin']] = True
                if notifications_actives('stockage'):
                    try:
                        tray.afficher_ballon(
                            'Ziskbit - Disque presque plein',
                            '{0} est a {1} % ({2})'.format(disque['nom'],
                                                           disque['calc'],
                                                           disque['txt']))
                    except Exception:
                        pass
    except Exception:
        pass


def surveiller_telephone():
    """Surveillance téléphone du PS : si apps/telephone-disque.ps1 ET
    telephone.json existent et surveillance=true dans telephone.json, lance
    ziskbit-services.py telephone via lance-silencieux.exe (service Python
    du processus fusionné)."""
    try:
        script_tel = os.path.join(APPS, 'telephone-disque.ps1')
        config_tel = os.path.join(APPS, 'telephone.json')
        surveiller = os.path.exists(script_tel)
        if surveiller and os.path.exists(config_tel):
            try:
                with open(config_tel, 'rb') as f:
                    donnees_tel = json.loads(decoder_comme_ps(f.read()))
                if 'surveillance' in donnees_tel:
                    surveiller = bool(donnees_tel['surveillance'])
            except Exception:
                pass
        if surveiller:
            lance_silencieux = os.path.join(DOSSIER, 'lanceur', 'lance-silencieux.exe')
            services_py = os.path.join(APPS, 'ziskbit-services.py')
            if os.path.exists(lance_silencieux):
                subprocess.Popen([lance_silencieux, services_py, 'telephone'])
            else:
                pythonw_tel = obtenir_pythonw()
                if pythonw_tel:
                    subprocess.Popen([pythonw_tel, services_py, 'telephone'])
            journaliser('Surveillance du telephone lancee (auto-montage + import '
                        'auto, service Python).')
    except Exception as erreur:
        journaliser('Surveillance telephone : ' + str(erreur))


def charger_camera_locale():
    """Bloc launch.cfg local du démarrage du PS : si le launch.cfg du
    dossier Ziskbit décrit une caméra IP, prépare la configuration."""
    try:
        chemin = os.path.join(DOSSIER, 'launch.cfg')
        if os.path.isfile(chemin):
            cfg = lire_cfg_simple(chemin)
            if cfg.get('type') and cfg['type'].lower() == 'ipcamera':
                titre = cfg.get('window_title') or 'IP Camera'
                largeur = int(cfg['width']) if re.fullmatch(r'\d+', cfg.get('width') or '') else 800
                hauteur = int(cfg['height']) if re.fullmatch(r'\d+', cfg.get('height') or '') else 600
                etat['camera_config'] = {
                    'Title': titre, 'Width': max(320, largeur),
                    'Height': max(192, hauteur),
                    'HasApp': bool(cfg.get('app') or cfg.get('stream_url')),
                    'StreamUrl': cfg.get('stream_url'), 'App': cfg.get('app'),
                    'Args': cfg.get('args')}
                etat['camera_racine'] = DOSSIER
                etat['camera_demarree'] = False
                menu_activer_camera()
                journaliser('Configuration caméra locale chargée')
    except Exception as erreur:
        journaliser('  -> configuration caméra locale : ' + str(erreur))


def fenetre_procedure(hwnd, message, wparam, lparam):
    """Procédure de la fenêtre cachée hôte de l'icône et des minutiers."""
    if message == WM_TIMER:
        gerer_minutier(wparam)
        return 0
    if message == WM_APP_TRAY:
        # Interactions souris sur l'icône (comportement du NotifyIcon PS).
        if lparam == WM_LBUTTONUP:
            # clic gauche : affiche le menu
            montrer_menu()
        elif lparam == WM_LBUTTONDBLCLK:
            # double-clic : ouvre le journal
            ouvrir_journal()
        elif lparam in (WM_RBUTTONUP, WM_CONTEXTMENU):
            # clic droit : le ContextMenuStrip du PS s'affiche nativement
            montrer_menu()
        return 0
    if message == WM_DESTROY:
        user32.PostQuitMessage(0)
        return 0
    return user32.DefWindowProcW(hwnd, message, wparam, lparam)


def boucle_messages():
    """Application.Run du PS."""
    msg = MSG()
    while True:
        retour = user32.GetMessageW(byref(msg), None, 0, 0)
        if retour <= 0:
            # 0 = WM_QUIT (arrêt propre), -1 = erreur GetMessage : le PS
            # bouclait sur Application.Run, on journalise pour le diagnostic.
            journaliser('Boucle de messages terminee (GetMessage=%s).' % retour)
            return
        user32.TranslateMessage(byref(msg))
        user32.DispatchMessageW(byref(msg))


# ============================================================
#  DÉMARRAGE
# ============================================================

def acquerir_mutex():
    """Mutex anti-doublon du PS. Renvoie le handle ou None si une autre
    instance tourne déjà (auquel cas on sort silencieusement, exit 0).

    Attente de 15 s quand on vient d'un Redémarrer (le temps que
    l'ancienne instance libère le mutex), vérification immédiate sinon.
    """
    global h_mutex
    h_mutex = kernel32.CreateMutexW(None, False, NOM_MUTEX)
    attente = 15000 if etat['redemarrage'] else 0
    resultat = kernel32.WaitForSingleObject(h_mutex, attente)
    # WAIT_OBJECT_0 = 0 : acquis ; WAIT_ABANDONED = 0x80 : équivalent de
    # l'AbandonedMutexException du PS, on considère le mutex obtenu.
    if resultat in (0, 0x80):
        return h_mutex
    return None


def demarrer():
    """Point d'entrée : séquence de démarrage du PS (bloc try final)."""
    global tray

    etat['redemarrage'] = any(a.lower() in ('-restart', '--restart', '/restart')
                              for a in sys.argv[1:])

    # Mutex anti-doublon : l'ancien lanceur PS et celui-ci ne cohabitent
    # jamais, et le skin qui lance le lanceur ne crée pas de doublon.
    if acquerir_mutex() is None:
        return  # exit 0, comme le PS

    # --- Fenêtre cachée hôte de l'icône ---
    global hwnd_principal

    class ClasseFenetre(Structure):
        _fields_ = [('style', wintypes.UINT), ('lpfnWndProc', WNDPROC),
                    ('cbClsExtra', ctypes.c_int), ('cbWndExtra', ctypes.c_int),
                    ('hInstance', wintypes.HINSTANCE), ('hIcon', wintypes.HICON),
                    ('hCursor', wintypes.HANDLE),
                    ('hbrBackground', wintypes.HBRUSH),
                    ('lpszMenuName', wintypes.LPCWSTR),
                    ('lpszClassName', wintypes.LPCWSTR)]

    procedure_reference = WNDPROC(fenetre_procedure)  # garde une référence
    classe = ClasseFenetre()
    classe.style = 0
    classe.lpfnWndProc = procedure_reference
    classe.hInstance = kernel32.GetModuleHandleW(None)
    classe.lpszClassName = 'ZiskbitLauncherTray'
    user32.RegisterClassW(byref(classe))
    hwnd_principal = user32.CreateWindowExW(
        0, 'ZiskbitLauncherTray', 'Ziskbit lanceur', 0, 0, 0, 0, 0,
        None, None, classe.hInstance, None)

    construire_menu()

    # --- Icône (dessinée, comme New-ZiskbitIcon) ---
    hicon = creer_icone_ziskbit()
    if not hicon:
        hicon = user32.LoadIconW(None, 32512)  # IDI_APPLICATION
    tray = IconeTray(hwnd_principal, hicon)

    try:
        charger_camera_locale()

        journaliser('=== Demarrage du Lanceur ===')
        if etat['redemarrage']:
            journaliser('Redemarrage demande depuis le menu.')
        journaliser('Dossier Ziskbit : ' + DOSSIER)
        import platform
        journaliser('Windows {0} - Python {1}'.format(platform.version(),
                                                      platform.python_version()))
        pythonw_demarrage = obtenir_pythonw()
        if pythonw_demarrage:
            journaliser('Python des volets : ' + pythonw_demarrage)
        else:
            journaliser("ATTENTION : pythonw.exe introuvable, les volets ne "
                        "pourront pas s ouvrir.")
        journaliser_nouvelle_maj()
        journaliser('Lanceur demarre')

        # $notify.Visible = $true
        tray.ajouter()

        # Premier passage (le scan n'a pas encore tourné : no-op, comme le PS)
        verifier_disquettes()

        # --- Minuteurs ---
        user32.SetTimer(hwnd_principal, TIMER_SCAN, 1000, None)
        user32.SetTimer(hwnd_principal, TIMER_UI, 500, None)
        user32.SetTimer(hwnd_principal, TIMER_ICONE, 350, None)
        user32.SetTimer(hwnd_principal, TIMER_LOG, 60000, None)

        # --- Téléphone : surveillance (service Python) ---
        surveiller_telephone()

        # --- Alertes disques ---
        user32.SetTimer(hwnd_principal, TIMER_ALERT, 300000, None)

        # --- Boucle de messages ---
        boucle_messages()
    finally:
        # Nettoyage du finally du PS
        etat['quit'] = True
        try:
            arreter_minutiers()
        except Exception:
            pass
        try:
            tray.supprimer()
        except Exception:
            pass
        try:
            user32.DestroyWindow(hwnd_principal)
        except Exception:
            pass
        try:
            kernel32.ReleaseMutex(h_mutex)
        except Exception:
            pass
        try:
            kernel32.CloseHandle(h_mutex)
        except Exception:
            pass


if __name__ == '__main__':
    demarrer()
