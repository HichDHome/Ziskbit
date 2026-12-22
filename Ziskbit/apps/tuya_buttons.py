# -*- coding: utf-8 -*-
"""Surveillance des interrupteurs sans fil Tuya (category « wxkg »).

Polling de ``Cloud.getdevicelog`` avec dédoublonnage par (event_id,
event_time). Chaque evenement est transmis a un callback :

    on_event(button_name, button_id, action)

où ``action`` vaut « single_click », « double_click » ou « long_press ».
L'ancienne valeur « press » est normalisée en « long_press ».

Configuration : les cles API cloud sont lues dans
``%USERPROFILE%\\tuya\\tinytuya.json`` (jamais committees).
"""

import os
import threading
import time

from tinytuya import Cloud

TUYA_DIR = os.environ.get("ZISKBIT_TUYA_DIR") or os.path.join(os.path.expanduser("~"), "tuya")
CLOUD_CONFIG = os.path.join(TUYA_DIR, "tinytuya.json")
SERVICE_LOCK = os.path.join(TUYA_DIR, "interrupteurs-service.lock")


def service_actif():
    """Vrai si le service autonome des interrupteurs tourne (verrou PID vivant).

    Le volet Éclairage s'en sert pour ne pas lancer un second moniteur :
    les actions d'un même appui partiraient sinon en double.
    """
    try:
        with open(SERVICE_LOCK, encoding="ascii") as f:
            pid = int(f.read().strip())
    except (OSError, ValueError):
        return False
    if pid <= 0 or pid == os.getpid():
        return False
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if handle:
            kernel32.CloseHandle(handle)
            return True
    except Exception:
        pass
    return False

POLL_INTERVAL = 5.0      # secondes entre deux lectures de logs
LOG_SIZE = 20            # nombre de logs recus a chaque poll


class ButtonMonitor:
    """Surveille un ensemble de boutons Tuya cloud et emet les evenements."""

    def __init__(self, buttons, on_event, on_error=None):
        """buttons : liste de dicts {"name", "device_id"}.
        on_event(nom, device_id, action) : callback appele dans le thread
        de surveillance (arapper via ``root.after`` cote UI).
        on_error(message) : callback en cas d'erreur cloud.
        """
        self.buttons = list(buttons)
        self.on_event = on_event
        self.on_error = on_error
        self._cloud = None
        self._seen = set()       # (device_id, event_id, event_time)
        self._stop = threading.Event()
        self._thread = None
        self._initialized = set()  # device_id deja initialises (pas de replay)

    def _client(self):
        if self._cloud is None:
            self._cloud = Cloud(configFile=CLOUD_CONFIG)
        return self._cloud

    def demarrer(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._boucle, daemon=True)
        self._thread.start()

    def arreter(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    @property
    def actif(self):
        return self._thread is not None and self._thread.is_alive()

    def _boucle(self):
        # Premier passage : on memorise les logs existants sans les emettre
        # (evite de rejouer tout l'historique au demarrage).
        for button in self.buttons:
            self._initialiser_button(button)
        while not self._stop.is_set():
            for button in self.buttons:
                if self._stop.is_set():
                    break
                self._poll_button(button)
            self._stop.wait(POLL_INTERVAL)

    def _initialiser_button(self, button):
        device_id = button["device_id"]
        try:
            logs = self._client().getdevicelog(device_id, size=LOG_SIZE)
            rows = (logs.get("result") or {}).get("logs") or []
            for row in rows:
                if not isinstance(row, dict):
                    continue
                key = (device_id, row.get("event_id"), row.get("event_time"))
                self._seen.add(key)
            self._initialized.add(device_id)
        except Exception as exc:
            if self.on_error:
                self.on_error("Initialisation {} : {}".format(button.get("name", device_id), exc))

    def _poll_button(self, button):
        device_id = button["device_id"]
        if device_id not in self._initialized:
            self._initialiser_button(button)
            return
        try:
            logs = self._client().getdevicelog(device_id, size=LOG_SIZE)
        except Exception as exc:
            if self.on_error:
                self.on_error("{} : {}".format(button.get("name", device_id), exc))
            return
        rows = (logs.get("result") or {}).get("logs") or []
        nouveaux = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            if row.get("code") != "switch_mode1":
                continue
            key = (device_id, row.get("event_id"), row.get("event_time"))
            if key in self._seen:
                continue
            self._seen.add(key)
            nouveaux.append(row)
        # Les logs sont renvoyes du plus recent au plus ancien :
        # on replay dans l'ordre chronologique.
        for row in reversed(nouveaux):
            action = row.get("value", "")
            if action == "press":
                action = "long_press"
            if action in ("single_click", "double_click", "long_press"):
                self.on_event(button.get("name", device_id), device_id, action)
