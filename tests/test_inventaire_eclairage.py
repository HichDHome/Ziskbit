import json
import tempfile
import unittest
from pathlib import Path

from Ziskbit.apps.inventaire_eclairage import (
    chemins_connus,
    inventorier,
)


class InventaireEclairageTests(unittest.TestCase):
    def test_sauvegarde_octet_pour_octet_et_original_intact(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            source = racine / "lampe.json"
            original = b'{\n  "nom": "Salon", "local_key": "SECRET_TEST"\n}\n'
            source.write_bytes(original)

            resultat = inventorier(
                [("preferences", source)],
                racine / "exports",
                horodatage="20261226-120000",
            )

            copie = resultat / "sauvegardes" / "preferences.json"
            manifeste = json.loads((resultat / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(copie.read_bytes(), original)
            self.assertEqual(source.read_bytes(), original)
            self.assertTrue(manifeste["sources"][0]["copie_verifiee"])
            self.assertTrue(manifeste["sources"][0]["original_inchange"])
            self.assertNotIn("SECRET_TEST", (resultat / "manifest.json").read_text(encoding="utf-8"))

    def test_manifeste_ne_reprend_pas_les_cles_ou_adresses_ip(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            source = racine / "protocoles.json"
            source.write_text(json.dumps({
                "192.0.2.10": {"ip": "192.0.2.10", "key": "SECRET_TEST"},
                "autre": {"ip": "192.0.2.11"},
            }), encoding="utf-8")

            resultat = inventorier([("protocoles", source)], racine / "exports")
            texte_manifeste = (resultat / "manifest.json").read_text(encoding="utf-8")
            entree = json.loads(texte_manifeste)["sources"][0]

            self.assertNotIn("192.0.2.10", texte_manifeste)
            self.assertNotIn("192.0.2.11", texte_manifeste)
            self.assertNotIn("SECRET_TEST", texte_manifeste)
            self.assertEqual(entree["nombre_cles_premier_niveau"], 2)
            self.assertNotIn("cles_premier_niveau", entree)

    def test_json_invalide_signale_sans_interrompre_inventaire(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            source = racine / "cassé.json"
            source.write_text("{pas du json", encoding="utf-8")

            resultat = inventorier([("cassé", source)], racine / "exports")
            manifeste = json.loads((resultat / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifeste["sources"][0]["lecture_json"], "echec")
            self.assertEqual((resultat / "sauvegardes" / "cassé.json").read_text(encoding="utf-8"),
                             "{pas du json")

    def test_fichier_absent_signale(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            resultat = inventorier([("absent", racine / "inexistant.json")], racine / "exports")
            manifeste = json.loads((resultat / "manifest.json").read_text(encoding="utf-8"))
            self.assertFalse(manifeste["sources"][0]["present"])
            self.assertIsNone(manifeste["sources"][0]["sauvegarde"])

    def test_chemins_connus_pointent_vers_les_bons_dossiers(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            chemins = dict(chemins_connus(racine / "profil", racine / "local", racine / "apps"))
            self.assertEqual(chemins["tuya_devices"], racine / "profil" / "tuya" / "devices.json")
            self.assertEqual(chemins["tuya_lampe_gui_config"],
                             racine / "profil" / "tuya" / "lampe_gui_config.json")
            self.assertEqual(chemins["ziskbit_midi_deck"],
                             racine / "local" / "Ziskbit" / "midi-deck.json")
            self.assertEqual(chemins["ziskbit_ambilight"], racine / "apps" / "ambilight.json")


if __name__ == "__main__":
    unittest.main()
