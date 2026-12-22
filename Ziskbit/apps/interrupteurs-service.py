# -*- coding: utf-8 -*-
"""Service autonome de surveillance des interrupteurs sans fil Tuya (24/7).

Extraction du moniteur du volet Éclairage : il tourne en permanence, même
fenêtre fermée, et exécute les actions configurées sur les lampes.

- Surveillance : polling du cloud Tuya (category « wxkg ») via
  ``tuya_buttons.ButtonMonitor`` (toutes les 5 s).
- Actions : clic simple / double-clic / appui long → toggle, on/off,
  extinction générale, rampe de luminosité, dégradé de couleur
  (``button_actions``).
- Configuration : ``~/tuya/lampe_gui_config.json`` (même fichier que le
  volet Éclairage) : ``enabled_buttons``, ``button_actions``,
  ``button_targets``, ``button_transition_seconds``, ``enabled_lamps``,
  ``rooms_by_lamp``.
- Clés cloud : ``~/tuya/tinytuya.json`` (jamais commitées).

Lancement   : pythonw apps\\interrupteurs-service.py
Statut      : python apps\\interrupteurs-service.py --statut
Verrou      : ~/tuya/interrupteurs-service.lock (PID) — le volet Éclairage
ne lance pas son propre moniteur quand ce service tourne (et inversement,
poser ``"button_monitor_mode": "service"`` dans lampe_gui_config.json
désactive le moniteur du volet, utile quand le service tourne sur une
autre machine, ex. le PC serveur).
"""

import ctypes
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import button_actions  # noqa: E402
import lampe as core  # noqa: E402
import tuya_buttons  # noqa: E402

TUYA_DIR = Path(core.TUYA_DIR)
FICHIER_CONFIG = TUYA_DIR / "lampe_gui_config.json"
FICHIER_VERROU = TUYA_DIR / "interrupteurs-service.lock"
FICHIER_LOG = TUYA_DIR / "interrupteurs-service.log"


def journaliser(message):
    ligne = "[{}] {}".format(time.strftime("%Y-%m-%d %H:%M:%S"), message)
    print(ligne)
    try:
        TUYA_DIR.mkdir(parents=True, exist_ok=True)
        with open(FICHIER_LOG, "a", encoding="utf-8") as f:
            f.write(ligne + "\n")
    except OSError:
        pass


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


def verifier_instance_unique():
    """Verrou atomique : refuse les doublons et le mode sans verrou."""
    try:
        TUYA_DIR.mkdir(parents=True, exist_ok=True)
        if FICHIER_VERROU.exists():
            try:
                ancien = int(FICHIER_VERROU.read_text(encoding="ascii").strip())
            except (OSError, ValueError):
                ancien = 0
            if ancien != os.getpid() and pid_vivant(ancien):
                return False
            # Verrou obsolète : on le retire avant une création atomique.
            try:
                FICHIER_VERROU.unlink()
            except FileNotFoundError:
                pass
        descripteur = os.open(str(FICHIER_VERROU),
                              os.O_WRONLY | os.O_CREAT | os.O_EXCL)
        with os.fdopen(descripteur, "w", encoding="ascii") as f:
            f.write(str(os.getpid()))
        return True
    except FileExistsError:
        return False
    except OSError as exc:
        journaliser("Verrou indisponible, service non démarré : {}".format(exc))
        return False


def retirer_verrou():
    try:
        if FICHIER_VERROU.exists():
            if FICHIER_VERROU.read_text(encoding="ascii").strip() == str(os.getpid()):
                FICHIER_VERROU.unlink()
    except OSError:
        pass


# ---------------------------------------------------------------------
#  Configuration et lampes (miroir du volet Éclairage)
# ---------------------------------------------------------------------

def charger_config():
    try:
        data = json.loads(FICHIER_CONFIG.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def normaliser_piece(nom):
    """Extrait la pièce d'un nom (« interrupteur salon » -> « salon »)."""
    import re
    texte = str(nom or "").strip().lower()
    for mot in ("interrupteur", "ampoule", "lumiere", "lumière", "lantern"):
        texte = re.sub(r"\b" + mot + r"\b", "", texte)
    return re.sub(r"\s+", " ", texte).strip()


def lamp_key(lamp):
    lamp_type = lamp.get("type")
    if lamp_type == "cloud":
        return "cloud|{}".format(lamp.get("device_id", "").strip())
    if lamp_type == "openrgb":
        return "openrgb|{}".format(lamp.get("name", "").strip())
    return "{}|{}".format(lamp.get("name", "").strip(), lamp.get("ip", "").strip())


def cle_protocole(lamp):
    lamp_type = lamp.get("type")
    if lamp_type == "cloud":
        return "cloud:" + lamp.get("device_id", "").strip()
    if lamp_type == "openrgb":
        return "openrgb:" + lamp.get("name", "").strip()
    return lamp.get("ip") or "tuya:" + lamp.get("name", "").strip()


def room_for(lamp, cfg):
    mapping = cfg.get("rooms_by_lamp", {})
    return mapping.get(lamp_key(lamp), mapping.get(lamp["name"], "Salon"))


def construire_items(cfg):
    """Lampes actives + devices, comme _reconstruire_items du volet."""
    try:
        lamps = core.load_lamps()
    except Exception as exc:
        journaliser("Lampes : {}".format(exc))
        lamps = []
    active_keys = {lamp_key(lamp) for lamp in lamps}
    enabled_keys = set(cfg.get("enabled_lamps", []))
    candidates = []
    try:
        raw = json.loads(Path(core.DEVICES_FILE).read_text(encoding="utf-8"))
        rows = raw.get("devices", []) if isinstance(raw, dict) else raw
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            name, ip = str(row.get("name", "")).strip(), str(row.get("ip", "")).strip()
            if name and row.get("id") and row.get("key"):
                candidates.append(dict(row, name=name, ip=ip))
    except Exception:
        pass
    try:
        for d in core.cloud_devices(("dj",)):
            candidates.append({"name": d["name"], "device_id": d["id"],
                               "type": "cloud", "category": d["category"]})
    except Exception as exc:
        journaliser("Inventaire cloud lampes : {}".format(exc))
    for candidate in candidates:
        key = lamp_key(candidate)
        if key in enabled_keys and key not in active_keys:
            lamps.append(candidate)
            active_keys.add(key)

    protocols = core.load_protocols()
    items = []
    for lamp in lamps:
        lamp_type = lamp.get("type")
        device = None
        try:
            if lamp_type in ("openrgb", "cloud"):
                device = core.new_device(lamp, 0, lamp_type)
            else:
                proto = protocols.get(cle_protocole(lamp))
                if proto:
                    device = core.new_device(lamp, proto["version"], proto["dev_type"])
        except Exception as exc:
            journaliser("Device {} : {}".format(lamp.get("name", "?"), exc))
        items.append({"lamp": lamp, "device": device})
    return items


def inventaire_boutons():
    """Interrupteurs cloud (category « wxkg »), comme le volet."""
    devices = core.cloud_devices(("wxkg",))
    return [{"name": d["name"], "device_id": d["id"], "type": "wxkg"}
            for d in devices]


def actions_bouton(cfg, device_id):
    config = cfg.get("button_actions", {}).get(device_id, {})
    actions = {}
    for event, _label in button_actions.EVENT_DEFINITIONS:
        valeur = config.get(event, button_actions.DEFAULT_ACTIONS[event])
        actions[event] = valeur if valeur in button_actions.ACTION_LABELS else "none"
    return actions


def indices_cible(bouton, items, cfg):
    """Lampes de la pièce choisie ou déduite du nom du bouton."""
    cible = cfg.get("button_targets", {}).get(bouton["device_id"], "auto")
    if str(cible).casefold() not in ("", "auto"):
        return [i for i in range(len(items))
                if str(room_for(items[i]["lamp"], cfg)).casefold() == str(cible).casefold()]
    piece = normaliser_piece(bouton["name"])
    indices = [i for i in range(len(items))
               if normaliser_piece(items[i]["lamp"].get("name", "")) == piece]
    if not indices:
        indices = [i for i in range(len(items))
                   if normaliser_piece(room_for(items[i]["lamp"], cfg)) == piece]
    return indices


def executer_action(bouton, event, items, cfg):
    """Exécute l'action configurée (miroir headless de _executer_action_bouton)."""
    action = actions_bouton(cfg, bouton["device_id"]).get(event, "none")
    if action == "none":
        return
    if action == "off_all":
        for item in items:
            device = item["device"]
            if device is None:
                continue
            try:
                device.turn_off()
            except Exception as exc:
                journaliser("Extinction {} : {}".format(item["lamp"].get("name", "?"), exc))
        journaliser("Interrupteur '{}' : extinction générale".format(bouton["name"]))
        return
    cibles = indices_cible(bouton, items, cfg)
    if not cibles:
        journaliser("Interrupteur '{}' : aucune lampe pour la cible".format(bouton["name"]))
        return
    duree = button_actions.duree_valide(cfg.get("button_transition_seconds", 4.0))
    for index in cibles:
        item = items[index]
        device = item["device"]
        if device is None:
            continue
        nom = item["lamp"].get("name", "?")
        try:
            if action in ("on", "off"):
                if action == "on":
                    device.turn_on()
                else:
                    device.turn_off()
            elif action == "toggle":
                if core.is_on(device):
                    device.turn_off()
                else:
                    device.turn_on()
            elif action in ("brightness_up", "brightness_down"):
                etapes = 6 if item["lamp"].get("type") == "cloud" else 24
                button_actions.rampe_luminosite(
                    device, "up" if action == "brightness_up" else "down", duree, etapes=etapes)
            elif action == "colour_gradient":
                etapes = 6 if item["lamp"].get("type") == "cloud" else 36
                button_actions.degrade_couleur(device, duree, etapes=etapes, luminosite=70)
        except Exception as exc:
            journaliser("Action {} sur {} : {}".format(action, nom, exc))
    journaliser("Interrupteur '{}' : {} -> {}".format(
        bouton["name"], event, button_actions.label_action(action)))


# ---------------------------------------------------------------------
#  Boucle principale
# ---------------------------------------------------------------------

def main():
    if "--statut" in sys.argv:
        try:
            pid = int(FICHIER_VERROU.read_text(encoding="ascii").strip())
        except (OSError, ValueError):
            pid = 0
        print("ACTIF" if pid_vivant(pid) else "INACTIF")
        return
    if not verifier_instance_unique():
        journaliser("Déjà en cours : instance doublon fermée.")
        return
    try:
        cfg = charger_config()
        actives = set(cfg.get("enabled_buttons", []))
        try:
            boutons = [b for b in inventaire_boutons() if b["device_id"] in actives]
        except Exception as exc:
            journaliser("Inventaire cloud interrupteurs : {}".format(exc))
            boutons = []
        if not boutons:
            journaliser("Aucun interrupteur activé (enabled_buttons dans {}). Sortie.".format(
                FICHIER_CONFIG))
            return
        items = construire_items(cfg)
        journaliser("Surveillance de {} interrupteur(s), {} lampe(s).".format(
            len(boutons), len(items)))

        pool = ThreadPoolExecutor(max_workers=2)
        etat = {"boutons": boutons, "items": items,
                "actifs": actives, "lamps": set(cfg.get("enabled_lamps", []))}

        def on_event(nom, device_id, action):
            if action == "press":
                action = "long_press"
            if action not in dict(button_actions.EVENT_DEFINITIONS):
                return
            bouton = next((b for b in etat["boutons"] if b["device_id"] == device_id),
                          {"device_id": device_id, "name": nom or device_id})
            # Recharge la config à chaque événement : les modifications
            # faites depuis un autre poste (config réseau partagée) sont
            # prises en compte sans redémarrer le service.
            pool.submit(executer_action, bouton, action, etat["items"], charger_config())

        def moniteur_neuf():
            return tuya_buttons.ButtonMonitor(
                etat["boutons"], on_event=on_event,
                on_error=lambda msg: journaliser("Cloud : {}".format(msg)))

        moniteur = moniteur_neuf()
        moniteur.demarrer()
        try:
            dernier_controle = time.time()
            while moniteur.actif:
                time.sleep(1.0)
                if time.time() - dernier_controle < 15:
                    continue
                dernier_controle = time.time()
                cfg_frais = charger_config()
                actifs = set(cfg_frais.get("enabled_buttons", []))
                lamps = set(cfg_frais.get("enabled_lamps", []))
                if actifs != etat["actifs"] or lamps != etat["lamps"]:
                    journaliser("Configuration modifiée : rechargement.")
                    etat["actifs"] = actifs
                    etat["lamps"] = lamps
                    try:
                        etat["boutons"] = [b for b in inventaire_boutons()
                                           if b["device_id"] in actifs]
                    except Exception as exc:
                        journaliser("Inventaire cloud interrupteurs : {}".format(exc))
                    etat["items"] = construire_items(cfg_frais)
                    moniteur.arreter()
                    moniteur = moniteur_neuf()
                    moniteur.demarrer()
        except KeyboardInterrupt:
            pass
        finally:
            moniteur.arreter()
            pool.shutdown(wait=False, cancel_futures=True)
            journaliser("Service arrêté.")
    finally:
        retirer_verrou()


if __name__ == "__main__":
    main()
