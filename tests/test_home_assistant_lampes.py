import json
import os
import tempfile
import unittest
from pathlib import Path

from Ziskbit.apps.home_assistant_lampes import (
    charger_dernier_plan,
    charger_liens,
    commande_couleur,
    commande_luminosite,
    commande_temperature,
    construire_modeles,
    enregistrer_liens,
    parametres_temperature,
)


class HomeAssistantLampesTests(unittest.TestCase):
    def test_modeles_relient_suggere_et_gardent_les_non_reliees(self):
        etats = [
            {"entity_id": "light.bureau", "state": "on",
             "attributes": {"friendly_name": "Bureau"}},
            {"entity_id": "light.salon", "state": "off", "attributes": {}},
        ]
        plan = {
            "appareils": [
                {"id": "app-1", "nom": "Bureau", "piece": "Bureau",
                 "entity_id_suggere": "light.bureau", "entity_id_ha": "light.bureau"},
                {"id": "app-2", "nom": "Fumoir", "piece": "Bureau",
                 "entity_id_suggere": "light.fumoir", "entity_id_ha": None},
            ]
        }

        modeles = construire_modeles(etats, plan, {})
        par_id = {modele["ziskbit_id"]: modele for modele in modeles}

        self.assertIsNotNone(par_id["app-1"]["etat"])
        self.assertEqual(par_id["app-1"]["entity_id"], "light.bureau")
        self.assertIsNone(par_id["app-2"]["etat"])
        self.assertEqual(par_id["app-2"]["entity_id"], "light.fumoir")
        self.assertEqual(len([m for m in modeles if m["entity_id"] == "light.salon"]), 1)

    def test_suggere_avec_nom_identique_est_relie_sans_reassignation(self):
        etats = [{
            "entity_id": "light.bureau", "state": "on",
            "attributes": {"friendly_name": "Bureau"},
        }]
        plan = {"appareils": [{
            "id": "app-1", "nom": "Bureau", "piece": "Bureau",
            "entity_id_suggere": "light.bureau", "entity_id_ha": None,
        }]}

        modeles = construire_modeles(etats, plan, {})

        self.assertEqual(len(modeles), 1)
        self.assertIsNotNone(modeles[0]["etat"])
        self.assertEqual(modeles[0]["entity_id"], "light.bureau")

    def test_suggere_seul_reste_a_relier_sans_commande(self):
        etats = [{"entity_id": "light.bureau", "state": "on", "attributes": {}}]
        plan = {"appareils": [{
            "id": "app-1", "nom": "Bureau", "piece": "Bureau",
            "entity_id_suggere": "light.bureau", "entity_id_ha": None,
        }]}

        modeles = construire_modeles(etats, plan, {})

        self.assertEqual(len(modeles), 1)
        self.assertIsNone(modeles[0]["etat"])
        self.assertEqual(modeles[0]["entity_id"], "light.bureau")

    def test_correspondance_importee_sans_nom_identique_reste_a_relier(self):
        etats = [{
            "entity_id": "light.bureau", "state": "on",
            "attributes": {"friendly_name": "Autre nom"},
        }]
        plan = {"appareils": [{
            "id": "app-1", "nom": "Bureau", "piece": "Bureau",
            "entity_id_suggere": None, "entity_id_ha": "light.bureau",
        }]}

        modele = construire_modeles(etats, plan, {})[0]

        self.assertIsNone(modele["etat"])
        self.assertFalse(modele["conflit"])

    def test_doublon_ne_permet_jamais_deux_cartes_commandables(self):
        etats = [{
            "entity_id": "light.bureau", "state": "on",
            "attributes": {"friendly_name": "Bureau"},
        }]
        plan = {"appareils": [
            {"id": "app-1", "nom": "Bureau", "piece": "Bureau",
             "entity_id_suggere": "light.bureau", "entity_id_ha": None},
            {"id": "app-2", "nom": "Bureau", "piece": "Bureau",
             "entity_id_suggere": "light.bureau", "entity_id_ha": None},
        ]}

        modeles = construire_modeles(etats, plan, {})

        self.assertEqual(len(modeles), 2)
        self.assertTrue(all(modele["etat"] is None for modele in modeles))
        self.assertTrue(all(modele["conflit"] for modele in modeles))

    def test_ids_dupliques_dans_le_plan_sont_tous_non_commandables(self):
        etats = [{
            "entity_id": "light.bureau", "state": "on",
            "attributes": {"friendly_name": "Bureau"},
        }]
        appareil = {
            "id": "app-1", "nom": "Bureau", "piece": "Bureau",
            "entity_id_suggere": "light.bureau", "entity_id_ha": None,
        }

        modeles = construire_modeles(etats, {"appareils": [appareil, dict(appareil)]}, {})

        self.assertEqual(len(modeles), 2)
        self.assertTrue(all(modele["etat"] is None for modele in modeles))
        self.assertTrue(all(modele["conflit"] for modele in modeles))

    def test_cartes_reliees_sont_affichees_en_premier(self):
        etats = [{
            "entity_id": "light.bureau", "state": "on",
            "attributes": {"friendly_name": "Bureau"},
        }]
        plan = {"appareils": [
            {"id": "app-1", "nom": "Bureau", "piece": "Bureau",
             "entity_id_suggere": "light.bureau", "entity_id_ha": None},
            {"id": "app-2", "nom": "Fumoir", "piece": "Bureau",
             "entity_id_suggere": "light.fumoir", "entity_id_ha": None},
        ]}

        modeles = construire_modeles(etats, plan, {})

        self.assertIsNotNone(modeles[0]["etat"])
        self.assertIsNone(modeles[1]["etat"])

    def test_lien_explicite_a_priorite_sur_le_suggere(self):
        etats = [
            {"entity_id": "light.bureau", "state": "on", "attributes": {}},
            {"entity_id": "light.salon", "state": "off", "attributes": {}},
        ]
        plan = {"appareils": [{
            "id": "app-1", "nom": "Bureau", "piece": "Bureau",
            "entity_id_suggere": "light.bureau", "entity_id_ha": None,
        }]}

        modele = construire_modeles(
            etats, plan, {"app-1": "light.salon"}
        )[0]

        self.assertEqual(modele["entity_id"], "light.salon")
        self.assertEqual(modele["etat"]["entity_id"], "light.salon")
        self.assertTrue(modele["explicite"])

    def test_dernier_plan_est_lu_sans_ecrire(self):
        with tempfile.TemporaryDirectory() as temporaire:
            base = Path(temporaire)
            ancien = base / "export-001" / "import.json"
            recent = base / "export-002" / "import.json"
            ancien.parent.mkdir()
            recent.parent.mkdir()
            ancien.write_text(json.dumps({"appareils": [{"id": "ancien"}]}), encoding="utf-8")
            recent.write_text("{invalide", encoding="utf-8")
            os.utime(ancien, (1, 1))
            os.utime(recent, (2, 2))

            plan = charger_dernier_plan(base)

            self.assertEqual(plan["appareils"][0]["id"], "ancien")
            self.assertEqual(len(list(base.glob("export-*/*"))), 2)

    def test_liens_sont_valides_et_sauvegardes(self):
        with tempfile.TemporaryDirectory() as temporaire:
            chemin = Path(temporaire) / "home-assistant-lampes.json"
            enregistrer_liens(chemin, {"app-1": "light.bureau"})
            enregistrer_liens(chemin, {"app-1": "light.salon"})

            self.assertEqual(charger_liens(chemin), {"app-1": "light.salon"})
            sauvegardes = list(Path(temporaire).glob("home-assistant-lampes.json.bak-*"))
            self.assertEqual(len(sauvegardes), 1)
            self.assertEqual(
                json.loads(sauvegardes[0].read_text(encoding="utf-8"))["liens"],
                {"app-1": "light.bureau"},
            )
            with self.assertRaises(ValueError):
                enregistrer_liens(chemin, {"app-1": "switch.salon"})
            invalide = Path(temporaire) / "liens-invalides.json"
            invalide.write_text("{invalide", encoding="utf-8")
            with self.assertRaises(ValueError):
                charger_liens(invalide)

    def test_commandes_luminosite_temperature_et_couleur(self):
        etat = {
            "entity_id": "light.bureau", "state": "on",
            "attributes": {
                "brightness": 128,
                "color_temp_kelvin": 4000,
                "min_color_temp_kelvin": 2000,
                "max_color_temp_kelvin": 6500,
                "rgb_color": [255, 0, 0],
                "supported_features": 1 | 2 | 32,
            },
        }

        self.assertEqual(commande_luminosite(etat, 50), ("turn_on", {"brightness": 128}))
        self.assertEqual(commande_luminosite(etat, 0), ("turn_off", {}))
        self.assertEqual(
            commande_temperature(etat, 4000), ("turn_on", {"color_temp_kelvin": 4000})
        )
        self.assertEqual(parametres_temperature(etat)["unite"], "K")
        self.assertEqual(
            commande_couleur(etat, (0, 255, 0)),
            ("turn_on", {"rgb_color": [0, 255, 0]}),
        )
        with self.assertRaises(ValueError):
            commande_luminosite(etat, 101)
        with self.assertRaises(ValueError):
            commande_temperature(etat, 9000)
        with self.assertRaises(ValueError):
            commande_couleur(etat, (256, 0, 0))

    def test_couleur_hs_est_convertie_si_rgb_non_expose(self):
        etat = {
            "entity_id": "light.bureau", "state": "on",
            "attributes": {"hs_color": [120, 100, 100], "supported_features": 16},
        }

        service, donnees = commande_couleur(etat, (255, 0, 0))

        self.assertEqual(service, "turn_on")
        self.assertAlmostEqual(donnees["hs_color"][0], 0)
        self.assertAlmostEqual(donnees["hs_color"][1], 100)
        self.assertAlmostEqual(donnees["hs_color"][2], 100)


if __name__ == "__main__":
    unittest.main()
