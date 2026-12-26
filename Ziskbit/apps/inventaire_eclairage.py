# -*- coding: utf-8 -*-
"""Inventaire et sauvegarde en lecture seule des configurations d’éclairage.

Ce module ne charge aucun moteur Ziskbit/Tuya/MIDI et n’effectue aucune
connexion réseau. Les originaux sont copiés octet pour octet ; le rapport
d’inventaire ne contient que des métadonnées JSON, sans noms de clés ni valeurs.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import Iterable


VERSION_EXPORT = 2
FICHIERS_CANDIDATS = (
    ("tuya_devices", "tuya/devices.json"),
    ("tuya_lampe_protocoles", "tuya/lampe_proto.json"),
    ("tuya_lampes", "tuya/lampe_lampes.json"),
    ("tuya_cloud", "tuya/tinytuya.json"),
    ("tuya_lampe_gui_config", "tuya/lampe_gui_config.json"),
    ("ziskbit_preferences_eclairage", "Ziskbit/lampe.json"),
    ("ziskbit_midi_deck", "Ziskbit/midi-deck.json"),
    ("ziskbit_midi_gigue", "Ziskbit/midi-gigue.json"),
    ("ziskbit_ambilight", "apps/ambilight.json"),
    ("ziskbit_geometrie_volets", "apps/volets-geometrie.json"),
)


def sha256_fichier(chemin: Path) -> str:
    """Calcule l’empreinte d’un fichier sans le modifier."""
    empreinte = hashlib.sha256()
    with chemin.open("rb") as fichier:
        for bloc in iter(lambda: fichier.read(1024 * 1024), b""):
            empreinte.update(bloc)
    return empreinte.hexdigest()


def _infos_json(chemin: Path) -> tuple[str, int | None]:
    """Retourne le type racine et le nombre de clés, sans exposer leur nom."""
    try:
        with chemin.open("r", encoding="utf-8-sig") as fichier:
            contenu = json.load(fichier)
    except (OSError, UnicodeError, json.JSONDecodeError):
        return "json_invalide_ou_illisible", None
    if isinstance(contenu, dict):
        return "objet", len(contenu)
    if isinstance(contenu, list):
        return "liste", None
    if contenu is None:
        return "null", None
    if isinstance(contenu, bool):
        return "booleen", None
    if isinstance(contenu, (int, float)):
        return "nombre", None
    return "chaine", None


def chemins_connus(home: Path, local_app_data: Path, apps_dir: Path):
    """Construit les chemins documentés ; ne devine pas de fichiers actifs."""
    racines = {
        "tuya": home,
        "local": local_app_data,
        "apps": apps_dir,
    }
    for etiquette, relatif in FICHIERS_CANDIDATS:
        if relatif.startswith("tuya/"):
            chemin = racines["tuya"] / relatif
        elif relatif.startswith("Ziskbit/"):
            chemin = racines["local"] / relatif
        else:
            chemin = racines["apps"] / Path(relatif).name
        yield etiquette, chemin


def inventorier(sources: Iterable[tuple[str, Path]], dossier_sortie: Path,
                horodatage: str | None = None) -> Path:
    """Copie les sources présentes et écrit un manifeste/rapport local."""
    sources = list(sources)
    dossier_sortie = Path(dossier_sortie).expanduser().resolve()
    dossier_sortie.mkdir(parents=True, exist_ok=True)

    horodatage = horodatage or datetime.now().strftime("%Y%m%d-%H%M%S")
    destination = dossier_sortie / ("inventaire-" + horodatage)
    suffixe = 1
    while destination.exists():
        destination = dossier_sortie / ("inventaire-{}-{}".format(horodatage, suffixe))
        suffixe += 1
    sauvegardes = destination / "sauvegardes"
    sauvegardes.mkdir(parents=True)

    entrees = []
    for etiquette, source_brute in sources:
        source = Path(source_brute).expanduser()
        entree = {
            "id": etiquette,
            "present": source.is_file(),
            "sauvegarde": None,
            "sha256": None,
            "taille_octets": None,
            "type_racine": None,
            "nombre_cles_premier_niveau": None,
            "lecture_json": "absent",
        }
        if source.is_file():
            empreinte_avant = sha256_fichier(source)
            nom_sauvegarde = etiquette + source.suffix
            copie = sauvegardes / nom_sauvegarde
            shutil.copy2(source, copie)
            empreinte_copie = sha256_fichier(copie)
            empreinte_apres = sha256_fichier(source)
            type_racine, nombre_cles = _infos_json(source) if source.suffix.lower() == ".json" else ("autre_fichier", None)
            entree.update({
                "sauvegarde": str(Path("sauvegardes") / nom_sauvegarde),
                "sha256": empreinte_avant,
                "taille_octets": source.stat().st_size,
                "type_racine": type_racine,
                "nombre_cles_premier_niveau": nombre_cles,
                "lecture_json": "ok" if type_racine not in ("json_invalide_ou_illisible",) else "echec",
                "copie_verifiee": empreinte_avant == empreinte_copie,
                "original_inchange": empreinte_avant == empreinte_apres,
            })
        entrees.append(entree)

    manifeste = {
        "format": "ziskbit-eclairage-inventaire",
        "version": VERSION_EXPORT,
        "horodatage_local": horodatage,
        "mode": "lecture_seule",
        "sources": entrees,
    }
    destination.mkdir(parents=True, exist_ok=True)
    (destination / "manifest.json").write_text(
        json.dumps(manifeste, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return destination


def construire_sources(home: Path, local_app_data: Path, apps_dir: Path):
    return list(chemins_connus(home, local_app_data, apps_dir))


def main(argv=None) -> int:
    analyseur = argparse.ArgumentParser(
        description="Inventorie et sauvegarde les configurations Ziskbit sans les modifier."
    )
    analyseur.add_argument("--home", type=Path, default=Path.home(),
                           help="Dossier utilisateur (par défaut : profil Windows courant).")
    analyseur.add_argument("--local-app-data", type=Path,
                           default=Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")),
                           help="Dossier LOCALAPPDATA.")
    analyseur.add_argument("--apps-dir", type=Path, default=Path(__file__).resolve().parent,
                           help="Dossier Ziskbit/apps de l’installation.")
    analyseur.add_argument("--output-dir", type=Path,
                           help="Destination locale ; défaut : LOCALAPPDATA/Ziskbit/migration-home-assistant.")
    args = analyseur.parse_args(argv)

    destination = args.output_dir or (args.local_app_data / "Ziskbit" / "migration-home-assistant")
    resultat = inventorier(
        construire_sources(args.home, args.local_app_data, args.apps_dir),
        destination,
    )
    print("Inventaire terminé : {}".format(resultat))
    print("Les originaux n’ont pas été modifiés. Le dossier contient des sauvegardes privées.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
