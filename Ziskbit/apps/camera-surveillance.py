# -*- coding: utf-8 -*-
"""Surveillance de la caméra IP : enregistrement par détection d'objets.

Lit le flux RTSP de la caméra, détecte avec un petit modèle YOLO
(cv2.dnn, CPU) et enregistre des clips MP4 selon des règles simples :

- une **personne** devant le portail → clip immédiat (dossier principal) ;
- un **animal** (chien, chat, oiseau…) → clip immédiat, dossier séparé
  ``animaux`` ;
- un **véhicule** n'est enregistré que s'il **s'arrête** (présent en
  continu au moins ``seuil_arret_vehicule`` secondes) — celui qui passe
  ne déclenche rien.

Une différence d'images sert de pré-filtre : le modèle ne tourne que
quand la scène bouge — sauf pendant un enregistrement, pour ne pas
perdre une personne restée immobile. Chaque clip démarre avec quelques
secondes d'avance (mémoire d'attente) et se termine quelques secondes
après la dernière détection. Les clips anciens sont purgés (âge et
taille maximum).

Réglages dans %LOCALAPPDATA%\\Ziskbit\\camera-surveillance.json,
partagé avec l'outil « Configuration ». Journal : %TEMP%.
"""

import ctypes
import json
import os
import sys
import time
from collections import deque
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import erreurs  # noqa: E402

DOSSIER_CONFIG = Path(os.environ.get("ZISKBIT_CONFIG_DIR") or os.path.join(os.environ.get("LOCALAPPDATA", str(Path.home())), "Ziskbit"))
FICHIER_CONFIG = DOSSIER_CONFIG / "camera-surveillance.json"
FICHIER_VERROU = DOSSIER_CONFIG / "camera-surveillance.lock"
FICHIER_ARRET = DOSSIER_CONFIG / "camera-surveillance.stop"
FICHIER_LOG = Path(os.environ.get("TEMP", str(DOSSIER_CONFIG))) / "ziskbit-camera-surveillance.log"

try:
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Ziskbit.CameraSurveillance")
except Exception:
    pass

CONFIG_DEFAUT = {
    "actif": True,
    "stream_url": "rtsp://192.168.1.XXX:554/11",
    "dossier": "",           # vide = %LOCALAPPDATA%\Ziskbit\camera
    "sensibilite": 6,        # 1 (très sensible) … 20 (peu sensible)
    "avance_secondes": 3,
    "apres_secondes": 6,
    "seuil_arret_vehicule": 6,
    "jours_conservation": 7,
    "taille_max_mo": 2048,
    "confiance_detection": 0.45,
    # Taille minimale des boîtes détectées (en % de la hauteur de l'image) :
    # élimine les fausses détections minuscules au loin (rue, artefacts).
    "taille_personne_min": 8,
    "taille_vehicule_min": 15,
    # Reconnaissance des animaux : activation, taille minimale des boîtes
    # (en % de la hauteur de l'image), classement d'espèce (2e modèle) et
    # passe araignée. Tout est réglable depuis Paramètres → Caméra.
    "animaux_actif": True,
    "taille_animal_min": 5,
    "animaux_especes": True,
    "animaux_araignees": True,
}

# Groupes d'objets COCO qui déclenchent l'enregistrement.
PERSONNE = {0}
ANIMAUX = {14, 15, 16, 17, 18, 19, 20, 21, 22, 23}          # oiseau … girafe
VEHICULES = {1, 2, 3, 5, 7}                                  # vélo, voiture, moto, bus, camion

CHEMIN_MODELE = Path(__file__).with_name("modeles") / "yolov8n.onnx"

# Noms français des animaux COCO (classes 14 à 23).
NOMS_ANIMAUX = {
    14: "oiseau", 15: "chat", 16: "chien", 17: "cheval", 18: "mouton",
    19: "vache", 20: "elephant", 21: "ours", 22: "zebre", 23: "girafe",
}

CHEMIN_CLS = Path(__file__).with_name("modeles") / "classificateur.onnx"
CHEMIN_CLS_LABELS = Path(__file__).with_name("modeles") / "classificateur-labels.json"

# Noms français des classes ImageNet qui nous intéressent (animaux) :
# le 2e étage (classificateur) précise l'espèce quand il reconnaît.
NOMS_FR = {
    # araignées
    "black and gold garden spider": "araignee argiope",
    "barn spider": "araignee de grange",
    "garden spider": "araignee epeire",
    "black widow": "veuve noire",
    "tarantula": "mygale",
    # oiseaux
    "brambling": "pinson du Nord", "goldfinch": "chardonneret",
    "house finch": "roselin", "junco": "junco", "indigo bunting": "passerin indigo",
    "robin": "rouge-gorge", "bulbul": "bulbul", "jay": "geai", "magpie": "pie",
    "chickadee": "mesange", "water ouzel": "cincle plongeur", "kite": "milan",
    "bald eagle": "pygargue a tete blanche", "vulture": "vautour",
    "great grey owl": "chouette lapone", "African grey": "perroquet gris",
    "macaw": "ara", "sulphur-crested cockatoo": "cacatoes", "lorikeet": "loriquet",
    "coucal": "coucal", "bee eater": "guepier", "hornbill": "calao",
    "hummingbird": "colibri", "jacamar": "jacamar", "toucan": "toucan",
    "drake": "colvert", "red-breasted merganser": "harle", "goose": "oie",
    "black swan": "cygne noir", "white stork": "cigogne blanche",
    "black stork": "cigogne noire", "spoonbill": "spatule", "flamingo": "flamant",
    "little blue heron": "heron", "American egret": "aigrette", "bittern": "butor",
    "crane bird": "grue", "crane": "grue", "limpkin": "courlan",
    "European gallinule": "poule d'eau", "American coot": "foulque",
    "bustard": "outarde", "ruddy turnstone": "tournepierre",
    "red-backed sandpiper": "becasseau", "redshank": "chevalier",
    "dowitcher": "becassin", "oystercatcher": "huitrier", "egret": "aigrette",
    "quail": "caille", "partridge": "perdrix", "black grouse": "tetras lyre",
    "ptarmigan": "lagopede", "ruffed grouse": "tetras",
    "prairie chicken": "tetras des prairies", "peacock": "paon",
    "hen": "poule", "cock": "coq", "pelican": "pelican",
    # chats
    "Egyptian cat": "chat", "Persian cat": "chat persan", "Siamese cat": "chat siamois",
    "tabby": "chat tigre", "tiger cat": "chat tigre", "Egyptian Mau": "chat Mau",
    "lynx": "lynx",
    # chiens (races courantes)
    "Labrador retriever": "labrador", "golden retriever": "golden retriever",
    "German shepherd": "berger allemand", "German short-haired pointer": "braque allemand",
    "Chihuahua": "chihuahua", "Maltese dog": "bichon maltais", "Pekinese": "pekininois",
    "Shih-Tzu": "shih tzu", "Blenheim spaniel": "epagneul", "papillon dog": "papillon",
    "papillon": "papillon", "Afghan hound": "levrier afghan", "basset": "basset",
    "beagle": "beagle", "bloodhound": "chien de Saint-Hubert",
    "English foxhound": "foxhound", "French bulldog": "bouledogue francais",
    "Great Dane": "dogue allemand", "Saint Bernard": "saint-bernard",
    "Eskimo dog": "chien esquimau", "malamute": "malamute", "Siberian husky": "husky",
    "dalmatian": "dalmatien", "boxer": "boxer", "Rottweiler": "rottweiler",
    "Doberman": "dobermann", "pug": "carlin", "chow": "chow-chow",
    "Border collie": "border collie", "collie": "colley", "keeshond": "keeshond",
    "Pomeranian": "spitz nain", "poodle": "caniche", "toy poodle": "caniche",
    "miniature poodle": "caniche", "standard poodle": "caniche",
    "cocker spaniel": "cocker", "Welsh springer spaniel": "epagneul",
    "malinois": "malinois", "kuvasz": "kuvasz", "dingo": "dingo",
    # autres visiteurs du jardin
    "red fox": "renard roux", "kit fox": "renard", "Arctic fox": "renard polaire",
    "grey fox": "renard gris", "timber wolf": "loup", "white wolf": "loup blanc",
    "red wolf": "loup rouge", "badger": "blaireau", "weasel": "belette",
    "mink": "vison", "European polecat": "putois", "black-footed ferret": "furet",
    "otter": "loutre", "skunk": "moufette", "raccoon": "raton laveur",
    "hare": "lievre", "wood rabbit": "lapin", "Angora": "lapin angora",
    "hamster": "hamster", "porcupine": "porc-epic", "fox squirrel": "ecureuil",
    "marmot": "marmotte", "beaver": "castor", "guinea pig": "cochon d'Inde",
    "mouse": "souris", "rat": "rat", "hog": "sanglier", "wild boar": "sanglier",
    "sorrel": "cheval", "Arabian camel": "dromadaire",
}

# Repli générique par mot-clé anglais si la classe n'est pas listée.
REPLIS_FR = (("spider", "araignee"), ("heron", "heron"), ("eagle", "aigle"),
             ("owl", "chouette"), ("finch", "pinson"), ("sparrow", "moineau"),
             ("warbler", "fauvette"), ("hound", "chien de chasse"),
             ("spaniel", "epagneul"), ("retriever", "chien rapporteur"),
             ("terrier", "terrier"), ("shepherd", "chien de berger"),
             ("poodle", "caniche"), ("mastiff", "dogue"), ("cat", "chat"))


def nom_francais(label):
    """Nom français d'une classe ImageNet, ou None si inconnu."""
    if not label:
        return None
    if label in NOMS_FR:
        return NOMS_FR[label]
    for mot, nom in REPLIS_FR:
        if mot in label:
            return nom
    return None


def est_une_araignee(label):
    return bool(label) and ("spider" in label or label == "tarantula")


def journaliser(message):
    ligne = "{0:%d/%m/%Y %H:%M:%S}  {1}".format(datetime.now(), message)
    try:
        print(ligne, flush=True)
    except OSError:
        pass
    try:
        if FICHIER_LOG.exists() and FICHIER_LOG.stat().st_size > 1_000_000:
            texte = FICHIER_LOG.read_text(encoding="utf-8", errors="replace")
            FICHIER_LOG.write_text(texte[len(texte) // 2:], encoding="utf-8")
        with FICHIER_LOG.open("a", encoding="utf-8") as log:
            log.write(ligne + "\n")
    except OSError:
        pass


def lire_config():
    config = dict(CONFIG_DEFAUT)
    try:
        config.update(json.loads(FICHIER_CONFIG.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    return config


def ecrire_config_defaut():
    if not FICHIER_CONFIG.exists():
        try:
            FICHIER_CONFIG.parent.mkdir(parents=True, exist_ok=True)
            FICHIER_CONFIG.write_text(
                json.dumps(CONFIG_DEFAUT, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass


def dossier_clips(config):
    if config.get("dossier"):
        return Path(config["dossier"])
    return FICHIER_CONFIG.parent / "camera"


def pid_vivant(pid):
    if pid <= 0:
        return False
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if handle:
            kernel32.CloseHandle(handle)
            return True
        return False
    except Exception:
        return False


def verifier_instance_unique():
    """Verrou atomique : refuse les doublons et le mode sans verrou."""
    try:
        FICHIER_VERROU.parent.mkdir(parents=True, exist_ok=True)
        if FICHIER_VERROU.exists():
            try:
                ancien = int(FICHIER_VERROU.read_text(encoding="ascii").strip())
            except (OSError, ValueError):
                ancien = 0
            if ancien != os.getpid() and pid_vivant(ancien):
                return False
            # Verrou obsolète : on le retire avant une création atomique.
            try:
                FICHIER_VERROU.unlink()
            except FileNotFoundError:
                pass
        descripteur = os.open(str(FICHIER_VERROU),
                              os.O_WRONLY | os.O_CREAT | os.O_EXCL)
        with os.fdopen(descripteur, "w", encoding="ascii") as f:
            f.write(str(os.getpid()))
        return True
    except FileExistsError:
        return False
    except OSError as exc:
        journaliser("Verrou indisponible, service non démarré : {}".format(exc))
        return False


def retirer_verrou():
    try:
        if FICHIER_VERROU.exists():
            if FICHIER_VERROU.read_text(encoding="ascii").strip() == str(os.getpid()):
                FICHIER_VERROU.unlink()
    except OSError:
        pass


def demander_arret():
    try:
        FICHIER_ARRET.write_text("", encoding="ascii")
        return True
    except OSError:
        return False


def arret_demande():
    try:
        if FICHIER_ARRET.exists():
            FICHIER_ARRET.unlink()
            return True
    except OSError:
        pass
    return False


class EcrivainClip:
    """Un clip en cours : tampon d'avance, écriture, finalisation."""

    def __init__(self, chemin, tampon_jpeg, fps, taille, espece=None, proba=None):
        import cv2
        self.debut = time.time()
        self.espece = espece          # nom français (clips d'animaux)
        self.proba = proba            # meilleure confiance vue (0-1)
        self.chemin_temporaire = chemin.with_name(chemin.stem + ".part.mp4")
        self.chemin_final = chemin
        self.ecrivain = cv2.VideoWriter(str(self.chemin_temporaire),
                                        cv2.VideoWriter_fourcc(*"mp4v"),
                                        fps, taille)
        self.actif = self.ecrivain.isOpened()
        if self.actif:
            for jpeg in tampon_jpeg:
                image = cv2.imdecode(jpeg, cv2.IMREAD_COLOR)
                if image is not None:
                    self.ecrivain.write(image)

    def ecrire(self, image):
        if self.actif:
            self.ecrivain.write(image)

    def cloturer(self):
        if self.actif:
            self.ecrivain.release()
            self.actif = False
            try:
                self.chemin_temporaire.replace(self.chemin_final)
            except OSError as exc:
                journaliser("  -> finalisation impossible : " + erreurs.court(exc))
                return None
            if self.espece and self.proba:
                # Nom demandé : « chat - 87%.mp4 » (espèce - probabilité).
                pourcent = int(round(self.proba * 100))
                base = "{0} - {1}%".format(self.espece, pourcent)
                cible = self.chemin_final.with_name(base + ".mp4")
                numero = 2
                try:
                    while cible.exists():
                        cible = self.chemin_final.with_name(
                            "{0} - {1}% - {2}.mp4".format(self.espece, pourcent, numero))
                        numero += 1
                    self.chemin_final.replace(cible)
                    self.chemin_final = cible
                except OSError as exc:
                    journaliser("  -> renommage impossible : " + erreurs.court(exc))
            return self.chemin_final
        return None


def purger_clips(dossier, jours, taille_max_mo):
    """Supprime les clips trop vieux, puis les plus anciens si dépassement."""
    if not dossier.is_dir():
        return
    limite = time.time() - max(1, jours) * 86400
    restants = []
    try:
        for chemin in dossier.rglob("*.mp4"):
            etat = chemin.stat()
            if etat.st_mtime < limite:
                chemin.unlink()
            else:
                restants.append((etat.st_mtime, etat.st_size, chemin))
    except OSError:
        pass
    total = sum(taille for _, taille, _ in restants)
    taille_max = max(64, taille_max_mo) * 1024 * 1024
    for _, taille, chemin in sorted(restants):
        if total <= taille_max:
            break
        try:
            chemin.unlink()
            total -= taille
            journaliser("  -> purge (taille) : " + chemin.name)
        except OSError:
            pass


class Surveillant:
    def __init__(self, config):
        self.config = config
        self.arreter = False
        self.etiquettes = []

    def demander_arret(self):
        self.arreter = True

    def charger_modele(self):
        import cv2
        if not CHEMIN_MODELE.is_file():
            raise FileNotFoundError(f"Modèle de détection introuvable : {CHEMIN_MODELE}")
        return cv2.dnn.readNetFromONNX(str(CHEMIN_MODELE))

    def analyser(self, reseau, image, confiance_min):
        """Renvoie [(classe, confiance, cx, cy, largeur, hauteur)] après NMS.

        Les coordonnées sont dans l'espace 416x416 du modèle : elles se
        lisent comme des proportions de l'image entière.
        """
        import cv2
        import numpy as np
        blob = cv2.dnn.blobFromImage(image, 1 / 255.0, (416, 416),
                                     swapRB=True, crop=False)
        reseau.setInput(blob)
        prediction = reseau.forward(reseau.getUnconnectedOutLayersNames())[0][0]
        transposition = prediction.T                       # (n_boites, 84)
        xywh = transposition[:, :4]
        scores = transposition[:, 4:]
        identifiants = scores.argmax(axis=1)
        confiances = scores.max(axis=1)
        retenus = np.flatnonzero(confiances >= confiance_min)
        if retenus.size == 0:
            return []
        boites = [[float(cx - l / 2), float(cy - h / 2), float(l), float(h)]
                  for cx, cy, l, h in xywh[retenus]]
        indices = cv2.dnn.NMSBoxes(boites, confiances[retenus].tolist(),
                                   confiance_min, 0.45)
        if len(indices) == 0:
            return []
        # Les indices de NMSBoxes sont relatifs aux détections retenues :
        # on les remappe sur les tableaux complets.
        reels = retenus[np.array(indices).flatten()]
        return [(int(identifiants[k]), float(confiances[k]),
                 float(xywh[k][0]), float(xywh[k][1]),
                 float(xywh[k][2]), float(xywh[k][3]))
                for k in reels]

    def charger_classificateur(self):
        """Réseau de précision (espèce/race) et étiquettes ; None si absent."""
        import cv2
        if not (CHEMIN_CLS.is_file() and CHEMIN_CLS_LABELS.is_file()):
            return None, []
        try:
            etiquettes = json.loads(CHEMIN_CLS_LABELS.read_text(encoding="utf-8"))
            return cv2.dnn.readNetFromONNX(str(CHEMIN_CLS)), etiquettes
        except (OSError, ValueError) as exc:
            journaliser("Classificateur d'espèce ignoré : " + erreurs.court(exc))
            return None, []

    def preciser(self, cls_reseau, image, crop_px):
        """Classe un recadrage ; renvoie (étiquette anglaise, probabilité)."""
        import cv2
        import numpy as np
        x, y, l, h = crop_px
        l_img, h_img = image.shape[1], image.shape[0]
        x = max(0, int(x)); y = max(0, int(y))
        l = min(l_img - x, int(l)); h = min(h_img - y, int(h))
        if l < 24 or h < 24:
            return None, 0.0
        recadrage = image[y:y + h, x:x + l]
        petit = cv2.resize(recadrage, (224, 224)).astype("float32") / 255.0
        petit = (petit - np.array([0.485, 0.456, 0.406], dtype="float32")) \
            / np.array([0.229, 0.224, 0.225], dtype="float32")
        blob = petit[..., ::-1].transpose(2, 0, 1)[None].copy()
        cls_reseau.setInput(blob)
        logits = cls_reseau.forward()[0].astype("float64")
        logits -= logits.max()
        probabilites = np.exp(logits) / np.exp(logits).sum()
        i = int(probabilites.argmax())
        return self.etiquettes[i] if self.etiquettes else None, float(probabilites[i])

    def plus_grosse_zone_mouvement(self, seuillee, image, fraction_min=0.12):
        """Plus grande zone de mouvement ; (x, y, l, h) en pixels si assez grande."""
        import cv2
        contours, _ = cv2.findContours(seuillee, cv2.RETR_EXTERNAL,
                                       cv2.CHAIN_APPROX_SIMPLE)
        if not contours:
            return None
        x, y, l, h = cv2.boundingRect(max(contours, key=cv2.contourArea))
        h_img, l_img = image.shape[:2]
        echelle_l = l_img / max(1, seuillee.shape[1])
        echelle_h = h_img / max(1, seuillee.shape[0])
        l *= echelle_l; h *= echelle_h
        if (l * h) / (l_img * h_img) < fraction_min:
            return None
        return (x * echelle_l, y * echelle_h, l, h)

    def boucle(self):
        import cv2
        import numpy as np

        config = self.config
        url = config.get("stream_url", "")
        if not url:
            journaliser("Aucune stream_url configurée : service en veille.")
            return
        os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "rtsp_transport;tcp"

        reseau = self.charger_modele()
        confiance_min = float(config.get("confiance_detection", 0.45))
        # Options de reconnaissance des animaux (Paramètres → Caméra).
        animaux_actif = bool(config.get("animaux_actif", True))
        animaux_especes = bool(config.get("animaux_especes", True))
        animaux_araignees = animaux_especes and bool(
            config.get("animaux_araignees", True))
        sensibilite = max(1, min(20, int(config.get("sensibilite", 6))))
        ratio_mouvement = 0.002 + (sensibilite - 1) * 0.004
        avance = max(0, int(config.get("avance_secondes", 3)))
        apres = max(1, int(config.get("apres_secondes", 6)))
        seuil_vehicule = max(2, int(config.get("seuil_arret_vehicule", 6)))
        dossier = dossier_clips(config)
        dossier_animaux = dossier / "animaux"
        for dossier_cree in (dossier, dossier_animaux):
            dossier_cree.mkdir(parents=True, exist_ok=True)

        journaliser(f"Surveillance démarrée : {url} (sensibilité {sensibilite}, "
                    f"clips dans {dossier})")

        cadence = 12.0            # images par seconde écrites dans les clips
        pas_ecriture = 2          # 1 image écrite sur 2 reçues (25 → 12,5)
        tampon = deque(maxlen=max(4, int(avance * cadence)))
        compteur_image = 0

        capture = None
        gris_precedent = None
        seuillee = None
        horloge_analyse = 0.0
        derniere_vue = {"presence": 0.0, "animaux": 0.0, "vehicule": 0.0}
        vehicule_depuis = 0.0
        vehicule_centre = None
        clips = {}
        derniere_purge = time.time()

        # 2e étage : précision d'espèce (oiseaux, araignées, races).
        # Charge le classificateur seulement si la reconnaissance d'espèce
        # est demandée (économie de mémoire et de CPU sinon).
        if animaux_especes:
            cls_reseau, etiquettes = self.charger_classificateur()
        else:
            cls_reseau, etiquettes = None, None
        self.etiquettes = etiquettes
        if cls_reseau is not None:
            journaliser("Classificateur d'espèce chargé (oiseaux, araignées, races)")

        try:
            while not self.arreter:
                if capture is None or not capture.isOpened():
                    capture = cv2.VideoCapture(url)
                    if not capture.isOpened():
                        journaliser("  -> flux RTSP injoignable, nouvel essai dans 10 s")
                        for _ in range(100):
                            if self.arreter:
                                break
                            time.sleep(0.1)
                        continue
                    gris_precedent = None
                    journaliser("  -> flux RTSP ouvert")

                ok, image = capture.read()
                if not ok:
                    journaliser("  -> flux interrompu, reconnexion")
                    capture.release()
                    capture = None
                    continue

                maintenant = time.time()
                compteur_image += 1

                # pré-roll : moitié des images, compressées en mémoire
                if compteur_image % pas_ecriture == 0:
                    ok_jpeg, jpeg = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 80])
                    if ok_jpeg:
                        tampon.append(jpeg)

                en_cours = bool(clips)
                tick = maintenant - horloge_analyse >= 0.4
                if not tick:
                    self.ecrire_clips_actifs(clips, image, compteur_image,
                                             pas_ecriture, maintenant, derniere_vue, apres)
                    continue
                horloge_analyse = maintenant

                gris = cv2.cvtColor(
                    cv2.resize(image, (320, max(1, int(320 * image.shape[0] / max(1, image.shape[1]))))),
                    cv2.COLOR_BGR2GRAY)
                gris = cv2.GaussianBlur(gris, (5, 5), 0)
                mouvement = 0.0
                if gris_precedent is not None:
                    difference = cv2.absdiff(gris, gris_precedent)
                    _niveau, seuillee = cv2.threshold(difference, 25, 255, cv2.THRESH_BINARY)
                    mouvement = float(np.count_nonzero(seuillee)) / seuillee.size
                gris_precedent = gris

                groupes = set()
                nom_espece = None      # nom retenu pour le clip animal
                proba_espece = 0.0     # probabilité de ce nom
                centre_vehicule = None
                # YOLO : si la scène bouge, ou si un clip est en cours
                # (une personne immobile ne fait presque pas de différence).
                if mouvement >= ratio_mouvement or en_cours:
                    tailles_min = {
                        "presence": max(1, float(config.get("taille_personne_min", 8))),
                        "animaux": max(1, float(config.get("taille_animal_min", 5))),
                        "vehicule": max(1, float(config.get("taille_vehicule_min", 15))),
                    }
                    detections = self.analyser(reseau, image, confiance_min)
                    meilleur_animal = None   # (conf, gid, cx, cy, w, h)
                    meilleur_vehicule = None
                    for identifiant, confiance, cx, cy, l, h in detections:
                        hauteur_pct = h / 416.0 * 100
                        if identifiant in PERSONNE and hauteur_pct >= tailles_min["presence"]:
                            groupes.add("presence")
                        elif identifiant in ANIMAUX and animaux_actif \
                                and hauteur_pct >= tailles_min["animaux"]:
                            groupes.add("animaux")
                            if meilleur_animal is None or confiance > meilleur_animal[0]:
                                meilleur_animal = (confiance, identifiant, cx, cy, l, h)
                        elif identifiant in VEHICULES and hauteur_pct >= tailles_min["vehicule"]:
                            groupes.add("vehicule")
                            if meilleur_vehicule is None or h > meilleur_vehicule[1][5]:
                                meilleur_vehicule = (confiance,
                                                     (identifiant, confiance, cx, cy, l, h))

                    # Passe « araignée » : gros plan de mouvement sans aucun
                    # objet connu (les araignées ne sont pas dans le modèle
                    # YOLO ; le classificateur, lui, les connaît). Coupable
                    # par l'option « espèces » et l'option « araignées ».
                    if (cls_reseau is not None and animaux_araignees
                            and not groupes and seuillee is not None):
                        zone = self.plus_grosse_zone_mouvement(seuillee, image)
                        if zone is not None:
                            etiquette, proba = self.preciser(cls_reseau, image, zone)
                            if est_une_araignee(etiquette) and proba >= 0.35:
                                groupes.add("animaux")
                                nom_espece = nom_francais(etiquette) or "araignee"
                                proba_espece = proba
                                meilleur_animal = None  # pas de boîte YOLO

                    # Précision d'espèce : le classificateur regarde la
                    # plus grosse détection d'animal de près.
                    if (cls_reseau is not None and animaux_especes
                            and "animaux" in groupes and meilleur_animal):
                        _conf, _gid, cx, cy, l, h = meilleur_animal
                        l_img, h_img = image.shape[1], image.shape[0]
                        zone = ((cx - l / 2) * l_img / 416.0 - l * l_img / 416.0 * 0.25,
                                (cy - h / 2) * h_img / 416.0 - h * h_img / 416.0 * 0.25,
                                l * l_img / 416.0 * 1.5, h * h_img / 416.0 * 1.5)
                        etiquette, proba = self.preciser(cls_reseau, image, zone)
                        nom = nom_francais(etiquette)
                        if nom and proba >= 0.35:
                            nom_espece, proba_espece = nom, proba

                    # véhicule : ne compte que s'il reste immobile (centre
                    # stable) — celui qui traverse l'image repart de zéro.
                    if "vehicule" in groupes and meilleur_vehicule:
                        cx, cy = meilleur_vehicule[1][2], meilleur_vehicule[1][3]
                        if vehicule_depuis == 0.0 or vehicule_centre is None:
                            vehicule_depuis = maintenant
                        elif (abs(cx - vehicule_centre[0]) > 4
                                or abs(cy - vehicule_centre[1]) > 4):
                            vehicule_depuis = maintenant
                        elif maintenant - vehicule_depuis >= seuil_vehicule:
                            derniere_vue["vehicule"] = maintenant
                        vehicule_centre = (cx, cy)
                    else:
                        vehicule_depuis = 0.0
                        vehicule_centre = None
                    if "presence" in groupes:
                        derniere_vue["presence"] = maintenant
                    if "animaux" in groupes:
                        derniere_vue["animaux"] = maintenant

                    # Nom par défaut (classe YOLO) si le classificateur
                    # n'a rien reconnu de précis.
                    if "animaux" in groupes and nom_espece is None and meilleur_animal:
                        conf, gid = meilleur_animal[0], meilleur_animal[1]
                        nom_espece = NOMS_ANIMAUX.get(gid, "animal")
                        proba_espece = conf

                    # Mise à jour du clip animal en cours : on garde le
                    # nom avec la meilleure probabilité vue jusqu'ici.
                    clip_animal = clips.get("animaux")
                    if clip_animal is not None and nom_espece:
                        if proba_espece > (clip_animal.proba or 0):
                            clip_animal.espece = nom_espece
                            clip_animal.proba = proba_espece

                if "presence" in groupes and "presence" not in clips:
                    clips["presence"] = self.ouvrir_clip(dossier, "presence", tampon)
                    journaliser("  -> personne détectée : enregistrement")
                if "animaux" in groupes and "animaux" not in clips:
                    clips["animaux"] = self.ouvrir_clip(
                        dossier_animaux, "animal", tampon, nom_espece, proba_espece)
                    journaliser("  -> animal détecté : enregistrement"
                                + (f" ({nom_espece} {int(proba_espece * 100)} %)"
                                   if nom_espece else ""))
                if ("vehicule" in groupes and "vehicule" not in clips
                        and vehicule_depuis > 0
                        and maintenant - vehicule_depuis >= seuil_vehicule):
                    clips["vehicule"] = self.ouvrir_clip(dossier, "vehicule-arrete", tampon)
                    journaliser(f"  -> véhicule arrêté depuis "
                                f"{int(maintenant - vehicule_depuis)} s : enregistrement")

                self.ecrire_clips_actifs(clips, image, compteur_image,
                                         pas_ecriture, maintenant, derniere_vue, apres)

                if maintenant - derniere_purge > 300:
                    purger_clips(dossier, int(config.get("jours_conservation", 7)),
                                 int(config.get("taille_max_mo", 2048)))
                    derniere_purge = maintenant
        finally:
            for groupe, clip in list(clips.items()):
                chemin = clip.cloturer()
                if chemin:
                    journaliser(f"  -> clip {groupe} finalisé : {chemin.name}")
            if capture is not None:
                capture.release()
            journaliser("Surveillance arrêtée.")

    def ouvrir_clip(self, dossier, prefixe, tampon, espece=None, proba=None):
        import cv2
        nom = "{0}-{1}.mp4".format(prefixe, datetime.now().strftime("%Y%m%d-%H%M%S"))
        forme = None
        premier = None
        for jpeg in tampon:
            image = cv2.imdecode(jpeg, cv2.IMREAD_COLOR)
            if image is not None:
                forme = (image.shape[1], image.shape[0])
                premier = image
                break
        clip = EcrivainClip(dossier / nom, list(tampon), cadence_globale,
                            forme if forme else (1280, 720),
                            espece=espece, proba=proba)
        if not clip.actif:
            journaliser("  -> impossible d'ouvrir l'écriture du clip " + nom)
        else:
            clip.debut = time.time()
        return clip

    def ecrire_clips_actifs(self, clips, image, compteur_image, pas_ecriture,
                            maintenant, derniere_vue, apres):
        for groupe, clip in list(clips.items()):
            if not clip.actif:
                del clips[groupe]
                continue
            if compteur_image % pas_ecriture:
                continue
            depuis_vue = maintenant - derniere_vue.get(groupe, 0.0)
            duree = maintenant - clip.debut
            if depuis_vue <= apres or duree < 3.0:
                clip.ecrire(image)
            else:
                chemin = clip.cloturer()
                del clips[groupe]
                if chemin:
                    try:
                        taille = chemin.stat().st_size // 1024
                    except OSError:
                        taille = 0
                    journaliser(f"  -> clip {groupe} terminé : {chemin.name} ({taille} Ko)")


cadence_globale = 12.0  # images/s des clips (pré-roll et live au même rythme)


def test_enregistrement(config):
    """Enregistre 5 secondes du flux pour valider la chaîne d'écriture."""
    import cv2
    os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "rtsp_transport;tcp"
    capture = cv2.VideoCapture(config.get("stream_url", ""))
    if not capture.isOpened():
        raise ConnectionError("flux RTSP injoignable pour le test")
    ok, image = capture.read()
    if not ok:
        capture.release()
        raise ConnectionError("le flux s'ouvre mais n'envoie pas d'image")
    dossier = dossier_clips(config)
    dossier.mkdir(parents=True, exist_ok=True)
    clip = EcrivainClip(dossier / ("test-" + datetime.now().strftime("%Y%m%d-%H%M%S") + ".mp4"),
                        [], cadence_globale, (image.shape[1], image.shape[0]))
    if not clip.actif:
        capture.release()
        raise OSError("OpenCV refuse de créer le fichier vidéo (codec mp4v)")
    ecrites = 0
    debut = time.time()
    while time.time() - debut < 5:
        ok, image = capture.read()
        if not ok:
            break
        clip.ecrire(image)
        ecrites += 1
    capture.release()
    chemin = clip.cloturer()
    if not chemin or not chemin.exists() or chemin.stat().st_size < 10_000:
        raise OSError("le clip de test est vide ou trop petit")
    journaliser(f"Clip de test écrit : {chemin} ({ecrites} images)")
    return chemin


def main():
    global FICHIER_CONFIG, FICHIER_VERROU, FICHIER_ARRET
    if "--config" in sys.argv:
        # Config alternative (ex. C:\\SERVICES\\camera-surveillance.json
        # quand le service tourne sur un autre PC). Verrou et arrêt
        # suivent le dossier de cette configuration.
        index = sys.argv.index("--config")
        if index + 1 >= len(sys.argv):
            raise SystemExit("--config nécessite un chemin de fichier JSON")
        FICHIER_CONFIG = Path(sys.argv[index + 1]).expanduser()
        FICHIER_VERROU = FICHIER_CONFIG.parent / "camera-surveillance.lock"
        FICHIER_ARRET = FICHIER_CONFIG.parent / "camera-surveillance.stop"
    ecrire_config_defaut()
    if "--auto-test" in sys.argv:
        chemin = test_enregistrement(lire_config())
        print("TEST-OK " + str(chemin))
        return
    if "--statut" in sys.argv:
        try:
            pid = int(FICHIER_VERROU.read_text(encoding="ascii").strip())
        except (OSError, ValueError):
            pid = 0
        print("ACTIF" if pid_vivant(pid) else "INACTIF")
        return
    if not verifier_instance_unique():
        journaliser("Déjà en cours : instance doublon fermée.")
        return
    config = lire_config()
    if not config.get("actif", True):
        journaliser("Surveillance désactivée dans la configuration : sortie.")
        retirer_verrou()
        return
    surveillant = Surveillant(config)
    thread_surveillance = threading.Thread(target=surveillant.boucle, daemon=True)
    thread_surveillance.start()
    try:
        while thread_surveillance.is_alive():
            if arret_demande():
                surveillant.demander_arret()
                journaliser("Arrêt demandé par le fichier d'arrêt.")
            time.sleep(1.0)
    except KeyboardInterrupt:
        surveillant.demander_arret()
    finally:
        # Attendre la fin RÉELLE du fil de surveillance avant de rendre la
        # main : sinon le superviseur décharge cv2 pendant que ce fil lit
        # encore le flux RTSP, et le prochain démarrage hérite d'un état
        # cassé (exception silencieuse de thread).
        thread_surveillance.join(timeout=30)
        retirer_verrou()


import threading  # noqa: E402  (en fin de module pour rester lisible ici)

if __name__ == "__main__":
    main()
