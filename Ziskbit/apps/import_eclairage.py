# -*- coding: utf-8 -*-
"""Import local en lecture seule de la configuration d’éclairage Ziskbit.

Le module réutilise l’export neutre Phase 1 pour préparer un plan de migration
vers Home Assistant. Il ne modifie aucun fichier source, aucun mapping MIDI et
aucune entité HA. Les identifiants HA sont seulement suggérés ou rapprochés de
noms publics lus via le client HA ; aucun secret n’est copié dans le plan.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import unicodedata
from pathlib import Path

try:
    from .export_eclairage import exporter
    from .home_assistant_client import HomeAssistantError, client_depuis_config
    from .inventaire_eclairage import construire_sources
except ImportError:  # Exécution directe depuis Ziskbit/apps
    from export_eclairage import exporter
    from home_assistant_client import HomeAssistantError, client_depuis_config
    from inventaire_eclairage import construire_sources


FORMAT_PLAN = "ziskbit-import-home-assistant"
FORMAT_RAPPORT = "ziskbit-import-rapport"
VERSION = 1


def _texte(valeur, defaut=""):
    return defaut if valeur is None else str(valeur).strip()


def _slug(valeur):
    texte = unicodedata.normalize("NFKD", _texte(valeur))
    texte = texte.encode("ascii", "ignore").decode("ascii").casefold()
    return re.sub(r"[^a-z0-9]+", "_", texte).strip("_") or "entite"


def _index_entites(etats):
    index = {}
    for etat in etats or []:
        if not isinstance(etat, dict):
            continue
        entity_id = _texte(etat.get("entity_id"))
        if not entity_id or "." not in entity_id:
            continue
        attributs = etat.get("attributes")
        attributs = attributs if isinstance(attributs, dict) else {}
        nom_affiche = _texte(attributs.get("friendly_name"))
        domaine, nom_technique = entity_id.split(".", 1)
        for texte in (entity_id, nom_technique, nom_affiche,
                      domaine + " " + nom_technique, domaine + " " + nom_affiche):
            if _texte(texte):
                index.setdefault(_slug(texte), set()).add(entity_id)
    return index


def _correspondance(appareil, index):
    noms = {appareil.get("nom"), appareil.get("nom_technique")}
    piece = _texte(appareil.get("piece"))
    if piece:
        noms.update((piece + " " + _texte(appareil.get("nom")),
                     _texte(appareil.get("nom")) + " " + piece))
    clefs = set()
    for nom in noms:
        if _texte(nom):
            clefs.update((_slug(nom), _slug("light " + _texte(nom))))
    candidats = set()
    for clef in clefs:
        candidats.update(index.get(clef, set()))
    if len(candidats) == 1:
        return next(iter(candidats))
    return None


def _entity_suggeree(appareil):
    nom = _texte(appareil.get("nom")) or _texte(appareil.get("nom_technique"))
    return "light." + _slug(nom)


def _copie_midi(mapping, appareils):
    champs = (
        "controleur", "section", "groupe", "controle", "mapped", "type",
        "parametre", "selection", "cibles", "cibles_non_resolues", "args", "continu",
    )
    copie = {cle: mapping.get(cle) for cle in champs if cle in mapping}
    copie["routage_propose"] = "legacy"
    copie["action_ha"] = None
    if mapping.get("type") != "lampe":
        return copie
    cibles = [appareils.get(cible) for cible in (mapping.get("cibles") or [])]
    if (mapping.get("selection") == "selection"
            and mapping.get("parametre") == "onoff"
            and len(cibles) == 1 and cibles[0] is not None
            and cibles[0].get("entity_id_ha")):
        entity_id = cibles[0]["entity_id_ha"]
        argument = _texte(mapping.get("args"), "toggle").lower() or "toggle"
        if argument == "on":
            service, donnees = "light.turn_on", {"entity_id": entity_id}
        elif argument == "off":
            service, donnees = "light.turn_off", {"entity_id": entity_id}
        else:
            service, donnees = "light.toggle", {"entity_id": entity_id}
        copie["routage_propose"] = "home_assistant"
        copie["action_ha"] = {
            "type": "home_assistant_service", "cible": service, "args": donnees,
        }
    return copie


def construire_plan(export, etats_ha=None, connexion_ha="non_configuree"):
    """Construit un plan neutre, sans écritures HA ni modifications MIDI."""
    index = _index_entites(etats_ha)
    appareils = []
    par_id = {}
    for source in export.get("appareils", []):
        if not isinstance(source, dict) or not _texte(source.get("id")):
            continue
        appareil = {
            cle: source.get(cle) for cle in (
                "id", "nom", "nom_technique", "piece", "type", "resolution", "doublon",
            ) if cle in source
        }
        appareil["entity_id_suggere"] = _entity_suggeree(source)
        appareil["entity_id_ha"] = _correspondance(source, index)
        appareil["correspondance"] = (
            "automatique" if appareil["entity_id_ha"] else "a_verifier"
        )
        appareils.append(appareil)
        par_id[appareil["id"]] = appareil

    midi = [_copie_midi(mapping, par_id) for mapping in export.get("midi", [])
            if isinstance(mapping, dict)]
    ids_bureau = {
        appareil["id"] for appareil in appareils
        if _slug(appareil.get("piece")) == "bureau"
    }
    bureau_midi = [
        mapping for mapping in midi
        if mapping.get("type") == "lampe" and mapping.get("cibles")
        and set(mapping["cibles"]).issubset(ids_bureau)
    ]
    plan = {
        "format": FORMAT_PLAN,
        "version": VERSION,
        "mode": "plan_local_lecture_seule",
        "pieces": export.get("pieces", []),
        "appareils": appareils,
        "interrupteurs": export.get("interrupteurs", []),
        "midi": midi,
        "preferences": export.get("preferences", {}),
        "ambilight": export.get("ambilight", {}),
        "phase4": {
            "piece": "Bureau",
            "appareils": [a["id"] for a in appareils if a["id"] in ids_bureau],
            "midi": bureau_midi,
        },
    }
    correspondances = sum(1 for a in appareils if a["entity_id_ha"])
    propositions = sum(1 for m in midi if m["routage_propose"] == "home_assistant")
    rapport = {
        "format": FORMAT_RAPPORT,
        "version": VERSION,
        "mode": "plan_local_lecture_seule",
        "connexion_ha": connexion_ha,
        "comptages": {
            "appareils": len(appareils),
            "appareils_bureau": len(ids_bureau),
            "correspondances_ha": correspondances,
            "mappings_midi": len(midi),
            "mappings_ha_proposes": propositions,
            "mappings_legacy": len(midi) - propositions,
        },
        "avertissements": [
            "Les entity_id suggérés ne sont pas des entités créées dans Home Assistant.",
            "Les mappings continus ou ambigus restent en legacy.",
            "Aucune configuration source ou aucun mapping MIDI n’a été modifié.",
        ],
    }
    if connexion_ha == "non_configuree":
        rapport["avertissements"].append(
            "Connexion HA non configurée : le plan local est tout de même produit."
        )
    elif connexion_ha == "indisponible":
        rapport["avertissements"].append(
            "Home Assistant est indisponible : les correspondances sont à vérifier."
        )
    return plan, rapport


def _ecrire_json(chemin, contenu):
    chemin.write_text(json.dumps(contenu, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def importer_depuis_export(export, destination, etats_ha=None, connexion_ha="non_configuree"):
    plan, rapport = construire_plan(export, etats_ha, connexion_ha)
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    _ecrire_json(destination / "import.json", plan)
    _ecrire_json(destination / "rapport-import.json", rapport)
    return {"dossier": str(destination), "plan": plan, "rapport": rapport}


def importer(sources, dossier_sortie, client=None):
    """Produit un nouvel export neutre puis son plan d’import local."""
    destination_export = exporter(sources, dossier_sortie)
    export = json.loads((destination_export / "export.json").read_text(encoding="utf-8"))
    etats_ha = None
    connexion_ha = "non_configuree"
    if client is not None:
        connexion_ha = "indisponible"
        try:
            etats_ha = client.etats()
            connexion_ha = "lue"
        except HomeAssistantError:
            pass
    return importer_depuis_export(export, destination_export, etats_ha, connexion_ha)


def importer_par_defaut(avec_ha=False):
    """Point d’entrée local utilisé par le bouton du volet Ziskbit."""
    local = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    client = None
    if avec_ha:
        try:
            client = client_depuis_config()
        except (OSError, ValueError):
            client = None
    return importer(
        construire_sources(Path.home(), local, Path(__file__).resolve().parent),
        local / "Ziskbit" / "migration-home-assistant",
        client=client,
    )


def main(argv=None):
    analyseur = argparse.ArgumentParser(description="Prépare un import local Ziskbit → Home Assistant.")
    analyseur.add_argument("--home", type=Path, default=Path.home())
    analyseur.add_argument(
        "--local-app-data", type=Path,
        default=Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")),
    )
    analyseur.add_argument("--apps-dir", type=Path, default=Path(__file__).resolve().parent)
    analyseur.add_argument("--output-dir", type=Path)
    analyseur.add_argument("--ha", action="store_true", help="Lit aussi les entités HA, sans les modifier.")
    args = analyseur.parse_args(argv)
    client = None
    if args.ha:
        try:
            client = client_depuis_config()
        except (OSError, ValueError):
            client = None
    destination = args.output_dir or (
        args.local_app_data / "Ziskbit" / "migration-home-assistant"
    )
    resultat = importer(
        construire_sources(args.home, args.local_app_data, args.apps_dir), destination, client,
    )
    comptages = resultat["rapport"]["comptages"]
    print("Import local préparé : {}".format(resultat["dossier"]))
    print("{} lampes, {} correspondances HA, {} mappings MIDI.".format(
        comptages["appareils"], comptages["correspondances_ha"], comptages["mappings_midi"],
    ))
    print("Aucun original, mapping MIDI ou équipement Home Assistant n’a été modifié.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
