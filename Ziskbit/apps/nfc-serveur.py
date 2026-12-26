#!/usr/bin/env python3
# =====================================================================
#  nfc-serveur.py : les tags NFC et QR codes du telephone deviennent des disquettes
#
#  Un tag NFC ou un QR code contient une URL du genre :
#      http://192.168.1.XXX:48721/launch/cours?t=<token>
#  Quand le telephone lit le tag (app NFC Tools) ou scanne le QR
#  (simple appareil photo), il propose d'ouvrir le lien ; ce serveur
#  recoit la requete, verifie le token et lance l'action associee
#  (les memes programmes que les disquettes).
#
#  - Aucune application a installer sur le telephone. Voir
#    NFC-SETUP.txt pour ecrire les tags et imprimer les QR codes.
#  - Configuration : nfc.json (a cote de ce script, cree au 1er
#    lancement avec un token secret genere automatiquement).
#  - Journal : %TEMP%\nfc.log
#  - Aucun module a installer : tout vient de Python.
#
#  SECURITE :
#    - le serveur ecoute sur le reseau LOCAL uniquement ; n'ouvrez
#      jamais ce port vers Internet (pas de redirection de port) ;
#    - chaque URL exige le token du fichier nfc.json ;
#    - seules les actions declarees dans nfc.json sont lancaables.
# =====================================================================

from __future__ import annotations

import hmac
import importlib.util
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

try:
    import ctypes
except ImportError:
    ctypes = None

# QR codes optionnels : pip install qrcode  (generation SVG, sans Pillow)
try:
    import qrcode
    import qrcode.image.svg
except Exception:
    qrcode = None

DOSSIER = Path(__file__).resolve().parent
CONFIG_PATH = DOSSIER / "nfc.json"
LOG_PATH = Path(os.environ.get("TEMP", ".")) / "nfc.log"

PORT_PAR_DEFAUT = 48721
DELAI_MIN_ANTI_DOUBLE = 2.0     # secondes entre deux lancements du meme tag

CONFIG_PAR_DEFAUT = {
    # Port d'ecoute. Interface : "" = toutes (le telephone doit pouvoir
    # joindre le PC) ; sinon une IP locale precise, ex. "192.168.1.XXX".
    "port": PORT_PAR_DEFAUT,
    "interface": "",
    # Secret partage : genere automatiquement au premier lancement.
    # Il fait partie des URL ecrites dans les tags NFC.
    "token": "",
    # Chaque action = la meme commande que la disquette equivalente.
    "actions": {
        "cours":   {"run": ["pythonw", str(DOSSIER / "cours.py")]},
        "photos":  {"run": ["wscript", str(DOSSIER / "photos.vbs")]},
        "lumiere": {"run": ["pythonw", str(DOSSIER / "lampe.py"), "toggle"]},
        "ecrans":  {"run": ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                            "-File", str(DOSSIER / "ecrans.ps1"), "-Action", "toggle"]},
        "musique": {"run": ["wscript", str(DOSSIER / "musique.vbs"), "-Drive", "A:",
                            "-Volume", "60", "-Rampe", "30", "-Fondu", "4"]},
    },
}


# ---------------------------------------------------------------------
#  Journal
# ---------------------------------------------------------------------
def log(message: str) -> None:
    ligne = f"{datetime.now():%H:%M:%S}  {message}"
    try:
        with LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(ligne + "\n")
    except Exception:
        pass
    try:
        print(ligne)
    except Exception:
        pass


# ---------------------------------------------------------------------
#  Configuration
# ---------------------------------------------------------------------
def charger_config() -> tuple[dict, bool]:
    """Lit nfc.json ; le cree (avec token) au premier lancement.

    Renvoie (config, cree_maintenant).
    """
    cree = False
    if not CONFIG_PATH.exists():
        config = json.loads(json.dumps(CONFIG_PAR_DEFAUT))
        config["token"] = secrets.token_urlsafe(18)
        with CONFIG_PATH.open("w", encoding="utf-8") as fh:
            json.dump(config, fh, indent=2, ensure_ascii=False)
        log(f"Configuration creee : {CONFIG_PATH}")
        cree = True
        return config, cree

    with CONFIG_PATH.open("r", encoding="utf-8-sig") as fh:
        utilisateur = json.load(fh)

    config = json.loads(json.dumps(CONFIG_PAR_DEFAUT))
    for cle, valeur in utilisateur.items():
        if cle == "actions" and isinstance(valeur, dict):
            config["actions"] = valeur          # les actions de l'utilisateur remplacent les defauts
        else:
            config[cle] = valeur
    if not config.get("token"):
        config["token"] = secrets.token_urlsafe(18)
        with CONFIG_PATH.open("w", encoding="utf-8") as fh:
            json.dump(config, fh, indent=2, ensure_ascii=False)
        log("Token manquant : un nouveau token a ete genere dans nfc.json")
    return config, cree


# ---------------------------------------------------------------------
#  Lancement des actions
# ---------------------------------------------------------------------
def ouvrir_lien(uri: str) -> None:
    """Ouvre un URI via le shell Windows (steam://, shell:AppsFolder, zaap://...)."""
    if os.name == "nt":
        os.startfile(uri)  # noqa: S606 (intentionnel : protocoles systeme)
    else:
        raise RuntimeError("Ouverture de liens possible sous Windows uniquement")


dernier_lancement: dict[str, float] = {}


def lancer_action(nom: str, actions: dict) -> tuple[bool, str]:
    action = actions.get(nom)
    if not isinstance(action, dict):
        return False, f"Action inconnue : {nom}"

    type_action = str(action.get("type", "script")).lower()
    try:
        if type_action == "steam":
            appid = str(action.get("appid", "")).strip()
            if not appid.isdigit():
                return False, f"Action '{nom}' : appid Steam invalide (chiffres uniquement)"
            ouvrir_lien(f"steam://run/{appid}")
        elif type_action == "xbox":
            aumid = str(action.get("aumid", "")).strip()
            nom_app = str(action.get("name", "")).strip()
            if aumid:
                ouvrir_lien(f"shell:AppsFolder\\{aumid}")
            elif nom_app:
                ouvrir_lien("ms-windows-store://search/?query=" + quote(nom_app))
            else:
                return False, f"Action '{nom}' : indique aumid= ou name="
        elif type_action == "url":
            url = str(action.get("url", "")).strip()
            if not re.match(r"^[A-Za-z][A-Za-z0-9+.\-]*://", url):
                return False, f"Action '{nom}' : URL invalide"
            ouvrir_lien(url)
        else:
            run = action.get("run")
            if not isinstance(run, list) or not run:
                return False, f"Action '{nom}' mal configuree (cle 'run' absente)"
            drapeaux = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            subprocess.Popen([str(arg) for arg in run], cwd=DOSSIER, creationflags=drapeaux)
    except Exception as exc:
        log(f"ERREUR lancement '{nom}' : {exc}")
        return False, f"Echec du lancement de '{nom}' (voir %TEMP%\\nfc.log)"

    maintenant = time.monotonic()
    precedent = dernier_lancement.get(nom, 0.0)
    if maintenant - precedent < DELAI_MIN_ANTI_DOUBLE:
        return True, f"{nom} : deja lance a l'instant (double tap ignore)"
    dernier_lancement[nom] = maintenant

    log(f"Action lancee : {nom} ({type_action})")
    return True, f"'{nom}' lance"


# ---------------------------------------------------------------------
#  IP du PC pour les URL des tags
# ---------------------------------------------------------------------
def ip_locale() -> str:
    """IP locale du PC sur le reseau (aucun paquet envoye).

    Les URL ecrites dans les tags doivent etre joignables depuis le
    telephone : jamais 127.0.0.1, meme si la page est ouverte en
    localhost sur le PC.
    """
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))     # routage seulement, rien n'est emis
            return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"


def ip_serveur(config: dict) -> str:
    """IP a mettre dans les URL des tags : interface imposee sinon IP locale."""
    return str(config.get("interface") or "") or ip_locale()


# ---------------------------------------------------------------------
#  Renommage d'une action (volet « Tags NFC & QR codes »)
# ---------------------------------------------------------------------
def nom_action_valide(nom: str) -> str:
    """Nom utilisable dans une URL, un dossier et un tag (regle du generateur)."""
    return re.sub(r"[^a-z0-9\-]+", "-", nom.strip().lower()).strip("-")


def regenerer_qr_png(texte: str, cible: Path) -> bool:
    """Reecrit un QR code PNG ; False si qrcode/Pillow manquent."""
    try:
        import qrcode as _qrcode
        import PIL  # noqa: F401
    except Exception:
        return False
    try:
        image = _qrcode.make(texte, error_correction=_qrcode.constants.ERROR_CORRECT_M,
                             box_size=10, border=2)
        image.save(cible)
        return True
    except Exception as exc:
        log(f"QR code impossible pour {cible.name} : {exc}")
        return False


def renommer_action(ancien: str, nouveau: str) -> tuple[bool, str]:
    """Renomme une action : nfc.json, dossier disquette et QR code.

    L'URL inscrite dans l'ancien tag/QR ne repond plus : il faut reecrire
    la puce ou reimprimer le code avec la nouvelle URL (la page les
    affiche juste apres).
    """
    nouveau = nom_action_valide(nouveau)
    if not nouveau:
        return False, "Nouveau nom vide : lettres minuscules, chiffres et tirets seulement."
    config, _cree = charger_config()
    actions = config.get("actions") if isinstance(config.get("actions"), dict) else {}
    if ancien not in actions:
        return False, f"Action inconnue : {ancien}"
    if nouveau == ancien:
        return True, "Nom inchange."
    if nouveau in actions:
        return False, f"Le nom '{nouveau}' est deja pris par une autre action."

    actions_ordonnees: dict = {}
    for cle, valeur in actions.items():
        actions_ordonnees[nouveau if cle == ancien else cle] = valeur
    config["actions"] = actions_ordonnees
    with CONFIG_PATH.open("w", encoding="utf-8") as fh:
        json.dump(config, fh, indent=2, ensure_ascii=False)

    dossier_ancien = DOSSIER / "disquettes" / ancien
    dossier_nouveau = DOSSIER / "disquettes" / nouveau
    if dossier_ancien.is_dir() and dossier_ancien != dossier_nouveau:
        if dossier_nouveau.exists():
            log(f"Renommage : {dossier_nouveau} existe deja, dossier {dossier_ancien} laisse en place")
        else:
            try:
                shutil.move(str(dossier_ancien), str(dossier_nouveau))
            except Exception as exc:
                log(f"Renommage du dossier impossible : {exc}")

    qr_ancien = dossier_nouveau / f"qr-{ancien}.png"
    if qr_ancien.is_file():
        url = f"http://{ip_serveur(config)}:{int(config.get('port', 48721))}/launch/{nouveau}?t={config['token']}"
        qr_nouveau = dossier_nouveau / f"qr-{nouveau}.png"
        if regenerer_qr_png(url, qr_nouveau):
            qr_ancien.unlink(missing_ok=True)
        else:
            qr_ancien.rename(qr_nouveau)
            log("QR non regenere (qrcode/pillow manquants ?) : ancien PNG renomme seulement")

    log(f"Action renommee : {ancien} -> {nouveau}")
    return True, (f"Renomme : {ancien} -> {nouveau}. "
                  "Reecris le tag NFC ou reimprime le QR : l'ancienne URL ne repond plus.")


def supprimer_action(nom: str) -> tuple[bool, str]:
    """Retire une action de nfc.json et supprime son dossier disquette.

    Le tag NFC ou le QR code deja ecrits ne repondront plus : page(404).
    """
    config, _cree = charger_config()
    actions = config.get("actions") if isinstance(config.get("actions"), dict) else {}
    if nom not in actions:
        return False, f"Action inconnue : {nom}"
    actions.pop(nom)
    config["actions"] = actions
    with CONFIG_PATH.open("w", encoding="utf-8") as fh:
        json.dump(config, fh, indent=2, ensure_ascii=False)
    dossier = DOSSIER / "disquettes" / nom
    if dossier.is_dir():
        try:
            shutil.rmtree(dossier)
        except Exception as exc:
            log(f"Suppression du dossier {dossier} impossible : {exc}")
    log(f"Action supprimee : {nom}")
    return True, (f"Action supprimee : {nom}. Le tag NFC ou le QR code "
                  "deja ecrits ne repondent plus.")


# ---------------------------------------------------------------------
#  Pages HTML (volontairement minuscules)
# ---------------------------------------------------------------------
def page(message: str, ok: bool = True) -> bytes:
    couleur = "#1e5a3c" if ok else "#7a3040"
    icone = "&#9989;" if ok else "&#9940;"
    return f"""<!DOCTYPE html>
<html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Ziskbit NFC</title></head>
<body style="background:#1f1f1f;color:#eee;font-family:sans-serif;
             display:flex;align-items:center;justify-content:center;height:100vh;margin:0">
<div style="text-align:center">
  <div style="font-size:64px">{icone}</div>
  <p style="font-size:20px;color:{couleur}">{message}</p>
</div></body></html>""".encode("utf-8")


def qr_svg(texte: str) -> str | None:
    """Renvoie un QR code en SVG inline, ou None si qrcode n'est pas installe."""
    if qrcode is None:
        return None
    try:
        image = qrcode.make(texte, image_factory=qrcode.image.svg.SvgPathImage,
                            error_correction=qrcode.constants.ERROR_CORRECT_M)
        svg = image.to_string()
        if isinstance(svg, bytes):
            svg = svg.decode("utf-8")
        svg = svg[svg.index("<svg"):]
        return svg.replace("<svg ", '<svg style="width:150px;height:150px;background:#fff;border-radius:8px" ', 1)
    except Exception as exc:
        log(f"QR code impossible pour {texte!r} : {exc}")
        return None


def page_lancement(message: str, ok: bool = True,
                   nom_jaquette: str | None = None, token: str = "") -> bytes:
    """Page affichee sur le telephone apres un scan, avec la jaquette du jeu."""
    couleur = "#1e5a3c" if ok else "#7a3040"
    icone = "&#9989;" if ok else "&#9940;"
    image = ""
    if nom_jaquette:
        src = f"/jaquette/{quote(nom_jaquette)}?t={quote(token)}"
        image = (f'<img src="{src}" alt="" '
                 'style="max-width:240px;max-height:340px;border-radius:12px;'
                 'margin-bottom:10px;box-shadow:0 4px 18px rgba(0,0,0,.5)">')
    return f"""<!DOCTYPE html>
<html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Ziskbit NFC</title></head>
<body style="background:#1f1f1f;color:#eee;font-family:sans-serif;
             display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0">
<div style="text-align:center;padding:20px">
  {image}
  <div style="font-size:64px">{icone}</div>
  <p style="font-size:20px;color:{couleur}">{message}</p>
</div></body></html>""".encode("utf-8")


# Jaquettes deja ratees dans cette session du serveur : on ne retente pas
# a chaque scan (jeu absent de Steam, pas d'Internet...).
_JAQUETTES_RATEES: set[str] = set()


def chemin_jaquette(nom: str) -> Path | None:
    """Chemin de la jaquette d'une action, si le fichier existe deja."""
    dossier = DOSSIER / "disquettes" / nom
    for fichier in ("jaquette.png", "jaquette.jpg"):
        if (dossier / fichier).is_file():
            return dossier / fichier
    return None


def assurer_jaquette(nom: str, action: dict) -> Path | None:
    """Jaquette ou pictogramme de l'action, telecharges a la demande.

    Jeux : jaquette de la boutique Steam ; programmes : icône du .exe
    composée sur une couverture nuit ; liens web : favicon composé de
    la même façon (voir nfc-biblio.jaquette_action). Si la source est
    indisponible, une couverture générée prend le relais.
    Best effort : renvoie None sans jamais bloquer la page si le
    telechargement echoue ; un echec n'est pas retente dans la session.
    """
    chemin = chemin_jaquette(nom)
    if chemin is not None:
        return chemin
    if nom in _JAQUETTES_RATEES or not isinstance(action, dict):
        return None
    try:
        spec = importlib.util.spec_from_file_location(
            "nfc_biblio", DOSSIER / "nfc-biblio.py")
        biblio = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(biblio)
        chemin = biblio.jaquette_action(nom, action)
    except Exception as exc:
        log(f"Jaquette '{nom}' impossible : {exc}")
        chemin = None
    if chemin is None:
        _JAQUETTES_RATEES.add(nom)
    return chemin


def page_ecriture(config: dict, ip: str) -> bytes:
    """Page d'ecriture d'une puce NFC depuis le telephone (protegee par token).

    Deux chemins :
      - Web NFC (Chrome Android) : ecriture directe, mais exige une
        connexion securisee (HTTPS) ; en HTTP local Chrome desactive
        NDEFReader, d'ou le chemin de secours ;
      - application gratuite NFC Tools : on copie l'URL, on la colle
        dans « Ecrire > Ajouter un enregistrement > URL ».

    Les URL pointent toujours vers l'IP du PC (jamais 127.0.0.1).
    """
    port = config["port"]
    token = config["token"]
    url_page = f"http://{ip}:{port}/ecriture?t={token}"

    cartes = []
    for i, nom in enumerate(config["actions"]):
        url = f"http://{ip}:{port}/launch/{nom}?t={token}"
        cartes.append(f"""<div class="carte">
  <div class="nom">{nom}</div>
  <div class="url">{url}</div>
  <button data-id="{i}" onclick="ecrire(this, '{url}')">Ecrire sur la puce</button>
  <button data-id="{i}" onclick="copier(this, '{url}')">Copier l'URL</button>
  <div class="etat" id="etat-{i}"></div>
</div>""")
    bloc_cartes = "\n".join(cartes) or "<p>Aucune action declaree dans nfc.json.</p>"

    svg_page = qr_svg(url_page)
    ouverture = f"""<p>Ouvrez cette page sur le telephone :<br>
<code style="overflow-wrap:anywhere">{url_page}</code></p>
{f'<div>{svg_page}</div><p style="color:#888;font-size:13px">Scannez ce QR avec le telephone pour ouvrir la page.</p>' if svg_page else ''}"""

    gabarit = """<!DOCTYPE html>
<html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Ziskbit - Ecrire une puce NFC</title>
<style>
 body{background:#1f1f1f;color:#eee;font-family:sans-serif;margin:24px}
 h1{font-size:24px}
 .carte{margin:14px 0;padding:16px;background:#2a2a2a;border-radius:12px}
 .nom{font-size:18px;margin-bottom:6px}
 .url{color:#9ab;font-size:12px;overflow-wrap:anywhere;margin-bottom:10px}
 button{background:#3a6ea5;color:#fff;border:0;border-radius:8px;
        padding:10px 14px;margin-right:8px;margin-top:4px;font-size:14px}
 .etat{margin-top:8px;color:#ffd479;min-height:18px;font-size:14px}
 .secours{background:#333;border-radius:12px;padding:16px;margin-top:24px;
          font-size:14px;color:#ccc}
</style></head>
<body>
<h1>Ecrire une puce NFC</h1>
__OUVERTURE__
<p>Approchez la puce (autocollant, badge...) de l'arriere du telephone,
puis cliquez sur son bouton.</p>
__CARTES__
<div class="secours">
<b>Le bouton « Ecrire » reste sans effet ?</b> L'ecriture directe (Web NFC)
demande <b>Chrome sur Android</b> et une connexion securisee ; ce serveur
tourne en HTTP local, Chrome la desactive donc souvent. Dans ce cas,
avec l'application gratuite <b>NFC Tools</b> : <i>Ecrire</i> &gt;
<i>Ajouter un enregistrement</i> &gt; <i>URL</i>, collez l'URL copiee,
puis <i>Ecrire</i> en approchant la puce. La puce se reecrit autant de
fois que voulu tant qu'elle n'est pas verrouillee.
</div>
<script>
function etat(id, texte) {
  document.getElementById('etat-' + id).textContent = texte;
}
function copier(bouton, url) {
  var id = bouton.dataset.id;
  var fini = function() {
    etat(id, "URL copiee : collez-la dans NFC Tools (Ecrire > Ajouter un enregistrement > URL).");
  };
  if (navigator.clipboard && window.isSecureContext) {
    navigator.clipboard.writeText(url).then(fini, function() { copierAncien(url, fini); });
  } else {
    copierAncien(url, fini);
  }
}
function copierAncien(url, fini) {
  var z = document.createElement('textarea');
  z.value = url;
  document.body.appendChild(z);
  z.select();
  try { document.execCommand('copy'); fini(); } catch (e) { }
  document.body.removeChild(z);
}
function ecrire(bouton, url) {
  var id = bouton.dataset.id;
  if (!('NDEFReader' in window)) {
    etat(id, "Ecriture directe indisponible ici (navigateur ou HTTP local) : utilisez NFC Tools avec l'URL copiee.");
    return;
  }
  etat(id, 'Approchez la puce de l\\'arriere du telephone...');
  new NDEFReader().write({ records: [{ recordType: 'url', data: url }] }).then(function() {
    etat(id, 'Puce ecrite ! Testez-la : approchez le telephone du tag, le PC doit reagir.');
  }, function(erreur) {
    etat(id, 'Echec : ' + erreur + ' (puce verrouillee ? reapprochez-la et reessayez)');
  });
}
</script>
</body></html>"""
    html = (gabarit.replace("__OUVERTURE__", ouverture)
                   .replace("__CARTES__", bloc_cartes))
    return html.encode("utf-8")


def page_reglages(config: dict, host: str) -> bytes:
    """Liste les URL a ecrire dans les tags NFC ou a imprimer en QR (protegee par token)."""
    port = config["port"]
    token = config["token"]
    cartes = []
    for nom in config["actions"]:
        url = f"http://{host}:{port}/launch/{nom}?t={token}"
        svg = qr_svg(url)
        apercu = (f'<div>{svg}</div><div style="max-width:220px;overflow-wrap:anywhere;color:#9ab;font-size:12px;margin-top:8px">{url}</div>'
                  if svg else f'<code style="overflow-wrap:anywhere">{url}</code>')
        cartes.append(f"""<div style="display:inline-block;margin:14px;padding:16px;background:#2a2a2a;border-radius:12px;text-align:center;vertical-align:top">
  <div style="font-size:18px;margin-bottom:8px">{nom}</div>
  {apercu}
  <form onsubmit="return renommer(this, '{nom}')" style="margin-top:10px">
    <input value="{nom}" spellcheck="false" style="background:#1f1f1f;color:#eee;border:1px solid #555;border-radius:8px;padding:8px;width:150px;font-size:13px">
    <button type="submit" style="background:#3a6ea5;color:#fff;border:0;border-radius:8px;padding:8px 12px;font-size:13px">Renommer</button>
  </form>
</div>""")
    note_qr = ("Les QR codes s'impriment tels quels : scannez-les avec l'appareil photo."
               if qrcode is not None else
               "QR codes indisponibles : <code>python -m pip install -r requirements-nfc.txt</code>")
    gabarit = """<!DOCTYPE html>
<html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Ziskbit NFC & QR - tags</title></head>
<body style="background:#1f1f1f;color:#eee;font-family:sans-serif;margin:32px">
<h1>Tags NFC &amp; QR codes Ziskbit</h1>
<p><a href="__LIEN_ECRITURE__" style="color:#8cf;font-size:18px">Ecrire une puce NFC avec le telephone &#8594;</a></p>
<p><b>NFC</b> : copiez chaque URL dans un tag NFC (bouton « Copier l'URL » de la
page d'ecriture, ou l'application <b>NFC Tools</b>, categorie « Autre » &gt;
« URL/Fichier »), puis collez le tag ou vous voulez.<br>
<b>QR</b> : __NOTE_QR__</p>
__CARTES__
<p style="color:#888">« Renommer » change le nom de l'action (nfc.json, sous-dossier
disquette et QR code) : utile pour sortir d'un nom du genre <code>disquette-c81df38e</code>.
Apres renommage, reecris la puce ou reimprime le QR : l'ancienne URL ne repond plus.</p>
<p style="color:#888">Ce token est secret : quiconque connait une de ces URL ou
un de ces codes peut lancer les actions sur votre PC. Ne partagez pas cette page
et ne collez pas les tags/codes hors de chez vous.</p>
<script>
function renommer(form, ancien) {
  var champ = form.querySelector('input');
  var bouton = form.querySelector('button');
  var nouveau = champ.value.trim();
  if (!nouveau || nouveau === ancien) { return false; }
  bouton.disabled = true;
  fetch('/renommer?t=' + encodeURIComponent('__TOKEN__'), {
    method: 'POST',
    headers: {'Content-Type': 'application/x-www-form-urlencoded'},
    body: new URLSearchParams({ancien: ancien, nouveau: nouveau}).toString()
  }).then(function(reponse) { return reponse.json(); }).then(function(reponse) {
    if (reponse.ok) { location.reload(); }
    else { bouton.disabled = false; alert(reponse.message); }
  }).catch(function(erreur) { bouton.disabled = false; alert('Echec : ' + erreur); });
  return false;
}
</script>
</body></html>"""
    return (gabarit.replace("__LIEN_ECRITURE__", f"/ecriture?t={token}")
                   .replace("__NOTE_QR__", note_qr)
                   .replace("__CARTES__", "".join(cartes))
                   .replace("__TOKEN__", token)).encode("utf-8")


# ---------------------------------------------------------------------
#  Serveur HTTP
# ---------------------------------------------------------------------

class ServeurNFC(ThreadingHTTPServer):
    """HTTPServer avec un port reserve a une seule instance.

    HTTPServer active SO_REUSEADDR, qui sous Windows permet a plusieurs
    processus d'ecouter le meme port : les requetes partiraient vers une
    instance imprevisible (d'ou des serveurs fantomes empiles ap chaque
    redemarrage). On l'interdit et on reserve le port exclusivement.
    """

    allow_reuse_address = False

    def server_bind(self) -> None:
        if os.name == "nt" and socket is not None:
            try:
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            except OSError:
                pass
        super().server_bind()


class RequeteHandler(BaseHTTPRequestHandler):
    config: dict = {}

    def _token_valide(self, query: dict) -> bool:
        fourni = (query.get("t") or [""])[0] or self.headers.get("X-NFC-Token", "")
        return bool(fourni) and hmac.compare_digest(fourni, self.config["token"])

    def do_GET(self) -> None:  # noqa: N802 (API http.server)
        # Relecture de nfc.json a chaque requete : une action ajoutee par
        # le generateur (ou a la main) fonctionne sans redemarrer le serveur.
        try:
            config, _cree = charger_config()
        except Exception as exc:
            log(f"nfc.json illisible : {exc}")
            self._repondre(500, page("nfc.json illisible (voir %TEMP%\\nfc.log)", ok=False))
            return
        self.config = config

        url = urlparse(self.path)
        query = parse_qs(url.query)

        if not self._token_valide(query):
            self._repondre(403, page("Token invalide ou manquant.", ok=False))
            return

        if url.path == "/ecriture":
            self._repondre(200, page_ecriture(self.config, ip_serveur(self.config)))
            return

        if url.path.startswith("/jaquette/"):
            nom = url.path[len("/jaquette/"):].strip("/")
            if "/" in nom or not nom or nom not in self.config["actions"]:
                self._repondre(404, page("Jaquette inconnue.", ok=False))
                return
            chemin = assurer_jaquette(nom, self.config["actions"][nom])
            if chemin is None:
                self._repondre(404, page("Pas de jaquette pour cette action.", ok=False))
                return
            try:
                self._repondre_image(200, chemin)
            except OSError:
                pass  # telephone parti avant la fin de l'image : sans gravite
            return

        correspondance = url.path.startswith("/launch/")
        if correspondance:
            nom = url.path[len("/launch/"):].strip("/")
            if "/" in nom or not nom:
                self._repondre(404, page("URL inconnue.", ok=False))
                return
            if nom not in self.config["actions"]:
                log(f"Refus : action inconnue '{nom}'")
                self._repondre(404, page(f"Action inconnue : {nom}", ok=False))
                return
            ok, message = lancer_action(nom, self.config["actions"])
            nom_jaquette = None
            if ok:
                chemin = assurer_jaquette(nom, self.config["actions"][nom])
                nom_jaquette = nom if chemin is not None else None
            try:
                import notifications
                notifications.notifier(
                    "Ziskbit - Tag NFC/QR",
                    f"Action « {nom} » lancée sur le PC." if ok
                    else f"Action « {nom} » : échec ({message})",
                    erreur=not ok, service="nfc")
            except Exception:
                pass
            self._repondre(200 if ok else 500,
                           page_lancement(message, ok=ok, nom_jaquette=nom_jaquette,
                                          token=self.config["token"]))
            return

        self._repondre(404, page("URL inconnue.", ok=False))

    def do_POST(self) -> None:  # noqa: N802
        url = urlparse(self.path)
        if url.path.startswith("/launch/"):
            self.do_GET()
            return
        self._repondre(404, page("URL inconnue.", ok=False))

    def _repondre(self, code: int, corps: bytes) -> None:
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(corps)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(corps)

    def _repondre_image(self, code: int, chemin: Path) -> None:
        corps = chemin.read_bytes()
        self.send_response(code)
        self.send_header("Content-Type",
                         "image/png" if chemin.suffix == ".png" else "image/jpeg")
        self.send_header("Content-Length", str(len(corps)))
        self.send_header("Cache-Control", "max-age=86400")
        self.end_headers()
        self.wfile.write(corps)

    def log_message(self, format: str, *args) -> None:  # silence sur stderr
        pass


# --- Mécanisme d'arrêt gracieux ---------------------------------------
# Le superviseur ziskbit-services.py ne peut pas tuer le processus NFC
# proprement avec serve_forever(). On utilise un fichier d'arrêt :
# demander_arret() l'écrit, arret_demande() le teste dans la boucle.

FICHIER_STOP = os.path.join(
    os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
    "Ziskbit", "nfc-serveur.stop")


def demander_arret() -> None:
    """Écrit le fichier d'arrêt pour demander l'arrêt gracieux du serveur."""
    try:
        os.makedirs(os.path.dirname(FICHIER_STOP), exist_ok=True)
        with open(FICHIER_STOP, "w", encoding="utf-8") as f:
            f.write("stop")
    except OSError:
        pass


def arret_demande() -> bool:
    """Renvoie True si un arrêt a été demandé (fichier présent)."""
    return os.path.exists(FICHIER_STOP)


def main() -> int:
    log("=== Serveur NFC Ziskbit ===")
    try:
        config, cree = charger_config()

        port = int(config.get("port", PORT_PAR_DEFAUT))
        interface = str(config.get("interface", "") or "")
        adresse = (interface, port) if interface else ("", port)

        try:
            serveur = ServeurNFC(adresse, RequeteHandler)
        except OSError as exc:
            log(f"Port {port} indisponible ({exc}) : le serveur tourne deja ?")
            return 2

        log(f"Serveur NFC a l'ecoute sur le port {port}")
        if cree:
            log("Volet des tags NFC : menu de l'icone -> NFC et QR code -> Tags NFC et QR codes")
            if os.name == "nt" and ctypes:
                try:
                    ctypes.windll.user32.MessageBoxW(
                        0,
                        "Serveur NFC demarre.\n\n"
                        "Pour gerer les tags NFC et les QR codes, ouvre le volet "
                        "\u00ab Tags NFC et QR codes \u00bb : menu de l'icone Ziskbit "
                        "-> NFC et QR code.\n\n"
                        f"Journal : {LOG_PATH}",
                        "Ziskbit NFC", 0x40)
                except Exception:
                    pass

        # Boucle avec timeout pour tester le fichier d'arrêt à chaque tour.
        # serve_forever() ne permet pas d'arrêt gracieux depuis l'extérieur.
        serveur.timeout = 1.0
        while not arret_demande():
            serveur.handle_request()
        serveur.server_close()
        log("Serveur NFC arrete (fichier d'arret detecte)")
        return 0
    except KeyboardInterrupt:
        log("Serveur NFC arrete")
        return 0
    except Exception as exc:
        log(f"ERREUR FATALE : {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
