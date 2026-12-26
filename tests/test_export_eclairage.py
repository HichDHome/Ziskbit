import json
import tempfile
import unittest
from pathlib import Path

from Ziskbit.apps.export_eclairage import exporter


class ExportEclairageTests(unittest.TestCase):
    def _ecrire(self, chemin, contenu):
        chemin.parent.mkdir(parents=True, exist_ok=True)
        chemin.write_text(json.dumps(contenu, ensure_ascii=False), encoding="utf-8")

    def _sources(self, racine):
        home = racine / "home"
        local = racine / "local"
        apps = racine / "apps"
        sources = {
            "tuya_devices": home / "tuya" / "devices.json",
            "tuya_lampes": home / "tuya" / "lampe_lampes.json",
            "tuya_lampe_gui_config": home / "tuya" / "lampe_gui_config.json",
            "ziskbit_preferences_eclairage": local / "Ziskbit" / "lampe.json",
            "ziskbit_midi_deck": local / "Ziskbit" / "midi-deck.json",
            "ziskbit_ambilight": apps / "ambilight.json",
        }
        self._ecrire(sources["tuya_devices"], [
            {"name": "Lampe locale", "id": "ID_LOCAL_SECRETE", "key": "CLE_LOCAL_SECRETE",
             "ip": "192.0.2.10", "category": "dj"},
        ])
        self._ecrire(sources["tuya_lampes"], [
            {"name": "Lampe locale", "ip": "192.0.2.10"},
            {"name": "Lampe cloud", "type": "cloud", "device_id": "CLOUD_ID_SECRETE"},
        ])
        self._ecrire(sources["tuya_lampe_gui_config"], {
            "rooms": ["Salon", "Bureau"],
            "rooms_by_lamp": {
                "Lampe locale|192.0.2.10": "Bureau",
                "cloud|CLOUD_ID_SECRETE": "Salon",
            },
            "lamp_names": {
                "Lampe locale|192.0.2.10": "Lumière bureau",
                "cloud|CLOUD_ID_SECRETE": "Lumière cloud",
            },
            "enabled_lamps": [],
            "enabled_buttons": ["INTERRUPTEUR_SECRETE"],
            "button_actions": {
                "INTERRUPTEUR_SECRETE": {
                    "single_click": "on", "double_click": "off_all", "long_press": "brightness_down",
                },
            },
            "button_targets": {"INTERRUPTEUR_SECRETE": "Bureau"},
            "button_gateways": {"INTERRUPTEUR_SECRETE": {"secret": "GATEWAY_SECRET"}},
            "button_transition_seconds": 4,
            "etages": [{"nom": "rez-de-chaussee", "pieces": ["Bureau"]}],
        })
        self._ecrire(sources["ziskbit_preferences_eclairage"], {
            "blancs": {"travail": [90, 80], "normal": [100, 50]},
            "demarrage": {"luminosite": 70, "temperature": 50},
            "secret": "PREF_SECRET",
        })
        self._ecrire(sources["ziskbit_midi_deck"], {
            "appareils": {
                "m-audio-trigger-finger-pro": {
                    "banques": {
                        "A": {
                            "pad_01": {
                                "mapped": True, "type": "lampe", "cible": "luminosite",
                                "args": "", "lampes": "Lampe locale|Lampe cloud",
                                "titre": "SECRET_TITRE",
                            },
                            "pad_02": {
                                "mapped": True, "type": "launch_exe",
                                "cible": r"C:\secret\app.exe", "args": "TOKEN_SECRET",
                                "titre": "SECRET_TITRE",
                            },
                        },
                    },
                    "profils": {},
                },
            },
        })
        self._ecrire(sources["ziskbit_ambilight"], {
            "placements": {"Lampe locale": "gauche", "Inconnue": "droite"},
            "luminosite": 0.65, "blanc_max": 5, "lumieres_blanches": False,
            "lissage": 0.3, "fps": 12, "ecran": 1,
            "secret": "AMBILIGHT_SECRET",
        })
        return sources

    def test_export_neutre_masque_les_secrets_et_preserve_les_sources(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            sources = self._sources(racine)
            originaux = {label: path.read_bytes() for label, path in sources.items()}

            resultat = exporter(sources, racine / "exports", horodatage="20260101-120000")
            export = json.loads((resultat / "export.json").read_text(encoding="utf-8"))
            rapport = json.loads((resultat / "rapport.json").read_text(encoding="utf-8"))
            texte_exporte = (resultat / "export.json").read_text(encoding="utf-8")
            texte_rapport = (resultat / "rapport.json").read_text(encoding="utf-8")

            self.assertEqual(export["format"], "ziskbit-eclairage-export-neutre")
            self.assertEqual(export["version"], 1)
            self.assertEqual(len(export["appareils"]), 2)
            local = next(a for a in export["appareils"] if a["nom_technique"] == "Lampe locale")
            cloud = next(a for a in export["appareils"] if a["nom_technique"] == "Lampe cloud")
            self.assertEqual(local["resolution"], "local_resolu")
            self.assertEqual(local["piece"], "Bureau")
            self.assertEqual(cloud["resolution"], "cloud_non_verifie")
            self.assertEqual(export["interrupteurs"][0]["id"], "inter-001")
            self.assertTrue(export["interrupteurs"][0]["actif"])

            mappings = export["midi"]
            lampe = next(m for m in mappings if m["type"] == "lampe")
            self.assertEqual(lampe["selection"], "selection")
            self.assertEqual(len(lampe["cibles"]), 2)
            self.assertTrue(lampe["continu"])
            autre = next(m for m in mappings if m["type"] == "launch_exe")
            self.assertEqual(autre["details"], "masques")
            self.assertNotIn("cible", autre)
            self.assertNotIn("args", autre)
            self.assertEqual(rapport["comptages"]["mappings_midi"], 2)
            self.assertEqual(rapport["ambilight_placements_non_resolus"], 1)
            self.assertTrue(rapport["originaux_inchanges"])

            for secret in (
                "ID_LOCAL_SECRETE", "CLE_LOCAL_SECRETE", "CLOUD_ID_SECRETE",
                "INTERRUPTEUR_SECRETE", "GATEWAY_SECRET", "PREF_SECRET",
                "TOKEN_SECRET", "SECRET_TITRE", "AMBILIGHT_SECRET", "192.0.2.10",
                r"C:\secret\app.exe",
            ):
                self.assertNotIn(secret, texte_exporte)
                self.assertNotIn(secret, texte_rapport)
            for label, path in sources.items():
                self.assertEqual(path.read_bytes(), originaux[label])

            second = exporter(sources, racine / "exports", horodatage="20260101-120000")
            self.assertEqual(
                (resultat / "export.json").read_bytes(), (second / "export.json").read_bytes()
            )

    def test_doublons_et_references_ambigues_sont_signales(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            sources = self._sources(racine)
            self._ecrire(sources["tuya_devices"], [])
            self._ecrire(sources["tuya_lampes"], [
                {"name": "Lampe locale", "ip": "192.0.2.10"},
                {"name": "Lampe locale", "ip": "192.0.2.10"},
            ])
            self._ecrire(sources["ziskbit_midi_deck"], {
                "appareils": {
                    "m-audio-trigger-finger-pro": {
                        "banques": {"A": {"pad_01": {
                            "mapped": True, "type": "lampe", "lampes": "Lampe locale",
                        }}},
                        "profils": {},
                    },
                },
            })

            resultat = exporter(sources, racine / "exports")
            export = json.loads((resultat / "export.json").read_text(encoding="utf-8"))
            rapport = json.loads((resultat / "rapport.json").read_text(encoding="utf-8"))

            self.assertEqual(len(export["appareils"]), 2)
            self.assertTrue(all(a["doublon"] for a in export["appareils"]))
            self.assertEqual(len(rapport["doublons"]), 1)
            self.assertEqual(len(rapport["appareils_non_resolus"]), 2)
            self.assertEqual(export["midi"][0]["cibles_non_resolues"], 1)
            self.assertEqual(rapport["midi_cibles_non_resolues"], 1)

    def test_json_invalide_est_signale_sans_interrompre(self):
        with tempfile.TemporaryDirectory() as temporaire:
            racine = Path(temporaire)
            sources = self._sources(racine)
            sources["tuya_lampes"].write_text("{json invalide", encoding="utf-8")

            resultat = exporter(sources, racine / "exports")
            rapport = json.loads((resultat / "rapport.json").read_text(encoding="utf-8"))

            self.assertIn("tuya_lampes", rapport["erreurs_sources"])
            self.assertEqual(rapport["comptages"]["appareils"], 0)


if __name__ == "__main__":
    unittest.main()
