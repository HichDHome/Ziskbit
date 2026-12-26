# -*- coding: utf-8 -*-
"""Export neutre, versionné et en lecture seule de la configuration d’éclairage.

Ce module ne charge aucun moteur Ziskbit/Tuya/MIDI et n’effectue aucun accès
réseau. Il ne recopie pas les identifiants Tuya, les clés, les adresses IP ou
les cibles libres des actions MIDI : les références sont converties en IDs
neutres ou masquées. Les fichiers sources ne sont jamais modifiés.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
from collections import Counter
from datetime import datetime
from pathlib import Path

try:
    from .inventaire_eclairage import construire_sources, sha256_fichier
except ImportError:  # Exécution directe : python Ziskbit/apps/export_eclairage.py
    from inventaire_eclairage import construire_sources, sha256_fichier


FORMAT_EXPORT = "ziskbit-eclairage-export-neutre"
FORMAT_RAPPORT = "ziskbit-eclairage-rapport-neutre"
VERSION_EXPORT = 1
SOURCES_PHASE1 = (
    "tuya_devices",
    "tuya_lampes",
    "tuya_lampe_gui_config",
    "ziskbit_preferences_eclairage",
    "ziskbit_midi_deck",
    "ziskbit_ambilight",
)
EVENTS_INTERRUPTEURS = ("single_click", "double_click", "long_press")
ACTIONS_DEFAUT = {
    "single_click": "toggle",
    "double_click": "off_all",
    "long_press": "brightness_down",
}
ACTIONS_INTERRUPTEURS = {
    "none", "toggle", "on", "off", "off_all", "colour_gradient",
    "brightness_up", "brightness_down", "brightness_toggle",
    "brightness_toggle_direct", "night_mode", "day_night_toggle",
    "brightness_toggle_slow",
}
PARAMETRES_LAMPE = ("luminosite", "temperature", "couleur", "saturation", "onoff")
TYPES_MIDI = {
    "none", "launch_exe", "launch_cfg", "disquette", "audio", "url",
    "hotkey", "commande", "voicemeeter", "obs", "lampe",
}


def _texte(valeur, defaut=""):
    if valeur is None:
        return defaut
    return str(valeur).strip()


def _dict(valeur):
    return valeur if isinstance(valeur, dict) else {}


def _list(valeur):
    return valeur if isinstance(valeur, list) else []


def _nombre(valeur, defaut, minimum, maximum, entier=False):
    try:
        nombre = float(str(valeur).replace(",", "."))
        nombre = max(minimum, min(maximum, nombre))
        return int(round(nombre)) if entier else nombre
    except (TypeError, ValueError):
        return defaut


def _ip_valide(valeur):
    try:
        ipaddress.ip_address(_texte(valeur))
        return True
    except ValueError:
        return False


def _lire_json(chemin: Path):
    if not chemin.is_file():
        return None, "absent"
    try:
        return json.loads(chemin.read_text(encoding="utf-8-sig")), "ok"
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None, "echec"


def _cle_lampe(lamp):
    """Clé technique interne, jamais copiée dans l’export."""
    type_lampe = _texte(lamp.get("type")).lower()
    nom = _texte(lamp.get("name"))
    if type_lampe == "cloud":
        return "cloud|" + _texte(lamp.get("device_id"))
    if type_lampe == "openrgb":
        return "openrgb|" + nom
    return nom + "|" + _texte(lamp.get("ip"))


def _normaliser_lampes(lampes, devices, gui):
    records = []
    infos = {
        "entrees_invalides": 0,
        "doublons": [],
        "non_resolus": [],
        "enabled_non_resolus": 0,
    }
    lignes_devices = _list(devices) if isinstance(devices, list) else _list(_dict(devices).get("devices"))
    devices_par_nom = {}
    for row in lignes_devices:
        if isinstance(row, dict) and _texte(row.get("name")):
            devices_par_nom.setdefault(_texte(row.get("name")).casefold(), []).append(row)

    noms_affiches = _dict(gui.get("lamp_names"))
    pieces_par_lampe = _dict(gui.get("rooms_by_lamp"))
    for index, lamp in enumerate(_list(lampes)):
        if not isinstance(lamp, dict) or not _texte(lamp.get("name")):
            infos["entrees_invalides"] += 1
            continue
        nom = _texte(lamp.get("name"))
        type_lampe = _texte(lamp.get("type")).lower() or "local"
        if type_lampe not in ("local", "cloud", "openrgb"):
            type_lampe = "local"
        cle = _cle_lampe(lamp)
        nom_affiche = _texte(noms_affiches.get(cle) or noms_affiches.get(nom) or nom)
        piece = _texte(pieces_par_lampe.get(cle) or pieces_par_lampe.get(nom) or "Salon") or "Salon"
        resolution = "configuration_conservee"
        if type_lampe == "local":
            candidats = [
                row for row in devices_par_nom.get(nom.casefold(), [])
                if row.get("id") and row.get("key") and _ip_valide(row.get("ip"))
            ]
            if len(candidats) == 1:
                resolution = "local_resolu"
            elif len(candidats) > 1:
                resolution = "local_ambigu"
            else:
                resolution = "local_non_resolu"
        elif type_lampe == "cloud":
            # Aucun appel cloud : la configuration est conservée, non validée en ligne.
            resolution = "cloud_non_verifie"
        else:
            resolution = "openrgb_configuration"
        records.append({
            "_cle": cle,
            "_nom": nom,
            "nom": nom_affiche,
            "nom_technique": nom,
            "piece": piece,
            "type": type_lampe,
            "resolution": resolution,
        })

    comptes = Counter((r["type"], r["_nom"].casefold()) for r in records)
    for record in records:
        record["doublon"] = comptes[(record["type"], record["_nom"].casefold())] > 1
    records.sort(key=lambda r: (
        r["type"], r["_nom"].casefold(), r["piece"].casefold(),
        r["nom"].casefold(), r["_cle"],
    ))
    for index, record in enumerate(records, 1):
        record["id"] = "app-{:03d}".format(index)

    vus = set()
    for record in records:
        cle = (record["type"], record["_nom"].casefold())
        if comptes[cle] > 1 and cle not in vus:
            infos["doublons"].append({
                "type": record["type"], "nom": record["_nom"],
                "occurrences": comptes[cle],
            })
            vus.add(cle)
        if record["resolution"] in ("local_non_resolu", "local_ambigu"):
            infos["non_resolus"].append({"id": record["id"], "resolution": record["resolution"]})

    enabled = {_texte(v) for v in _list(gui.get("enabled_lamps")) if _texte(v)}
    connues = {r["_cle"] for r in records}
    infos["enabled_non_resolus"] = len(enabled - connues)
    return records, infos


def _normaliser_pieces(gui):
    rooms = {"Salon"}
    for room in _list(gui.get("rooms")):
        if _texte(room):
            rooms.add(_texte(room))
    for field in ("rooms_by_lamp", "button_targets"):
        for value in _dict(gui.get(field)).values():
            texte = _texte(value)
            if texte and texte.casefold() not in ("auto", ""):
                rooms.add(texte)

    etages = []
    for entry in _list(gui.get("etages")):
        if isinstance(entry, str):
            nom, pieces = _texte(entry), []
        elif isinstance(entry, dict):
            nom = _texte(entry.get("nom") or entry.get("name"))
            pieces = _list(entry.get("pieces"))
        else:
            continue
        if not nom:
            continue
        existants = next((e for e in etages if e["nom"].casefold() == nom.casefold()), None)
        if existants is None:
            existants = {"nom": nom, "pieces": []}
            etages.append(existants)
        for piece in pieces:
            piece = _texte(piece)
            if piece:
                rooms.add(piece)
                if piece.casefold() not in {p.casefold() for p in existants["pieces"]}:
                    existants["pieces"].append(piece)

    attribuees = {p.casefold() for e in etages for p in e["pieces"]}
    manquantes = sorted((r for r in rooms if r.casefold() not in attribuees), key=str.casefold)
    if manquantes:
        target = next((e for e in etages if e["nom"].casefold() == "sans étage"), None)
        if target is None:
            target = {"nom": "Sans étage", "pieces": []}
            etages.append(target)
        target["pieces"].extend(manquantes)
    etages.sort(key=lambda e: e["nom"].casefold())
    return sorted(rooms, key=str.casefold), etages


def _normaliser_interrupteurs(gui):
    enabled = {_texte(v) for v in _list(gui.get("enabled_buttons")) if _texte(v)}
    raw_ids = set(enabled)
    for field in ("button_actions", "button_targets", "button_gateways"):
        raw_ids.update(str(k) for k in _dict(gui.get(field)).keys() if str(k))
    actions_par_id = _dict(gui.get("button_actions"))
    cibles_par_id = _dict(gui.get("button_targets"))
    records = []
    for index, raw_id in enumerate(sorted(raw_ids, key=str.casefold), 1):
        config = _dict(actions_par_id.get(raw_id))
        actions = {}
        for event in EVENTS_INTERRUPTEURS:
            value = _texte(config.get(event, ACTIONS_DEFAUT[event])).lower()
            actions[event] = value if value in ACTIONS_INTERRUPTEURS else "none"
        cible = _texte(cibles_par_id.get(raw_id), "auto") or "auto"
        records.append({
            "id": "inter-{:03d}".format(index),
            "actif": raw_id in enabled,
            "actions": actions,
            "cible": cible,
            "transition_secondes": _nombre(
                gui.get("button_transition_seconds"), 4.0, 0.5, 30.0
            ),
        })
    return records


def _normaliser_preferences(preferences):
    preferences = _dict(preferences)
    blancs = {}
    for nom in ("travail", "normal"):
        valeur = _list(_dict(preferences.get("blancs")).get(nom))
        if len(valeur) == 2:
            blancs[nom] = [
                _nombre(valeur[0], 100, 0, 100, entier=True),
                _nombre(valeur[1], 50, 0, 100, entier=True),
            ]
    demarrage = {}
    for cle in ("luminosite", "temperature"):
        if cle in _dict(preferences.get("demarrage")):
            demarrage[cle] = _nombre(
                _dict(preferences.get("demarrage"))[cle], 70 if cle == "luminosite" else 50,
                0, 100, entier=True,
            )
    return {"blancs": blancs, "demarrage": demarrage}


def _normaliser_ambilight(ambilight, records):
    ambilight = _dict(ambilight)
    resultat = {}
    for cle, defaut, minimum, maximum in (
        ("luminosite", 0.65, 0.0, 1.0), ("blanc_max", 5, 0, 100),
        ("lissage", 0.30, 0.0, 1.0), ("fps", 12, 1, 60), ("ecran", 1, 1, 16),
    ):
        if cle in ambilight:
            resultat[cle] = _nombre(ambilight[cle], defaut, minimum, maximum,
                                    entier=cle in ("blanc_max", "fps", "ecran"))
    if "lumieres_blanches" in ambilight:
        resultat["lumieres_blanches"] = bool(ambilight["lumieres_blanches"])

    placements = []
    non_resolus = 0
    for nom, position in _dict(ambilight.get("placements")).items():
        recherche = _texte(nom).casefold()
        correspondances = [
            r for r in records
            if r["_nom"].casefold() == recherche or r["nom"].casefold() == recherche
        ]
        if len(correspondances) == 1:
            placements.append({
                "appareil": correspondances[0]["id"],
                "position": _texte(position) or "inconnue",
            })
        else:
            non_resolus += 1
    if placements or non_resolus:
        resultat["placements"] = placements
    return resultat, non_resolus


def _selection_lampes(entry):
    brut = entry.get("lampes")
    if isinstance(brut, str):
        brut = brut.split("|") if brut.strip() else []
    if not isinstance(brut, (list, tuple)):
        return []
    resultat = []
    for valeur in brut:
        texte = _texte(valeur)
        if texte and texte not in resultat:
            resultat.append(texte)
    return resultat


def _parametre_lampe(entry):
    cible = _texte(entry.get("cible")).lower()
    for parametre in PARAMETRES_LAMPE:
        if parametre in cible:
            return parametre
    return "luminosite"


def _args_numerique(args):
    try:
        float(str(args).replace(",", "."))
        return True
    except (TypeError, ValueError):
        return False


def _args_lampe_surs(entry):
    args = entry.get("args") or ""
    if isinstance(args, list):
        args = " ".join(str(a) for a in args)
    args = _texte(args)
    if not args:
        return ""
    if _args_numerique(args):
        return args
    return args if args.lower() in ("toggle", "on", "off") else "masque"


def _normaliser_midi(deck, records):
    par_nom = {}
    for record in records:
        par_nom.setdefault(record["_nom"].casefold(), []).append(record)
    mappings = []
    infos = {"cibles_non_resolues": 0, "details_masques": 0, "types_inconnus": 0}
    appareils = _dict(_dict(deck).get("appareils"))
    for controleur, appareil in appareils.items():
        appareil = _dict(appareil)
        for section in ("banques", "profils"):
            for groupe, entrees in _dict(appareil.get(section)).items():
                for controle, entry in _dict(entrees).items():
                    if not isinstance(entry, dict):
                        continue
                    type_action = _texte(entry.get("type"), "none").lower()
                    if type_action not in TYPES_MIDI:
                        type_action = "inconnu"
                        infos["types_inconnus"] += 1
                    mapping = {
                        "controleur": str(controleur),
                        "section": section,
                        "groupe": str(groupe),
                        "controle": str(controle),
                        "mapped": bool(entry.get("mapped")),
                        "type": type_action,
                    }
                    if type_action == "lampe":
                        references = _selection_lampes(entry)
                        cibles = []
                        non_resolues = 0
                        if references:
                            for reference in references:
                                correspondances = par_nom.get(reference.casefold(), [])
                                if len(correspondances) == 1:
                                    cibles.append(correspondances[0]["id"])
                                else:
                                    non_resolues += 1
                            selection = "selection"
                        else:
                            cibles = [r["id"] for r in records]
                            selection = "toutes"
                        args = _args_lampe_surs(entry)
                        mapping.update({
                            "parametre": _parametre_lampe(entry),
                            "selection": selection,
                            "cibles": cibles,
                            "cibles_non_resolues": non_resolues,
                            "args": args,
                            "continu": not _args_numerique(args),
                        })
                        infos["cibles_non_resolues"] += non_resolues
                    else:
                        # Les chemins, URL, commandes et arguments peuvent contenir des secrets.
                        mapping["details"] = "masques"
                        infos["details_masques"] += 1
                    mappings.append(mapping)
    return mappings, infos


def _destination_nouvelle(dossier_sortie: Path, horodatage: str):
    dossier_sortie.mkdir(parents=True, exist_ok=True)
    destination = dossier_sortie / ("export-" + horodatage)
    suffixe = 1
    while destination.exists():
        destination = dossier_sortie / ("export-{}-{}".format(horodatage, suffixe))
        suffixe += 1
    destination.mkdir(parents=True)
    return destination


def _ecrire_json(chemin: Path, contenu):
    chemin.write_text(json.dumps(contenu, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def exporter(sources, dossier_sortie, horodatage=None):
    """Écrit `export.json` et `rapport.json`, sans écrire dans les sources."""
    sources = {k: Path(v) for k, v in dict(sources).items() if k in SOURCES_PHASE1}
    horodatage = horodatage or datetime.now().strftime("%Y%m%d-%H%M%S")
    avant = {label: sha256_fichier(path) if path.is_file() else None for label, path in sources.items()}
    charges = {label: _lire_json(path) for label, path in sources.items()}

    def donnees(label):
        return charges.get(label, (None, "absent"))[0]

    records, infos_lampes = _normaliser_lampes(
        donnees("tuya_lampes"), donnees("tuya_devices"), _dict(donnees("tuya_lampe_gui_config"))
    )
    pieces, etages = _normaliser_pieces(_dict(donnees("tuya_lampe_gui_config")))
    interrupteurs = _normaliser_interrupteurs(_dict(donnees("tuya_lampe_gui_config")))
    mappings, infos_midi = _normaliser_midi(_dict(donnees("ziskbit_midi_deck")), records)
    preferences = _normaliser_preferences(donnees("ziskbit_preferences_eclairage"))
    ambilight, placements_non_resolus = _normaliser_ambilight(donnees("ziskbit_ambilight"), records)
    apres = {label: sha256_fichier(path) if path.is_file() else None for label, path in sources.items()}

    export = {
        "format": FORMAT_EXPORT,
        "version": VERSION_EXPORT,
        "mode": "lecture_seule",
        "pieces": pieces,
        "etages": etages,
        "appareils": [
            {k: v for k, v in record.items() if not k.startswith("_")}
            for record in records
        ],
        "interrupteurs": interrupteurs,
        "midi": mappings,
        "preferences": preferences,
        "ambilight": ambilight,
    }
    rapport = {
        "format": FORMAT_RAPPORT,
        "version": VERSION_EXPORT,
        "mode": "lecture_seule",
        "sources": [
            {
                "id": label,
                "present": path.is_file(),
                "lecture_json": charges[label][1],
                "sha256": avant[label],
            }
            for label, path in sources.items()
        ],
        "originaux_inchanges": avant == apres,
        "comptages": {
            "appareils": len(records),
            "pieces": len(pieces),
            "interrupteurs": len(interrupteurs),
            "interrupteurs_actifs": sum(1 for i in interrupteurs if i["actif"]),
            "mappings_midi": len(mappings),
            "mappings_lampe": sum(1 for m in mappings if m["type"] == "lampe"),
        },
        "doublons": infos_lampes["doublons"],
        "appareils_non_resolus": infos_lampes["non_resolus"],
        "enabled_lamps_non_resolus": infos_lampes["enabled_non_resolus"],
        "entrees_lampes_invalides": infos_lampes["entrees_invalides"],
        "midi_cibles_non_resolues": infos_midi["cibles_non_resolues"],
        "midi_details_masques": infos_midi["details_masques"],
        "midi_types_inconnus": infos_midi["types_inconnus"],
        "ambilight_placements_non_resolus": placements_non_resolus,
        "erreurs_sources": [label for label, (_, statut) in charges.items() if statut == "echec"],
    }
    destination = _destination_nouvelle(Path(dossier_sortie), horodatage)
    _ecrire_json(destination / "export.json", export)
    _ecrire_json(destination / "rapport.json", rapport)
    return destination


def main(argv=None):
    analyseur = argparse.ArgumentParser(
        description="Exporte la configuration d’éclairage vers un format neutre, sans modifier les sources."
    )
    analyseur.add_argument("--home", type=Path, default=Path.home())
    analyseur.add_argument(
        "--local-app-data", type=Path,
        default=Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")),
    )
    analyseur.add_argument("--apps-dir", type=Path, default=Path(__file__).resolve().parent)
    analyseur.add_argument("--output-dir", type=Path)
    args = analyseur.parse_args(argv)
    sources = dict(construire_sources(args.home, args.local_app_data, args.apps_dir))
    destination = args.output_dir or (
        args.local_app_data / "Ziskbit" / "migration-home-assistant"
    )
    resultat = exporter(sources, destination)
    print("Export neutre terminé : {}".format(resultat))
    print("Les originaux n’ont pas été modifiés. Aucun secret n’a été copié dans l’export.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
