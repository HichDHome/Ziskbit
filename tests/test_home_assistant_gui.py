import unittest

from Ziskbit.apps.home_assistant_gui import (
    filtrer_etats,
    parse_variables_texte,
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


if __name__ == "__main__":
    unittest.main()
