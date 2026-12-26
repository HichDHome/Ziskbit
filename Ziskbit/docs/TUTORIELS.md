# Tutoriels Ziskbit

Guides pas à pas pour configurer chaque module comme tu le souhaites.
Les chemins supposent une installation par copie dans `C:\Ziskbit` — utilise ton Python 3.12 habituel (installé avec « Add to PATH »).

**Sommaire**

1. [Téléphone : WebDAV Server + Syncthing (le pas-à-pas complet)](#1-téléphone--webdav-server--syncthing)
2. [Lampes Tuya (éclairage)](#2-lampes-tuya)
3. [Ambilight](#3-ambilight)
4. [RVB du PC / OpenRGB](#4-rvb-du-pc--openrgb)
5. [Climat Daikin Onecta](#5-climat-daikin-onecta)
6. [Surveillance C411 (qBittorrent)](#6-surveillance-c411)
7. [Panneau de bureau](#7-panneau-de-bureau)
8. [Gestion réseau (disques, WOL, santé)](#8-gestion-réseau)
9. [Volet Configuration (météo, réveil serveur)](#9-volet-configuration)
10. [Caméra IP](#10-caméra-ip)
11. [Lanceur, générateur, NFC et QR codes](#11-lanceur-générateur-nfc-et-qr-codes)
12. [Contrôleurs MIDI](#12-contrôleurs-midi)
13. [Dépannage général](#13-dépannage-général)
14. [Températures CPU/GPU](#14-températures-cpugpu-dans-le-panneau-de-bureau)
15. [Écran du boîtier](#15-écran-du-boîtier-remplace-lapplication-mars-gaming)

---

## 1. Téléphone : WebDAV Server + Syncthing

C'est le point de friction du projet : deux applications à installer sur Android. Une fois configurées, tout est automatique (disque `T:`, import photos). Les QR codes pour les installer sont dans `Ziskbit\apps\qr-apps/`.

### 1.0 Le plus simple : l'Assistant téléphone (2 min)

Sur le PC : icône du Lanceur → menu **Téléphone → Assistant d'installation (QR codes)**, ou carte **Gestion réseau** → **📱 Téléphone**. La fenêtre affiche les **3 QR codes à scanner**, enregistre la connexion (IP, port) et connecte `T:` — elle fait tout ce qui suit, guidé.

### 1.1 IP fixe du téléphone (5 min, fortement conseillé)

Le script sait retrouver le téléphone tout seul, mais une IP fixe rend tout plus fiable :

1. Ouvre la box (Livebox/Freebox…), section **DHCP** ou **Baux statiques**.
2. Repère le téléphone dans la liste des appareils, réserve son IP (ex. `192.168.1.XXX`).
3. Note cette IP — tu la mettras dans `telephone.json` plus bas.

### 1.2 WebDAV Server : le stockage du téléphone en disque réseau (10 min)

> **Pourquoi WebDAV et pas SMB ?** Windows ne sait se connecter en SMB qu'au port 445, qu'Android ne peut pas ouvrir sans root. Le WebDAV est en revanche géré nativement par Windows sur n'importe quel port — c'est la voie qui fonctionne à coup sûr, avec lecture **et** écriture.

1. **Installer** : scanne le QR code `webdav-server.png` (dossier `qr-apps`) → Play Store → installe une application « WebDAV Server » (plusieurs conviennent, prends-en une bien notée).
2. **Autorisation fichiers** : au premier lancement, l'app demande **« Tous les fichiers »** (All files access) → accorde-la. Sans elle, seul un dossier limité sera partageable.
3. **Port** : démarre le serveur et note le port affiché (souvent **8080**). Recopie-le dans le champ « Port » de l'assistant côté PC.
4. **Serveur démarré** : l'écran doit afficher l'adresse `http://192.168.1.XXX:8080`. Le serveur reste actif même si tu fermes l'app ; il s'arrête uniquement via sa notification.
5. **Empêcher Android de le tuer** : Paramètres Android → Applications → WebDAV Server → **Batterie** → « Sans restriction » / désactive l'optimisation de batterie. Sinon le serveur meurt en veille et `T:` disparaît.
6. **Côté PC** — `C:\Ziskbit\apps\telephone.json` (créé au premier lancement, éditable au bloc-notes) :

   ```json
   {
     "ip": "192.168.1.XXX",
     "port": 8080,
     "lecteur": "T:",
     "surveillance": true,
     "import_auto": true
   }
   ```

   Si l'application demande un utilisateur/mot de passe, ajoute `"utilisateur": "..."` et `"mot_de_passe": "..."`.
7. **Connecter** : icône Lanceur (tray) → menu **Téléphone → Connecter**, ou carte **Gestion réseau** → **📱 Téléphone**. Le script essaie tout seul les formes WebDAV (et SMB sur le port 445 si un jour le serveur y est) et monte `T:` dans Ce PC. **Déconnecter** / **Statut** dans le même menu.

### 1.3 Syncthing : les photos vers le PC (15 min)

1. **Installer côté Android** : scanne `syncthing.png` (page officielle, F-Droid ou GitHub). À l'ouverture, accorde les autorisations de stockage et désactive l'optimisation de batterie (comme ci-dessus).
2. **Installer côté PC** : télécharge Syncthing Windows sur la même page, installe et lance-le (icône tray, interface web `http://127.0.0.1:8384`).
3. **Appairer les deux appareils** :
   - PC : interface web → **Actions → Afficher l'identifiant** → QR code.
   - Téléphone : Syncthing → **Appareils → +** → scanner le QR du PC. Confirme des deux côtés.
4. **Partager le dossier photo depuis le téléphone** :
   - Téléphone : **Dossiers → +** → choisis le dossier **DCIM/Camera** (ou Camera + Pictures/Screenshots si tu veux aussi les captures).
   - Nomme-le `PhoneSync`, coche **Envoyer uniquement** (le téléphone ne reçoit rien), partage-le avec le PC.
5. **Accepter sur le PC** : une notification dans l'interface web → **Ajouter** → chemin : `C:\Users\<toi>\Pictures\PhoneSync`. Les photos arrivent en Wi-Fi dès que le téléphone est chez toi.
6. **Import dans la Photothèque** :
   - **Manuel** : bouton **⇪ Photos** (carte Gestion réseau du panneau) — trie par année/mois et ouvre l'album HTML.
   - **Automatique** : dès que ≥ 3 nouvelles photos sont synchronisées, la surveillance du Lanceur lance l'import et te prévient par ballon. Désactivable avec `"import_auto": false` dans `telephone.json`.
7. **Dossiers de photos** (optionnel) — `C:\Ziskbit\apps\photos.json` :

   ```json
   {
     "sources": ["%USERPROFILE%\\Pictures\\PhoneSync",
                 {"path": "%USERPROFILE%\\Pictures\\PhoneSync-Captures", "subfolder": "Captures"}],
     "destination": "%USERPROFILE%\\Pictures\\Phototheque",
     "open_album": true
   }
   ```

   > **Sans configurer Syncthing** : les captures d'écran sont aussi lues **directement sur le téléphone** via le lecteur `T:` — `T:\Pictures\Screenshots` est déjà déclaré par défaut dans `photos.json`. Dans l'**assistant téléphone**, le panneau **« 3 · Dossiers à importer »** permet d'ajouter ou retirer des dossiers en un clic (WhatsApp, Telegram…), de parcourir `T:` et de lancer un import immédiat — aucune manipulation sur le téléphone, tant que `T:` est connecté.

### 1.4 Dépannage téléphone

| Symptôme | Cause probable / solution |
|---|---|
| « Téléphone introuvable » | Serveur WebDAV arrêté ? PC et téléphone sur le même Wi-Fi ? L'IP dans `telephone.json` est-elle bonne ? |
| `T:` disparaît après un moment | Android a tué l'app : désactive l'optimisation de batterie (étape 6) |
| `T:` visible mais lecture seule | Autorisation « Tous les fichiers » non accordée dans l'application du téléphone |
| « Lecteur T: non connecté — source ignorée » | Le téléphone est hors ligne : relie-le (assistant téléphone → « Connecter T: maintenant »). L'import passera dès qu'il est branché |
| Jauge téléphone absente ou « espace non communiqué » | Beaucoup d'applis WebDAV Android ne communiquent pas leur espace libre : la jauge affiche alors « Connecté — espace non communiqué » plutôt que des chiffres faux (c'est voulu) |
| L'import ne part jamais | Syncthing en pause côté téléphone, ou dossier non partagé ; vérifie `%USERPROFILE%\Pictures\PhoneSync`. Pour les dossiers `T:`, le téléphone doit simplement être connecté |
| « Erreur système 67 » | Si l'application du téléphone est un serveur **SMB**, c'est normal : Windows ne peut pas s'y connecter sur un port autre que 445 (impossible sans root). Installe une application **WebDAV Server** à la place (QR code de l'assistant) et note son port |

Détails supplémentaires : [`Ziskbit/TELEPHONE-SETUP.txt`](../Ziskbit/TELEPHONE-SETUP.txt).

---

## 2. Lampes Tuya

1. **Compte Tuya** : les lampes doivent être dans l'application Smart Life / Tuya et **allumées sur le même Wi-Fi** que le PC.
2. **Associer tinytuya** (une fois) :

   ```
   python -m pip install tinytuya
   python -m tinytuya wizard
   ```

   L'assistant crée `%USERPROFILE%\tuya\devices.json` (id + clé locale de chaque lampe).
3. **Déclarer les lampes** : dans le volet Éclairage, bouton **« ＋ Lumière » → Lampe Tuya (devices.json)** — choisis l'appareil, son nom affiché et sa pièce. La liste complète vit dans `%USERPROFILE%\tuya\lampe_lampes.json` (créé au premier lancement ; éditable à la main : nom + `ip` fixe à la box, comme le téléphone). Retirer une lumière : carte → **Plus ▾ → Supprimer cette lumière**.
4. **Tester** : `python lampe.py status` puis `python lampe.py on`.

   **Ampoules Tuya cloud (Wi-Fi et Zigbee via gateway)** : si tes ampoules sont rattachées à une gateway Tuya multi-mode, choisis **« ＋ Lumière » → Cloud Tuya (Wi-Fi / Zigbee)**. La liste se recharge depuis le cloud ; sélectionne une ou plusieurs ampoules puis leur pièce, et clique **Ajouter**. Les clés API cloud se lisent dans `%USERPROFILE%\tuya\tinytuya.json` (fichier hors dépôt, jamais commité). Pilotage par le cloud Tuya : latence de 1 à 3 s entre une commande et son état réel. Si la recherche réseau signale un port déjà utilisé, ferme les autres volets Éclairage avant de réessayer.

   **Interrupteurs sans fil (cloud)** : bouton **« ⌨ Interrupteurs »** dans le volet Éclairage. Active chaque bouton Zigbee (`wxkg`), choisis sa pièce (**Auto** déduit la pièce du nom) et assigne séparément le **clic simple**, le **double-clic** et l'**appui long** : toggle, allumage/extinction de la pièce, extinction générale, dégradé de couleur, montée ou descente douce de luminosité. La durée des transitions se règle avec le curseur **INTERRUPTEURS · TRANSITIONS** du volet (0,5 à 30 s). Les événements `long_press` sont pris en charge, avec dédoublonnage du polling cloud toutes les 5 s. Si une ampoule Zigbee n'expose que `switch_led` via le cloud, les transitions couleur/luminosité sont refusées avec une explication : il faut alors une commande locale de la passerelle.
5. **Barre LED LSC** (Battletron) : si `set_colour` ne fait rien, lance le diagnostic et envoie la sortie :

   ```
   python C:\Ziskbit\apps\ambilight.py --diagnostic
   ```

   Ça liste les DPs réellement supportés par l'appareil pour adapter les commandes.

## 3. Ambilight

1. Prérequis : `pip install mss` + lampes configurées (section 2).
2. Ouvre le panneau **Éclairage** → section **AMBILIGHT** :
   - bouton **▶ Ambilight / ■ Arrêter** ;
   - une liste par lampe : **Gauche / Droite / Tout l'écran** (mémoïsé dans `ambilight.json`) ;
   - un sélecteur d'**écran** si tu as plusieurs moniteurs.
3. Réglages fins en ligne de commande : `python ambilight.py --fps 30 --lissage 0.6 --luminosite 0.65 --ecran 1`.
4. Bon test : une vidéo YouTube colorée en plein écran. Si les couleurs semblent faibles, baisse `--lissage` (réactivité) et ajuste `--luminosite`.

## 4. RVB du PC / OpenRGB

1. Installe **OpenRGB** (officiel, openrgb.org) et lance-le **en administrateur** (accès SMBus de la carte mère B850M Force).
2. **Point critique** : dans OpenRGB, active l'onglet **SDK Server** (port 6742, « Start Server »). Le paquet `openrgb-python` du projet parle à ce serveur — si la lampe « PC RVB » reste noire, c'est 99 % un serveur SDK non démarré ou un pare-feu qui bloque le 6742.
3. Vérifie que tes composants sont détectés (onglet Devices). Sur certaines cartes AMD récentes, il faut la dernière version d'OpenRGB.
4. Coche **« Démarrer le serveur SDK au lancement »** dans OpenRGB, et mets un raccourci d'OpenRGB dans `shell:startup`.
5. Dans le panneau Éclairage, la lampe virtuelle **PC RVB** se pilote comme une lampe Tuya (couleur, effet, intensité).
6. Piège connu : si un autre logiciel RGB tourne (Gigabyte RGB Fusion, SignalRGB…), ils se battent pour le SMBus — n'en garde qu'un.
7. **Ajouter une sortie précise du PC** (ventilateur du CPU, ruban d'un header…) : volet Éclairage → **« ＋ Lumière » → RVB du PC (OpenRGB)**. Choisis l'appareil détecté puis la zone ; le champ **LED** force le nombre de LED quand OpenRGB affiche « 0 LED » sur la zone (fréquent sur un header ARGB, où le contrôleur ne peut pas deviner ce qui est branché).
8. **Limite matérielle connue** (cartes Gigabyte B850M, contrôleur ITE 5711) : OpenRGB détecte les headers ARGB mais ne peut pas encore les piloter (bug OpenRGB #5031, zones à « 0 LED »). Une écriture forcée (champ **LED**) est envoyée quand même, mais tant que le bug n'est pas corrigé côté OpenRGB/firmware ITE, ces sorties restent sur leur couleur d'origine. Test simple : change la couleur d'un mode (ex. Static) dans l'interface OpenRGB elle-même — si la sortie ne réagit pas là non plus, le pilotage logiciel n'est pas encore possible.

## 5. Climat Daikin Onecta

1. Crée un compte développeur sur **developer.daikin.eu** (gratuit), déclare une application, note `Client ID`, `Client Secret` et le **Reference ID** de ton unité.
2. Renseigne `%USERPROFILE%\Documents\Secret DAIKIN.txt` :

   ```
   Client ID: xxxx
   Client Secret: xxxx
   Reference ID: xxxx
   ```

3. Ouvre le panneau **Climat** (carte du panneau ou menu de l'icône) → première connexion OAuth → autorise.
4. Les horaires cloud ONECTA se lisent/modifient dans le panneau (confirmation avant chaque écriture).

## 6. Surveillance C411

1. Prérequis : **qBittorrent** installé avec son **Serveur Web** activé (Options → Web UI, port 8080, mot de passe).
2. Le moteur `c411-autodl` (dans `c:\services`) se configure :
   - fichier `.env` à côté du moteur, **ou**
   - tableau de bord web → **Réglages** (champs `C411_*`, `QBIT_*`, `REGEX_EXCLUSION`, `C411_CATEGORIES`).
3. **Principe** : seuls les **filtres** que tu crées téléchargent — rien d'autre ne passe jamais. Un filtre = nom/titre, saison, catégorie C411 (menus et sous-catégories : Films & Vidéos · Série TV, · Animation Série, · Documentaire…, Ebook, Musique, Jeu Vidéo…) et la catégorie qBittorrent de destination.
4. Fenêtre **Surveillance C411** (carte du panneau) : état du moteur, ratio, dernier passage, gestion des surveillances ; la vitesse en direct est aussi sur le panneau (↓/↑).
5. Anti-doublons : les éléments déjà téléchargés sont marqués (ratio/tags qBittorrent) et ignorés au passage suivant.
6. Pastilles C411 : au démarrage et à la fin d’un téléchargement, la pastille affiche le **nom du torrent et sa taille** (ou « taille inconnue » si qBittorrent ne la fournit pas).
7. **Samples** : le filtre **Musiques → Samples** utilise la catégorie C411 `3050` et ne conserve que les packs marqués `sample`. Ils sont rangés dans la catégorie qBittorrent **`SAMPLES`**, dossier **`\\HICHEM\P\SAMPLES`**.

## 7. Panneau de bureau

Le panneau de bureau est un widget tkinter (`apps\ziskbit-panel.py`) posé au fond de l'écran : horloge, météo animée, jauges CPU/RAM/GPU avec températures, cartes d'accès rapide.

1. **Lancer** : menu de l'icône du Lanceur → **Panneau du bureau**, ou `pythonw apps\ziskbit-panel.py`. Si le widget tourne déjà, il vient au premier plan quelques secondes puis retourne au fond de l'écran.
2. **Positionnement** : glisse-le à la souris où tu veux ; sa position est mémorisée (`%LOCALAPPDATA%\Ziskbit\ziskbit-panel.json`).
3. **Lanceur** : ses options sont les **4 icônes de la carte Lanceur** du panneau (générateur ▶, NFC ◉, icône de lancement ▣, journal ▤). L'icône en zone de notification garde le menu complet.
4. Jauges Gestion réseau : **double-clic** ouvre le disque dans l'Explorateur ; point vert/rouge = disponibilité ; jauge rouge au-delà du **seuil 95 %**.
5. Journal : `%TEMP%\ziskbit-panel.log`. La version affichée est lue dans `apps\version.txt`.

## 8. Gestion réseau

Ouvre l'application : carte **Gestion réseau** du panneau (ou `stockage_gui.py`).

1. **Ajouter un disque** : nom + chemin (`\\SERVEUR\j`, `\\SERVEUR\p`, `C:\`, un autre partage…). Les **4 premiers** apparaissent sur le panneau, dans l'ordre (▲▼).
2. **Par disque** : double-clic → Explorateur ; **⏏** déconnecte le partage ; **🔗** monte une lettre de lecteur persistante (ex. `T:`) ; **🔍** liste les **20 plus gros** dossiers/fichiers (top 20).
3. **⚡ Réveil serveur** : Wake-on-LAN. Une fois : tape l'adresse MAC du serveur (PC serveur → `ipconfig /all` → « Adresse physique »), elle est mémorisée dans `stockage.json`. Le serveur doit avoir WOL activé dans son BIOS + Windows (gestionnaire de périphériques → carte réseau → « Autoriser ce périphérique à réveiller l'ordinateur »).
4. **Panneau SANTÉ** : état en direct du serveur SERVEUR (SMB) et des services C411 (8412), stockage (8415), NFC (48721) — vert/rouge, rafraîchi toutes les 10 s.
5. **Seuil d'alerte** : 95 % par défaut (`"seuil_alerte": 95` dans `%LOCALAPPDATA%\Ziskbit\stockage.json`). Au dépassement : jauge rouge, popup, ballon tray.
6. Service : **Démarrer le service** dans l'app, ou `lance-silencieux.exe` + `stockage-service.py` dans `shell:startup`.

## 9. Volet Configuration

Ouvre le volet : bouton **⚙ Configuration** du panneau de bureau (rangée « Outils rapides »), menu de l'icône du Lanceur → **Configuration**, ou `configuration_gui.py`.

1. **Météo du panneau** : entre ton **code postal** → **Rechercher** → double-clic sur ta commune → **Enregistrer cette commune**. La température et le picto (soleil, pluie, neige…) apparaissent à côté de la date du panneau sous 10 minutes (service stockage démarré requis). Config dans `%LOCALAPPDATA%\Ziskbit\meteo.json`.
2. **Réveil serveur (Wake-on-LAN)** : tape l'**adresse MAC** du PC serveur (sur le serveur : `ipconfig /all` → « Adresse physique ») → **Enregistrer**. Le bouton **⚡ Réveil serveur** du volet Gestion réseau n'en demandera plus. **⚡ Tester le réveil** envoie tout de suite le paquet magique. Le serveur doit avoir WOL activé dans son BIOS + Windows (gestionnaire de périphériques → carte réseau → « Autoriser ce périphérique à réveiller l'ordinateur »).

## 10. Caméra IP

1. La caméra doit avoir un **flux RTSP** local (URL du type `rtsp://192.168.1.XXX:554/11` — voir la doc de la caméra).
2. **Identifiants** : l'app « Préparer les appareils » (bouton du panneau) enregistre l'URL et les identifiants dans le **coffre Windows** (`cmdkey`), jamais en clair dans les fichiers.
3. La disquette **Cam IP** (ou la carte du panneau) lit le flux dans **VLC**.
4. Config : `nfc.json` / config caméra locale (`HasApp`, `StreamUrl`).

### 10 bis. Surveillance automatique (personnes, animaux, véhicules arrêtés)

Un service caché (`apps\camera-surveillance.py`) regarde le flux RTSP en continu et **enregistre des clips MP4 uniquement quand il faut** :

- une **personne** devant le portail → clip immédiat ;
- un **animal** (chien, chat, oiseau…) → clip immédiat, rangé dans le sous-dossier **`animaux`**, nommé **« espèce - probabilité »** (ex. `chien - 62%.mp4`). Un **2ᵉ classificateur** (ImageNet) précise l'espèce quand il la reconnaît : oiseaux précis (chardonneret, rouge-gorge…), **races de chats et chiens**, autres visiteurs du jardin (renard, hérisson…). Sans précision, nom générique (`oiseau - 71%.mp4`) ;
- une **araignée en gros plan** (souvent au printemps, devant l'objectif) → clip dans `animaux` aussi : quand un gros bloc de mouvement ne correspond à aucun objet connu, le classificateur regarde la zone et reconnaît les **5 classes d'araignées d'ImageNet** (`araignee epeire - 57%.mp4`, `veuve noire`, `mygale`…) ;
- un **véhicule** → clip seulement s'il **s'arrête** : présent au moins `seuil_arret_vehicule` secondes **et centre immobile** — une voiture qui traverse l'image repart de zéro, peu importe sa taille.

La détection utilise un petit modèle YOLO (`apps\modeles\yolov8n.onnx`) sur le PC, chaque clip démarre avec **3 secondes d'avance** (mémoire d'attente) et continue **6 secondes après** la dernière détection.

**Réglages** : tout se fait dans le volet **Configuration** (section « Surveillance caméra IP ») — activer/désactiver, URL du flux, dossier des clips, sensibilité (1 = très sensible, 20 = que les gros mouvements), durée avant qu'une voiture arrêtée compte, temps de poursuite, durée de conservation (7 jours par défaut) et taille maximale des clips (2 Go par défaut, les plus anciens sont supprimés). La case **« Démarrer automatiquement avec Windows »** dépose le lanceur le raccourci de démarrage (`lance-silencieux.exe` + `camera-surveillance.py`) dans `shell:startup`.

**Filtre de taille** : pour ignorer ce qui se passe loin (la rue derrière le portail), une détection ne compte que si elle occupe une taille suffisante dans l'image — `taille_personne_min` 8 %, `taille_vehicule_min` 15 %, `taille_animal_min` 5 % de la hauteur (modifiables dans `camera-surveillance.json`). Une voiture qui passe (petite dans l'image) ne déclenche jamais ; une personne au portail est bien plus grande.

**Boutons** : « Tester le flux » vérifie que la caméra répond, « Démarrer maintenant » / « Arrêter » pilotent le service sans redémarrer Windows.

**Fichiers** : config `%LOCALAPPDATA%\Ziskbit\camera-surveillance.json`, clips dans `%LOCALAPPDATA%\Ziskbit\camera` (personnes et véhicules) et `camera\animaux`, journal `%TEMP%\ziskbit-camera-surveillance.log`.

**Remarque** : les bibliothèques `opencv-python` et `numpy` sont nécessaires (`pip install -r apps\requirements-camerasurveillance.txt`).

## 11. Lanceur, générateur, NFC et QR codes

1. **Disquettes** : chaque clé USB porte `launch.cfg` (type `exe`, `steam`, `xbox`, `url`, `ipcamera`) — insérée, elle lance l'action. Format détaillé dans le README.
2. **Enregistrement automatique** : dès qu'une clé USB présente un `launch.cfg` encore inconnu, le Lanceur le **conserve** dans `disquettes\<nom>\launch.cfg` (nom déduit du cfg ou de l'étiquette de la clé) et **génère son action NFC + QR code** — elle apparaît aussitôt dans le volet **Tags NFC et QR codes**. Une **boîte de dialogue propose le nom** (modifiable ; Annuler garde la proposition). Ballon de notification pour prévenir ; une disquette déjà connue n'est jamais dupliquée. **Renommage** : le volet Tags NFC a un bouton **« Renommer »** par action (`nfc.json` + sous-dossier + QR mis à jour ; réécris ensuite la puce ou réimprime le QR, l'ancienne URL ne répond plus).
3. **Générateur de lancements** (icône ▶ de la carte Lanceur) : une définition produit disquette + tag NFC + QR code à la fois. Boutons « Parcourir » qui listent les jeux Steam installés et les applis Xbox/Store. **« Choisir un jeu dans les bibliothèques… »** va plus loin : tous tes jeux (Steam possédés, famille Steam, Xbox, Epic, GOG, Amazon, Ubisoft… via Playnite) avec PEGI ; le formulaire se remplit seul (GOG/Amazon/etc. donnent un lien `playnite://` lancé par disquette comme par NFC). Pour les jeux Steam non installés, une clé API gratuite est à coller une fois via « Configurer Steam » (détails : `NFC-SETUP.txt`, section 6).
4. **Serveur NFC** : menu de l'icône → « Serveur NFC » ; première ouverture → `nfc.json` (token secret). Le menu **« Tags NFC et QR codes (volet) »** ouvre une vraie fenêtre (comme les autres volets), en **thème nuit aligné sur le panneau de bureau**, avec ses **halos multicolores en fond** : une carte par action avec grande jaquette et QR, boutons **Renommer / Jaquette / Copier l'URL / Imprimer le QR / Tester / Supprimer**, accès à la **page d'écriture** du téléphone et au générateur. Les couvertures générées combinent ambient flouté, halos, tuile en verre, monogramme et nom de l'action ; les jaquettes Steam/Xbox restent celles des boutiques. Les titres affichés sont sans tirets, tandis que les URLs et tags conservent les identifiants techniques. Le contexte des actions permet de reconnaître Cours, Photos, Lumière, Écrans, Musique et Plex, avec des pictogrammes vectoriels et des libellés dédiés sur les couvertures générées. Plus aucune page web côté PC : seule la page d'écriture reste ouverte dans le navigateur du téléphone. Détails : [`Ziskbit/NFC-SETUP.txt`](../Ziskbit/NFC-SETUP.txt).
5. **Icône de lancement** (tray) : menu complet (caméra, éclairage, climat, téléphone, C411, gestion réseau…).

## 12. Contrôleurs MIDI

Ziskbit transforme tes pads, faders et knobs en lanceurs physiques. Tout se règle dans le volet **MIDI** (menu du Lanceur → « MIDI (contrôleurs) ») : les contrôleurs y sont affichés en **réplique photo-réaliste** (rendu constructeur, contrôles calibrés au bouton près) et chaque appui s'y voit en direct — le pad frappé s'illumine sur la photo. Chaque contrôleur a **son onglet** dans la barre « Contrôleur affiché : » ; un seul volet photo est montré à la fois, et le MIDI Learn bascule tout seul sur l'onglet du contrôleur capté.

**Guide illustré complet** (captures d'écran, premier mapping pas à pas, types d'actions, banques A-D, profils par application, couleurs des pads, retransmission loopMIDI, dépannage) : [`docs/GUIDE-VOLET-MIDI.md`](../docs/GUIDE-VOLET-MIDI.md).

1. **Brancher** : relie le contrôleur en USB. Le service démarre tout seul avec le volet et détecte les ports (Trigger Finger Pro, KeyLab Essential 49 MK4 — multi-ports géré).
2. **Assigner une action** : clique sur un pad dans le dessin du contrôleur (ou « Apprendre un contrôle » puis touche le pad : MIDI Learn le trouve tout seul), puis choisis :
   - **Lancer un programme** (.exe, avec arguments) — Windows ;
   - **Lancer une disquette** (.cfg — mêmes formats que les clés USB : `type=exe|url|steam`) — Ziskbit ;
   - **Lire un son** (.wav ou .mp3, avec anti-rebond de 2 s pour les knobs fatigués) ;
   - **Ouvrir un site web** ;
   - **Raccourci clavier** envoyé à la fenêtre active (ex : `ctrl shift f1` pour une scène OBS, un transport FL Studio).
3. **Jouer en même temps dans FL Studio (ou un autre DAW)** : installe [loopMIDI](https://www.tobias-erichsen.de/software/loopmidi.html) et crée un port (une seule fois) — Ziskbit **choisit le port loopMIDI tout seul** dès qu'il existe, sans réglage dans le volet (tu peux toujours en choisir un autre dans **« Sortie MIDI (FL Studio, DAW…) »**). Dans FL Studio, active ce port comme entrée MIDI (en désactivant les entrées directes des contrôleurs pour éviter les doublons). Tous les messages du contrôleur sont **retransmis tels quels** au DAW pendant que Ziskbit exécute ses mappings — les deux en même temps.
4. **Banques** : 4 banques (A à D) par contrôleur, commutables d'un clic — 4 jeux d'actions complets.
5. **Profils automatiques** : crée un profil (ex : `obs64`, `fl64`) dans le menu « Modifier » du volet : ses mappings prennent le dessus dès que cette application est au premier plan, et la banque reprend la main sinon.
6. **Couleurs des pads** : dans l'éditeur d'action, « Couleur du contrôle » propose une palette façon matériel (pads RVB) ou une couleur libre — elle est reproduite sur le dessin du contrôleur. Pour changer la couleur **du matériel lui-même** (Trigger Finger Pro), ça se règle sur le contrôleur en mode **Pad** (couleur « on »/« off » par banque) — voir [`docs/materiel/MIDI-MATERIEL.md`](../../docs/materiel/MIDI-MATERIEL.md).
7. **Panneau de bureau** : une ligne affiche la banque active et le dernier déclenchement ; le volet garde un journal en direct.

Les mappings sont enregistrés dans `%LOCALAPPDATA%\Ziskbit\midi-deck.json`. Un ancien `C:\Ziskbit\midi-deck.json` est repris automatiquement. Les touches du clavier maître ne déclenchent jamais d'action : seul les pads, faders et knobs (sur front montant) le peuvent.

Pour jouer un son avec une pastille, ouvre **Paramètres → Pastilles → Gérer les pastilles par action**, sélectionne l’action (par exemple **Minuteur terminé**) puis **Son à lancer → Choisir…** et choisis un `.wav` ou `.mp3`. Le son suit la pastille avec un anti-rebond de 2 s.

## 13. Dépannage général

- **« Ce module n'est pas présent dans cette installation »** (Configuration, Préparer les appareils…) : le panneau est récent mais `C:\Ziskbit\apps` est ancien. Recopie la dernière version du dépôt dans `C:\Ziskbit`, puis relance le Lanceur (menu → **Redémarrer**).
- **« Erreur système 67 »** en connectant le téléphone : le nom de partage SMB de l'application Android ne correspond pas à celui configuré côté PC. Ouvre l'application SMB du téléphone, note le nom exact du partage, et corrige-le dans l'Assistant téléphone (QR codes / configuration).

| Problème | Où regarder |
|---|---|
| Un panneau GUI ne s'ouvre pas | Journal du Lanceur (`%TEMP%\ziskbit-launcher.log`) ou menu → « Ouvrir le journal » |
| Jauges du panneau à zéro | Service correspondant lancé ? (c411 : 8412, stockage : 8415) — `/status` dans le navigateur |
| Ambilight ne bouge pas | Lampes allumées, bon écran choisi, `pip install mss`, journal console `python ambilight.py` |
| PC RVB noir | Serveur SDK OpenRGB démarré (port 6742) ? OpenRGB en admin ? |
| Fan/header ARGB du PC ne change jamais de couleur | Section 4 point 8 : bug OpenRGB #5031 (Gigabyte B850M / ITE 5711) — teste le mode Static dans OpenRGB ; si aucune réaction, aucun logiciel ne peut piloter cette sortie pour l'instant |
| Une lampe n'apparaît plus / en trop dans le volet | Ajout : bouton « ＋ Lumière » ; suppression : carte → Plus ▾ → Supprimer ; liste complète : `%USERPROFILE%\tuya\lampe_lampes.json` |
| Une lampe répond en retard dans le volet | Firmware de la lampe lent (mesurer avec `python lampe.py status`) : le volet **désactive le fondu automatiquement** au-delà de 0,8 s de réponse ; si ça persiste, vérifier le Wi-Fi 2,4 GHz et une mise à jour du firmware de la lampe |
| Téléphone / `T:` | Section 1.4 ci-dessus |
| Erreur « Pillow n'est pas installé » | `python -m pip install pillow pillow-heif` |
| Le panneau de bureau ne se lance pas | `pythonw apps\ziskbit-panel.py` ; journal `%TEMP%\ziskbit-panel.log` |

Journaux : `%TEMP%\ziskbit-launcher.log`, `%TEMP%\ziskbit-c411-service.log`, `%TEMP%\ziskbit-stockage-service.log`, `%TEMP%\ziskbit-telephone.log`, `%TEMP%\nfc.log`.

## 14. Températures CPU/GPU dans le panneau de bureau

Le panneau affiche en haut, à côté de CPU et RAM : l'**utilisation GPU**, les **températures CPU et GPU**, les fréquences et les puissances. **LibreHardwareMonitor est abandonné** : plus rien à installer.

- **CPU** : **Core Temp** doit être installé et tourner — la température, la fréquence et la puissance sont lues dans sa mémoire partagée (`CoreTempMappingObjectEx`, via `apps\coretemp_lib.py`) ;
- **GPU (cartes NVIDIA)** : `nvidia-smi` (inclus avec les pilotes NVIDIA) ;
- **usage CPU, RAM et réseau** : WMI Windows natif.

Le service Gestion réseau (port 8415) rassemble ces valeurs (`/systeme`) et le panneau de bureau les affiche.

## 15. Écran du boîtier (remplace l'application MARS GAMING)

L'écran segmenté du boîtier (étiquettes en verre : température CPU en haut, fréquence CPU en 4 chiffres, température GPU en bas à droite) est piloté **directement par Ziskbit** : plus besoin de l'application MARS GAMING (`LCD-CS.exe`). Le service Gestion réseau fait tourner en lui-même un petit module (`apps\lcd-soeyi.py`) qui écrit une fois par seconde les vraies valeurs sur l'écran, via l'USB (module Soeyi, VID 0x5131 / PID 0x2007) :

- **Températures CPU et GPU** : Core Temp (tutoriel 14, via `apps\coretemp_lib.py`) pour le CPU et `nvidia-smi` pour le GPU ;
- **Fréquence CPU (MHz)** : Core Temp ;
- **Puissances CPU et GPU (W)** : Core Temp / `nvidia-smi` (envoyées aussi, usage futur de l'écran).

**Important — ne pas relancer l'application MARS GAMING** : si `LCD-CS.exe` tourne en même temps, les deux logiciels écrivent leurs trames en concurrence et l'écran clignote entre les deux. Son démarrage automatique est la tâche planifiée **« SoeyiAutomaticStartTask »** (lancée à l'ouverture de session, en admin) : désactive-la une fois pour toutes avec une invite admin dans PowerShell :

```powershell
Disable-ScheduledTask -TaskName 'SoeyiAutomaticStartTask'
```

L'application MARS GAMING peut rester installée (Ziskbit ne l'utilise plus du tout) ; tu peux aussi la désinstaller. Journal du module : `%TEMP%\ziskbit-lcd-soeyi.log`. Test manuel possible : `python apps\lcd-soeyi.py` depuis `C:\Ziskbit` (Ctrl+C pour arrêter).

**L'écran s'allume tout seul à l'ouverture de la session** : le service Gestion réseau (qui le pilote) est lancé par un raccourci de `shell:startup` vers `lance-silencieux.exe` + `stockage-service.py` (à créer : `Win+R` → `shell:startup`). Si l'écran reste éteint au démarrage, vérifie que ce raccourci existe ; pour un essai immédiat, double-clique `apps\lance-silencieux.exe + stockage-service.py` (il ne fait rien si le service tourne déjà).

**Pour régler l'écran**, ouvre l'outil **Écran du boîtier** (`apps\ecran-boitier_gui.py`) : il montre l'état de la connexion en direct et permet de choisir ce qu'affiche chaque zone — températures CPU/GPU, utilisation CPU/GPU/RAM, fréquence CPU/GPU, puissances, RAM utilisée, **ventilateurs (RPM)**, **débit réseau ↓/↑** et **heure (HH:MM)** —, d'activer ou couper l'écran et de lancer un **test « 88 »** de toutes les zones. Les changements s'appliquent tout seuls en une seconde (réglages dans `%LOCALAPPDATA%\Ziskbit\lcd-soeyi.json`, aucun redémarrage nécessaire).


## 16. Inventaire avant migration Home Assistant

Avant toute migration, l’outil d’inventaire copie les configurations Ziskbit identifiées sans les modifier.

1. Sur le PC où Ziskbit est installé, ouvre un terminal dans le dossier du dépôt.
2. Lance `python Ziskbit/apps/inventaire_eclairage.py`.
3. Le dossier de sortie est créé par défaut dans `%LOCALAPPDATA%\\Ziskbit\\migration-home-assistant`, avec un sous-dossier horodaté.
4. Vérifie dans `manifest.json` que les copies indiquent `copie_verifiee: true` et `original_inchange: true`.
5. **Ne partage pas le dossier `sauvegardes`** : les fichiers originaux peuvent contenir des identifiants, clés et mots de passe. Seul le manifeste peut être communiqué après vérification qu’il ne contient pas de données privées.

L’outil est strictement local : il ne contacte ni Tuya ni Home Assistant et n’écrit pas dans les configurations d’origine.

Pour produire l’export neutre de la Phase 1 :

1. Lance `python Ziskbit/apps/export_eclairage.py`.
2. Le dossier `export-<horodatage>` contient `export.json` (appareils, pièces, interrupteurs, mappings MIDI, préférences et Ambilight) et `rapport.json` (couverture, doublons et éléments non résolus).
3. Les identifiants Tuya, adresses IP, clés et cibles libres des actions MIDI ne sont pas copiés. Les références MIDI sont converties en identifiants neutres ou masquées.
4. Vérifie `originaux_inchanges: true` dans le rapport. Ne partage pas les configurations sources ni les exports personnels.

## 17. Adaptateur Home Assistant (Phase 2)

Le client `Ziskbit/apps/home_assistant_client.py` est indépendant des moteurs Tuya et MIDI. Il utilise la bibliothèque standard Python et ne contacte Home Assistant que lorsque tu l’appelles explicitement.

1. Crée le fichier local `%LOCALAPPDATA%\Ziskbit\home-assistant.json` avec ton URL racine et ton jeton d’accès longue durée :

   ```json
   {
     "url": "http://homeassistant.local:8123",
     "token": "VOTRE_JETON_LONGUE_DUREE",
     "timeout": 10
   }
   ```

2. **Ne commit et ne partage jamais ce fichier** : il contient le jeton. L’URL doit être la racine du serveur, sans `/api` à la fin.
3. Teste la connexion avec `python Ziskbit/apps/home_assistant_client.py --action check`.
4. Liste les IDs des scènes ou scripts avec `--action scenes` ou `--action scripts`.

Le client fournit aussi `etats()`, `etat(entity_id)`, `services()`, `capacites(entity_id)`, `declencher_scene()` et `executer_script()`. Les erreurs 401/403 sont distinguées des indisponibilités réseau ; après trois échecs réseau, un circuit temporaire s’ouvre et `reconnect()` permet de le réinitialiser.

## 18. Pont MIDI / Home Assistant (Phase 3)

Le pont `Ziskbit/apps/midi_ha_bridge.py` ne réécrit pas le deck MIDI historique. Les anciennes actions restent disponibles et les nouvelles actions HA ont leurs propres types.

La configuration locale `%LOCALAPPDATA%\Ziskbit\home-assistant.json` peut contenir :

```json
{
  "url": "http://homeassistant.local:8123",
  "token": "VOTRE_JETON_LONGUE_DUREE",
  "timeout": 10,
  "midi": {
    "mode": "legacy",
    "lampes": {
      "Nom technique de la lampe": ["light.salon"]
    }
  }
}
```

**Ne commit et ne partage jamais ce fichier.** Le mode peut être changé dans le volet MIDI → Paramètres → Plus d'options → Mode MIDI / HA.

- `legacy` : fonctionnement historique ; les nouvelles actions HA sont ignorées.
- `home_assistant` : les nouvelles actions HA sont actives. Une ancienne action `lampe` n'est traduite que si elle est discrète (pas un fader continu), si son paramètre est `onoff` ou `luminosite`, si toutes les lampes sélectionnées ont une correspondance HA explicite et si le toggle ne vise qu'une seule entité. Les sélections globales/partielles et les autres paramètres restent en legacy.
- `mirror` : legacy + HA uniquement pour une action `lampe` portant explicitement `"mirror": true` en booléen. Sans cet accord, le mapping reste en legacy. Le mirror intentionnel double la commande et doit être validé séparément ; il n'est jamais activé pour un fader continu.

Si HA est indisponible avant l'envoi d'une commande traduite, l'action historique replie en legacy. Après un envoi HA, aucun second envoi legacy n'est fait pour éviter une double commande ambiguë.

Nouvelles actions dans l'éditeur MIDI :

- **Scène HA** : `cible = scene.entity_id`, options JSON facultatives dans `args`, ex. `{"transition": 2}`.
- **Script HA** : `cible = script.entity_id`, variables JSON dans `args`, ex. `{"delai": 2}`.
- **Service HA** : `cible = domaine.service`, données JSON du service dans `args`, ex. `{"entity_id": "light.salon", "brightness_pct": 40}`.

Les nouvelles actions HA sont discrètes : elles ne déclenchent pas une commande à chaque message CC. Les tests sont simulés ; aucun test matériel MIDI ou serveur HA réel n'est prétendu.

## 19. Panneau Home Assistant et essais Phase 4

La carte **Home Assistant** du panneau de bureau ouvre `Ziskbit · Home Assistant`, avec un thème sombre, des halos animés très lentement et une navigation basse inspirée d’iOS. Le sélecteur de disposition propose **Auto**, **Vertical** (écran vertical, tuiles empilées) et **WQHD** (vue large en deux colonnes) ; les deux modes sont maximisés. Le volet propose :

- **Connexion** : saisie locale de l’URL racine et du jeton, avec champ masqué. **Enregistrer et tester** crée une sauvegarde `.bak` horodatée et conserve les réglages MIDI existants. Laisser le jeton vide conserve celui déjà enregistré ;
- **Import Ziskbit** : le bouton **Importer mes lampes Ziskbit** réutilise localement tes lampes, pièces et mappings pour produire `import.json` et `rapport-import.json` dans `migration-home-assistant`. Aucun original ni mapping n’est modifié ; les suggestions HA ne sont pas des entités créées ;
- **Lampes** : cartes par lampe et pièce, lampes reliées en premier, avec allumage/extinction, luminosité, température de couleur et couleur selon les capacités HA, palette de teintes, scènes et commandes groupées sur la vue filtrée, avec confirmation si toutes les pièces sont sélectionnées. Les lampes Ziskbit non reliées restent « à relier » ; les liens sont enregistrés localement dans `home-assistant-lampes.json` avec sauvegarde, sans modifier les originaux Tuya ;
- **Bureau** : grande tuile avec jauge circulaire, état actuel, pourcentage d’intensité et graphique des 24 dernières heures pour l’identifiant Bureau saisi, alimentés par l’historique réel HA ; lecture seule, sans autre pièce, avec défilement en vertical ;
- **Scènes** : activation d’une scène sélectionnée ;
- **Scripts** : prise en charge conservée dans le client pour la suite, mais onglet JSON masqué dans ce panneau simplifié.

La configuration reste dans `%LOCALAPPDATA%\Ziskbit\home-assistant.json` et ne doit jamais être partagée. Le jeton n’est pas recopié dans le formulaire après enregistrement ni dans les erreurs. Le volet ne remplace pas le volet Éclairage et ne modifie pas les mappings MIDI.

Les commandes HA équivalentes sont disponibles dans **Lampes**. Les fonctions propres à Tuya/OpenRGB — ajout/suppression d’appareils, conversion local/cloud, surveillance des interrupteurs, Ambilight et modes musique/minuteur — restent dans l’ancien volet Éclairage et ne sont pas simulées dans Home Assistant.

L’import peut aussi être lancé sans interface avec `python Ziskbit/apps/import_eclairage.py`. Ajoute `--ha` pour lire les entités HA en lecture seule si la connexion locale est configurée. Le plan ne dispense pas d’avoir une instance HA et ses intégrations : il réutilise l’existant Ziskbit au lieu de te faire réassigner manuellement.

Pour les essais sur ton installation réelle, suis [`TESTS-MANUELS-HOME-ASSISTANT.md`](TESTS-MANUELS-HOME-ASSISTANT.md). **Cette passe est strictement limitée à la pièce Bureau** : commence en mode `legacy`, sans `mirror`, avec une lampe Bureau, vérifie son graphique dans l’onglet **Bureau** et, seulement si disponible, une scène ou un script strictement Bureau. Ne teste aucune autre pièce et ne modifie pas les mappings ou le MIDI Learn. Les tests automatiques du dépôt sont simulés ; la validation du serveur HA et du matériel MIDI se fait manuellement.
