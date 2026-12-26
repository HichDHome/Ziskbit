import queue
import unittest
from unittest.mock import Mock, patch

from Ziskbit.apps import home_assistant_gui
from Ziskbit.apps.home_assistant_gui import (
    filtrer_etats,
    intensite_etat,
    mode_disposition,
    parse_variables_texte,
    points_intensite,
    repartition_etats,
    resume_etat,
)


class HomeAssistantGuiTests(unittest.TestCase):
    def setUp(self):
        self.etats = [
            {"entity_id": "light.salon", "state": "on",
             "attributes": {"secret": "VALEUR_SENSIBLE"}},
            {"entity_id": "light.bureau", "state": "off", "attributes": {}},
            {"entity_id": "scene.repos", "state": "on", "attributes": {}},
            {"entity_id": "script.fermer", "state": "off", "attributes": {}},
        ]

    def test_filtre_domaine_et_recherche(self):
        self.assertEqual(
            [e["entity_id"] for e in filtrer_etats(self.etats, "light")],
            ["light.salon", "light.bureau"],
        )
        self.assertEqual(
            [e["entity_id"] for e in filtrer_etats(self.etats, recherche="salon")],
            ["light.salon"],
        )
        self.assertEqual(filtrer_etats(None), [])

    def test_resume_n_expose_pas_les_attributs(self):
        resume = resume_etat(self.etats[0])
        self.assertEqual(resume, "light.salon — on")
        self.assertNotIn("VALEUR_SENSIBLE", resume)
        self.assertNotIn("secret", resume)

    def test_variables_json_valides_et_invalides(self):
        self.assertEqual(parse_variables_texte(""), {})
        self.assertEqual(parse_variables_texte('{"delai": 2}'), {"delai": 2})
        for texte in ("[1, 2]", "{json invalide"):
            with self.subTest(texte=texte), self.assertRaises(ValueError):
                parse_variables_texte(texte)


    def test_repartition_etats_utilise_uniquement_les_domaines(self):
        self.assertEqual(
            repartition_etats(self.etats),
            [("light", 2), ("scene", 1), ("script", 1)],
        )
        self.assertEqual(repartition_etats(None), [])
        self.assertNotIn("VALEUR_SENSIBLE", str(repartition_etats(self.etats)))

    def test_panneau_simplifie_masque_scripts(self):
        volet = Mock()
        with patch.object(home_assistant_gui, "NavigationOnglets") as navigation:
            home_assistant_gui.VoletHomeAssistant._construire_onglets(volet)
        volet._construire_connexion.assert_called_once_with(navigation.return_value)
        volet._construire_etats.assert_called_once_with()
        volet._construire_bureau.assert_called_once_with()
        volet._construire_scenes.assert_called_once_with()
        volet._construire_scripts.assert_not_called()

    def test_commande_groupee_toutes_pieces_exige_confirmation(self):
        volet = Mock()
        volet.piece_var.get.return_value = "Toutes les pièces"
        volet._entity_ids_vues.return_value = ["light.bureau"]
        with patch.object(home_assistant_gui.messagebox, "askyesno", return_value=False):
            home_assistant_gui.VoletHomeAssistant._commander_vue(volet, "turn_on")
        volet._executer_service_multiple.assert_not_called()

        with patch.object(home_assistant_gui.messagebox, "askyesno", return_value=True) as confirmation:
            home_assistant_gui.VoletHomeAssistant._commander_vue(volet, "turn_on")
        confirmation.assert_called_once()
        volet._executer_service_multiple.assert_called_once_with("turn_on", ["light.bureau"], {})

    def test_action_ok_conserve_le_verrou_pendant_rafraichissement(self):
        volet = Mock()
        volet.ferme = False
        volet._events = queue.Queue()
        volet._events.put(("action_ok", "Commande envoyée"))
        callbacks = {}
        volet._apres_ids = set()
        def programmer(delai, callback, idle=False):
            callbacks[delai] = callback
            identifiant = "apres-" + str(delai)
            volet._apres_ids.add(identifiant)
            return identifiant
        volet._programmer_apres.side_effect = programmer

        home_assistant_gui.VoletHomeAssistant._traiter_events(volet)

        self.assertTrue(volet._occupation)
        self.assertIn(600, callbacks)
        callbacks[600]()
        volet.actualiser.assert_called_once_with(force=True)

    def test_erreur_evenement_ne_stoppe_pas_la_boucle(self):
        volet = Mock()
        volet.ferme = False
        volet._occupation = True
        volet._events.get_nowait.side_effect = RuntimeError("erreur simulée")
        volet._apres_ids = set()

        home_assistant_gui.VoletHomeAssistant._traiter_events(volet)

        self.assertFalse(volet._occupation)
        volet._programmer_apres.assert_called_once_with(100, volet._traiter_events)

    def test_dispositions_automatiques_et_manuelles(self):
        self.assertEqual(mode_disposition("Auto", 1080, 1920), "vertical")
        self.assertEqual(mode_disposition("Auto", 2560, 1440), "wqhd")
        self.assertEqual(mode_disposition("Vertical", 2560, 1440), "vertical")
        self.assertEqual(mode_disposition("WQHD", 1080, 1920), "wqhd")

    def test_points_intensite_sans_donnees_inventees(self):
        historique = [[
            {"state": "on", "attributes": {"brightness": 128},
             "last_changed": "2026-12-26T10:00:00Z"},
            {"state": "off", "attributes": {},
             "last_changed": "2026-12-26T11:00:00+00:00"},
            {"state": "on", "attributes": {},
             "last_changed": "2026-12-26T12:00:00+00:00"},
            {"state": "on", "attributes": {"brightness": 255},
             "last_changed": "2026-12-26T13:00:00+00:00"},
        ]]
        points = points_intensite(historique)
        self.assertEqual([valeur for _instant, valeur in points], [128.0, 0.0, 255.0])
        self.assertEqual([instant for instant, _valeur in points], sorted(
            instant for instant, _valeur in points
        ))
        self.assertIsNone(intensite_etat({"state": "on", "attributes": {}}))
        self.assertEqual(points_intensite([]), [])


if __name__ == "__main__":
    unittest.main()
