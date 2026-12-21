# -*- coding: utf-8 -*-
"""evenements_systeme.py — Surveillance des événements système avec pastilles.

Surveille la température CPU (via Core Temp) et émet des pastilles quand
des seuils configurables sont franchis. La configuration vit dans
%LOCALAPPDATA%/Ziskbit/evenements.json.

Exemple de config :
{
  "temperature": {
    "actif": true,
    "seuil_avertissement": 70,
    "seuil_critique": 85,
    "intervalle_s": 5
  }
}
"""

import json
import os
import threading
import time
from pathlib import Path

APPDATA = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local")))
FICHIER_CONFIG = APPDATA / "Ziskbit" / "evenements.json"

CONFIG_DEFAUT = {
    "temperature": {
        "actif": True,
        "seuil_avertissement": 70,
        "seuil_critique": 85,
        "intervalle_s": 5,
    },
}

# État interne : pour ne pas émettre la pastille à chaque lecture si le
# seuil reste franchi. On ne notifie qu'au franchissement.
_etat_temperature = {"dernier_niveau": 0}  # 0=normal, 1=avertissement, 2=critique


def config_lire() -> dict:
    """Lit la configuration des événements système."""
    cfg = json.loads(json.dumps(CONFIG_DEFAUT))  # deep copy
    try:
        donnees = json.loads(FICHIER_CONFIG.read_text(encoding="utf-8"))
        for section, valeurs in donnees.items():
            if section in cfg and isinstance(valeurs, dict):
                cfg[section].update(valeurs)
    except Exception:
        pass
    return cfg


def config_ecrire(partiel: dict) -> dict:
    """Fusionne et enregistre la configuration."""
    cfg = config_lire()
    for section, valeurs in (partiel or {}).items():
        if section in cfg and isinstance(valeurs, dict):
            cfg[section].update(valeurs)
    FICHIER_CONFIG.parent.mkdir(parents=True, exist_ok=True)
    FICHIER_CONFIG.write_text(
        json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return cfg


def _pastille_temperature(temperature: int, niveau: int):
    """Émet une pastille de température.

    niveau : 1 = avertissement (orange), 2 = critique (rouge)
    """
    try:
        import surcouche
        if niveau == 2:
            titre = "TEMPÉRATURE CRITIQUE : %d°C" % temperature
            cle = "temperature/critique"
        else:
            titre = "Température élevée : %d°C" % temperature
            cle = "temperature/avertissement"
        surcouche.SURCOUCHE.afficher("🌡️", None, titre, cle_action=cle)
    except Exception:
        pass


def _pastille_temperature_retrait():
    """Émet une pastille quand la température redevient normale."""
    try:
        import surcouche
        surcouche.SURCOUCHE.afficher(
            "🌡️", None, "Température normale",
            cle_action="temperature/normal")
    except Exception:
        pass


def verifier_temperature():
    """Lit la température CPU et émet une pastille si un seuil est franchi.

    Ne notifie qu'au changement de niveau (normal → avertissement → critique
    → normal), pas à chaque lecture.
    """
    cfg = config_lire()
    config_temp = cfg.get("temperature", {})
    if not config_temp.get("actif", True):
        return

    try:
        import coretemp_lib
        temperature = coretemp_lib.lire_temperature_coretemp()
    except Exception:
        return

    if temperature is None:
        return

    seuil_avert = config_temp.get("seuil_avertissement", 70)
    seuil_crit = config_temp.get("seuil_critique", 85)

    if temperature >= seuil_crit:
        niveau = 2
    elif temperature >= seuil_avert:
        niveau = 1
    else:
        niveau = 0

    if niveau != _etat_temperature["dernier_niveau"]:
        _etat_temperature["dernier_niveau"] = niveau
        if niveau == 2:
            _pastille_temperature(temperature, 2)
        elif niveau == 1:
            _pastille_temperature(temperature, 1)
        elif niveau == 0 and _etat_temperature["dernier_niveau"] != 0:
            _pastille_temperature_retrait()


def boucle_temperature():
    """Boucle de surveillance de la température (à lancer dans un thread)."""
    cfg = config_lire()
    intervalle = cfg.get("temperature", {}).get("intervalle_s", 5)
    while True:
        try:
            verifier_temperature()
        except Exception:
            pass
        time.sleep(intervalle)


def demarrer_surveillance():
    """Démarre la surveillance de la température dans un thread daemon."""
    fil = threading.Thread(target=boucle_temperature, daemon=True,
                           name="surveillance-temperature")
    fil.start()
    return fil


def main():
    """Point d'entrée pour le superviseur ziskbit-services.py.

    Lance la boucle de surveillance de la température jusqu'à interruption.
    """
    print("Service de surveillance des événements système démarré.")
    try:
        boucle_temperature()
    except KeyboardInterrupt:
        print("Service arrêté.")
    return 0


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "test":
        print("Configuration actuelle :")
        print(json.dumps(config_lire(), ensure_ascii=False, indent=2))
        print("\nVérification de la température...")
        verifier_temperature()
        print("Terminé.")
    else:
        sys.exit(main())
