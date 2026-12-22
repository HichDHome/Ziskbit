# =====================================================================
#  lampe.py : controle de plusieurs lampes Tuya (Ceiling Lamp RGB, Battletron)
#
#  Utilisation :
#     python lampe.py detect            -> cherche le protocole de chaque lampe
#     python lampe.py status            -> affiche l'etat de chaque lampe
#     python lampe.py on | off          -> allume / eteint toutes les lampes
#     python lampe.py toggle            -> si une lampe est allumee : tout eteindre,
#                                          sinon tout allumer
#     python lampe.py travail | normal  -> blancs predefinis (voir WHITES)
#     python lampe.py pause             -> couleur de pause (voir PAUSE_RGB)
#     python lampe.py couleur R G B     -> couleur libre (0 a 255)
#
#  Les identifiants et cles viennent de C:\Users\<toi>\tuya\devices.json.
#  La liste des lampes se regle dans tuya\lampe_lampes.json (ou directement
#  dans le volet Eclairage : bouton "+ Lumiere" / "Supprimer" sur chaque carte).
#  Le protocole de chaque lampe est memorise dans tuya\lampe_proto.json.
#  Les erreurs sont ecrites dans : %TEMP%\lampe.log
# =====================================================================

import sys
import os
import json
import struct
import datetime
import ipaddress
from concurrent.futures import ThreadPoolExecutor

import tinytuya


def _pastille_lumiere(nom, allume):
    """Émet une pastille de surcouche quand une lampe change d'état
    (allumée / éteinte). Ne jamais interférer avec le contrôle de la
    lampe : toutes les erreurs sont ignorées."""
    try:
        import surcouche
        etat = "allumée" if allume else "éteinte"
        surcouche.SURCOUCHE.afficher(
            "💡", None, "Lumière %s %s" % (nom, etat),
            cle_action="lumiere/%s/%s" % (nom, "on" if allume else "off"))
    except Exception:
        pass


# =====================================================================
#  CONFIGURATION
# =====================================================================
# Liste par defaut, utilisee uniquement pour creer lampe_lampes.json au
# premier lancement. Ensuite c'est le fichier utilisateur qui fait foi.
# "name" = nom exact de la lampe dans devices.json ; "ip" = son adresse IP.
# Une lampe Tuya dont l'IP n'est pas une vraie adresse (ex. 192.168.x.x) est
# simplement ignoree : remplace-la par l'IP reelle quand tu la connais
# (python -m tinytuya scan, dans le dossier tuya).
LAMPS_DEFAUT = [
    {"name": "Ceiling Lamp RGB",                   "ip": "192.168.1.XXX"},
    {"name": "Battletron Gaming Light Bar (2024)", "ip": "192.168.1.XXX"},
    # Lampe "virtuelle" : le RVB du PC (ventilateur/header ARGB de la carte
    # mere), pilote par le serveur SDK d'OpenRGB (pas de devices.json Tuya).
    # "device" = appareil OpenRGB (index ou nom), "zone" = zone cible
    # (-1 = tout l'appareil), "leds" = nombre de LED force (utile quand
    # OpenRGB ne peut pas deviner combien de LED sont branchees sur un
    # header ARGB, par exemple un ventilateur RVB du CPU).
    {"name": "PC RVB", "type": "openrgb", "host": "127.0.0.1", "port": 6742,
     "device": 0, "zone": -1},
]

# Protocoles essayes par "detect" (version, type d'appareil).
# La 3.5 est INDISPENSABLE : c'est celle de la Ceiling Lamp RGB.
CANDIDATES = [
    (3.5, "default"),
    (3.4, "default"),
    (3.3, "default"),
    (3.3, "device22"),
    (3.2, "default"),
    (3.1, "default"),
]

WHITES    = {"travail": (90, 80), "normal": (100, 50)}   # (luminosite %, temperature %)
PAUSE_RGB = (60, 200, 120)

# Préférences utilisateur (Paramètres → Appareils → Éclairage) :
# %LOCALAPPDATA%\Ziskbit\lampe.json écrase les préréglages ci-dessus
# et l'état appliqué au démarrage. Fichier optionnel, relu à chaque
# lancement de lampe.py (une commande = un processus, donc à chaud).
LAMPE_PREFS = {}
try:
    _PREFS_FILE = os.path.join(
        os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
        "Ziskbit", "lampe.json")
    with open(_PREFS_FILE, "r", encoding="utf-8") as _f:
        _prefs = json.load(_f)
    if isinstance(_prefs, dict):
        LAMPE_PREFS = _prefs
except (OSError, ValueError):
    pass

for _nom, _valeurs in (LAMPE_PREFS.get("blancs") or {}).items():
    if _nom in WHITES and isinstance(_valeurs, (list, tuple)) and len(_valeurs) == 2:
        try:
            WHITES[_nom] = (max(0, min(100, int(_valeurs[0]))),
                            max(0, min(100, int(_valeurs[1]))))
        except (TypeError, ValueError):
            pass

TUYA_DIR     = os.environ.get("ZISKBIT_TUYA_DIR") or os.path.join(os.path.expanduser("~"), "tuya")
DEVICES_FILE = os.path.join(TUYA_DIR, "devices.json")
PROTO_FILE   = os.path.join(TUYA_DIR, "lampe_proto.json")
LAMPS_FILE   = os.path.join(TUYA_DIR, "lampe_lampes.json")
LOG_FILE     = os.path.join(os.environ.get("TEMP", "."), "lampe.log")


# ---------------------------------------------------------------------
#  Journal
# ---------------------------------------------------------------------
def write_log(msg, level="ERREUR"):
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write("{:%H:%M:%S}  {} : {}\n".format(datetime.datetime.now(), level, msg))
    except Exception:
        pass


def valid_ip(ip):
    """Vrai si 'ip' est une vraie adresse IP (192.168.x.x ne l'est pas)."""
    try:
        ipaddress.ip_address(ip)
        return True
    except ValueError:
        return False


# ---------------------------------------------------------------------
#  Memoire des protocoles : {"192.168.1.XXX": {"version": 3.5, "dev_type": "default"}}
# ---------------------------------------------------------------------
def save_protocols(data):
    with open(PROTO_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def load_protocols():
    if not os.path.exists(PROTO_FILE):
        return {}
    try:
        with open(PROTO_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}

    # Ancien format (une seule lampe) : {"version": 3.5, "dev_type": "default"}
    # -> on le rattache a la premiere lampe de la liste (la Ceiling Lamp RGB).
    if "version" in data and "dev_type" in data:
        legacy = {"version": data.pop("version"), "dev_type": data.pop("dev_type")}
        data.setdefault(LAMPS_DEFAUT[0]["ip"], legacy)
        try:
            save_protocols(data)
        except Exception:
            pass
    return data


# ---------------------------------------------------------------------
#  Connexion a une lampe
# ---------------------------------------------------------------------
class OpenRgbDevice:
    """RGB du PC (carte mere / ventilateur) pilote via le serveur SDK d'OpenRGB.

    Interface calquee sur tinytuya.BulbDevice (set_colour, set_white_percentage,
    turn_on, status) pour que lampe_gui et ambilight fonctionnent sans y voir
    que du feu. OpenRGB doit tourner avec son SDK Server actif (port 6742).

    Ciblage (champs de la lampe dans lampe_lampes.json) :
      "device" : index ou nom de l'appareil OpenRGB (defaut 0 = premier) ;
      "zone"   : index de la zone (-1 = toutes les zones de l'appareil) ;
      "leds"   : nombre de LED force. Un header ARGB ne dit pas a OpenRGB
                 combien de LED y sont branchees (zones a 0 LED) : avec ce
                 champ, on ecrit quand meme la couleur sur la zone.
    """

    def __init__(self, lamp):
        self.host = lamp.get("host", "127.0.0.1")
        self.port = int(lamp.get("port", 6742))
        self.cible = lamp.get("device", 0)          # index int ou nom d'appareil
        self.zone = int(lamp.get("zone", -1))       # -1 = toutes les zones
        self.leds_forces = lamp.get("leds")         # None = aucune force
        self.nom = lamp["name"]
        self._client = None
        self._appareil = None
        self._echec = "pas encore connecte"
        self._allume = False
        self._luminosite = 70
        self._temperature = 50
        self._derniere = (255, 255, 255)

    def _choisir_appareil(self, client):
        appareils = list(client.devices)
        if not appareils:
            raise RuntimeError("aucun appareil detecte par OpenRGB")
        if isinstance(self.cible, int) and not isinstance(self.cible, bool):
            if 0 <= self.cible < len(appareils):
                return appareils[self.cible]
            raise RuntimeError("appareil OpenRGB numero {} absent ({} appareil(s) detecte(s))".format(
                self.cible, len(appareils)))
        nom = str(self.cible).strip().casefold()
        for appareil in appareils:
            if str(appareil.name).strip().casefold() == nom:
                return appareil
        noms = ", ".join(str(a.name) for a in appareils)
        raise RuntimeError("appareil OpenRGB « {} » introuvable (detecte : {})".format(self.cible, noms))

    def _connecter(self):
        if self._client is not None:
            return True
        try:
            from openrgb import OpenRGBClient
            client = OpenRGBClient(self.host, self.port, name="Ziskbit")
            self._appareil = self._choisir_appareil(client)
            self._client = client
            self._activer_mode_direct()
            self._echec = None
            return True
        except ImportError:
            self._echec = "module 'openrgb' absent : lance python -m pip install openrgb-python avec le Python qui execute ce panneau"
            self._client = None
            return False
        except Exception as exc:
            self._echec = "OpenRGB injoignable sur {}:{} ({})".format(self.host, self.port, exc)
            self._client = None
            return False

    def _activer_mode_direct(self):
        for mode in getattr(self._appareil, "modes", []):
            if str(getattr(mode, "name", "")).lower() == "direct":
                self._appareil.set_mode(mode)
                return

    def status(self):
        if not self._connecter():
            return {"Error": self._echec}
        return {"dps": {"20": self._allume, "21": "direct", "22": self._luminosite}}

    def turn_on(self, nowait=False):
        if self._connecter():
            self._allume = True
            _pastille_lumiere(self.nom, True)

    def turn_off(self, nowait=False):
        self._allume = False
        self._appliquer(0, 0, 0)
        _pastille_lumiere(self.nom, False)

    def set_brightness_percentage(self, niveau, nowait=False):
        niveau = max(0, min(100, int(niveau)))
        self._luminosite = niveau
        if niveau == 0:
            self._appliquer(0, 0, 0)
            return
        facteur = niveau / 100.0
        r, g, b = self._derniere
        self._appliquer(int(r * facteur), int(g * facteur), int(b * facteur))

    def get_brightness_percentage(self, state=None):
        return self._luminosite

    def get_colourtemp_percentage(self, state=None):
        return self._temperature

    def set_timer(self, minutes):
        pass

    def set_musicmode(self, mode):
        pass

    def _ecrire_zone_brute(self, zone, couleur, nombre):
        """Ecrit `nombre` LED de `couleur` sur `zone`, meme si OpenRGB en declare 0.

        Necessaire pour les headers ARGB (ARGB_V2...) dont la zone apparait
        avec 0 LED : le controleur accepte quand meme une ecriture de zone
        avec un nombre de LED impose.
        """
        from openrgb import utils
        comms = zone.comms
        comms.send_header(
            zone.device_id,
            utils.PacketType.RGBCONTROLLER_UPDATEZONELEDS,
            struct.calcsize("iIH" + 3 * nombre * "b" + nombre * "x"))
        buff = struct.pack("iH", zone.id, nombre) + couleur.pack() * nombre
        buff = struct.pack("I", len(buff) + struct.calcsize("I")) + buff
        comms.send_data(buff)

    def _zone_zero_led(self, zone):
        return (not getattr(zone, "leds", None)) and not (getattr(zone, "segments", None) or [])

    def _ecrire_zone(self, zone, couleur):
        if self._zone_zero_led(zone):
            if self.leds_forces:
                self._ecrire_zone_brute(zone, couleur, int(self.leds_forces))
                return
            raise RuntimeError(
                "zone « {} » : OpenRGB n'y voit aucune LED. Si un eclairage est "
                "branche dessus, ajoute son nombre de LED (champ « leds ») a la "
                "lumiere dans le volet Eclairage, puis retente.".format(getattr(zone, "name", "?")))
        for led in zone.leds:
            led.set_color(couleur)

    def _appliquer(self, r, g, b):
        if not self._connecter():
            raise RuntimeError(self._echec)
        from openrgb.utils import RGBColor
        couleur = RGBColor(int(r), int(g), int(b))
        zones = getattr(self._appareil, "zones", [])
        if self.zone == -1 or not zones:
            # Toutes les zones : on ignore celles sans LED connue (header ARGB
            # vide), on ne se plaint que si rien n'a pu etre ecrit du tout.
            ecrites = 0
            for z in zones:
                if self._zone_zero_led(z) and not self.leds_forces:
                    continue
                self._ecrire_zone(z, couleur)
                ecrites += 1
            if ecrites == 0:
                raise RuntimeError(
                    "aucune zone pilotable sur « {} » : OpenRGB n'y voit aucune LED "
                    "(ajoute le nombre de LED des eclairages branches via le volet "
                    "Eclairage, champ « leds »)".format(self._appareil.name))
        else:
            if not 0 <= self.zone < len(zones):
                raise RuntimeError("zone OpenRGB numero {} absente ({} zone(s) sur « {} »)".format(
                    self.zone, len(zones), self._appareil.name))
            self._ecrire_zone(zones[self.zone], couleur)

    def set_colour(self, r, g, b):
        self._derniere = (max(0, min(255, int(r))), max(0, min(255, int(g))), max(0, min(255, int(b))))
        self._appliquer(*self._derniere)

    def set_white_percentage(self, luminosite, temperature):
        self._derniere = (255, 255, 255)
        self._luminosite = max(0, min(100, int(luminosite)))
        self._temperature = max(0, min(100, int(temperature)))
        n = max(15, min(255, int(255 * luminosite / 100)))
        self._appliquer(n, n, n)

    def set_hsv(self, h, s, v, nowait=False):
        """Même convention que tinytuya.BulbDevice.set_hsv : h, s, v flottants 0-1.
        La luminosité mémorisée module la couleur (comme pour le blanc)."""
        facteur = max(0, min(100, self._luminosite)) / 100.0
        import colorsys
        r, g, b = colorsys.hsv_to_rgb(max(0.0, min(1.0, float(h))),
                                      max(0.0, min(1.0, float(s))),
                                      max(0.0, min(1.0, float(v))))
        self.set_colour(int(r * 255 * facteur), int(g * 255 * facteur), int(b * 255 * facteur))


class CloudBulbDevice:
    """Ampoule Tuya pilotee via le cloud (tinytuya.Cloud.sendcommand).

    Interface calquee sur tinytuya.BulbDevice pour que lampe_gui et
    ambilight functioning sans modification. Utilise pour les ampoules
    Zigbee rattachees a une gateway multi-mode (category « dj »).

    Mapping DPS (confirme par test cloud) :
      switch_led      (bool)    -> on/off
      work_mode       (enum)    -> white / colour / scene / music
      bright_value_v2 (10-1000) -> luminosite 0-100 %
      temp_value_v2   (0-1000)  -> temperature couleur 0-100 %

    La configuration dans lampe_lampes.json :
      {"name": "ampoule salon", "type": "cloud", "device_id": "bff30..."}
    """

    CLOUD_CONFIG = os.path.join(TUYA_DIR, "tinytuya.json")

    def __init__(self, lamp):
        self.device_id = lamp["device_id"]
        self.nom = lamp["name"]
        self._cloud = None
        self._allume = False
        self._mode = "white"
        self._luminosite = 70
        self._temperature = 50
        self._derniere_rgb = (255, 255, 255)
        self._capacites = None

    def _client(self):
        if self._cloud is None:
            from tinytuya import Cloud
            self._cloud = Cloud(configFile=self.CLOUD_CONFIG)
        return self._cloud

    def _send(self, commands):
        """Envoie une liste de {code, value}. Le format DOIT etre
        {'commands': [{'code':..., 'value':...}]} sinon erreur 913."""
        payload = {"commands": [{"code": c, "value": v} for c, v in commands]}
        result = self._client().sendcommand(self.device_id, payload)
        if not (isinstance(result, dict) and result.get("success")):
            raise RuntimeError("Commande cloud refusee par Tuya : {}".format(result))
        return result

    def _get_dps(self):
        """Lit l'etat reel via le cloud. Renvoie {code: value}."""
        result = self._client().getstatus(self.device_id)
        if not (isinstance(result, dict) and result.get("success")):
            raise RuntimeError("Lecture cloud impossible : {}".format(result))
        rows = result.get("result") or []
        return {r.get("code"): r.get("value") for r in rows if isinstance(r, dict)}

    def capabilities(self):
        """Codes DPS réellement exposés par le cloud pour cet appareil.

        certains sous-appareils Zigbee n'exposent que ``switch_led`` ; il ne
        faut alors pas prétendre pouvoir faire une rampe de couleur ou de
        luminosité via cette route.
        """
        if self._capacites is None:
            self._capacites = set(self._get_dps())
        return set(self._capacites)

    # --- Interface BulbDevice ----------------------------------------

    def status(self):
        try:
            dps = self._get_dps()
        except Exception as exc:
            return {"Error": str(exc)}
        self._allume = bool(dps.get("switch_led", False))
        self._mode = str(dps.get("work_mode", self._mode))
        bright = dps.get("bright_value_v2")
        if isinstance(bright, (int, float)):
            self._luminosite = max(0, min(100, round((bright - 10) / 990 * 100)))
        temp = dps.get("temp_value_v2")
        if isinstance(temp, (int, float)):
            self._temperature = max(0, min(100, round(temp / 1000 * 100)))
        # Format compatible BulbDevice : dps "20"=on, "21"=mode
        return {"dps": {"20": self._allume, "21": self._mode,
                        "23": self._luminosite, "24": self._temperature}}

    def turn_on(self, nowait=False):
        self._send([("switch_led", True)])
        self._allume = True
        _pastille_lumiere(self.nom, True)

    def turn_off(self, nowait=False):
        self._send([("switch_led", False)])
        self._allume = False
        _pastille_lumiere(self.nom, False)

    def set_brightness_percentage(self, niveau, nowait=False):
        niveau = max(0, min(100, int(niveau)))
        self._luminosite = niveau
        if niveau == 0:
            self.turn_off()
            return
        self._send([("switch_led", True),
                    ("bright_value_v2", 10 + round(niveau / 100 * 990))])
        self._allume = True

    def get_brightness_percentage(self, state=None):
        if state and isinstance(state, dict):
            dps = state.get("dps", {})
            if "23" in dps:
                return dps["23"]
        return self._luminosite

    def get_colourtemp_percentage(self, state=None):
        if state and isinstance(state, dict):
            dps = state.get("dps", {})
            if "24" in dps:
                return dps["24"]
        return self._temperature

    def set_white_percentage(self, luminosite, temperature):
        lum = max(0, min(100, int(luminosite)))
        temp = max(0, min(100, int(temperature)))
        self._luminosite = lum
        self._temperature = temp
        self._mode = "white"
        commands = [("switch_led", True), ("work_mode", "white")]
        if lum > 0:
            commands.append(("bright_value_v2", 10 + round(lum / 100 * 990)))
        commands.append(("temp_value_v2", round(temp / 100 * 1000)))
        self._send(commands)
        self._allume = True

    def set_colour(self, r, g, b, nowait=False):
        self._derniere_rgb = (int(r), int(g), int(b))
        self._mode = "colour"
        commands = [("switch_led", True), ("work_mode", "colour")]
        if "colour_data_v2" in self.capabilities():
            # Format HSV16 attendu par colour_data_v2 (teinte 0-360,
            # saturation et valeur 0-1000).
            commands.append(("colour_data_v2", tinytuya.BulbDevice.rgb_to_hexvalue(
                int(r), int(g), int(b), "hsv16")))
        self._send(commands)
        self._allume = True

    def set_hsv(self, h, s, v, nowait=False):
        import colorsys
        r, g, b = colorsys.hsv_to_rgb(max(0.0, min(1.0, float(h))),
                                      max(0.0, min(1.0, float(s))),
                                      max(0.0, min(1.0, float(v))))
        self.set_colour(int(r * 255), int(g * 255), int(b * 255), nowait=nowait)

    def set_timer(self, minutes):
        seconds = max(0, min(86400, int(minutes * 60)))
        if seconds > 0:
            self._send([("countdown_1", seconds)])

    def set_musicmode(self, mode):
        self._mode = "music"
        self._send([("switch_led", True), ("work_mode", "music")])
        self._allume = True


def cloud_devices(categories=("dj",)):
    """Liste les appareils Tuya cloud des categories demandees.

    Renvoie une liste de dicts {"name", "id", "category"}.
    Les cles API ne sont jamais exposees.
    """
    from tinytuya import Cloud
    cloud = Cloud(configFile=os.path.join(TUYA_DIR, "tinytuya.json"))
    response = cloud.getdevices()
    if isinstance(response, dict):
        if response.get("success") is False:
            raise RuntimeError("Le cloud Tuya a refusé la lecture des appareils.")
        response = response.get("result") or []
    if not isinstance(response, list):
        raise RuntimeError("Réponse inattendue du cloud Tuya pour la liste des appareils.")
    result = []
    for dev in response:
        if not isinstance(dev, dict):
            continue
        if dev.get("category") in categories and dev.get("id"):
            result.append({
                "name": dev.get("name", dev.get("id", "")),
                "id": dev["id"],
                "category": dev.get("category", ""),
            })
    return result


def new_device(lamp, version, dev_type):
    if dev_type == "openrgb":
        return OpenRgbDevice(lamp)
    if dev_type == "cloud":
        return CloudBulbDevice(lamp)
    d = tinytuya.BulbDevice(lamp["id"], lamp["ip"], lamp["key"],
                            dev_type=dev_type, version=version)
    # Echecs rapides : 3 s d'attente, 1 seule tentative
    for name, value in (("set_socketTimeout", 3), ("set_socketRetryLimit", 1)):
        fn = getattr(d, name, None)
        if fn:
            fn(value)
    return d


def status_ok(st):
    return isinstance(st, dict) and "dps" in st and "Error" not in st


def find_protocol(lamp):
    """Essaie tous les protocoles ; renvoie (appareil, protocole) ou (None, None)."""
    if lamp.get("type") == "openrgb":
        # Pas de negociation : l'appareil existe si le serveur SDK tourne ;
        # les erreurs seront remontees au moment des commandes.
        return new_device(lamp, 0, "openrgb"), {"version": 0, "dev_type": "openrgb"}
    if lamp.get("type") == "cloud":
        # Pas de negociation : le cloud Tuya est joignable des que les cles
        # sont valides. On verifie en lisant le status une fois.
        d = new_device(lamp, 0, "cloud")
        st = d.status()
        if status_ok(st):
            return d, {"version": 0, "dev_type": "cloud"}
        return None, None
    for version, dev_type in CANDIDATES:
        print("Essai pour {} : version {} - type {} ...".format(lamp["name"], version, dev_type))
        try:
            d = new_device(lamp, version, dev_type)
            st = d.status()
        except Exception as e:
            print("  -> echec :", e)
            continue
        if status_ok(st):
            print("  -> OK !")
            return d, {"version": version, "dev_type": dev_type}
        print("  -> echec :", st.get("Error", st) if isinstance(st, dict) else st)
    return None, None


# ---------------------------------------------------------------------
#  Liste des lampes : fichier utilisateur lampe_lampes.json
#  (cree automatiquement au premier lancement avec LAMPS_DEFAUT)
# ---------------------------------------------------------------------
def enregistrer_lampes_utilisateur(lamps_cfg):
    """Ecrit les entrees brutes dans lampe_lampes.json."""
    os.makedirs(TUYA_DIR, exist_ok=True)
    with open(LAMPS_FILE, "w", encoding="utf-8") as f:
        json.dump(lamps_cfg, f, indent=2, ensure_ascii=False)


def charger_lampes_utilisateur():
    """Lit lampe_lampes.json (entrees brutes). Le fichier est cree au premier
    lancement avec LAMPS_DEFAUT. Renvoie toujours une liste."""
    if os.path.exists(LAMPS_FILE):
        try:
            with open(LAMPS_FILE, encoding="utf-8") as f:
                data = json.load(f)
        except Exception as exc:
            write_log("lampe_lampes.json illisible ({}) : liste par defaut utilisee".format(exc))
            return list(LAMPS_DEFAUT)
        if not isinstance(data, list):
            write_log("lampe_lampes.json n'est pas une liste : liste par defaut utilisee")
            return list(LAMPS_DEFAUT)
        return [cfg for cfg in data if _lampe_valide(cfg)]
    lamps_cfg = list(LAMPS_DEFAUT)
    try:
        enregistrer_lampes_utilisateur(lamps_cfg)
    except Exception:
        pass
    return lamps_cfg


def _lampe_valide(cfg):
    """Vrai si l'entree est utilisable (au moins un nom ; IP correcte si Tuya)."""
    if not isinstance(cfg, dict) or not str(cfg.get("name", "")).strip():
        return False
    if cfg.get("type") in ("openrgb", "cloud"):
        return True
    return valid_ip(str(cfg.get("ip", "")))


def load_lamps():
    """Lampes configurees (lampe_lampes.json), avec id et cle lus dans devices.json."""
    configs = charger_lampes_utilisateur()
    # devices.json n'est requis que s'il y a des lampes Tuya locale (pas cloud/openrgb)
    besoin_devices = any(cfg.get("type") not in ("openrgb", "cloud") for cfg in configs)
    all_data = []
    if besoin_devices:
        if not os.path.exists(DEVICES_FILE):
            raise RuntimeError("devices.json introuvable : {}".format(DEVICES_FILE))
        with open(DEVICES_FILE, encoding="utf-8") as f:
            all_data = json.load(f)

    lamps = []
    for cfg in configs:
        if cfg.get("type") in ("openrgb", "cloud"):
            # Lampe non-locale (OpenRGB ou cloud Tuya) : pas de devices.json ni d'IP.
            lamps.append(dict(cfg))
            continue
        found = next((x for x in all_data if x.get("name", "").strip() == cfg["name"]), None)
        if not found:
            msg = "lampe '{}' absente de devices.json (relance : python -m tinytuya wizard)".format(cfg["name"])
            print(msg); write_log(msg)
            continue
        if not valid_ip(cfg["ip"]):
            msg = "IP non configuree pour '{}' ({}) : lampe ignoree".format(cfg["name"], cfg["ip"])
            print(msg); write_log(msg, "INFO")
            continue
        lamp = dict(found)
        lamp["name"] = cfg["name"]      # nom propre (devices.json peut contenir un espace en trop)
        lamp["ip"] = cfg["ip"]
        lamps.append(lamp)
    return lamps


# ---------------------------------------------------------------------
#  Action sur UNE lampe (executee en parallele pour toutes les lampes)
# ---------------------------------------------------------------------
def do_action(d, action, args):
    if action == "status":
        return d.status()
    if action == "on":
        d.turn_on()
    elif action == "off":
        d.turn_off()
    elif action in WHITES:
        brightness, temperature = WHITES[action]
        d.turn_on()
        d.set_white_percentage(brightness, temperature)
    elif action == "pause":
        d.turn_on()
        d.set_colour(*PAUSE_RGB)
    elif action == "couleur":
        d.turn_on()
        d.set_colour(*args)
    elif action == "luminosite":
        d.turn_on()
        d.set_brightness_percentage(args)
    return None


def toute_luminosite(niveau, connections=None):
    """Luminosité 0-100 % sur TOUTES les lampes (allume les éteintes).
    (Conservée pour compatibilité : passe par appliquer_lumiere.)"""
    return appliquer_lumiere("luminosite", niveau, connections)


# Derniers réglages connus, pour combiner les paramètres entre eux (la
# saturation s'applique à la teinte choisie au knob « couleur », etc.).
# Luminosité/température de départ : réglées dans Paramètres (lampe.json).
def _valeur_demarrage(cle, defaut):
    try:
        return max(0, min(100, int((LAMPE_PREFS.get("demarrage") or {}).get(cle, defaut))))
    except (TypeError, ValueError):
        return defaut


ETAT_LUMIERE = {"luminosite": _valeur_demarrage("luminosite", 70),
                "temperature": _valeur_demarrage("temperature", 50),
                "hue": 0, "sat": 100}


def appliquer_lumiere(parametre, valeur, connections=None, selection=None):
    """Règle UN paramètre d'éclairage sur les lampes demandées.

    parametre : « luminosite » ou « temperature » ou « saturation » (0-100)
                ou « couleur » (teinte 0-360).
    connections (facultatif) : dict {ip ou nom : appareil déjà connecté}.
    selection (facultatif) : noms des lampes à commander. Une liste vide ou
    absente conserve le comportement historique : toutes les lampes.
    Le volet MIDI le réutilise d'un mouvement de knob au suivant pour ne pas
    retaper la détection de protocole et la reconnexion à chaque message."""
    if connections is None:
        connections = {}
    parametre = str(parametre or "luminosite").strip().lower()
    if parametre not in ("luminosite", "temperature", "couleur", "saturation", "onoff"):
        raise RuntimeError("paramètre lampe inconnu : {} (luminosite/temperature/couleur/saturation/onoff)".format(parametre))
    lamps = load_lamps()
    if isinstance(selection, str):
        selection = [selection]
    if selection:
        choisies = {str(nom).strip().casefold() for nom in selection
                    if nom is not None and str(nom).strip()}
        lamps = [lamp for lamp in lamps
                 if str(lamp.get("name", "")).strip().casefold() in choisies]
        if not lamps:
            raise RuntimeError("aucune lampe sélectionnée n'est disponible dans le volet Éclairage")
    protocols = load_protocols()
    tasks = []
    for lamp in lamps:
        lamp_type = lamp.get("type")
        if lamp_type == "cloud":
            cle = "cloud:" + lamp.get("device_id", "")
        elif lamp_type == "openrgb":
            cle = "openrgb:" + lamp.get("name", "")
        else:
            cle = lamp.get("ip") or lamp.get("name")
        d = connections.get(cle)
        if d is None:
            if lamp_type in ("openrgb", "cloud"):
                d = new_device(lamp, 0, lamp_type)
            else:
                p = protocols.get(lamp.get("ip"))
                if p:
                    d = new_device(lamp, p["version"], p["dev_type"])
                else:
                    d, proto = find_protocol(lamp)
                    if proto:
                        protocols[lamp["ip"]] = proto
                        save_protocols(protocols)
            if d:
                connections[cle] = d
        if d:
            tasks.append((lamp, d))
    if not tasks:
        raise RuntimeError("aucune lampe prête (vérifie le volet Éclairage et lance « python lampe.py detect »)")

    if parametre == "couleur":
        ETAT_LUMIERE["hue"] = max(0, min(360, int(valeur)))
    elif parametre == "saturation":
        ETAT_LUMIERE["sat"] = max(0, min(100, int(valeur)))
    elif parametre == "luminosite":
        ETAT_LUMIERE["luminosite"] = max(0, min(100, int(valeur)))
    elif parametre != "onoff":
        ETAT_LUMIERE["temperature"] = max(0, min(100, int(valeur)))

    if parametre == "onoff":
        # valeur : 1 = allumer, 0 = eteindre, "toggle" (ou None) = inverser
        # l'etat general : si une lampe est allumee, tout eteindre, sinon
        # tout allumer (meme semantique que « python lampe.py toggle »).
        if valeur is None or str(valeur).strip().lower() == "toggle":
            etats = run_parallel(tasks, lambda lamp, d: is_on(d))
            valeur = 0 if any(r for _, r, err in etats if err is None and r) else 1
        cible_on = 1 if int(valeur) > 0 else 0

    etat = dict(ETAT_LUMIERE)

    def pour_lampe(lamp, d):
        if parametre == "onoff":
            if cible_on:
                d.turn_on()
            else:
                d.turn_off()
            return cible_on
        d.turn_on()
        if parametre == "luminosite":
            d.set_brightness_percentage(etat["luminosite"])
        elif parametre == "temperature":
            # repasse en blanc : brightness + température combinées
            d.set_white_percentage(etat["luminosite"], etat["temperature"])
        elif parametre == "couleur":
            d.set_hsv(etat["hue"] / 360.0, etat["sat"] / 100.0, 1.0)
        else:
            d.set_hsv(etat["hue"] / 360.0, etat["sat"] / 100.0, 1.0)
        return etat[parametre]

    run_parallel(tasks, pour_lampe)
    return cible_on if parametre == "onoff" else etat[parametre]


def is_on(d):
    st = d.status()
    if not status_ok(st):
        raise RuntimeError(st.get("Error", st) if isinstance(st, dict) else st)
    dps = st["dps"]
    return bool(dps.get("20", dps.get("1", False)))   # 20 = ampoules/rubans, 1 = prises


def run_parallel(connections, func):
    """Execute func(lampe, appareil) sur toutes les lampes en meme temps.
    Une lampe en erreur n'empeche pas les autres."""
    def task(item):
        lamp, d = item
        try:
            return lamp["name"], func(lamp, d), None
        except Exception as e:
            write_log("{} : {}".format(lamp["name"], e))
            print("ERREUR {} : {}".format(lamp["name"], e))
            return lamp["name"], None, e
    with ThreadPoolExecutor(max_workers=max(1, len(connections))) as pool:
        return list(pool.map(task, connections))


# ---------------------------------------------------------------------
def main():
    if len(sys.argv) < 2:
        print("Usage : lampe.py [detect | status | on | off | toggle | travail | normal | pause | couleur R G B | luminosite 0-100]")
        return

    action = sys.argv[1].lower()
    known = {"detect", "status", "on", "off", "toggle", "pause", "couleur", "luminosite"} | set(WHITES)
    if action not in known:
        print("Action inconnue :", action)
        return

    # Couleur libre : on verifie les arguments avant de toucher aux lampes
    args = ()
    if action == "couleur":
        try:
            args = tuple(max(0, min(255, int(v))) for v in sys.argv[2:5])
            if len(args) != 3:
                raise ValueError
        except ValueError:
            print("Usage : lampe.py couleur R G B")
            return
    if action == "luminosite":
        try:
            args = max(0, min(100, int(sys.argv[2])))
        except (IndexError, ValueError):
            print("Usage : lampe.py luminosite 0-100")
            return

    lamps = load_lamps()
    protocols = load_protocols()

    # --- detect : on cherche (et on memorise) le protocole de chaque lampe ---
    if action == "detect":
        for lamp in lamps:
            print("Detection de {} ...".format(lamp["name"]))
            d, proto = find_protocol(lamp)
            if proto:
                if lamp.get("type") in ("openrgb", "cloud"):
                    pass  # pas de protocole a memoriser pour ces types
                else:
                    protocols[lamp["ip"]] = proto
                    save_protocols(protocols)
            else:
                print("  -> aucun protocole n'a fonctionne pour {}".format(lamp["name"]))
        print("Termine. Utilise : on / off / toggle / status")
        return

    # --- connexions : protocole memorise, sinon detection automatique ---
    connections = []
    for lamp in lamps:
        try:
            lamp_type = lamp.get("type")
            if lamp_type in ("openrgb", "cloud"):
                d = new_device(lamp, 0, lamp_type)
            else:
                p = protocols.get(lamp["ip"])
                if p:
                    d = new_device(lamp, p["version"], p["dev_type"])
                else:
                    print("Protocole inconnu pour {} : detection...".format(lamp["name"]))
                    d, proto = find_protocol(lamp)
                    if proto:
                        protocols[lamp["ip"]] = proto
                        save_protocols(protocols)
            if d:
                connections.append((lamp, d))
            else:
                write_log("{} : injoignable (lance 'detect')".format(lamp["name"]))
        except Exception as e:
            write_log("{} : {}".format(lamp["name"], e))

    if not connections:
        print("Aucun appareil pret. Lance 'detect' d'abord.")
        write_log("aucun appareil pret")
        return

    # --- toggle : si au moins une lampe est allumee, tout s'eteint, sinon tout s'allume ---
    if action == "toggle":
        etats = run_parallel(connections, lambda lamp, d: is_on(d))
        any_on = any(r for _, r, err in etats if err is None)
        action = "off" if any_on else "on"

    # --- action sur toutes les lampes, en parallele ---
    resultats = run_parallel(connections, lambda lamp, d: do_action(d, action, args))

    if action == "status":
        for name, res, err in resultats:
            print("--- {} ---".format(name))
            print(json.dumps(res, indent=2) if err is None else "ERREUR : {}".format(err))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        write_log("ERREUR CRITIQUE : {}".format(e))
        print("ERREUR CRITIQUE :", e)
