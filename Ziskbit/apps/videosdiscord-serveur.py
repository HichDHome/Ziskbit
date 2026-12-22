#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# =====================================================================
#  videosdiscord-serveur.py : sert le dossier des videos du telephone
#  en HTTP, pour lecture integree dans Discord via un tunnel HTTPS.
#
#  - liens directs .mp4 : Discord affiche un lecteur integre quand
#    l'URL est en HTTPS et finit par .mp4 ;
#  - requetes Range gerees (avance/recul dans la video) ;
#  - page d'accueil listant les fichiers avec bouton "copier le lien".
#
#  Utilise par videosdiscord_gui.py (demarrer/arreter en thread) ;
#  peut aussi tourner seul : python videosdiscord-serveur.py
#  Configuration : videosdiscord.json (a cote de ce script)
# =====================================================================

from __future__ import annotations

import json
import os
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote

FICHIER_CONFIG = Path(__file__).with_name("videosdiscord.json")

CONFIG_DEFAUT = {
    # Dossier servi (celui ou photos.py exporte les videos du telephone).
    # Chemin generique : adapte-le dans videosdiscord.json (hors depot).
    "dossier": r"\\SERVEUR\P\Captures\vidéo smartphone",
    "port": 8000,
    # Chemin de cloudflared.exe ; "" = a cote du script, puis %LOCALAPPDATA%\Ziskbit
    "cloudflared": "",
}

MIME = {
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
    ".mkv": "video/x-matroska",
    ".avi": "video/x-msvideo",
    ".m4v": "video/x-m4v",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".pdf": "application/pdf",
}

PAGE = """<!DOCTYPE html>
<html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Vidéos</title>
<style>
 body {{ font-family: system-ui, sans-serif; max-width: 720px; margin: 2rem auto; padding: 0 1rem; }}
 h1 {{ font-size: 1.3rem; }}
 li {{ margin: .4rem 0; display: flex; gap: .5rem; align-items: center; }}
 a {{ color: #5865f2; text-decoration: none; word-break: break-all; }}
 a:hover {{ text-decoration: underline; }}
 button {{ border: 1px solid #ccc; background: #f5f5f5; border-radius: 6px;
           padding: 2px 8px; cursor: pointer; font-size: .8rem; }}
 .note {{ color: #666; font-size: .85rem; }}
</style></head><body>
<h1>🎬 Vidéos partagées</h1>
<p class="note">Clique sur un lien pour lire, ou copie-le dans Discord :
les liens <code>.mp4</code> s'y affichent avec un lecteur intégré.</p>
<ul>{items}</ul>
<script>
function copier(btn, url) {{
  navigator.clipboard.writeText(url).then(() => {{
    btn.textContent = "copié !";
    setTimeout(() => btn.textContent = "copier le lien", 1500);
  }});
}}
</script>
</body></html>"""


def lire_config() -> dict:
    data = dict(CONFIG_DEFAUT)
    if FICHIER_CONFIG.exists():
        try:
            with FICHIER_CONFIG.open("r", encoding="utf-8-sig") as fh:
                utilisateur = json.load(fh)
            if isinstance(utilisateur, dict):
                data.update(utilisateur)
        except (OSError, ValueError):
            pass  # config illisible : on garde les valeurs par defaut
    else:
        try:
            sauver_config(data)
        except OSError:
            pass
    return data


def sauver_config(data: dict) -> None:
    FICHIER_CONFIG.parent.mkdir(parents=True, exist_ok=True)
    with FICHIER_CONFIG.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
        fh.write("\n")


def chemin_cloudflared(config: dict | None = None) -> Path | None:
    """Cherche cloudflared.exe : config, a cote du script, puis %LOCALAPPDATA%\\Ziskbit."""
    data = config or lire_config()
    candidats = []
    if data.get("cloudflared"):
        candidats.append(Path(data["cloudflared"]))
    candidats.append(Path(__file__).with_name("cloudflared.exe"))
    candidats.append(Path(os.environ.get("LOCALAPPDATA", ".")) / "Ziskbit" / "cloudflared.exe")
    for candidat in candidats:
        if candidat.is_file():
            return candidat
    return None


def _safe_path(dossier: Path, rel: str) -> Path | None:
    rel = rel.lstrip("/")
    chemin = os.path.normpath(os.path.join(str(dossier), rel))
    racine = os.path.normpath(str(dossier))
    if chemin == racine or chemin.startswith(racine + os.sep):
        return Path(chemin)
    return None


def creer_handler(dossier: Path):
    """Construit la classe HTTP qui sert le dossier donne."""

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _cible(self) -> Path | None:
            rel = unquote(self.path.split("?", 1)[0])
            return _safe_path(dossier, rel)

        def _type(self, chemin: Path) -> str:
            return MIME.get(chemin.suffix.lower(), "application/octet-stream")

        def do_GET(self):
            cible = self._cible()
            if cible is None:
                self.send_error(403)
                return
            if cible.is_dir():
                self._listing()
                return
            if not cible.is_file() or cible.suffix.lower() not in MIME:
                self.send_error(404)
                return
            self._fichier(cible)

        def do_HEAD(self):
            cible = self._cible()
            if cible is None:
                self.send_error(403)
                return
            if cible.is_file() and cible.suffix.lower() in MIME:
                self.send_response(200)
                self.send_header("Content-Type", self._type(cible))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(cible.stat().st_size))
            elif cible.is_dir():
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
            else:
                self.send_error(404)
                return
            self.end_headers()

        def _listing(self):
            hote = self.headers.get("Host", f"localhost:{self.server.server_port}")
            try:
                entrees = sorted(os.listdir(dossier))
            except OSError as exc:
                corps = f"<h1>Erreur : dossier inaccessible</h1><p>{exc}</p>"
                self._html(corps, 500)
                return
            elements = []
            for nom in entrees:
                if (dossier / nom).is_dir():
                    elements.append(f"<li>📁 {nom}/</li>")
                    continue
                if Path(nom).suffix.lower() not in MIME:
                    continue
                url = f"https://{hote}/{quote(nom)}"
                elements.append(
                    f'<li>🎞️ <a href="/{quote(nom)}">{nom}</a>'
                    f'<button onclick="copier(this, \'{url}\')">copier le lien</button></li>'
                )
            self._html(PAGE.format(items="\n".join(elements)), 200)

        def _html(self, corps: str, code: int = 200):
            donnees = corps.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(donnees)))
            self.end_headers()
            self.wfile.write(donnees)

        def _fichier(self, chemin: Path):
            taille = chemin.stat().st_size
            plage = self.headers.get("Range")
            debut, fin = 0, taille - 1
            if plage:
                m = re.match(r"bytes=(\d*)-(\d*)", plage)
                if m and (m.group(1) or m.group(2)):
                    if m.group(1):
                        debut = int(m.group(1))
                        if m.group(2):
                            fin = int(m.group(2))
                    else:
                        debut = max(0, taille - int(m.group(2)))
                    if debut >= taille:
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{taille}")
                        self.end_headers()
                        return
            longueur = fin - debut + 1
            self.send_response(206 if plage else 200)
            self.send_header("Content-Type", self._type(chemin))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(longueur))
            if plage:
                self.send_header("Content-Range", f"bytes {debut}-{fin}/{taille}")
            self.end_headers()
            try:
                with chemin.open("rb") as fh:
                    fh.seek(debut)
                    restant = longueur
                    while restant > 0:
                        morceau = fh.read(min(65536, restant))
                        if not morceau:
                            break
                        self.wfile.write(morceau)
                        restant -= len(morceau)
            except (BrokenPipeError, ConnectionResetError):
                pass  # lecture interrompue (seek, fermeture) : normal

        def log_message(self, fmt, *args):
            pass  # le GUI n'affiche pas le journal HTTP

    return Handler


def demarrer(dossier: str | Path, port: int = 8000) -> ThreadingHTTPServer:
    """Cree et demarre le serveur dans un thread demon. Retourne l'objet serveur."""
    dossier = Path(dossier)
    serveur = ThreadingHTTPServer(("0.0.0.0", int(port)), creer_handler(dossier))
    thread = threading.Thread(target=serveur.serve_forever, daemon=True)
    thread.start()
    return serveur


def arreter(serveur: ThreadingHTTPServer) -> None:
    serveur.shutdown()
    serveur.server_close()


def main() -> int:
    config = lire_config()
    dossier = config["dossier"]
    port = int(config.get("port", 8000))
    if not Path(dossier).is_dir():
        print(f"ATTENTION : dossier inaccessible : {dossier}")
    print(f"Serveur video sur http://localhost:{port} — dossier : {dossier}")
    print("(Pour Discord, lance videosdiscord_gui.py : il ajoute le tunnel HTTPS.)")
    serveur = demarrer(dossier, port)
    try:
        threading.Event().wait()  # tourne jusqu'au Ctrl+C
    except KeyboardInterrupt:
        print("\nArrêt du serveur.")
        arreter(serveur)
    return 0


if __name__ == "__main__":
    sys.exit(main())
