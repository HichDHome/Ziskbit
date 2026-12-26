import importlib.util
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock


class MidiNexusIntegrationTests(unittest.TestCase):
    def test_dispatch_legacy_et_nouvelle_action_ha(self):
        apps = Path(__file__).resolve().parents[1] / "Ziskbit" / "apps"
        with tempfile.TemporaryDirectory() as temporaire, mock.patch.dict(
                os.environ, {"LOCALAPPDATA": temporaire}):
            config = Path(temporaire) / "Ziskbit" / "home-assistant.json"
            config.parent.mkdir(parents=True)
            config.write_text(json.dumps({
                "url": "http://ha.local:8123", "token": "TEST",
                "midi": {"mode": "legacy"},
            }), encoding="utf-8")
            sys.path.insert(0, str(apps))
            try:
                spec = importlib.util.spec_from_file_location(
                    "ziskbit_midi_nexus_integration_test", apps / "midi-nexus.py"
                )
                nexus = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(nexus)
                surcouche = types.SimpleNamespace(
                    PICTOS={}, SURCOUCHE=types.SimpleNamespace(afficher=lambda *args, **kwargs: None)
                )
                notifications = types.SimpleNamespace(notifier=lambda *args, **kwargs: None)
                with mock.patch.dict(sys.modules, {
                        "surcouche": surcouche, "notifications": notifications}), \
                        mock.patch.object(nexus, "journaliser", lambda *args, **kwargs: None), \
                        mock.patch.object(nexus, "piloter_lampe") as legacy, \
                        mock.patch.object(nexus, "envoyer_raccourci") as hotkey:
                    self.assertTrue(nexus.executer_action({
                        "mapped": True, "type": "lampe", "cible": "onoff", "args": "toggle",
                    }, "dev", "pad_1", {}))
                    legacy.assert_called_once()
                    self.assertTrue(nexus.executer_action({
                        "mapped": True, "type": "hotkey", "cible": "ctrl f1", "args": "",
                    }, "dev", "pad_2", {}))
                    hotkey.assert_called_once_with("ctrl f1")

                import midi_ha_bridge as bridge

                class FakeHA:
                    def __init__(self):
                        self.calls = []

                    def appeler_service(self, domaine, service, donnees=None):
                        self.calls.append((domaine, service, donnees or {}))

                fake = FakeHA()
                with mock.patch.dict(sys.modules, {
                        "surcouche": surcouche, "notifications": notifications}), \
                        mock.patch.object(nexus, "journaliser", lambda *args, **kwargs: None), \
                        mock.patch.object(bridge, "client_depuis_config", return_value=fake):
                    bridge.definir_mode("home_assistant", config)
                    self.assertTrue(nexus.executer_action({
                        "mapped": True, "type": "home_assistant_scene",
                        "cible": "scene.repos", "args": "",
                    }, "dev", "pad_3", {}))
                self.assertEqual(fake.calls, [
                    ("scene", "turn_on", {"entity_id": "scene.repos"}),
                ])
            finally:
                sys.path.remove(str(apps))
                sys.modules.pop("ziskbit_midi_nexus_integration_test", None)


if __name__ == "__main__":
    unittest.main()
