"""Lecture sans fenêtre d'un fichier WAV ou MP3 pour les actions MIDI.

Ce script est lancé par midi-nexus.py ou surcouche.py dans un processus
distinct : Windows Media Player reste ainsi responsable du décodage, y compris
pour les MP3, et les services ne dépendent pas d'un lecteur externe.
"""

import ctypes
import hashlib
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

EXTENSIONS_AUDIO = {".wav", ".mp3"}
DUREE_MAX_SECOURS = 300.0
DELAI_LANCEMENT_AUDIO = 2.0
_DERNIERS_LANCEMENTS = {}
_VERROU_LANCEMENT = threading.Lock()


def _normaliser_volume(valeur):
    """Volume WMP borné à 0–100 ; 100 par défaut si la valeur est invalide."""
    try:
        return max(0, min(100, int(round(float(valeur)))))
    except (TypeError, ValueError):
        return 100


def journaliser(message):
    """Journal technique discret ; aucune exception brute à l'écran."""
    try:
        dossier = Path(os.environ.get("TEMP", str(Path.home())))
        with (dossier / "ziskbit-audio.log").open("a", encoding="utf-8") as flux:
            flux.write("%s  %s\n" % (time.strftime("%d/%m/%Y %H:%M:%S"), message))
    except OSError:
        pass


def lancer_fichier(cible, delai=DELAI_LANCEMENT_AUDIO, volume=100):
    """Lance un WAV/MP3 avec un volume de 0 à 100.

    Retourne None si l'anti-rebond le bloque. Le délai est mémorisé par chemin
    normalisé dans ce processus ; le mutex Windows complète la protection entre
    les services.
    """
    chemin = Path(cible).expanduser()
    if chemin.suffix.lower() not in EXTENSIONS_AUDIO:
        raise ValueError("Le fichier audio doit être au format .wav ou .mp3.")
    chemin = chemin.resolve()
    if not chemin.is_file():
        raise FileNotFoundError("Fichier audio introuvable : %s" % chemin)
    cle = os.path.normcase(str(chemin))
    volume = _normaliser_volume(volume)
    with _VERROU_LANCEMENT:
        maintenant = time.monotonic()
        if maintenant - _DERNIERS_LANCEMENTS.get(cle, 0.0) < delai:
            return None
        commande = [
            sys.executable or "pythonw.exe",
            str(Path(__file__).resolve()), str(chemin), str(volume),
        ]
        subprocess.Popen(
            commande, close_fds=True, cwd=str(chemin.parent),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        _DERNIERS_LANCEMENTS[cle] = maintenant
    return True


def _verrou_fichier(chemin):
    """Mutex Windows propre à ce fichier, ou False si déjà en lecture."""
    if os.name != "nt":
        return None
    empreinte = hashlib.sha256(
        os.path.normcase(str(chemin)).encode("utf-8")).hexdigest()[:20]
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.argtypes = [
        ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.GetLastError.restype = ctypes.c_ulong
    handle = kernel32.CreateMutexW(
        None, False, "Local\\ZiskbitAudio_" + empreinte)
    if not handle:
        raise OSError("impossible de créer le verrou audio")
    if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        kernel32.CloseHandle(handle)
        return False
    return handle


def jouer(chemin, volume=100):
    """Joue un fichier avec WMP au volume demandé (0–100)."""
    verrou = _verrou_fichier(chemin)
    if verrou is False:
        return False
    if os.name != "nt":
        raise RuntimeError("La lecture audio Windows Media Player nécessite Windows.")

    import pythoncom
    import win32com.client

    com_initialise = False
    wmp = None
    try:
        pythoncom.CoInitialize()
        com_initialise = True
        wmp = win32com.client.Dispatch("WMPlayer.OCX.7")
        wmp.settings.autoStart = False
        wmp.settings.mute = False
        wmp.settings.volume = _normaliser_volume(volume)
        wmp.URL = str(chemin)
        wmp.controls.play()

        debut = time.monotonic()
        duree = 0.0
        while True:
            # WMP a besoin de ce pompage pour ouvrir le média et avancer.
            pythoncom.PumpWaitingMessages()
            ecoule = time.monotonic() - debut
            if not duree:
                try:
                    duree = max(0.0, float(wmp.currentMedia.duration))
                except Exception:
                    pass
            etat = wmp.playState
            if duree and ecoule >= duree + 1.0:
                break
            # Laisse WMP ouvrir un fichier long avant de conclure à un arrêt.
            if ecoule > 3.0 and etat in (0, 1, 8):
                break
            if ecoule > 5.0 and not duree and etat not in (3, 6, 7, 9):
                break
            if ecoule > DUREE_MAX_SECOURS and not duree:
                break
            time.sleep(0.05)
        return True
    finally:
        if wmp is not None:
            try:
                wmp.controls.stop()
            except Exception:
                pass
            try:
                wmp.close()
            except Exception:
                pass
        if verrou:
            try:
                ctypes.windll.kernel32.CloseHandle(verrou)
            except Exception:
                pass
        if com_initialise:
            pythoncom.CoUninitialize()


def main():
    if len(sys.argv) not in (2, 3):
        return 2
    chemin = Path(sys.argv[1]).expanduser()
    volume = _normaliser_volume(sys.argv[2]) if len(sys.argv) == 3 else 100
    try:
        chemin = chemin.resolve()
    except OSError:
        return 2
    if chemin.suffix.lower() not in EXTENSIONS_AUDIO or not chemin.is_file():
        journaliser("Fichier audio absent ou format non pris en charge : %s" % chemin)
        return 2
    try:
        jouer(chemin, volume)
    except Exception as exc:
        journaliser("Lecture audio impossible (%s) : %s" % (
            type(exc).__name__, exc))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
