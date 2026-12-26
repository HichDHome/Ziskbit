import io
import json
import tempfile
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from Ziskbit.apps.home_assistant_client import (
    HomeAssistantAuthError,
    HomeAssistantAPIError,
    HomeAssistantClient,
    HomeAssistantUnavailable,
    client_depuis_config,
    config_formulaire,
    enregistrer_config,
)


class ReponseFake:
    def __init__(self, payload=None, status=200, brut=None):
        self.status = status
        self.brut = brut if brut is not None else json.dumps(payload).encode("utf-8")

    def read(self):
        return self.brut

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class OpenerFake:
    def __init__(self, routes=None, resultats=None):
        self.routes = routes or {}
        self.resultats = list(resultats or [])
        self.appels = []

    def open(self, request, timeout=None):
        self.appels.append(request)
        if self.resultats:
            resultat = self.resultats.pop(0)
            if isinstance(resultat, BaseException):
                raise resultat
            return resultat
        cle = (request.method, request.full_url)
        if cle not in self.routes:
            raise AssertionError("Requête inattendue : {}".format(cle))
        resultat = self.routes[cle]
        if isinstance(resultat, BaseException):
            raise resultat
        return resultat


def http_error(requête, code):
    return urllib.error.HTTPError(requête.full_url, code, "error", {}, io.BytesIO(b"{}"))


class HomeAssistantClientTests(unittest.TestCase):
    def client(self, opener, **kwargs):
        return HomeAssistantClient(
            "http://ha.local:8123", "TOKEN_SECRETE", opener=opener,
            delai_reconnexion=60, **kwargs
        )

    def test_disponible_utilise_le_jeton_sans_l_exposer(self):
        url = "http://ha.local:8123/api/"
        opener = OpenerFake(routes={("GET", url): ReponseFake({"message": "API running."})})
        client = self.client(opener)

        self.assertTrue(client.disponible())
        demande = opener.appels[0]
        self.assertEqual(demande.get_header("Authorization"), "Bearer TOKEN_SECRETE")
        self.assertEqual(demande.full_url, url)

    def test_etats_entite_scenes_scripts_et_capacites(self):
        states = [
            {"entity_id": "light.salon", "state": "on",
             "attributes": {"brightness": 120, "supported_features": 39}},
            {"entity_id": "scene.repos", "state": "on", "attributes": {}},
            {"entity_id": "script.fermer", "state": "off", "attributes": {}},
        ]
        base = "http://ha.local:8123/api/"
        opener = OpenerFake(routes={
            ("GET", base + "states"): ReponseFake(states),
            ("GET", base + "states/light.salon"): ReponseFake(states[0]),
            ("GET", base + "services"): ReponseFake([{"domain": "light"}]),
        })
        client = self.client(opener)

        self.assertEqual(len(client.etats()), 3)
        self.assertEqual(client.etat("light.salon")["entity_id"], "light.salon")
        self.assertEqual([s["entity_id"] for s in client.scenes()], ["scene.repos"])
        self.assertEqual([s["entity_id"] for s in client.scripts()], ["script.fermer"])
        capacites = client.capacites("light.salon")
        self.assertEqual(capacites["supported_features"], 39)
        self.assertIn("brightness", capacites["attributs"])
        self.assertNotIn("120", json.dumps(capacites))
        self.assertEqual(client.services(), [{"domain": "light"}])

    def test_scene_et_script_envoient_les_bons_services(self):
        base = "http://ha.local:8123/api/"
        opener = OpenerFake(routes={
            ("POST", base + "services/scene/turn_on"): ReponseFake([]),
            ("POST", base + "services/script/turn_on"): ReponseFake([]),
        })
        client = self.client(opener)

        client.declencher_scene("scene.repos")
        client.executer_script("script.fermer", {"delai": 2})

        scene, script = opener.appels
        self.assertEqual(json.loads(scene.data), {"entity_id": "scene.repos"})
        self.assertEqual(json.loads(script.data), {
            "entity_id": "script.fermer", "variables": {"delai": 2},
        })
        self.assertEqual(script.get_header("Content-type"), "application/json")

    def test_commandes_lumiere_valident_domaine_service_et_payload(self):
        base = "http://ha.local:8123/api/"
        opener = OpenerFake(routes={
            ("GET", base + "states"): ReponseFake([
                {"entity_id": "light.salon", "state": "on", "attributes": {}},
                {"entity_id": "switch.salon", "state": "off", "attributes": {}},
            ]),
            ("POST", base + "services/light/turn_on"): ReponseFake([]),
            ("POST", base + "services/light/turn_off"): ReponseFake([]),
            ("POST", base + "services/light/toggle"): ReponseFake([]),
        })
        client = self.client(opener)

        self.assertEqual([e["entity_id"] for e in client.lumieres()], ["light.salon"])
        client.commander_lumiere("light.salon", "turn_on", {"brightness": 128})
        client.commander_lumiere("light.salon", "turn_off")
        client.commander_lumiere("light.salon", "toggle")
        payloads = [json.loads(demande.data) for demande in opener.appels[1:]]
        self.assertEqual(payloads, [
            {"brightness": 128, "entity_id": "light.salon"},
            {"entity_id": "light.salon"},
            {"entity_id": "light.salon"},
        ])
        with self.assertRaises(ValueError):
            client.commander_lumiere("switch.salon", "turn_on")
        with self.assertRaises(ValueError):
            client.commander_lumiere("light.salon", "delete")
        with self.assertRaises(ValueError):
            client.commander_lumiere("light.salon", "turn_on", ["invalide"])

    def test_historique_filtere_entite_et_valide_reponse(self):
        payload = [[
            {"entity_id": "light.bureau", "state": "on",
             "attributes": {"brightness": 128}},
        ]]
        opener = OpenerFake(resultats=[ReponseFake(payload)])
        client = self.client(opener)
        self.assertEqual(client.historique("light.bureau", 24), payload)
        demande = opener.appels[0]
        parsed = urllib.parse.urlsplit(demande.full_url)
        self.assertIn("/api/history/period/", parsed.path)
        requete = urllib.parse.parse_qs(parsed.query)
        self.assertEqual(requete["filter_entity_id"], ["light.bureau"])
        self.assertEqual(requete["minimal_response"], ["true"])
        self.assertIn("end_time", requete)
        with self.assertRaises(ValueError):
            client.historique("light.bureau", 0)
        opener_invalide = OpenerFake(resultats=[ReponseFake({"invalide": True})])
        with self.assertRaises(HomeAssistantAPIError):
            self.client(opener_invalide).historique("light.bureau")

    def test_erreurs_http_et_json_sont_sures(self):
        base = "http://ha.local:8123/api/"
        demande_401 = urllib.request.Request(base + "states")
        opener = OpenerFake(routes={
            ("GET", base + "states"): http_error(demande_401, 401),
            ("GET", base + "states/light.salon"): ReponseFake(brut=b"{invalide"),
        })
        client = self.client(opener)
        with self.assertRaises(HomeAssistantAuthError) as contexte:
            client.etats()
        self.assertNotIn("TOKEN_SECRETE", str(contexte.exception))
        with self.assertRaises(HomeAssistantAPIError):
            client.etat("light.salon")

    def test_http_503_entre_dans_la_reconnexion(self):
        base = "http://ha.local:8123/api/"
        demande = urllib.request.Request(base)
        opener = OpenerFake(routes={("GET", base): http_error(demande, 503)})
        client = self.client(opener)
        with self.assertRaises(HomeAssistantUnavailable):
            client.disponible()

    def test_reseau_ouvre_le_circuit_puis_reconnecte(self):
        opener = OpenerFake(resultats=[
            urllib.error.URLError("hors ligne"),
            urllib.error.URLError("hors ligne"),
            urllib.error.URLError("hors ligne"),
        ])
        client = self.client(opener)
        for _ in range(3):
            with self.assertRaises(HomeAssistantUnavailable):
                client.disponible()
        self.assertTrue(client.circuit_ouvert)
        with self.assertRaises(HomeAssistantUnavailable):
            client.disponible()
        self.assertEqual(len(opener.appels), 3)

        opener.resultats.append(ReponseFake({"message": "API running."}))
        self.assertTrue(client.reconnect())
        self.assertFalse(client.circuit_ouvert)
        self.assertEqual(len(opener.appels), 4)

    def test_configuration_locale_et_validation(self):
        with tempfile.TemporaryDirectory() as temporaire:
            chemin = Path(temporaire) / "home-assistant.json"
            chemin.write_text(json.dumps({
                "url": "http://ha.local:8123", "token": "TOKEN_SECRETE", "timeout": 3,
            }), encoding="utf-8")
            client = client_depuis_config(chemin)
            self.assertEqual(client.base_url, "http://ha.local:8123")
            self.assertEqual(client.timeout, 3)

            chemin.write_text(json.dumps({"url": "invalide", "token": "TOKEN_SECRETE"}),
                              encoding="utf-8")
            with self.assertRaises(ValueError) as contexte:
                client_depuis_config(chemin)
            self.assertNotIn("TOKEN_SECRETE", str(contexte.exception))

            chemin.write_text(json.dumps({
                "url": "http://ha.local:8123/api", "token": "TOKEN_SECRETE",
            }), encoding="utf-8")
            with self.assertRaises(ValueError):
                client_depuis_config(chemin)


    def test_formulaire_et_enregistrement_preservent_les_reglages(self):
        with tempfile.TemporaryDirectory() as temporaire:
            chemin = Path(temporaire) / "home-assistant.json"
            chemin.write_text(json.dumps({
                "url": "http://ha.local:8123",
                "token": "ANCIEN_JETON",
                "timeout": 10,
                "midi": {"mode": "legacy", "lampes": {"Salon": ["light.salon"]}},
            }), encoding="utf-8")
            publics = config_formulaire(chemin)
            self.assertEqual(publics, {"url": "http://ha.local:8123", "timeout": "10"})
            self.assertNotIn("token", publics)
            self.assertNotIn("ANCIEN_JETON", str(publics))

            enregistrer_config("http://ha.local:8123/", "", 4, chemin)
            config = json.loads(chemin.read_text(encoding="utf-8"))
            self.assertEqual(config["url"], "http://ha.local:8123")
            self.assertEqual(config["token"], "ANCIEN_JETON")
            self.assertEqual(config["timeout"], 4.0)
            self.assertEqual(config["midi"]["mode"], "legacy")
            self.assertEqual(config["midi"]["lampes"], {"Salon": ["light.salon"]})
            sauvegardes = list(Path(temporaire).glob("home-assistant.json.bak-*"))
            self.assertEqual(len(sauvegardes), 1)
            self.assertEqual(
                json.loads(sauvegardes[0].read_text(encoding="utf-8"))["token"],
                "ANCIEN_JETON",
            )

    def test_reparation_avec_sauvegarde_et_erreurs_sans_jeton(self):
        with tempfile.TemporaryDirectory() as temporaire:
            chemin = Path(temporaire) / "home-assistant.json"
            chemin.write_text("{configuration cassée", encoding="utf-8")
            self.assertEqual(config_formulaire(chemin), {"url": "", "timeout": "10"})
            enregistrer_config("http://ha.local:8123", "NOUVEAU_JETON", 3, chemin)
            config = json.loads(chemin.read_text(encoding="utf-8"))
            self.assertEqual(config["token"], "NOUVEAU_JETON")
            sauvegardes = list(Path(temporaire).glob("home-assistant.json.bak-*"))
            self.assertEqual(len(sauvegardes), 1)
            self.assertEqual(sauvegardes[0].read_text(encoding="utf-8"), "{configuration cassée")
            enregistrer_config("http://ha.local:8123", "", 4, chemin)
            self.assertEqual(len(list(Path(temporaire).glob("home-assistant.json.bak-*"))), 2)
            avant = chemin.read_bytes()
            with self.assertRaises(ValueError) as contexte:
                enregistrer_config("URL invalide", "NOUVEAU_JETON", 3, chemin)
            self.assertNotIn("NOUVEAU_JETON", str(contexte.exception))
            self.assertEqual(chemin.read_bytes(), avant)
            nouveau = Path(temporaire) / "nouveau.json"
            with self.assertRaises(ValueError):
                enregistrer_config("http://ha.local:8123", "", 3, nouveau)
            self.assertFalse(nouveau.exists())


if __name__ == "__main__":
    unittest.main()
