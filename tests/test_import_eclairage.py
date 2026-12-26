import json
import tempfile
import unittest
from pathlib import Path

from Ziskbit.apps.import_eclairage import construire_plan, importer_depuis_export


class ImportEclairageTests(unittest.TestCase):
    def _export(self):
        return {
            "format": "ziskbit-eclairage-export-neutre",
            "version": 1,
            "pieces": ["Bureau", "Salon"],
            "appareils": [
                {"id": "app-001", "nom": "Lampe Bureau", "nom_technique": "Lampe Bureau",
                 "piece": "Bureau", "type": "local", "resolution": "local_resolu", "doublon": False},
                {"id": "app-002", "nom": "Lampe Salon", "nom_technique": "Lampe Salon",
                 "piece": "Salon", "type": "cloud", "resolution": "cloud_non_verifie", "doublon": False},
            ],
            "interrupteurs": [],
            "midi": [
                {"type": "lampe", "parametre": "luminosite", "selection": "selection",
                 "cibles": ["app-001"], "args": "", "continu": True},
                {"type": "lampe", "parametre": "onoff", "selection": "selection",
                 "cibles": ["app-001"], "args": "toggle", "continu": False},
                {"type": "lampe", "parametre": "onoff", "selection": "selection",
                 "cibles": ["app-001", "app-002"], "args": "toggle", "continu": False},
                {"type": "launch_exe", "details": "masques"},
            ],
            "preferences": {}, "ambilight": {},
        }

    def test_plan_reutilise_les_noms_et_garde_les_continus_en_legacy(self):
        etats = [{
            "entity_id": "light.lampe_bureau", "state": "on",
            "attributes": {"friendly_name": "Lampe Bureau", "secret": "NE_PAS_COPIER"},
        }]
        plan, rapport = construire_plan(self._export(), etats, "lue")
        bureau, salon = plan["appareils"]
        self.assertEqual(bureau["entity_id_ha"], "light.lampe_bureau")
        self.assertEqual(bureau["correspondance"], "automatique")
        self.assertIsNone(salon["entity_id_ha"])
        self.assertEqual(salon["entity_id_suggere"], "light.lampe_salon")
        self.assertEqual(plan["midi"][0]["routage_propose"], "legacy")
        self.assertEqual(plan["midi"][1]["routage_propose"], "home_assistant")
        self.assertEqual(plan["midi"][1]["action_ha"]["cible"], "light.toggle")
        self.assertEqual(plan["midi"][2]["routage_propose"], "legacy")
        self.assertEqual(plan["phase4"]["appareils"], ["app-001"])
        self.assertEqual(len(plan["phase4"]["midi"]), 2)
        self.assertEqual(rapport["comptages"]["correspondances_ha"], 1)
        self.assertEqual(rapport["comptages"]["mappings_ha_proposes"], 1)
        self.assertNotIn("NE_PAS_COPIER", json.dumps(plan, ensure_ascii=False))

    def test_sans_ha_produit_des_suggestions_sans_affirmation(self):
        plan, rapport = construire_plan(self._export())
        self.assertTrue(all(a["entity_id_ha"] is None for a in plan["appareils"]))
        self.assertTrue(all(a["entity_id_suggere"].startswith("light.") for a in plan["appareils"]))
        self.assertEqual(rapport["connexion_ha"], "non_configuree")
        self.assertTrue(any("non configurée" in a for a in rapport["avertissements"]))

    def test_import_ecrit_le_plan_sans_modifier_l_export(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            export = self._export()
            source = racine / "export.json"
            source.write_text(json.dumps(export, ensure_ascii=False), encoding="utf-8")
            avant = source.read_bytes()
            resultat = importer_depuis_export(export, racine / "import")
            self.assertEqual(source.read_bytes(), avant)
            self.assertTrue((racine / "import" / "import.json").is_file())
            self.assertTrue((racine / "import" / "rapport-import.json").is_file())
            self.assertEqual(resultat["rapport"]["comptages"]["appareils"], 2)


if __name__ == "__main__":
    unittest.main()
