import copy
import json
import tempfile
import unittest
from pathlib import Path

from Ziskbit.apps.home_assistant_client import HomeAssistantAPIError, HomeAssistantUnavailable
from Ziskbit.apps.midi_ha_bridge import (
    definir_mode,
    executer_action_ha,
    executer_lampe_route,
    mode_courant,
)


class HAClientFake:
    def __init__(self, erreur_disponible=None, erreur_service=None):
        self.erreur_disponible = erreur_disponible
        self.erreur_service = erreur_service
        self.appels = []
        self.scripts = []
        self.disponibilites = 0

    def disponible(self):
        self.disponibilites += 1
        if self.erreur_disponible:
            raise self.erreur_disponible
        return True

    def appeler_service(self, domaine, service, donnees=None):
        self.appels.append((domaine, service, donnees or {}))
        if self.erreur_service:
            raise self.erreur_service
        return []

    def executer_script(self, script_id, variables=None):
        self.scripts.append((script_id, variables or {}))
        return []


class MidiHABridgeTests(unittest.TestCase):
    def config(self, racine, mode, lampes=None):
        chemin = racine / "home-assistant.json"
        chemin.write_text(json.dumps({
            "url": "http://ha.local:8123",
            "token": "TOKEN_TEST",
            "timeout": 2,
            "midi": {"mode": mode, "lampes": lampes or {}},
        }), encoding="utf-8")
        return chemin

    def test_legacy_conserve_le_mapping_et_ignore_les_nouvelles_actions(self):
        with tempfile.TemporaryDirectory() as temporaire:
            chemin = self.config(Path(temporaire), "legacy")
            entry = {"mapped": True, "type": "lampe", "cible": "onoff", "args": "toggle"}
            original = copy.deepcopy(entry)
            legacy = []
            ha = HAClientFake()

            resultat = executer_lampe_route(
                entry, executer_legacy=lambda: legacy.append("legacy"),
                client=ha, config_path=chemin,
            )

            self.assertTrue(resultat)
            self.assertEqual(legacy, ["legacy"])
            self.assertEqual(entry, original)
            self.assertEqual(ha.appels, [])
            self.assertFalse(executer_action_ha(
                {"type": "home_assistant_scene", "cible": "scene.repos"},
                client=ha, config_path=chemin,
            ))

    def test_home_assistant_traduit_onoff_et_luminosite_discrets(self):
        with tempfile.TemporaryDirectory() as temporaire:
            chemin = self.config(Path(temporaire), "home_assistant", {
                "Lampe salon": ["light.salon"],
            })
            ha = HAClientFake()
            legacy = []
            onoff = {"type": "lampe", "cible": "onoff", "args": "toggle",
                     "lampes": ["Lampe salon"]}

            self.assertTrue(executer_lampe_route(
                onoff, executer_legacy=lambda: legacy.append(1), client=ha, config_path=chemin,
            ))
            self.assertEqual(ha.appels[-1], (
                "light", "toggle", {"entity_id": ["light.salon"]},
            ))

            luminosite = {"type": "lampe", "cible": "luminosite", "args": "",
                          "lampes": ["Lampe salon"]}
            self.assertTrue(executer_lampe_route(
                luminosite, valeur=64, executer_legacy=lambda: legacy.append(1),
                client=ha, config_path=chemin,
            ))
            self.assertEqual(ha.appels[-1][2]["brightness_pct"], 50)
            self.assertEqual(legacy, [])

    def test_indisponibilite_avant_envoi_replie_en_legacy_sans_double_commande(self):
        with tempfile.TemporaryDirectory() as temporaire:
            chemin = self.config(Path(temporaire), "home_assistant", {
                "Lampe salon": ["light.salon"],
            })
            entry = {"type": "lampe", "cible": "onoff", "args": "toggle",
                     "lampes": ["Lampe salon"]}
            legacy = []
            ha = HAClientFake(erreur_disponible=HomeAssistantUnavailable("hors ligne"))

            self.assertTrue(executer_lampe_route(
                entry, executer_legacy=lambda: legacy.append(1), client=ha, config_path=chemin,
            ))
            self.assertEqual(legacy, [1])
            self.assertEqual(ha.appels, [])

            ha = HAClientFake(erreur_service=HomeAssistantAPIError("échec HTTP"))
            with self.assertRaises(HomeAssistantAPIError):
                executer_lampe_route(
                    entry, executer_legacy=lambda: legacy.append(1), client=ha, config_path=chemin,
                )
            self.assertEqual(legacy, [1])
            self.assertEqual(len(ha.appels), 1)

    def test_continus_et_parametres_non_traduits_restent_en_legacy(self):
        with tempfile.TemporaryDirectory() as temporaire:
            chemin = self.config(Path(temporaire), "home_assistant", {
                "Lampe salon": ["light.salon"],
            })
            ha = HAClientFake()
            legacy = []
            for entry, continu in (
                ({"type": "lampe", "cible": "luminosite", "args": ""}, True),
                ({"type": "lampe", "cible": "couleur", "args": "120"}, False),
            ):
                self.assertTrue(executer_lampe_route(
                    entry, valeur=64, continu=continu,
                    executer_legacy=lambda: legacy.append(1), client=ha, config_path=chemin,
                ))
            self.assertEqual(len(legacy), 2)
            self.assertEqual(ha.appels, [])

    def test_selections_incompletes_et_toggle_multiple_restent_en_legacy(self):
        with tempfile.TemporaryDirectory() as temporaire:
            chemin = self.config(Path(temporaire), "home_assistant", {
                "Lampe salon": ["light.salon", "light.salon_2"],
            })
            ha = HAClientFake()
            legacy = []
            for entry in (
                {"type": "lampe", "cible": "luminosite", "args": "40"},
                {"type": "lampe", "cible": "luminosite", "args": "40",
                 "lampes": ["Lampe salon", "Lampe inconnue"]},
                {"type": "lampe", "cible": "onoff", "args": "toggle",
                 "lampes": ["Lampe salon"]},
            ):
                self.assertTrue(executer_lampe_route(
                    entry, executer_legacy=lambda: legacy.append(1),
                    client=ha, config_path=chemin,
                ))
            self.assertEqual(len(legacy), 3)
            self.assertEqual(ha.appels, [])

    def test_mirror_exige_un_accord_booleen_et_ne_rejoue_pas_legacy(self):
        with tempfile.TemporaryDirectory() as temporaire:
            chemin = self.config(Path(temporaire), "mirror", {
                "Lampe salon": ["light.salon"],
            })
            entry = {"type": "lampe", "cible": "onoff", "args": "toggle",
                     "lampes": ["Lampe salon"], "mirror": True}
            legacy = []
            ha = HAClientFake()
            self.assertTrue(executer_lampe_route(
                entry, cle_action="pad_1", executer_legacy=lambda: legacy.append(1),
                client=ha, config_path=chemin,
            ))
            self.assertEqual(len(legacy), 1)
            self.assertEqual(len(ha.appels), 1)

            entry["mirror"] = "true"  # Une chaîne ne doit jamais armer le mirror.
            self.assertTrue(executer_lampe_route(
                entry, cle_action="pad_2", executer_legacy=lambda: legacy.append(1),
                client=ha, config_path=chemin,
            ))
            self.assertEqual(len(legacy), 2)
            self.assertEqual(len(ha.appels), 1)

            entry["mirror"] = True
            ha = HAClientFake(erreur_service=HomeAssistantAPIError("échec"))
            self.assertTrue(executer_lampe_route(
                entry, cle_action="pad_3", executer_legacy=lambda: legacy.append(1),
                client=ha, config_path=chemin,
            ))
            self.assertEqual(len(legacy), 3)

    def test_nouvelles_actions_scene_script_et_service(self):
        with tempfile.TemporaryDirectory() as temporaire:
            chemin = self.config(Path(temporaire), "home_assistant")
            ha = HAClientFake()
            self.assertTrue(executer_action_ha({
                "type": "home_assistant_scene", "cible": "scene.repos",
                "args": '{"transition": 2}',
            }, client=ha, config_path=chemin))
            self.assertEqual(ha.appels[-1], (
                "scene", "turn_on", {"transition": 2, "entity_id": "scene.repos"},
            ))

            self.assertTrue(executer_action_ha({
                "type": "home_assistant_script", "cible": "script.fermer",
                "args": '{"delai": 2}',
            }, client=ha, config_path=chemin))
            self.assertEqual(ha.scripts[-1], ("script.fermer", {"delai": 2}))

            self.assertTrue(executer_action_ha({
                "type": "home_assistant_service", "cible": "light.turn_on",
                "args": '{"entity_id": "light.salon", "brightness_pct": 40}',
            }, client=ha, config_path=chemin))
            self.assertEqual(ha.appels[-1], (
                "light", "turn_on", {"entity_id": "light.salon", "brightness_pct": 40},
            ))

    def test_definir_mode_preserve_la_configuration_locale(self):
        with tempfile.TemporaryDirectory() as temporaire:
            chemin = self.config(Path(temporaire), "legacy", {"Lampe": ["light.salon"]})
            definir_mode("mirror", chemin)
            config = json.loads(chemin.read_text(encoding="utf-8"))
            self.assertEqual(config["midi"]["mode"], "mirror")
            self.assertEqual(config["midi"]["lampes"], {"Lampe": ["light.salon"]})
            self.assertEqual(config["url"], "http://ha.local:8123")
            self.assertEqual(config["token"], "TOKEN_TEST")
            self.assertEqual(mode_courant(chemin), "mirror")


if __name__ == "__main__":
    unittest.main()
