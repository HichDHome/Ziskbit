# Ziskbit

Un PC Windows qui se pilote avec des **disquettes** : on insère une clé USB (le « lecteur de disquettes »), et selon ce qu'elle contient, le PC lance un mode — étude, musique, éclairage, caméra, écrans, import de photos, jeu…

Le projet est volontairement **sans service Windows, sans tâche planifiée et sans installation invasive** : un seul programme résident (le lanceur, avec une icône dans la zone de notification), des scripts Python/PowerShell standards, et des fichiers de configuration simples. Et un souci constant de la **mémoire** : le lanceur tourne en Python pur (~42 Mo là où le PowerShell d'origine en pesait 80–170), les services partagent un seul processus, et chaque composant lourd se décharge quand on ne s'en sert pas — détail poste par poste dans [Un seul processus pour les services](#un-seul-processus-pour-les-services).

---

## Sommaire

1. [Comment ça marche](#comment-ça-marche)
2. [Installation](#installation)
3. [Le format `launch.cfg`](#le-format-launchcfg)
4. [Les disquettes fournies](#les-disquettes-fournies)
5. [Lancer depuis le téléphone : NFC et QR codes](#lancer-depuis-le-téléphone--nfc-et-qr-codes)
6. [Le téléphone comme disque réseau](#le-téléphone-comme-disque-réseau)
7. [Le volet MIDI : contrôleurs en lanceurs physiques](#le-volet-midi--contrôleurs-en-lanceurs-physiques)
8. [Panneau de bureau et applications de bureau](#panneau-de-bureau-et-applications-de-bureau)
9. [Vidéosurveillance : la caméra du portail](#vidéosurveillance--la-caméra-du-portail)
10. [Les volets en images](#les-volets-en-images)
11. [Configuration et journaux](#configuration-et-journaux)
12. [Sécurité et vie privée](#sécurité-et-vie-privée)
13. [Dépannage](#dépannage)
14. [Structure du dépôt](#structure-du-dépôt)
15. [Pistes et idées d'améliorations à venir](#pistes-et-idées-daméliorations-à-venir)
16. [Journal des changements](CHANGEMENTS.md)

---

## Comment ça marche

```
┌─────────────┐   USB insérée    ┌──────────────────────┐   lit    ┌────────────────┐
│  Disquette   ├─────────────────►│  ziskbit-launcher.py  ├─────────►│  launch.cfg    │
│  (clé USB)   │   détectée 2 s   │  (icône systray)     │          └───────┬────────┘
└─────────────┘                  └──────────┬───────────┘                  │ type=...
                                            │                    ┌─────────▼─────────┐
                              menu clic droit│                   │ exe / steam / xbox │
                              ┌──────────────▼──────────────┐    │ url / ipcamera     │
                              │ Éclairage · Climat · MIDI   │    └────────────────────┘
                              │ Mode cours · Écrans · C411  │
                              │ Gestion réseau · NFC        │
                              │ Configuration · Journal · Quitter│
                              └─────────────────────────────┘
```

- **`ziskbit-launcher.py`** tourne en permanence (lancé sans fenêtre par `lance-silencieux.exe`), **en Python pur** — icône tray dessinée en GDI, dialogues tkinter, appels Win32 en `ctypes`, bibliothèque standard uniquement : **~42 Mo en mémoire**, contre 80–170 Mo pour l'ancienne version PowerShell (qui reste dans le dépôt en secours). Il scanne les lecteurs amovibles **et les clés USB déclarées comme disques fixes** (fréquent sur les clés USB 3.0 / SSD externes : elles apparaissent alors en « Disque local » dans Gestion des disques) à la seconde. Un **mutex** (`Local\ZiskbitLauncher`, partagé avec l'ancien script) garantit qu'une seule instance tourne.
- **Un exécutable compilé** : `Ziskbit\apps\Ziskbit.exe` (le volet Configuration, PyInstaller) apparaît dans le Gestionnaire des tâches sous son propre nom, sa propre icône et sa consommation réelle — au lieu de `python.exe`. Il est reconstruit localement avec PyInstaller (voir « Reconstruire les exécutables ») ; le lanceur, lui, n'a plus besoin de compilation (script Python direct).
- À l'insertion d'une clé, il cherche un **`launch.cfg`** à sa racine (ou dans `CAM IP\`). Selon le `type=` déclaré, il lance le programme, l'URL, le jeu Steam/Xbox ou le flux caméra.
- Au **retrait** de la clé, les effets liés (musique, journal de détection) s'arrêtent proprement.
- Le **menu clic droit** de l'icône donne accès aux applications permanentes (lampe, climat, caméra, mode cours, écrans, gestion réseau, NFC) et au journal.
- **L'icône de la zone de notification est animée par état** : une disquette dessinée en GDI (corps en dégradé, volet métallique avec reflet, étiquette lisible même en 16 px) dont le **bandeau et la fente changent de couleur** selon ce qui se passe — **vert fixe** en veille, **ambre pulsant** quand une disquette est insérée (en attente de choix), **comète cyan** pendant le traitement d'un lancement, **rouge clignotant** en cas d'erreur. Les ~17 icônes des animations sont rendues une seule fois puis mises en cache, et le minuteur (350 ms) ne travaille qu'en état animé : l'animation ne coûte rien en veille.

Chaque fonctionnalité est isolée dans son propre script : insérer une disquette ne lance jamais rien d'autre que ce que le `.cfg` décrit. À l'insertion, un **ballon Windows** annonce la disquette détectée et son mode (« lancement du mode exe », « steam »…).

---

## Installation

L'installation se fait **sans installeur** : copiez le contenu du dépôt dans `C:\Ziskbit`, puis lancez `lanceur\lance-silencieux.exe` — aucun assistant, aucune case à cocher.

### Prérequis

| Composant | Rôle | Obligatoire ? |
|---|---|---|
| Windows 10/11 | Système hôte | Oui |
| PowerShell 5.1 (inclus à Windows) | Scripts `.ps1` (écrans, musique, téléphone…) | Oui |
| Python 3.12 (installé à la main, avec « Add Python to PATH ») | `apps/cours.py`, `apps/photos.py`, `apps/lampe.py`, `apps/lampe_gui.py`, dashboard Daikin, panneau de bureau | Pour ces modules |
| `pip install tinytuya` | Pilotage des lampes Tuya | Disquettes lampe |
| `pip install pillow pillow-heif` | Import photos (JPEG/HEIC) | Disquette Photos |
| `pip install aiohttp` | Client API Daikin Onecta (`requirements-daikin.txt`) | Panneau Climat |
| VLC | Flux RTSP de la caméra IP | Disquette Cam IP |
| Module PowerShell `DisplayConfig` (`Install-Module DisplayConfig -Scope CurrentUser`) | Bascule des écrans | Disquette Écrans |
| `pip install qrcode` (`requirements-nfc.txt`) | QR codes du volet Tags NFC | Serveur NFC (optionnel) |

### Mise en place

1. Copiez le **contenu** du dossier `Ziskbit/` du dépôt vers **`C:\Ziskbit`**.
2. Démarrez le lanceur : double-clic sur `lanceur\lance-silencieux.exe` (il lance `lanceur\ziskbit-launcher.py` sans fenêtre). L'icône apparaît dans la zone de notification (sur Windows 11, elle peut être sous la flèche `^` — glissez-la vers la barre pour la garder visible).
3. Pour un démarrage automatique à l'ouverture de session : `Win+R` → `shell:startup` → collez un raccourci vers `lanceur\lance-silencieux.exe` (argument `lanceur\ziskbit-launcher.py`).
4. Copiez le `launch.cfg` de votre choix sur une clé USB, insérez-la : c'est tout.

> Sans Python embarqué : `photos.py` et le lanceur utilisent le Python 3.12 installé sur le système (via le PATH). Pour tout retirer, supprimez simplement le dossier `C:\Ziskbit` et le raccourci de `shell:startup`.

Chaque module a sa fiche d'installation détaillée : [`photos-SETUP.txt`](Ziskbit/docs/photos-SETUP.txt) (Syncthing sans fil), [`scripts/dashboard/INSTALLATION.md`](Ziskbit/scripts/dashboard/INSTALLATION.md) (Daikin Onecta).

---

## Le format `launch.cfg`

Un simple fichier texte à la racine de la disquette, en `clé=valeur`. Les lignes vides et les `#` (en début **ou fin** de ligne) sont ignorés.

### `type=exe` (par défaut)

```ini
path=D:\Jeux\MonJeu.exe       # programme à lancer (chemin absolu ou relatif à la disquette)
args=--fullscreen             # arguments transmis (optionnel)
installer=setup.exe           # si path est absent : propose d'installer (optionnel)
fallback=https://exemple.com  # si path est absent : ouvre ce lien/fichier (optionnel)
```

Un chemin relatif est résolu depuis la racine de la disquette : la clé reste utilisable quel que soit sa lettre de lecteur.

### `type=steam`

```ini
type=steam
appid=39150                   # AppID Steam (ex. Final Fantasy VIII ; fin de l'URL de la page du jeu)
page=store                    # optionnel : ouvre la page boutique si non installé
```

Jeu installé → `steam://run/` ; non installé → page bibliothèque ou boutique.

### `type=xbox` (Microsoft Store / Game Pass)

```ini
type=xbox
name=Forza Horizon 5          # recherche dans le menu Démarrer et le Store
# ou, plus précis :
aumid=Microsoft.FlightSimulator_8wekyb3d8bbwe!App
productid=9PNXSM71S5Q6        # 12 caractères, pour les liens msxbox/store
```

### `type=url`

```ini
type=url
url=zaap://app/games/game/dofus/dofus3?launch
launcher=C:\Program Files (x86)\Ankama\Ankama Launcher.exe   # optionnel
launcher_process=Ankama Launcher                              # process à attendre
wait=20                                                       # secondes avant d'ouvrir l'URL
```

Si le lanceur externe n'est pas déjà lancé, il est démarré puis attendu (60 s max) avant d'ouvrir l'URL.

### `type=ipcamera`

```ini
type=ipcamera
stream_url=rtsp://192.168.1.XXX:554/11     # flux RTSP lu par VLC (identifiants voir plus bas)
window_title=IP Camera - Webcam          # optionnel
width=800                                # optionnel (min 320)
height=600                               # optionnel (min 192)
```

Les identifiants RTSP ne sont **jamais** écrits dans le `.cfg` : enregistrez-les une fois avec
`enregistrer-identifiants-camera.ps1` (chiffrés via DPAPI pour votre compte Windows, dans
`%APPDATA%\ZiskbitLauncher\camera-credentials.xml`).

---

## Les disquettes fournies

| Dossier | Type | Effet |
|---|---|---|
| `disquettes/CAM IP/` | `ipcamera` | Ouvre le flux RTSP de la caméra dans VLC |
| `disquettes/dofus/` | `url` | Lance Dofus 3 via l'Ankama Launcher |
| `disquettes/ecrans/` | `exe` | Bascule tous les écrans ↔ WQHD seul (`ecrans.ps1 -Action toggle`, s'adapte au nombre branché) |
| `disquettes/GameRoulette/` | `steam` | Lance un jeu aléatoire via Playnite (`GameRoulette.ps1`) |
| `disquettes/lumiere/` | `exe` | Inverse l'état des lampes Tuya (`lampe.py toggle`) |
| `disquettes/photos/` | `exe` | Importe les photos du téléphone (`photos.py` → `photos.py`) |
| `disquettes/videosdiscord/` | `exe` | Ouvre « Vidéos Discord » : compresse une vidéo sous la taille d envoi de Discord (`videosdiscord_gui.py`) |
| `disquettes/playlist-musicale/` | `exe` | Jukebox WMP avec fondu (`musique.ps1`) |
| `disquettes/FinalFantasyVII*`, `NobodySavesTheWorld/`… | `steam`/`exe` | Lanceurs de jeux |
| `disquettes/PokémonJaune/` | `exe` | Ouvre la ROM dans l'émulateur associé |

### Ce que font les modules derrière

- **`cours.py` — Mode cours.** Ouvre les sites ENT/Moodle/Zimbra (retrouvés **automatiquement dans les favoris** Brave/Chrome/Edge par nom de favori), le dossier de cours, Zotero et Joplin, puis affiche un **minuteur Pomodoro** (25/5, longue pause, cycles réglables) qui colore la lampe selon la phase. Configuration : `cours.json`. Se lance aussi **sans la disquette** : menu de l'icône du Lanceur → **Mode cours**.
- **`photos.py` — Import photos sans fil.** Le téléphone envoie ses photos via **Syncthing** (voir [`photos-SETUP.txt`](Ziskbit/docs/photos-SETUP.txt), mode *Receive Only* pour ne jamais perdre une photo). Le script copie les nouveaux fichiers dans une **photothèque classée par année/mois**, dédupliquée par **SHA-256**, génère des miniatures (HEIC accepté) et ouvre un **album HTML**. Sources multiples : photos **et captures d'écran** du téléphone, les captures étant rangées à part dans `Phototheque\Captures\` (champ `subfolder` de la source dans `photos.json`). **Sans configurer Syncthing** : les captures sont aussi lues directement sur le téléphone via le lecteur `T:` (`T:\Pictures\Screenshots` est préconfiguré), et l'**assistant téléphone** (panneau « Dossiers à importer ») permet d'ajouter ou retirer des dossiers en un clic. Chaque **vidéo** importée est en plus copiée à plat dans le dossier `videos_export` de `photos.json` (par défaut `\\SERVEUR\P\Captures\vidéo smartphone`) : c'est le dossier que l'app **Vidéos Discord** ouvre par défaut pour compresser les vidéos à envoyer dans Discord ; si le dossier est inaccessible, l'import continue et la vidéo reste dans la photothèque. L'import se lance sans la clé USB : bouton **« Photos »** de la carte **Gestion réseau** du panneau (ou de l'application Gestion réseau), ou menu de l'icône → **Gestion réseau** → **Importer les photos**. Un **ballon Windows** confirme chaque import : « Import terminé : N nouveau(x) fichier(s) ».
- **`videosdiscord_gui.py` — Vidéos Discord (compresseur).** Discord limite un envoi en compte gratuit (25 Mo ici) et personne ne peut dépasser cette limite, même un bot : cette fenêtre prend une vidéo, la réencode en 720p H.264 jusqu'à passer sous la taille visée (champ « Taille visée », 25 Mo par défaut) et pose le résultat à côté de l'original sous le nom `nom_discord.mp4` — il ne reste qu'à le glisser dans le salon, où Discord le lit directement. ffmpeg est nécessaire (`winget install Gyan.FFmpeg`) ; l'original n'est jamais modifié ; config (`taille_mo`, dossier de départ) dans `videosdiscord.json` dans `%LOCALAPPDATA%\Ziskbit`. Lancement : bouton **« Vidéos Discord »** des outils rapides du panneau, ou disquette dédiée.
- **`telephone-disque.ps1` — Le téléphone comme disque réseau.** Via une application serveur **WebDAV** sur le téléphone (stockage complet, lecture/écriture — SMB est impossible : Windows n'y accède qu'au port 445, qu'Android ne peut pas ouvrir sans root), le script détecte le téléphone sur le Wi-Fi (table ARP puis balayage), mémorise son IP et monte un lecteur persistant (`T:` par défaut) visible dans Ce PC. La **Photothèque du PC** peut aussi être partagée en lecture seule sur le réseau. Guide : [`TELEPHONE-SETUP.txt`](Ziskbit/docs/TELEPHONE-SETUP.txt).
- **`lampe.py` / `lampe_gui.py` — Éclairage.** Contrôle plusieurs lampes (`tinytuya`), protocole détecté automatiquement puis mémorisé, actions en parallèle. CLI (`on/off/toggle/travail/pause/couleur`) et interface graphique complète (pièces, palette, fondu **adaptatif** : le fondu de 10 étapes est désactivé automatiquement quand une lampe répond en plus de 0,8 s, pour ne pas multiplier sa latence). La liste des lumières se règle **directement dans le volet** (bouton **« ＋ Lumière »** : lampe Tuya de `devices.json` ou sortie RVB du PC via OpenRGB, avec ciblage appareil/zone et nombre de LED à forcer) ou par carte via **Plus ▾ → Supprimer** ; elle est mémorisée dans `~\tuya\lampe_lampes.json` (créé au premier lancement). Identifiants Tuya dans `~\tuya\devices.json` (hors dépôt). **Ampoules Tuya cloud (Wi-Fi et Zigbee via gateway)** : bouton **« ＋ Lumière » → Cloud Tuya (Wi-Fi / Zigbee)**, avec rechargement de la liste et ajout d'une ou plusieurs ampoules sélectionnées (clés API dans `%USERPROFILE%\tuya\tinytuya.json`, hors dépôt). La recherche réseau locale est sérialisée pour éviter les conflits de ports UDP. **Interrupteurs sans fil Zigbee** : **« ⌨ Interrupteurs »** permet d'activer chaque bouton, de choisir sa pièce et d'assigner séparément clic simple, double-clic et appui long (toggle, allumage/extinction, extinction générale, dégradé couleur, rampe de luminosité). La durée des transitions se règle directement dans le volet (`button_actions.py`, polling cloud `tuya_buttons.py`). Les sous-appareils Zigbee dont le cloud n'expose que `switch_led` nécessitent une commande locale de la passerelle pour les transitions couleur/luminosité.
- **`scripts/dashboard/` — Panneau Climat Daikin Onecta.** Client OAuth maison (`lib/integration.py`) : jetons chiffrés **DPAPI**, renouvellement automatique, gestion du quota (200 appels/jour). Commandes cloud et **programmation hebdomadaire** avec validation stricte des plannings (`lib/automation.py`). Voir [`scripts/dashboard/INSTALLATION.md`](Ziskbit/scripts/dashboard/INSTALLATION.md).
- **`ecrans.ps1` — Écrans.** Bascule les profils d'affichage (tous les écrans ↔ WQHD seul, quel que soit leur nombre) via le module `DisplayConfig` ; profils dans `ecrans/*.xml`, à (re)créer avec `-Action setup` quand la configuration change. La bascule est aussi au menu de l'icône : **Écrans (3 écrans / WQHD)**.
- **`musique.ps1` — Jukebox.** Toute la bibliothèque Windows Media Player en aléatoire, montée progressive du volume, **fondu et arrêt au retrait de la disquette**.
- **`PsychoData.ps1` — Terminal Wikipedia.** Menu console de recherche/favoris/historique sur l'API Wikipedia francophone (données dans `favoris.json` / `historique.json`).

---

## Lancer depuis le téléphone : NFC et QR codes

Le téléphone devient un **lecteur de disquettes** : un tag NFC collé au bureau ou un QR code imprimé lance une action sur le PC via le Wi-Fi local — sans installer la moindre application sur le téléphone.

```
Tap NFC / scan QR  →  URL http://<IP-DU-PC>:48721/launch/<action>?t=<token>
                   →  nfc-serveur.py vérifie le token et lance l'action
```

- **`nfc-serveur.py`** : petit serveur HTTP Python (stdlib uniquement). Menu de l'icône → **« Serveur NFC »**. Au premier lancement, `nfc.json` est créé avec un **token secret** généré automatiquement. Le menu **« Tags NFC et QR codes (volet) »** ouvre le **volet Tags NFC** — une vraie fenêtre comme les autres volets, en **thème nuit aligné sur le panneau de bureau** : **une carte par tag**, avec sa grande jaquette, son QR code et ses boutons **Renommer**, **Jaquette**, **Copier l'URL**, **Imprimer le QR** (ouvre une page prête à imprimer : QR en grand + nom de l'action, le dialogue d'impression s'ouvre tout seul — le QR de la bulle est cliquable aussi), **Tester** et **Supprimer**, les boutons **Page d'écriture (téléphone)** (démarre le serveur au besoin) et **Créer une action…** (ouvre le générateur). Les bulles se replacent en grille quand on redimensionne la fenêtre. Le fond reprend les **halos multicolores du panneau de bureau** (violet, cyan, rose, turquoise) sur un dégradé nuit, avec une visibilité renforcée et un canvas replacé au fond après chaque reconstruction ; le calcul reste en basse résolution pour rester léger. **Les titres affichés sont lisibles et sans tirets** (`counter strike 2`, `fl studio`) ; les identifiants techniques avec tirets restent utilisés dans les URLs, dossiers et tags NFC. Le contexte des actions (nom, script, URL) permet aussi de reconnaître **Cours, Photos, Lumière, Écrans, Musique et Plex** : leurs couvertures générées utilisent un pictogramme vectoriel et un libellé propres, au lieu d’une initiale générique. Plus aucune page web côté PC : seule la **page d'écriture** reste ouverte dans le navigateur du téléphone. **Jaquettes et pictogrammes en grand** : chaque bulle affiche l'image de l'action en 184×276 px, avec un bouton **« Jaquette »** pour la **générer automatiquement** (jeux : jaquette Steam ou recherche par nom ; programmes : icône extraite du `.exe` sur une **couverture nuit enrichie** (ambient flouté de l’icône, halos, tuile en verre, monogramme, nom et type), et **couverture générée** — ambient coloré + monogramme + lettrage — pour les scripts qui lancent un interpréteur (Python, wscript, PowerShell…) ou quand l'icône extraite est illisible ; liens web : favicon du site composé sur la même couverture), **choisir une image** du PC ou la **supprimer** ; la page du téléphone l'affiche après un scan (`disquettes/<nom>/jaquette.png`, téléchargée aussi automatiquement à la génération ou au premier scan des actions anciennes ; si la source est indisponible, une couverture générée prend le relais). Toute erreur d'interface est tracée dans `%TEMP%\nfc.log` (lignes `[volet]`) au lieu de laisser une fenêtre vide.
- **Actions** : déclarées dans `nfc.json` (`"actions": {"lumiere": {"run": [...]}}`) — les mêmes commandes que les disquettes.
- **QR codes** : affichés dans le volet Tags NFC (`python -m pip install -r requirements-nfc.txt` pour les activer côté PC).
- **Côté téléphone** : URL écrite dans un tag NFC avec l'app gratuite *NFC Tools* (NTAG213/215), ou QR scanné avec l'appareil photo. Un tap/scan → le navigateur ouvre le lien → l'action part, avec une page de confirmation ✅.
- **Types de lancements** : comme les disquettes — **jeu Steam** (`steam://run/`), **jeu Xbox/Store** (`shell:AppsFolder`), **programme** quelconque, **URL/protocole** (`zaap://`, `https://`…). Scanner le QR ou coller le NFC lance le jeu sur le PC, sans aucun câble. Un **ballon Windows** confirme chaque déclenchement : « Action « … » lancée sur le PC ».
- **Générateur de lancements** (menu → « Générateur de lancements ») : une seule définition (nom + type + champs) produit ce que vous cochez — **Launcher disquette** (`disquettes/<nom>/launch.cfg`), **Launcher NFC** (URL à écrire) et/ou **Launcher QR code** (PNG imprimable) — les trois à la fois si vous voulez ; vos choix sont mémorisés d'une session à l'autre. **Boutons « Parcourir »** : fichier pour les programmes, liste des **jeux Steam installés** et des **applis Xbox/Store du PC** pour les autres. **Bouton « Choisir un jeu dans les bibliothèques… »** : toute ta collection d'un coup, installée ou non, avec PEGI affiché et **menu « Plateforme »** (Steam, Xbox, Epic, GOG, Amazon…, toujours ouvert sur « Toutes » pour enchaîner les plateformes, plus case « Installes seulement ») — **jeux Steam possédés** (API Steam, clé gratuite : bouton « Configurer Steam »), **famille Steam et nombre de licences** (jeton de session optionnel), et **Playnite** (Xbox, Epic, GOG, Amazon, Ubisoft, EA…) ; un jeu GOG/Amazon/etc. produit un lien `playnite://` que disquettes comme NFC savent lancer. Le champ « Nom de l'action » suit le jeu choisi d'un launch à l'autre (un nom saisi à la main n'est jamais écrasé). **Bouton « Actualiser la bibliothèque »** pour voir les nouveaux achats (cache `nfc-biblio-cache.json`, 24 h). L'action est ajoutée à `nfc.json` et fonctionne immédiatement (le serveur relit sa config à chaque requête). **Enregistrement automatique** : une clé USB insérée avec un `launch.cfg` encore inconnu est conservée dans `disquettes\<nom>\` et son tag NFC + QR code sont générés d'office — une **boîte de dialogue propose le nom** (proposé d'après le `launch.cfg` ou l'étiquette de la clé, modifiable, Annuler garde la proposition). **Renommage** : dans le volet Tags NFC, chaque action a un bouton **« Renommer »** (utile pour sortir d'un nom du genre `disquette-c81df38e`) : `nfc.json`, le sous-dossier disquette et le QR code sont mis à jour ; réécrivez ensuite la puce ou réimprimez le QR, l'ancienne URL ne répond plus.
- **Garde-fous** : token obligatoire, seules les actions déclarées sont lançaibles, anti double-tap (2 s), journal `%TEMP%\nfc.log`, écoute **réseau local uniquement**.
- Prérequis : IP fixe du PC (réservation DHCP dans la box) et PC allumé. Détails dans [`NFC-SETUP.txt`](Ziskbit/docs/NFC-SETUP.txt).

---

## Le téléphone comme disque réseau

Le PC peut aussi monter **tout le stockage du téléphone** comme un disque réseau (`T:` par défaut), en lecture **et** écriture, sans fil :

- **Le plus simple** : l'**Assistant téléphone** (menu de l'icône → Gestion réseau → Assistant d'installation, ou bouton 📱 de Gestion réseau) affiche les **QR codes des applications Android** à scanner, enregistre la connexion et connecte le lecteur. Les QR sont aussi dans `Ziskbit\apps\qr-apps/`.
- **Côté téléphone** : une application serveur **WebDAV** (QR code dans l'assistant) partage le stockage interne (penser à accorder l'autorisation **« Tous les fichiers »**). Note le port affiché par l'app (souvent **8080**).
- **Côté PC** : icône du Lanceur → menu **Gestion réseau** → **Connecter le téléphone**, ou carte **Gestion réseau** → bouton **📱 Téléphone**. Le PC balaie le réseau, trouve le serveur WebDAV et monte `T:` (lecteur persistant).
- **Surveillance automatique** : dès que le Lanceur tourne, un petit process caché reconnecte tout seul `T:` quand le téléphone revient sur le Wi-Fi (ballon de notification) et lance l'**import des photos** dès que Syncthing a synchronisé quelques nouveaux fichiers — ou dès que les dossiers du téléphone (`T:`) contiennent de nouvelles photos. Désactivable dans `telephone.json` (`"surveillance": false` ou `"import_auto": false`).
- **Port** : le port se règle dans `telephone.json` (`"port": 8080` par défaut) ; le script essaie tout seul les formes WebDAV possibles.
- Détails et dépannage : [`TELEPHONE-SETUP.txt`](Ziskbit/docs/TELEPHONE-SETUP.txt).

---

## Le volet MIDI : contrôleurs en lanceurs physiques

Les contrôleurs MIDI branchés au PC deviennent des **lanceurs physiques** : chaque pad, fader, knob ou bouton déclenche une action — lancer un programme, monter une disquette, lire un fichier **WAV/MP3**, ouvrir un site, envoyer un raccourci clavier — **tout en continuant de jouer normalement dans FL Studio ou un autre DAW**.

| M-Audio Trigger Finger Pro | Arturia KeyLab Essential 49 MK4 |
|---|---|
| ![M-Audio Trigger Finger Pro](Ziskbit/apps/materiel/trigger-finger-pro.png) | ![Arturia KeyLab Essential 49 MK4](Ziskbit/apps/materiel/keylab-essential-49.png) |

### Le volet

Le volet **MIDI** (carte « Contrôleurs MIDI » du panneau de bureau, ou menu de l'icône du Lanceur) dessine chaque contrôleur en **réplique photo-réaliste** : le rendu est posé sur la **photo officielle du constructeur** (vues de face ci-dessus), avec les zones cliquables — pads, faders, knobs, transport, pas-à-pas, touches — calibrées **au bouton près** par-dessus. **Une fenêtre par contrôleur, strictement à la taille du matériel** : la photo borde la fenêtre (aucune bordure ni marge), les proportions du matériel sont **verrouillées** (le redimensionnement suit le ratio — M-Audio quasi carré en volet haut, Arturia très large en volet large) et les deux fenêtres tiennent ensemble sur l'écran au démarrage. Sans Pillow, le volet retombe sur un dessin vectoriel stylisé.

- **À l'appui réel sur le matériel, le contrôle s'illumine dans l'interface** (pads, touches, faders et knobs réagissent en direct) — et inversement, un clic dans le volet joue l'action comme si le contrôle était touché.
- **Bouton gauche = déclencher / configurer**, et la **couleur de chaque contrôle** se personnalise (palette façon matériel, reproduisant les couleurs RVB des pads du Trigger Finger Pro, + couleur libre).

### Les actions

Un clic sur un contrôle (ou un **MIDI Learn** — bouton dédié, puis touche le contrôle sur le matériel : le volet bascule tout seul sur le bon onglet) ouvre l'**éditeur d'action**. Sa liste **Action** propose des actions complètes en clair (« OBS — Changer de scène », « Lumière — Luminosité »…) qui fixent le type et la cible d'un seul choix ; la précision (scène ou source OBS) se choisit dans une **liste déroulante remplie en direct depuis OBS** (bouton ↻ pour relire, résultat gardé en mémoire, éditable si OBS est fermé ; les commandes sans paramètre — enregistrer, streamer, replay — masquent la ligne). Le format du deck ne change pas : `(type, cible, args)` est déduit du choix. Types d'action disponibles :

| Type d'action | Effet |
|---|---|
| **Programme** (.exe) | Lance le programme, avec arguments optionnels (ex : `WMP --minimized`) |
| **Disquette** (.cfg) | Monte une disquette : réutilise les formats `launch.cfg` (`exe`, `url`, `steam`) — une disquette devient un pad |
| **Audio** (.wav / .mp3) | Lit le fichier avec Windows Media Player, sans fenêtre externe ; **anti-rebond de 2 s par fichier** pour éviter les lancements en rafale dus aux knobs fatigués |
| **Site web** | Ouvre l'URL dans le navigateur par défaut |
| **Raccourci clavier** | Envoie la combinaison à la **fenêtre active** (ex : `Ctrl+R` pour OBS) |
| **OBS Studio** (obs-websocket) | Contrôle **natif** d'OBS : changer de **scène**, démarrer/arrêter **enregistrement** ou **stream**, couper une **source audio**, **volume** d'une source piloté par fader/knob (0-127 → −60/+6 dB), **buffer de replay**. À activer une fois dans OBS : Outils → **WebSocket Server Settings** (port 4455, mot de passe réglable dans le volet, bouton « Tester OBS ») |
| **Voicemeeter** (paramètre) | Fader/knob → volume Voicemeeter en direct, bouton → on/off |

### Banques et profils automatiques

- **4 banques (A/B/C/D)** par contrôleur : chaque contrôle porte jusqu'à 4 actions différentes, sélectionnées depuis le volet ou depuis le matériel (touche **Pad Bank**).
- **Profils automatiques** : quand une application passe au premier plan (OBS, FL Studio…), le profil correspondant s'active tout seul — le même pad lance une scène OBS quand OBS est au premier plan, et autre chose sinon.

### Jouer dans FL Studio en même temps

Avec une **sortie MIDI virtuelle [loopMIDI](https://www.tobias-erichsen.de/software/loopmidi.html)** installée, **tous les messages du contrôleur sont retransmis vers le DAW** : dès qu'un port loopMIDI existe, Ziskbit le choisit **automatiquement** (choix manuel possible dans le volet) — FL Studio reçoit tout en même temps que Ziskbit exécute ses mappings, sans rien couper ni débrancher.

### Service et configuration

- Le volet démarre tout seul **`midi-nexus.py`** (service résident, port **8416**, `127.0.0.1` uniquement) qui écoute les contrôleurs et sert l'état au volet et au panneau de bureau (`/etat`, `/panneau` : banque active, dernier déclenchement, activité des contrôles). La boucle d'écoute tourne à **5 ms** et le retour visuel du volet à **40 ms** : le pad s'illumine dès qu'on le touche, sans latence perceptible.
- **Surcouche visuelle** (`surcouche.py`) : quand un **signal MIDI mappé** agit sur un paramètre (pad, fader, knob), une **pastille-pilule** anti-aliasée apparaît en bas-centre de l'écran — badge circulaire **coloré selon le type d'action** (icône choisissable par mapping dans le volet), titre, **anneau de progression animé** avec le pourcentage pour faders/knobs — apparition en fondu, et s'efface seule après ~1,4 s. On voit donc d'un coup d'œil quel mapping vient de jouer, même fenêtres fermées. Le fil Tk tourne en tâche de fond du service : la pastille s'affiche même quand les volets sont fermés. Dans **Gérer les pastilles**, chaque action peut aussi recevoir un fichier **WAV/MP3** à jouer à son apparition, avec un anti-rebond de 2 s (par exemple pour **Minuteur terminé**).
- **Lecture audio** : `audio_player.py` lance les fichiers WAV/MP3 dans un processus Windows Media Player sans fenêtre ; un mutex par fichier et un délai de 2 s dans `midi-nexus.py` bloquent les instances et déclenchements parasites.
- Layouts calibrés : [`Ziskbit/apps/layouts/`](Ziskbit/apps/layouts/) (`m-audio-trigger-finger-pro.json`, `arturia-keylab-essential-49-mk4.json`) ; cartes MIDI par défaut, numéros de notes/CC et réglages matériel documentés.
- L'ancien `C:\Ziskbit\midi-deck.json` est **importé automatiquement** au premier lancement.
- Fiches techniques complètes du matériel (dimensions, messages MIDI par défaut, réglage des couleurs sur le matériel, manuels PDF) : [`Ziskbit/docs/materiel/MIDI-MATERIEL.md`](Ziskbit/docs/materiel/MIDI-MATERIEL.md).
- **Guide illustré pas à pas du volet** (captures d'écran, premier mapping, types d'actions, banques, profils, couleurs, retransmission, dépannage) : [`Ziskbit/docs/GUIDE-VOLET-MIDI.md`](Ziskbit/docs/GUIDE-VOLET-MIDI.md).

---

## Panneau de bureau et applications de bureau

Ziskbit se pilote aussi depuis un **panneau de bureau** (`apps/ziskbit-panel.py`, widget tkinter posé au fond du bureau) : horloge, cartes d'accès rapide et jauges en direct. Le haut du panneau affiche l'**utilisation CPU, GPU et RAM** (jauges en direct) ainsi que les **températures CPU/GPU** (température, fréquence et puissance CPU lues dans **Core Temp** via sa mémoire partagée `CoreTempMappingObjectEx` — `coretemp_lib.py` ; température, usage, puissance et fréquence GPU via **nvidia-smi** ; usage CPU, RAM et réseau via le WMI Windows natif — **plus aucune dépendance à LibreHardwareMonitor**), la **météo locale** (pictos animés, configurée dans le volet Configuration), la carte **Contrôleurs MIDI** (état du service en direct), la carte **Gestion réseau** aérée intègre le **débit réseau du PC** (↓/↑ en Ko/s ou Mo/s), et la vitesse qBittorrent est affichée dans la carte **Surveillance C411** (elle indique « Au repos » quand aucun transfert tourne). L'**en-tête** affiche aussi une **pastille vert/rouge par service** (Lanceur, Gestion réseau, MIDI, NFC, C411 — état lu en direct sur `/sante` du superviseur), au-dessus de la rangée services ; l'étiquette de version (lue dans `apps/version.txt`) s'y trouve également. Les **outils rapides** (pilules arrondies, icônes uniformes) ajoutent Redémarrer le Lanceur et Tutoriels. Chaque carte ouvre l'application de bureau complète correspondante (via `apps/launch.py`, qui trouve tout seul l'installation et le bon Python).

| Carte du panneau | Application ouverte | Rôle |
|---|---|---|
| Lanceur | Panneau Lanceur (config séparée `Lanceur\Lanceur.ini`) | Générateur de lancements, serveur NFC, icône de lancement, journal — s'ouvre **sans fermer** le tableau de bord |
| Éclairage | `lampe_gui.py` | Lampes Tuya (local + cloud), RVB du PC (OpenRGB), **ambilight**, interrupteurs sans fil Zigbee, lumières ajoutables/supprimables dans le volet |
| Climat | Panneau Daikin Onecta | Splits, horaires, programmation hebdomadaire |
| Caméra | Fenêtre caméra IP | Flux RTSP (identifiants du coffre Windows) |
| Téléphone | Menu de l'icône (Gestion réseau) / bouton 📱 | Connecter/déconnecter le disque `T:`, statut, partage de la Photothèque |
| Surveillance C411 | `c411_gui.py` | Surveillances (titres à télécharger tout seuls), **recherche directe sur C411** (**filtre en cascade** domaine → sous-catégorie C411 dans le volet, groupes `optgroup` dans le tableau de bord), téléchargement immédiat ou mise en surveillance, **affiche + synopsis** au clic sur un résultat, catégorie qBittorrent **au choix** pour chaque surveillance (menu déroulant, ou rangement automatique), vitesse qBittorrent en direct (Ko/s, Mo/s, Go/s) ; **journal du moteur** en direct (ajouts, rangements, refus surlignés) et **vignettes des affiches** dans le tableau des téléchargements ; **affichage responsive** : tout est visible au démarrage, **mode étendu 2 colonnes** sur écran WQHD+ (auto, bascule « Mode étendu / compact » mémorisée dans `%LOCALAPPDATA%\Ziskbit\c411-gui.json`) |
| Gestion réseau | `stockage_gui.py` | Disques réseau et locaux : ajout/ordre/suppression, double-clic → Explorateur, ⏏ déconnexion, 🔗 montage d'une lettre, 🔍 plus gros dossiers, ⚡ réveil serveur (Wake-on-LAN), panneau santé |
| Configuration | `configuration_gui.py` | Réglages transverses : météo du panneau (code postal → commune), adresse MAC du réveil serveur (Wake-on-LAN), **bulles de notification activables/désactivables par service** (lanceur, gestion réseau, téléphone, photos, MIDI, C411, NFC — avec bulle de test), **surveillance caméra IP** (activation, flux, dossiers, sensibilité, conservation, démarrage auto) |
| Surveillance caméra | `camera-surveillance.py` (service caché) | Enregistre des clips quand la caméra du portail voit une **personne**, un **animal** (dossier séparé `animaux`) ou un **véhicule arrêté** — une voiture qui passe ne déclenche rien ; tout est détaillé dans [Vidéosurveillance](#vidéosurveillance--la-caméra-du-portail) |
| MIDI | `midi_gui.py` | Contrôleurs MIDI en lanceurs physiques — réplique photo-réaliste, actions, banques, couleurs : tout est détaillé dans [Le volet MIDI](#le-volet-midi--contrôleurs-en-lanceurs-physiques) |
| Home Assistant | `home_assistant_gui.py` | Thème Glass HD avec cartes en verre, halos animés, boutons à reflet, tuiles de synthèse et graphique de répartition, dispositions **Vertical iOS** et **WQHD**, import local des lampes/pièces/mappings Ziskbit, configuration locale masquée, **cartes Lampes** avec allumage/extinction, luminosité, température, couleur, scènes et commandes groupées par vue, jauge/graphique 24 h du **Bureau** ; l’onglet Scripts/JSON est masqué ; essais limités à cette pièce, détaillés dans [les tests manuels](Ziskbit/docs/TESTS-MANUELS-HOME-ASSISTANT.md) |

### Le panneau de bureau (`apps/ziskbit-panel.py`)

Le panneau de bureau est `apps/ziskbit-panel.py`, un widget tkinter **posé au fond du bureau** (`HWND_BOTTOM`, sous toutes les fenêtres, jamais de vol de focus, absent d'alt-tab et de la barre des tâches), **déplaçable à la souris** (position mémorisée dans `%LOCALAPPDATA%\Ziskbit\ziskbit-panel.json`). Largeur logique de 760 px, **mise à l’échelle automatiquement selon le moniteur et la zone utile** (barre des tâches exclue), même palette que les volets tkinter. Les deux colonnes de cartes ont leurs bas alignés, sans modifier les écarts de 20 px ; la clé `echelle` du fichier `ziskbit-panel.json` permet de demander un facteur, plafonné pour tenir à l’écran. Il affiche :

- **En-tête** : horloge + date en français, **météo animée** (pictogrammes dessinés sur mesure en PIL, 30 i/s par condition : soleil, nuages, pluie, neige, orage, brume), **jauges CPU / RAM / GPU** antialiasées avec températures, **pastilles vert/rouge des 5 services** (`/sante` du superviseur) ;
- **Cartes** (grille 2 colonnes) : Éclairage, Climatisation, Caméra IP (captures + configuration), Lanceur (générateur, NFC, tray, journal), Surveillance C411 (vitesse qBittorrent en direct), **Gestion réseau** (les 4 disques avec barre de remplissage, cliquables → Explorateur, **débit réseau ↓/↑** en direct), **MIDI** (banque · profil, badges M-Audio/Arturia cliquables, 4 faders et 4 knobs **temps réel** — `midi-nexus` interrogé à 4 Hz, affichage à 10 Hz, barres déplacées en place sans recréation) et Études de Psychologie (icône psi animée) ;
- **Pictos de cartes photoréalistes et animés** (`PictosVifs` dans `ui_commun.py`) : chaque carte porte une **tuile en dégradé avec bevel et gloss** ornée d'un **objet dessiné en PIL** — ampoule Edison dont le souffle lumineux respire (Éclairage), flamme qui vacille (Climatisation), reflex avec objectif (Caméra), foyer incandescent — **48 frames par picto (2,4 s à 20 i/s)**, générées une fois en tâche de fond puis lues par une boucle partagée. Les badges **TFP et Arturia** de la carte MIDI utilisent les **vraies photos du matériel** (`materiel/`, recadrées en carré, masque arrondi, voile violet si actif) avec repli sur les glyphes dessinés si la photo manque. Tout est calibré pour rester lisible à 40 px ;
- **Actions** : chaque bouton appelle le lanceur existant via `apps/launch.py` (`lance-silencieux.exe` + `launch.py`) — aucun doublon de logique.

Lancement : `pythonw apps\ziskbit-panel.py` (ou raccourci dans `shell:startup`). **Depuis l'icône du lanceur** : menu → **Panneau du bureau** — si le widget tourne déjà, il vient au premier plan pendant 4 secondes (événement `Local\ZiskbitPanelAfficher`) puis retourne au fond du bureau ; s'il est absent, il est lancé. Journal : `%TEMP%\ziskbit-panel.log`. Pistes pour réduire encore la mémoire de ce panneau dans [Pistes et idées d'améliorations à venir](#pistes-et-idées-daméliorations-à-venir), bloc « Encore moins glouton ».

### Un design system partagé : `apps/ui_commun.py`

Tous les volets — et le panneau du bureau — tirent leur look d'un **kit graphique unique** : palette (Paper/Card/Ink/Blue/Teal/Rouge…), cartes blanches **arrondies à ombre douce** (`RoundedPanel`), **boutons pilules** à survol (`PillButton`), **pastilles d'état** vert/rouge (`Pastille`), **badges-glyphes** cliquables (`Tuile`), plus les tracés arrondis et mélanges de couleurs partagés avec la surcouche MIDI. Fini les copies locales : chaque volet importe le kit, donc **une retouche de style se propage d'un coup à toute l'interface** — panneau, volets MIDI, Éclairage, Gestion réseau, NFC, C411, Téléphone, Configuration, Vidéos Discord, Écran du boîtier.

Trois **services locaux** alimentent les jauges du panneau (processus Python cachés, écoutant uniquement sur `127.0.0.1`) :

- **`c411-service.py`** (port 8412) : moteur de surveillance C411 ; état servi au panneau de bureau via `/panneau`. **Recherche intégrée** (`/recherche`, `/recherche/details` + `/action/ajout`) : le volet et le tableau de bord cherchent un titre sur C411 en direct, **limité à une catégorie de l'arbre au choix** (paramètre `cat`, numéros validés côté service), affichent la **fiche** (affiche TMDB + synopsis + saison, acteurs, genres ; **affiche de secours pour tout torrent** : pochette via iTunes/Deezer pour la musique, Open Library pour les livres, torrents congénères puis TVMaze pour les films et séries) et téléchargent immédiatement via `manual_add` (mêmes protections que le moteur : doublon, espace disque, ratio, budget) ou transforment le titre en surveillance. À chaque **nouveau téléchargement démarré sur qBittorrent**, une **bulle de notification Windows** s'affiche en bas à droite (nom du torrent, taille ; une seule bulle récapitulative si plusieurs d'un coup). Les pastilles de début et de fin affichent également le nom et la taille du torrent. Les torrents sont rangés dans la **catégorie qBittorrent choisie dans le volet** (menu déroulant alimenté par les catégories réelles, choix par surveillance) ou, à défaut, selon le **rangement automatique** (table `CATEGORIES_QBIT` : FILMS, SERIES, ANIMÉS, ANIMATION, EBOOKS, MUSIQUE, TV, SPECTACLE…) ; une **catégorie absente est créée automatiquement**, avec son dossier de destination `\\serveur\p\<NOM>` (`DOSSIER_CATEGORIES`), et les vieilles catégories `c411-*` sont re-rangées. **Sécurité anti-téléchargements intempestifs** : si aucune surveillance n'est enregistrée, le moteur pose une exclusion totale (`.*`) au démarrage — rien ne se télécharge tant que tu n'as pas ajouté au moins une surveillance (ou un filtre d'exclusion). Connexion WebUI compatible qBittorrent 5.3+ (`/auth/login`) et antérieures (`/login`).
- **`midi-nexus.py`** (port 8416) : écoute résidente des contrôleurs MIDI ; voit [Le volet MIDI](#le-volet-midi--contrôleurs-en-lanceurs-physiques) pour les actions, banques, profils et la surcouche visuelle.
- **`stockage-service.py`** (port 8415) : espace libre des disques (partages réseau `\\SERVEUR\j`, `\\SERVEUR\p`, disques locaux `C:` ou lecteur WebDAV du téléphone `T:` — quota réel lu sur le serveur) ; jusqu'à **4 disques** affichés sur le panneau de bureau, dans l'ordre choisi dans l'application **Gestion réseau** ; changements appliqués à chaud. **Seuil d'alerte 95 %** (configurable : `seuil_alerte` dans `stockage.json`) — jauge rouge sur le panneau de bureau, alerte dans l'application et ballon sur l'icône du Lanceur. Démarrage automatique avec `lance-silencieux.exe` + `stockage-service.py` (raccourci à créer dans `shell:startup`) : le service — et donc l'écran du boîtier — se lance à l'ouverture de la session. Il sert aussi la **météo locale** (`/meteo`) : température et **picto animé** (soleil rayonnant, nuages qui dérivent, pluie, neige, orage, brume) affichés à côté de la date du panneau, commune choisie par code postal dans le volet **Configuration**. Il pilote aussi l'**écran du boîtier** (module `lcd-soeyi.py` : températures CPU/GPU et fréquence CPU écrites une fois par seconde en USB HID, en remplacement de l'application MARS GAMING — tutoriel 15), réglable dans l'outil **Écran du boîtier** (`ecran-boitier_gui.py` : contenu de chaque zone, test « 88 », marche/arrêt, état en direct).

### Un seul processus pour les services

`ziskbit-services.py` : stockage (8415), NFC (48721), MIDI (8416), la surveillance caméra **et la surveillance du téléphone** (détection réseau, auto-montage de `T:`, import auto des photos — l'ancien watcher PowerShell permanent de 80–120 Mo disparaît) tournent dans **un même processus supervisé** au lieu de cinq interpréteurs Python séparés. Chaque service garde son port, son serveur HTTP et son journal ; le superviseur **relance automatiquement un service qui crashe** (5 essais consécutifs), jamais un service arrêté proprement, et expose son état sur `GET /sante` (port de contrôle 8420) — c'est ce que lisent les pastilles vert/rouge de l'en-tête du panneau. Le Lanceur démarre le serveur NFC à travers lui ; à la main : `pythonw ziskbit-services.py` (tous) ou `pythonw ziskbit-services.py nfc midi` (un sous-ensemble). Le service C411 reste volontairement autonome : il exige le Python embarqué de son installation.

### L'empreinte mémoire, poste par poste

Réduire la consommation de RAM est un objectif de conception, pas un réglage : chaque poste a été repensé pour ne payer que ce qu'il utilise.

| Poste | Avant | Aujourd'hui | Gain |
|---|---|---|---|
| Lanceur (résident, tray) | 80–170 Mo (PowerShell + WinForms) | **~42–45 Mo** — `ziskbit-launcher.py`, bibliothèque standard, aucune dépendance chargée pour rien | ÷2 à ÷4 |
| Services résidents | 4-5 interpréteurs et scripts séparés ≈ 350–400 Mo | **1 processus supervisé** (`ziskbit-services.py`) pour stockage + NFC + MIDI + téléphone : **~92 Mo** sans la caméra | ÷4 |
| Surveillance du téléphone | 80–120 Mo (watcher PowerShell permanent) | **5e thread** du processus fusionné (~25 Mo au total) | inclus ci-dessus |
| Vidéosurveillance | ~150–170 Mo (OpenCV + YOLO chargés en permanence, même « arrêtée ») | **0 Mo au repos** — OpenCV n'est chargé que quand la surveillance tourne, et **déchargé à l'arrêt** (vérifié : 195 → 92 → 195 Mo sur deux cycles) | payé seulement quand utilisé |
| Volets et interfaces | un interpréteur par fenêtre | ouverts à la demande, fermés = mémoire rendue | — |
| Panneau du bureau (widget permanent) | Ancien panneau externe (moteur + Lua) : **~100 Mo** en permanence | **~51 Mo** — `apps/ziskbit-panel.py` (tkinter, décrit ci-dessous) | ÷2 |
| VBScript (wscript) | quelques dizaines de Mo éparpillés | **0** — dernier retire en décembre 2026 | supprimé |

**Bilan global, mesuré** : le noyau permanent (lanceur + services sans caméra + c411 + téléphone) tient en **~170 Mo** contre **~520-620 Mo** avant la refonte — **environ 3,5 fois moins**. Avec la caméra de surveillance active, l'ensemble monte à ~370 Mo : c'est le poste le plus lourd, mais il est désormais **choisi et réversible** (un bouton « Arrêter » restitue les ~170 Mo d'OpenCV à l'instant où on n'en a plus besoin). Les pistes pour aller encore plus loin sont regroupées dans [Pistes et idées d'améliorations à venir](#pistes-et-idées-daméliorations-à-venir), bloc « Encore moins glouton ».

L'**ambilight** fait suivre les couleurs de l'écran aux lampes : chaque lampe est placée à `gauche`, `droite` ou `tout l'écran`, l'écran analysé se choisit dans le panneau (multi-écrans). Le lissage, la luminosité des couleurs (`luminosite`) et le **plafond de luminosité blanche** (`blanc_max`, défaut 5 % — une lumière blanche étant bien plus éclatante qu'une couleur à intensité égale) se règlent **depuis le volet** (bouton **« ⚙ Réglages »** de la section Ambilight, appliqués à chaud) ou dans `apps/ambilight.json` / en ligne de commande (`python apps\ambilight.py --fps 60 --lissage 0.5 --blanc-max 5`). Tout est rendu **en mode couleur unique** : les scenes desaturees deviennent un **gris neutre plaque a `blanc_max`** — **aucun changement de mode a l'ampoule**, source de flashs — et **chaque lampe recoit au maximum ~8 commandes/s** (`INTERVALLE_ENVOI`) : au-dela, les ampoules Tuya rapides clignotent. L'option **« Activer lumière blanches »** (Paramètres ou volet → Réglages) réactive le vrai mode blanc pour les scenes desaturees, **avec un risque de flashs** au changement de mode. Le RVB du PC (carte mère, ventilateur) passe par **OpenRGB** : la lampe virtuelle « PC RVB » apparaît dans le panneau comme une lampe Tuya. Chaque sortie RVB du PC peut aussi devenir sa propre lumière (bouton **« ＋ Lumière » → RVB du PC**) avec le choix de l'appareil OpenRGB, de la zone et, si OpenRGB affiche « 0 LED » sur un header ARGB (ventilateur du CPU…), le nombre de LED à forcer.

---

## Vidéosurveillance : la caméra du portail

La caméra IP du portail n'est pas qu'un flux à regarder : **`camera-surveillance.py`** la surveille en continu et **enregistre des clips MP4 quand quelque chose d'important se passe**. Un petit modèle de détection d'objets (**YOLOv8n**, format ONNX, exécuté sur le CPU via `cv2.dnn` — aucun GPU requis) classe ce qu'il voit :

- **une personne** devant le portail → clip immédiat (dossier principal) ;
- **un animal** (chien, chat, oiseau…) → clip immédiat, rangé dans un dossier séparé `animaux` ;
- **un véhicule** uniquement s'il **s'arrête** (présent en continu au moins 6 s) — celui qui passe ne déclenche rien.

Pour rester léger (quelques % de CPU en veille) :

- une **différence d'images** sert de pré-filtre : le modèle ne tourne que quand la scène bouge — sauf pendant un enregistrement, pour ne pas perdre une personne restée immobile ;
- la **sensibilité** (1 à 20) et la **taille minimale des boîtes détectées** éliminent les déclenchements au loin (rue, artefacts).

Chaque clip démarre avec **quelques secondes d'avance** (mémoire d'attente) et se termine quelques secondes après la dernière détection. Les clips anciens sont **purgés automatiquement** (âge et taille totale maximum : 7 jours / 2 Go par défaut). Emplacement par défaut : `%LOCALAPPDATA%\Ziskbit\camera`.

**Réglages** : tout est dans le volet **Configuration**, panneau « Surveillance caméra IP » — activation, URL du flux RTSP, dossier des clips, sensibilité, seuil d'arrêt des véhicules, durée d'enregistrement après détection, conservation (jours et taille). La case **Activer la surveillance** pilote tout : le superviseur démarre la caméra au boot quand elle est active, et démarre/arrête/redémarre le service **en direct** (le module OpenCV — le plus lourd, ~100 Mo — est déchargé de la mémoire à l'arrêt et rechargé frais à la reprise). Si le flux est protégé par un mot de passe, les identifiants s'enregistrent une fois pour toutes avec `apps\enregistrer-identifiants-camera.ps1` : **chiffrés pour le compte Windows** (DPAPI), jamais en clair dans les fichiers.

**Regarder** : la disquette `CAM IP`, la carte **Caméra** du panneau ou le menu de l'icône ouvrent le flux RTSP dans VLC ; les clips se consultent dans le dossier `camera` (une galerie intégrée au volet est prévue, cf. Pistes).

Journal : `%TEMP%\ziskbit-camera-surveillance.log`.

---

## Les volets en images

Chaque application de bureau ouvre un **volet** : une fenêtre tkinter dans le style Ziskbit. Voici les principaux, avec les zones numérotées (①②③…) repérées sur chaque capture.

### Éclairage — `lampe_gui.py`

![Volet Éclairage](docs/captures-volets/eclairage.png)

1. **＋ Lumière** : ajouter une lampe Tuya (local ou cloud via gateway Zigbee) ou une sortie RVB du PC (OpenRGB). **⌨ Interrupteurs** : activer les boutons sans fil (clic simple = ampoule de la pièce, double-clic = tout éteindre).
2. **Allumer / Éteindre** toutes les lampes d'un coup.
3. **Ambilight** : les lampes suivent les couleurs de l'écran (écran gauche / droite au choix).
4. **Filtre par pièce** (« Gérer les pièces »).
5. Par lampe : ambiances, luminosité, température et menu **Plus ▾**.

### Gestion réseau — `stockage_gui.py`

![Volet Gestion réseau](docs/captures-volets/gestion-reseau.png)

1. Ajouter un disque, démarrer le service, raccourcis **Téléphone** et **Photos**.
2. Nom affiché + chemin (partage réseau ou disque local).
3. Réordonner (haut/bas) · Modifier · Supprimer.
4. Monter une lettre · lien direct · Explorateur.

### Surveillance C411 — `c411_gui.py`

![Volet Surveillance C411](docs/captures-volets/c411.png)

1. État du moteur, ratio C411 et dernier passage.
2. **Ajoute tes titres** : le moteur télécharge et range tout seul.
3. Journal du moteur en direct et téléchargements qBittorrent avec vignettes.
4. Tableau de bord web et démarrage du service.
4. Téléchargements qBittorrent en direct : catégorie, vitesse, ratio.

**Samples** : le filtre **Musiques → Samples** utilise la catégorie C411 `3050` et ne garde que les packs dont le titre contient `sample`. Ils sont rangés dans la catégorie qBittorrent **`SAMPLES`**, avec le dossier **`\\HICHEM\P\SAMPLES`**.

### Paramètres — `configuration_gui.py` (ex-Configuration)

![Volet Configuration](docs/captures-volets/configuration.png)

Fenêtre unifiée à 7 catégories (barre latérale) : **Général** (météo du panneau, bulles de notification), **Appareils** (écran du boîtier),
**Caméra & surveillance** (surveillance, identifiants RTSP chiffrés
DPAPI, dossier des clips), **Réseau** (Wake-on-LAN), **Média** (vidéos
Discord), **Sécurité** et **Système & aide** (journal, tutoriels,
redémarrage du lanceur). Les outils rapides du panneau y ont
tous migré, et des **cartes dédiées** couvrent désormais le compresseur
vidéos Discord, l'import photos (Syncthing) et l'ambilight. La page
**Système & aide** affiche un **À propos** avec un lien cliquable vers
le dépôt GitHub.

### Sécurité — `securite.py`

Moteur d'audit et d'actions affiché dans Paramètres → Sécurité :

1. **Audit en direct** : secrets des configs (DPAPI ou en clair), ports
   en écoute (LAN voulu vs accidentel, filtrage des services internes
   de Windows), caméra, Syncthing, pare-feu, Defender, BitLocker, UAC.
2. **Actions correctives** : chiffrement DPAPI d'un clic pour les
   secrets restés en clair (les services lisent le préfixe `dpapi:`),
   commandes Windows guidées avec confirmation et élévation UAC quand
   il le faut, liens vers les réglages (`ms-settings:`).
3. Les identifiants de la caméra s'enregistrent depuis la fenêtre au
   même format `Export-Clixml` que le script PowerShell d'origine.
4. **Liste blanche des ports LAN** : carte « Ports autorisés sur le
   réseau » (Paramètres → Sécurité) où l'on déclare les ports voulus
   (numéro + nom, un par ligne, stockés dans `securite.json`) — l'audit
   les compte alors comme services voulus au lieu de lever une
   « attention ».
5. **Discrétion** : les audits et la création de raccourcis lancent
   PowerShell avec `CREATE_NO_WINDOW` — plus aucune console ne
   clignote à l'écran.

### Assistant téléphone — `telephone_gui.py`

![Volet Assistant téléphone](docs/captures-volets/telephone.png)

1. **QR WebDAV** : stockage du téléphone en disque réseau (T:).
2. **QR Syncthing** : envoie les photos au PC.
3. Connexion PC : IP, port, partage, lecteur (`telephone.json`).

### Tags NFC et QR codes — `nfc-serveur.py`

![Volet Tags NFC](docs/captures-volets/nfc.png)

1. **Créer une action…** (jeu, programme, URL).
2. **Page d'écriture** sur le téléphone.
3. URL du tag : le token secret protège l'accès.
4. Renommer, copier, tester ou supprimer.

### Générateur de lancements — `nfc-generateur.py`

![Volet Générateur de lancements](docs/captures-volets/generateur.png)

1. Nom unique : minuscules et tirets.
2. 4 types de lancement ; « Choisir un jeu » liste tes jeux installés.
3. Produit la disquette, le NFC et le QR.

### Écran du boîtier — `ecran-boitier_gui.py`

![Volet Écran du boîtier](docs/captures-volets/ecran-boitier.png)

Ziskbit **remplace l'application MARS GAMING** (LCD-CS.exe) pour piloter l'écran segmenté du boîtier (module Soeyi/U600, USB HID) : un thread écrit **une fois par seconde** les températures CPU et GPU, la fréquence du processeur et les puissances — mesures issues de **Core Temp** (température max des cœurs, fréquence et puissance CPU, mémoire partagée) et de **nvidia-smi** (GPU), avec usage CPU, RAM et réseau via le WMI Windows natif — **LibreHardwareMonitor abandonné**, **sans aucune dépendance** (accès USB direct). Zones de l'écran (étiquettes en verre fixes) : température CPU (2 chiffres du haut), fréquence CPU (4 chiffres bas-gauche), température GPU (2 chiffres bas-droite).

Le volet permet de choisir ce qu'affiche chaque zone, d'activer ou couper l'écran, de lancer le **test « 88 »** (toutes les zones allumées) et de suivre l'état en direct ; les réglages (`%LOCALAPPDATA%\Ziskbit\lcd-soeyi.json`) sont appliqués par le service **en une seconde**, sans redémarrage. Pour que l'écran reste à Ziskbit, la tâche planifiée du constructeur (`SoeyiAutomaticStartTask`, qui relance LCD-CS.exe) doit rester désactivée : deux contrôleurs écriraient leurs trames en concurrence. Protocole rétro-ingénieré d'après le projet libre « u600-case-display » (MIT).

### Climat (Daikin Onecta) — `scripts/dashboard/`

![Volet Climat](docs/captures-volets/climat.png)

1. Connecte ton compte Onecta (jetons DPAPI).
2. Onglets : appareils détectés / programmation hebdomadaire.
3. Par split : allumer/éteindre, mode, consigne, horaires.

---

## Configuration et journaux

Toutes les applications suivent la même convention : un fichier de configuration **à côté du script**, un journal dans **`%TEMP%`**, aucun réglage dans le code.

| Application | Configuration | Journal |
|---|---|---|
| Lanceur | `launch.cfg` (par disquette) | `%TEMP%\ziskbit-launcher.log` |
| Mode cours | `cours.json` (créé au 1er lancement) | `%TEMP%\cours.log` |
| Photos | `photos.json` | `%TEMP%\photos.log` |
| Vidéos Discord | `%LOCALAPPDATA%\Ziskbit\videosdiscord.json` (taille visée, dossier de départ) | barre d'état de la fenêtre |
| Lampe | `~\tuya\devices.json` + `lampe_lampes.json` + `lampe_proto.json` (+ `tinytuya.json` pour le cloud) | `%TEMP%\lampe.log` |
| Écrans | `ecrans\*.xml` | `%TEMP%\ecrans.log` |
| Musique | arguments du `launch.cfg` | `%TEMP%\musique.log` |
| Serveur NFC | `nfc.json` | `%TEMP%\nfc.log` |
| Générateur de lancements | écrit dans `nfc.json` + `disquettes/` | `%TEMP%\nfc-generateur.log` |
| Bibliothèques de jeux (générateur NFC) | `nfc-biblio-cache.json` + clés Steam dans `nfc.json` | `%TEMP%\nfc.log` |
| Ambilight | `Ziskbit/apps/ambilight.json` | journal de la lampe |
| Surveillance C411 | `%LOCALAPPDATA%\Ziskbit\c411-service.json` | `%TEMP%\ziskbit-c411-service.log` |
| Gestion réseau | `%LOCALAPPDATA%\Ziskbit\stockage.json` | `%TEMP%\ziskbit-stockage-service.log` |
| Surveillance caméra IP | `%LOCALAPPDATA%\Ziskbit\camera-surveillance.json` | `%TEMP%\ziskbit-camera-surveillance.log` (clips : `%LOCALAPPDATA%\Ziskbit\camera`) |
| Téléphone (disque réseau) | `Ziskbit\apps\telephone.json` | `%TEMP%\ziskbit-telephone.log` |
| Panneau de bureau | position dans `%LOCALAPPDATA%\Ziskbit\ziskbit-panel.json` | `%TEMP%\ziskbit-panel.log` |
| Home Assistant | `%LOCALAPPDATA%\Ziskbit\home-assistant.json` (URL, jeton local, mode MIDI) | statut dans le volet Home Assistant |

Les chemins utilisent les **variables d'environnement** (`%USERPROFILE%`, `%LOCALAPPDATA%`) : le projet fonctionne quel que soit le nom du compte Windows. Le menu **« Ouvrir le journal »** de l'icône affiche le journal du lanceur ; les autres sont dans `%TEMP%`.

---

## Sécurité et vie privée

- **Aucun secret dans ce dépôt** (vérifié par scan). Ce qui est stocké ailleurs, chiffré :
  - identifiants caméra RTSP → `%APPDATA%\ZiskbitLauncher\camera-credentials.xml` (**DPAPI**, via `enregistrer-identifiants-camera.ps1`) ;
  - jetons OAuth Daikin → `%LOCALAPPDATA%\Ziskbit\Daikin\tokens.dpapi` (**DPAPI**) ;
  - identifiants Daikin Onecta → `Documents\Secret DAIKIN.txt` (hors dépôt, à ne jamais committer) ;
  - clés des lampes Tuya → `~\tuya\devices.json` (hors dépôt).
- **Syncthing 100 % local** : la procédure recommandée désactive la découverte globale et les relais ; les dossiers du PC sont en *Receive Only* pour empêcher toute suppression par le téléphone.
- Par conception, une disquette **exécute ce que son `launch.cfg` décrit** dès l'insertion — n'insérez que des clés que vous maîtrisez.
- Aucune donnée ne sort du réseau local, hormis les API choisies explicitement (Wikipedia, Daikin Onecta).

---

## Dépannage

| Symptôme | Cause probable / solution |
|---|---|
| « pas de launch.cfg a la racine » dans le journal | Le fichier s'appelle `launch.cfg.txt` (extensions masquées) ou n'est pas à la racine |
| La disquette est visible dans Ce PC mais pas dans le lanceur | Clé USB 3.0 / SSD externe déclarée « Disque local » ? C'est géré — vérifiez que `launch.cfg` est bien à la racine de la clé |
| Des fenêtres noires (console) clignotent toutes les quelques secondes | Anciennes versions interrogeaient les températures avec des fenêtres visibles : corrigé — recopiez la dernière version du dépôt dans `C:\Ziskbit` |
| `appid manquant ou invalide` (Steam) | Le `appid=` doit contenir uniquement des chiffres ; les commentaires doivent être sur leur propre ligne |
| Le chemin avec accents n'est pas trouvé (ex. `Pokémon`) | Enregistrez le `.cfg` en **UTF-8 avec BOM** (Notepad : encodage « UTF-8 avec BOM ») |
| La lampe ne répond pas | `python lampe.py detect` pour (re)trouver le protocole ; vérifiez le nom et l'IP dans `~\tuya\lampe_lampes.json` (modifiable aussi dans le volet) |
| Une lumière RVB du PC reste noire | Serveur SDK OpenRGB démarré (port 6742) ? Si la zone affiche « 0 LED », ajoute la lumière avec son **nombre de LED** (volet → ＋ Lumière → RVB du PC) ; voir aussi [`TUTORIELS.md`](Ziskbit/docs/TUTORIELS.md) section 4 |
| « Pillow n'est pas installe » | `python -m pip install pillow pillow-heif` |
| « Aucune nouvelle photo » | Le dossier `PhoneSync` est vide : Syncthing n'a pas encore synchronisé (voir `Ziskbit/docs/photos-SETUP.txt`) |
| Deux minuteurs Pomodoro refusés | Voului : un seul à la fois (verrou par port local) ; fermez la fenêtre existante |
| L'icône a disparu de la zone de notification | Relancez `lanceur\lance-silencieux.exe` (qui démarre `lanceur\ziskbit-launcher.py`), ou **Redémarrer** depuis le menu d'une autre instance |
| `powershell.exe — 0xc0000142` / « Unknown Hard Error » au démarrage | Historique : une boucle d'erreurs MIDI (port `port_sortie` absent) déclenchait une bulle PowerShell **par message reçu** jusqu'à épuiser Windows. Corrigé : garde-fou dans `notifications.py` (1 bulle/service/10 s, 6/min max) et backoff de 30 s dans `midi-nexus.py`. Si cela revient, vérifiez que le port loopMIDI du deck (`port_sortie` de `midi-deck.json`) existe bien |
| HTTP 429 dans le panneau Climat | Quota Daikin atteint (200 appels/jour) : attendez, évitez de spammer « Actualiser » |
| Le tap NFC / QR ne fait rien | Serveur NFC non lancé (menu → « Serveur NFC »), PC éteint, ou IP du PC changée — réécrivez le tag / réimprimez le QR |
| « Token invalide ou manquant » en tapant l'adresse à la main | Vous avez copié un exemple de la doc — dans le volet **« Tags NFC et QR codes »**, le bouton **Copier l'URL** construit la bonne URL tout seul |
| « nfc.json introuvable » dans le générateur | Réglé : le générateur crée `nfc.json` lui-même (token neuf) si le serveur n'a jamais tourné |
| « Token invalide » sur le téléphone | L'URL du tag ne correspond plus au token de `nfc.json` (fichier recréé) : régénérez les tags depuis le volet **Tags NFC et QR codes** |
| Les jauges de disques du panneau affichent « Non connecté » | Partage inaccessible (serveur éteint, session non ouverte) ou service arrêté : cliquez la carte **Gestion réseau** → « Démarrer le service », ou relancez `apps\lance-silencieux.exe + stockage-service.py` |
| L'écran du boîtier clignote ou affiche d'anciennes valeurs | L'application MARS GAMING (`LCD-CS.exe`) tourne en même temps : quittez-la (icône dans la zone de notification) et désactivez son autostart (tutoriel 15) |
| L'écran du boîtier reste éteint au démarrage | Le raccourci « Ziskbit - Gestion reseau » manque dans `shell:startup` (Win+R) : recréez-le vers `apps\lance-silencieux.exe + stockage-service.py` |
| La carte Surveillance C411 affiche « service non lancé » | Démarrez le service depuis la fenêtre C411 (bouton dédié) ou via `apps\c411-control.ps1 -Action start` |
| L'ambilight ne suit pas le bon écran | Choisissez l'écran dans le panneau lumière (section AMBILIGHT) ; testez avec `python apps\ambilight.py --test` |
| Le lecteur du téléphone (`T:`) n'apparaît pas | L'application serveur WebDAV du téléphone est-elle active, sur le même Wi-Fi ? Notez son IP dans `telephone.json` (champ `ip`) — voir [`TELEPHONE-SETUP.txt`](Ziskbit/docs/TELEPHONE-SETUP.txt) |
| « Erreur système 67 » en connectant le téléphone | Si l'application du téléphone est un serveur **SMB**, c'est normal : Windows ne peut pas s'y connecter hors port 445. Installe une application **WebDAV Server** (QR code de l'assistant) et note son port |
| Le panneau annonce « module non présent » (Configuration, Préparer les appareils…) | Le panneau est à jour mais `C:\Ziskbit\apps` est ancien : recopie la dernière version du dépôt dans `C:\Ziskbit` |

Les journaux (`%TEMP%\*.log`) contiennent le détail de chaque action et erreur.

---

## Structure du dépôt

- `Ziskbit/apps/inventaire_eclairage.py` : inventaire et sauvegarde locale en lecture seule des configurations avant migration Home Assistant (aucun secret ni export personnel à commiter).
- `Ziskbit/apps/export_eclairage.py` : export neutre versionné des appareils, pièces, interrupteurs et mappings MIDI, avec identifiants masqués et rapport de couverture (lecture seule).
- `Ziskbit/apps/home_assistant_client.py` : client REST Home Assistant isolé (jeton local, états, services, lampes, scènes, scripts, capacités et reconnexion), sans dépendance aux moteurs Ziskbit.
- `Ziskbit/apps/home_assistant_lampes.py` : cartes de contrôle HA, détection des capacités, palette couleur et liens locaux `home-assistant-lampes.json` avec sauvegardes ; aucun original Tuya ni mapping MIDI n’est modifié.
- `Ziskbit/apps/midi_ha_bridge.py` : pont MIDI rétrocompatible avec modes `legacy`, `home_assistant` et `mirror` fail-safe, nouvelles actions scène/script/service HA et repli legacy sans double commande.

```
Ziskbit/                                        # Le programme, à copier dans C:\Ziskbit
├── lanceur/                                   # Le lanceur résident
│   ├── ziskbit-launcher.py                    #   lanceur (Python pur, ~42 Mo) : icône systray, scan USB, modes
│   ├── lance-silencieux.cs / lance-silencieux.exe   #   démarrage sans fenêtre (compilé localement)
│   └── mettre-a-jour-cles-usb.ps1             #   migration des launch.cfg des clés USB
├── apps/                                      # Tous les modules (config JSON à côté de chaque script)
│   ├── cours.py / cours.json                  # Mode cours + Pomodoro
│   ├── photos.py / photos.json                    # Import photos sans fil (Syncthing)
│   ├── videosdiscord_gui.py                    # Compresseur vidéo pour Discord (25 Mo max)
│   ├── lampe.py / lampe_gui.py                # Éclairage Tuya (local + cloud) : CLI + interface
│   ├── tuya_buttons.py                        # Interrupteurs sans fil Zigbee (polling cloud)
│   ├── ambilight.py / ambilight.json          # Ambilight (mss) : lampes suivent l'écran
│   ├── c411-service.py / c411_gui.py          # Surveillance C411 : service local + fenêtre
│   ├── c411-control.ps1 / c411-configurer.ps1
│   ├── stockage-service.py / stockage_gui.py  # Gestion réseau (port 8415) + écran du boîtier
│   ├── lcd-soeyi.py                           # Écran du boîtier (USB HID, remplace MARS GAMING)
│   ├── ecran-boitier_gui.py                   # Outil Écran du boîtier (zones, test, état)
│   ├── configuration_gui.py                   # Volet Configuration (météo, réveil serveur, notifications, surveillance caméra)
│   ├── Ziskbit.exe                            #   volet Configuration compilé (PyInstaller, non commité) : visible dans le Gestionnaire des tâches
│   ├── camera-surveillance.py                 # Surveillance caméra IP : clips sur détection (personne/animal/véhicule arrêté)
│   ├── telephone-surveillance.py              # Surveillance du téléphone : 5e service du processus fusionné
│   ├── modeles/yolov8n.onnx                   # Modèle de détection (YOLO, CPU)
│   ├── lance-silencieux.exe + stockage-service.py                  # Démarrage auto du service gestion réseau
│   ├── telephone-disque.ps1 / telephone_gui.py  # Téléphone en disque réseau (T:)
│   ├── nfc-serveur.py / nfc-generateur.py     # Tags NFC & QR codes
│   ├── nfc_contexte.py                       # Titres et pictogrammes contextuels NFC
│   ├── ziskbit-services.py                    # Superviseur : stockage+NFC+MIDI+caméra dans un processus
│   ├── notifications.py                       # Ballons Windows partagés (anti-saturation)
│   ├── surcouche.py                           # Pastille flottante des actions MIDI
│   ├── ecrans.ps1 / ecrans/*.xml                 # Bascule tous les écrans ↔ WQHD
│   ├── musique.ps1                               # Jukebox WMP
│   ├── GameRoulette.ps1 / PsychoData.ps1
│   ├── ipcamera_funcs.ps1 / enregistrer-identifiants-camera.ps1
│   ├── midi-nexus.py / midi_gui.py            # Volet MIDI : réplique photo-réaliste des contrôleurs
│   ├── audio_player.py                        # Lecture WAV/MP3 sans fenêtre via Windows Media Player
│   ├── layouts/*.json / materiel/*.png        # Layouts calibrés + photos officielles des contrôleurs
│   ├── launch.py                              # Dispatcher des actions du panneau de bureau
│   ├── version.txt                            # Version affichée (Version=... / DateMAJ=...)
│   ├── meteo/                                 # Icônes météo du panneau
│   ├── qr-apps/                               # QR codes des applications Android
│   ├── ziskbit-panel.py                       # Panneau de bureau tkinter (widget fond de bureau)
│   └── ziskbit-lightbulb.ico / ziskbit-camera.ico
├── docs/                                      # Guides embarqués avec l'application
│   ├── TUTORIELS.md                           # Tutoriels (Android, OpenRGB…)
│   ├── GUIDE-VOLET-MIDI.md                    # Guide illustré du volet MIDI
│   ├── materiel/                              # Fiches + manuels PDF du matériel MIDI
│   └── NFC-SETUP.txt / photos-SETUP.txt / TELEPHONE-SETUP.txt
├── lib/                                       # Client OAuth Daikin + validation des plannings
├── scripts/
│   ├── program_manager.py                     # Point d'entrée compatible du dashboard
│   └── dashboard/                             # Panneau Climat Daikin Onecta (tkinter)
├── disquettes/<nom>/launch.cfg                # Un dossier = une disquette
└── requirements-*.txt                         # Dépendances Python par module
docs/                                          # Journal de développement (dépôt)
├── devlog.txt / Devlog_v2.md / Devlog_v3.md
└── INSTALLATION.md / README.txt
```

> **Caméra IP** : la fenêtre de contrôle est fournie par `Ziskbit/apps/ipcamera_funcs.ps1`
> (icône dédiée `ziskbit-camera.ico`, identifiant Windows `Ziskbit.CameraIP`, double-clic
> pour fermer). Les anciens fichiers `ipcamera.exe`, `ipcamera_funcs.ipcamera_funcs.ps1`,
> `ipcamera_funcs.ipcamera_test.ps1` et `lanceur/test_launch.ps1` sont supprimés.

---

## Développement

- **Conventions** : pas de dépendance obligatoire hors Python/PowerShell standards ; chaque module gère sa propre config (JSON) et son journal (`%TEMP%`) ; les chemins utilisateur passent par les variables d'environnement.
- **Historique** : `devlog.txt`, `Devlog_v2.md` et `Devlog_v3.md` retracent les évolutions (ambilight, OpenRGB, surveillance C411, panneau de bureau, Gestion réseau…) ; `scripts/dashboard/journal-validations.md` consigne les validations manuelles (caméra, éclairage, climat).
- Les fonctions pures de `cours.py` (`construire_phases`, `chercher_favori`) et de `photos.py` (`parse_date_text`, `date_from_filename`) sont testables telles quelles — les premiers tests unitaires sont les bienvenus.
- **Compatibilité et lectures tierces** : `migration_appdata.py` importe au premier lancement les données de l'ancien nom du projet (`%LOCALAPPDATA%\FloppyNexus` → `Ziskbit`, une seule fois, l'ancien dossier reste en place) ; `nfc-playnite-export.ps1` lit la base Playnite (LiteDB x86, via la DLL embarquée de Playnite, en lecture seule) pour alimenter « Choisir un jeu dans les bibliothèques… ».

### Reconstruire les exécutables

Seul `Ziskbit\apps\Ziskbit.exe` (volet Configuration, PyInstaller) se compile : sa source reste `configuration_gui.py`, et on le recompile **en local** quand elle change. Le lanceur, lui, n'a **plus besoin de compilation** : `ziskbit-launcher.py` est un script Python pur (le `.ps1` d'origine reste dans le dépôt en secours). Les `.exe` ne sont **pas committés** : ils sont reconstruits localement avec PyInstaller.

La version affichée dans le panneau de bureau est lue dans `Ziskbit\apps\version.txt` (`Version=...` / `DateMAJ=...`). Tous les points d'entrée (raccourci Startup, panneau de bureau) passent par `lance-silencieux.exe` + `ziskbit-launcher.py`, et les actions du panneau par `apps\launch.py`.

---

## Pistes et idées d'améliorations à venir

Idées prospectives, aucune n'est engagée — elles servent de feuille de route ouverte :

**Lanceur et disquettes**

- **Historique des lancements** : un volet (ou une carte du panneau) qui liste les dernières disquettes insérées, taps NFC et déclenchements MIDI, avec horodatage — le journal existe déjà dans `%TEMP%`, il reste à le rendre consultable.
- **Éditeur de `launch.cfg` dans le menu** : créer ou modifier une disquette depuis l'icône de la zone de notification, sans passer par le générateur complet.
- **Détection au démarrage** : si une clé est déjà insérée quand le Lanceur démarre, la traiter immédiatement au lieu d'attendre la prochaine insertion.

**Volets et ergonomie**

- **Recherche / filtre global** : un champ de recherche dans les volets à listes longues (Tags NFC, Gestion réseau, Éclairage).
- **Thème sombre** pour les volets tkinter, aligné sur celui du panneau de bureau.
- **Menu unifié** : regrouper volets, services et outils rapides dans un même panneau (aujourd'hui répartis entre le menu de l'icône et le panneau de bureau).

**Encore moins glouton (RAM)** — la refonte a divisé l'empreinte du noyau par ~3,5 (voir [L'empreinte mémoire](#lempreinte-mémoire-poste-par-poste)) ; les pistes suivantes visent le reste :

- **Caméra par plages horaires** : la surveillance du portail est le poste le plus lourd (~170 Mo avec OpenCV + YOLO). Un simple calendrier d'activation dans la config (ex. active la nuit, arrêtée le jour) rendrait cette mémoire la plupart du temps, sans rien perdre en sécurité la nuit.
- **C411 sur le Python du système** : le service C411 embarque son propre interpréteur Python dédié (~35 Mo + duplication de l'exécutable). Le porter sur le Python 3.12 du système supprimerait cette duplication — au prix de perdre son isolation volontaire.
- **Téléphone conditionnel** : la surveillance du téléphone (~25 Mo) tourne même quand aucun appareil n'est configuré ; la démarrer seulement si un appareil connu a déjà été appairé éviterait de la payer sur les installations sans téléphone.
- **Panneau tkinter, encore plus léger** (~51 Mo aujourd'hui) : les six endpoints interrogés toutes les 2 s (`/systeme`, `/sante`, `/meteo`, `/stockage`, 8412, 8416) pourraient être agrégés en **un seul appel fusionné** côté superviseur (une connexion au lieu de six) ; les **frames météo** (60 images PIL par condition) pourraient être **mises en cache sur disque** (`%LOCALAPPDATA%\Ziskbit\meteo-cache\`) pour ne payer la génération qu'une fois par condition, et les **disques/c411/midi** rafraîchis à 5 s plutôt qu'à 2 s — un débit réseau ou un fader MIDI n'a pas besoin d'une seconde de latence.
- **Mesure intégrée** : un bouton « Mesurer » dans le volet Configuration (ou une carte du panneau) qui affiche l'empreinte poste par poste en direct — pour repérer une dérive au lieu de la découvrir des semaines plus tard.

**Fiabilité des services**

- **Redémarrage automatique** de `c411-service.py` et `stockage-service.py` en cas de crash (surveillance par le Lanceur, avec bulle d'information).
- **États des services dans le volet Configuration** : une ligne par service local (ports 8412/8415/8416/48721) avec état, démarrage/arrêt et lien vers le journal.

**Notifications et caméra**

- **Bulles cliquables** : cliquer la bulle « torrent ajouté » ouvre le volet C411, « disquette détectée » ouvre le journal, etc.
- **Galerie des clips de surveillance** : miniatures et lecture des clips (personne/animal/véhicule) directement dans un volet, plutôt que dans l'Explorateur.

**Ouverture**

- **Tests unitaires élargis** : les fonctions pures de `cours.py` et `photos.py` sont déjà testables ; étendre aux parseurs `launch.cfg`, à la validation des plannings Daikin et aux parseurs qBittorrent.
- **Documentation anglaise** : traduire ce README pour élargir l'audience du projet.
- **Version portable** : un `.zip` sans installation (le lanceur embarqué suffit déjà en grande partie), pour les PC où l'on ne veut pas copier les fichiers à la main.


