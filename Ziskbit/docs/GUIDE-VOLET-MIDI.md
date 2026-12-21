# Guide du volet MIDI — notice d'utilisation

Bienvenue ! Ce guide explique **tout** ce que le volet **MIDI** de Ziskbit sait faire, pas à pas, pour un débutant comme pour un utilisateur avancé. Ziskbit transforme tes pads, faders et knobs en **lanceurs physiques** : tu appuies sur un pad de ton contrôleur, et une action se déclenche (lancer OBS, ouvrir un site, envoyer un raccourci clavier…).

> Fiches techniques du matériel (dimensions, CC par défaut, manuels constructeur) : [`MIDI-MATERIEL.md`](materiel/MIDI-MATERIEL.md).

---

## 0. Réglages matériels recommandés (à faire une fois)

Ziskbit écoute les contrôleurs en continu : quelques réglages **sur le matériel** évitent qu'il soit noyé sous des messages inutiles (horloge MIDI, doubles ports, aftertouch…). À régler une fois pour toutes, ils sont mémorisés par les contrôleurs.

### M-Audio Trigger Finger Pro

Le TFP embarque un séquenceur avec **horloge MIDI hardware** (24 impulsions par noire, environ 48 messages/s à 120 BPM, plus Start/Stop/position). Cette horloge ne sert **que** à synchroniser son séquenceur pas-à-pas avec un autre appareil : vers Ziskbit ou FL Studio, elle sature les ports pour rien et pollue les captures (MIDI Learn, journal).

1. **Mode Performance → 3e touche de fonction (Prefs)** : les préférences contiennent les réglages de canal/routage MIDI et d'**horloge MIDI**.
2. **Clock Source : `Internal`** — le TFP ne se met pas à attendre une horloge externe qui n'arrive pas.
3. **Ne transmets pas l'horloge vers l'USB** (Send/Transmit Clock : `Off`, ou routage de l'horloge limité à la prise MIDI Out si tu synchronises du vrai matériel). Tu n'utilises probablement pas le séquenceur du TFP : laisse-le arrêté (pas de **Play** lancé) et l'horloge reste silencieuse.
4. **Les 3 ports USB du TFP n'ont pas le même rôle** — c'est le port 1 qui intéresse Ziskbit :
   - **Port 1** : MIDI standard (notes, CC) → **c'est celui-là que Ziskbit écoute et mappe** ;
   - **Port 2** : Mackie Control/HUI → réservé au transport DAW, ne mappe pas dessus ;
   - **Port 3** : communication Arsenal → ignore-le.
5. Le **capteur de pression des pads** envoie de l'aftertouch (ou un CC, au choix en mode **Pad**) en continu tant que tu appuies : c'est normal, Ziskbit le filtre ; mais évite de laisser un objet posé sur un pad.

> **Raccordement en MIDI DIN** : le TFP peut être branché **en câble MIDI 5 broches vers une interface audio** (ex : M-Audio AIR 192|6) au lieu de l'USB. Dans ce cas ses messages arrivent sur le port de l'interface (ex : `AIR 192 6 0`) — Ziskbit le reconnaît automatiquement ; sinon, sélectionne ce port dans **« Port MIDI de ce contrôleur »** (section 13). Les réglages d'horloge ci-dessus s'appliquent pareil : l'horloge part alors dans le câble DIN et sature le port de l'interface.

### Arturia KeyLab Essential 49 MK4

Le KeyLab expose **plusieurs ports USB virtuels** : `MIDI` (notes/CC du clavier, pads, knobs, faders), `MCU/HUI` (transport DAW), `ALV` et `DIN Thru`. **Ziskbit écoute le port `MIDI`** : c'est là que doivent vivre tes mappings.

1. **Désactive le MIDI Thru** si un clavier/pédale DIN est branché et renvoyé tel quel (via le **MIDI Control Center** d'Arturia, ou l'écran **PREFS** du clavier) : sinon les mêmes messages arrivent en double.
2. **Désactive la transmission d'horloge MIDI** (MIDI Clock/Tempo) si tu n'utilises pas le séquenceur du KeyLab : même raison que pour le TFP — des messages en continu qui ne servent à rien en dehors de la synchro musicale.
3. **Faders et knobs** : le KeyLab envoie des CC différents selon les presets de son écran — note que Ziskbit apprend les CC **réellement envoyés** (MIDI Learn), donc pas besoin de reprogrammer le matériel, mais évite de changer de preset au milieu d'une session de mapping.
4. Après un débranchement/rebranchement USB, Windows peut **renuméroter les ports** (ex : `MIDI 4` devient `MIDI 6`) : c'est sans conséquence, Ziskbit reconnaît l'affectation par le **nom de base** du port.

---

## 1. Ouvrir le volet

1. Ouvre le **Lanceur Ziskbit**.
2. Menu → **« MIDI (contrôleurs) »**.

**Deux fenêtres s'ouvrent, une par contrôleur** : « Ziskbit · MIDI — M-Audio Trigger Finger Pro » et « Ziskbit · MIDI — Arturia KeyLab Essential 49 MK4 ». **Elles s'ouvrent déjà bien placées**, et **chaque fenêtre est strictement à la taille de son matériel** : aucune bordure, aucune marge — la photo du contrôleur borde la fenêtre, et la fenêtre garde **exactement les proportions du matériel** (ratio verrouillé : quand tu élargis, la hauteur suit toute seule ; le M-Audio, presque carré, en volet **haut** ; l'Arturia, très large, en volet **large**). Une fine bande de légende sous la photo rappelle les actions mappées. **Les réglages vivent dans une fenêtre séparée « Paramètres »** (statut, boutons, banques, sortie MIDI, port, éditeur d'action, journal en direct) : elle s'ouvre toute seule quand tu **cliques un contrôle** sur la photo, ou via le bouton **Paramètres de mapping…** (présent dans la fenêtre Paramètres elle-même). Tu peux ensuite tout redimensionner ou déplacer librement (côte à côte ou sur deux écrans), chaque volet respectant toujours le ratio de son matériel. Le service d'écoute démarre tout seul.

---

## 2. Tour du propriétaire

Chaque fenêtre a la même structure ; voici celle du M-Audio Trigger Finger Pro. Chaque zone numérotée est expliquée juste en dessous.

![Vue annotée du volet MIDI](midi-guide/captures/volet-annote.png)

| Zone | Nom | À quoi ça sert |
|---|---|---|
| 1 | **Entête** | État du service + bouton **Apprendre un contrôle (MIDI Learn)** |
| 2 | **Banques & sortie MIDI** | 4 banques A/B/C/D de mappings + choix du port loopMIDI pour la retransmission |
| 4 | **Réplique photo-réaliste** | Ton contrôleur dessiné sur sa photo officielle : **chaque contrôle est cliquable** (clic gauche) et ouvre un **menu clic droit** (mapper, couleur, effacer) |
| 6 | **Éditeur d'action** | Le mapping du contrôle sélectionné : type d'action, cible, couleur… |
| 7 | **Journal en direct** | Toutes les activités : déclenchements, profils activés, erreurs |

Le contrôleur affiché réagit en permanence : à chaque appui physique sur un pad, le pad **s'illumine en blanc** sur la photo ; les faders montrent leur niveau avec **leur valeur 0-127 affichée pendant le mouvement**, les knobs dessinent un arc. Les contrôles **mappés** portent un **point turquoise** et leur **libellé d'action** (ex : « Scène 1 », « VM ») écrit sous eux sur la photo.

![Pad frappé : il s'illumine en blanc](midi-guide/captures/flash-pad.png)

---

## 3. Deux fenêtres, deux contrôleurs

Chaque contrôleur a **sa propre fenêtre** :

![Barre d'onglets avec le KeyLab affiché](midi-guide/captures/volet-keylab.png)

- La fenêtre **M-Audio** et la fenêtre **Arturia** sont indépendantes : place-les côte à côte ou sur deux écrans, selon ton setup.
- Les banques et la sortie MIDI sont **partagées** : changer de banque dans une fenêtre s'applique aux deux.
- Si tu utilises le **MIDI Learn**, Ziskbit fait apparaître **la fenêtre du contrôleur qui a parlé** et y sélectionne le contrôle capté.

La réplique est **au bouton près** : pads numérotés 13-16 en haut comme sur le matériel, 4 knobs + 4 faders, transport, 16 pas-à-pas, clavier 49 touches du KeyLab… Clique n'importe où : la zone cliquable est calibrée sur la photo.

---

## 4. Assigner une action à un contrôle (le cœur du système)

### Pas à pas

1. **Clique sur le contrôle** à assigner dans la réplique (un pad, un fader, un knob, un bouton de transport…), avec le **clic gauche** ou le **clic droit → « Mapper ce contrôle… »**. Il est entouré de turquoise et l'éditeur **Action du contrôle** se remplit en bas.
2. Remplis **l'Action** : la liste propose des actions toutes prêtes, en clair (« OBS — Changer de scène », « OBS — Enregistrer : démarrer / arrêter », « Lumière — Allumer / éteindre »…). Une ligne = une action complète, pas besoin de configurer deux choses.
3. Si l'action a besoin d'une précision, une seule ligne **Précision** apparaît — et pour OBS, c'est une **liste remplie en direct depuis ton OBS** (scènes ou sources audio) : choisis dans la liste, c'est tout. Le bouton **↻** relit la liste si tu viens de créer une scène. Le bouton **Choisir…** ne sert plus que pour Voicemeter (choix multiple de faders) et Parcourir… (programmes, fichiers .cfg).
4. Le **nom affiché s'écrit tout seul** si tu le laisses vide (aussi sur le panneau de bureau). Nom, badge, couleur du contrôle, on/off et connexion OBS sont sous **« Plus d'options »**.
5. Clique **Enregistrer** (vert). Utilise **Tester** (bleu) pour essayer sans enregistrer, **Effacer le mapping** (rouge) pour retirer l'action.

![Éditeur d'action rempli pour un raccourci clavier](midi-guide/captures/editeur-keylab.png)

### Les actions disponibles

| Action (liste) | Précision | Exemple |
|---|---|---|
| **OBS — Changer de scène** | Scène (liste en direct) | Bascule sur la scène choisie |
| **OBS — Enregistrer : démarrer / arrêter** | — | Chaque appui démarre ou arrête l'enregistrement |
| **OBS — Streamer : démarrer / arrêter** | — | Idem pour le stream |
| **OBS — Couper ou rétablir un son (mute)** | Source audio (liste en direct) | Coupe/rétablit le micro ou une source du mixer |
| **OBS — Volume d'une source (fader/knob)** | Source audio (liste en direct) | Le fader règle le volume (0-127) |
| **OBS — Sauver le replay** | — | Sauve les dernières secondes |
| **Son — Régler Voicemeter** | Bouton **Choisir des faders…** (choix multiple, ils bougent ensemble) | Volume d'une entrée ou d'un bus ; Comportement vide = volume au fader/knob, « toggle » = on/off, ou valeur fixe |
| **Lumière — Allumer / éteindre** | — | Comportement « toggle » = on/off à chaque appui |
| **Lumière — Luminosité / Température / Couleur / Saturation** | — | Réglage au knob/fader, ou valeur fixe en Comportement |
| **Ouvrir un programme** | Chemin du .exe (bouton Parcourir…) | `C:\Program Files\obs-studio\bin\64bit\obs64.exe` + option `--minimized` via Suggestions |
| **Ouvrir une disquette Ziskbit (.cfg)** | Fichier .cfg (bouton Parcourir…) | Lance un jeu/exe/site configuré en disquette Ziskbit |
| **Son — Lire un fichier .wav / .mp3** | Fichier audio (bouton Choisir…) | Lecture avec Windows Media Player ; anti-rebond de 2 s par fichier |
| **Ouvrir un site web** | Adresse | `https://www.youtube.com` |
| **Envoyer un raccourci clavier** | Touches séparées par des espaces | `ctrl shift f1` |
| **Exécuter une commande Windows** | Commande | `notepad.exe`, `shutdown /s /t 0`, un `.bat`… |
| **Ne rien faire (contrôle libre)** | — | Le contrôle ne déclenche rien (il reste utilisable en MIDI) |

> **Astuce OBS / DAW** : le raccourci clavier est envoyé à la fenêtre **active**. Mets OBS au premier plan, frappe le pad → c'est OBS qui reçoit le raccourci.

### Ce qui se passe à l'appui

1. Le pad **s'illumine en blanc** sur la réplique.
2. L'action se déclenche (programme lancé, touches envoyées…).
3. Une **pastille** apparaît brièvement en bas au centre de l'écran : un **badge circulaire coloré selon le type d'action** (🎚️ Voicemeter, 💡 lampe, 🎥 OBS, 🎮 disquette, ⌨️ raccourci…), le nom de l'action, et pour les knobs/faders un **anneau de progression animé autour du badge avec le pourcentage** (0-127 → 0-100 %). Elle apparaît en fondu et s'efface seule après ~1,4 s — même avec les volets fermés.
4. Une **notification Windows** confirme le lancement.
5. Le **journal en direct** trace la ligne, et le panneau de bureau affiche le badge.

### Le contrôle continu et la zone morte

Les knobs et faders pilotent leurs cibles **en continu** (tu tournes, le volume suit). Les potentiomètres usés qui « dérivent » tout seuls sont filtrés par une **zone morte** : une variation de moins de 10 points par rapport à la dernière valeur émise est ignorée, et un pot au repos depuis 4 secondes doit dériver d'au moins 24 points d'un coup pour se « réveiller ». Une vraie rotation passe toujours ; la gigue et la lente dérive, jamais. Les deux butées restent par ailleurs **toujours atteignables** : une valeur de 0 ou 127 passe la zone morte même en pleine gigue (knob à fond en bas = lumière à 0, à fond en haut = 127).

Pour une action **audio**, un second filet de sécurité bloque les déclenchements du même fichier pendant **2 secondes**, même s'ils viennent de mappings différents. Un mutex Windows évite aussi deux lecteurs pour le même son. Un appel bloqué ne produit ni pastille ni notification.

---

## 4 bis. Piloter OBS : brancher OBS en 2 minutes

Ziskbit pilote OBS **en direct** (changer de scène, enregistrer, streamer, mute, volume d'une source, replay) via le module officiel **obs-websocket**, intégré à OBS Studio depuis la version 28. Ça se branche en deux étapes : **OBS donne les identifiants, Ziskbit les recopie**.

### Étape 1 — dans OBS : activer le serveur WebSocket

1. Ouvre **OBS Studio**.
2. Menu **Outils → WebSocket Server Settings** (sur les vieilles versions : *Outils → WebSockets Server Settings*, après avoir installé le plugin obs-websocket).
3. Coche **Enable WebSocket server** (Activer le serveur WebSocket).
4. Note les deux informations affichées :
   - **Server Port** : presque toujours `4455` ;
   - **Server Password** : le mot de passe (bouton *Show Connect Info* pour tout afficher d'un coup). Tu peux en définir un dans *Password Settings* — ou laisser vide si tu es seul sur ta machine.
5. Clique **Apply**. OBS garde ce réglage pour les prochaines sessions — **tu ne fais ça qu'une fois**.

### Étape 2 — dans Ziskbit : recopier les identifiants

1. Dans l'éditeur, choisis une action **OBS — …** (par ex. « OBS — Changer de scène »).
2. Déplie **« Plus d'options »** en bas de l'éditeur : la ligne **Connexion OBS** apparaît.
   - **Serveur** : `127.0.0.1:4455` (la valeur par défaut convient dans 99 % des cas — c'est le port d'OBS).
   - **Mot de passe** : recopie celui noté à l'étape 1 (laisse vide si OBS n'en a pas).
3. Clique **Tester OBS** : tu dois voir « **OBS connecté (obs-websocket 5.x)** — connexion enregistrée ». C'est enregistré définitivement, plus besoin d'y toucher.
4. De retour dans l'éditeur, la ligne **Précision** liste les scènes ou sources **en direct** de ton OBS : choisis dans la liste (ou clique **↻** pour relire), enregistre — le pad pilote ton OBS.

### Si « Tester OBS » échoue

| Message | Cause | Solution |
|---|---|---|
| Connexion refusée | OBS n'est pas lancé, ou le serveur WebSocket est désactivé | Lance OBS, refais l'étape 1 |
| Authentification échouée | Mauvais mot de passe | Recopie le mot de passe depuis *Outils → WebSocket Server Settings* |
| Délai dépassé | Port modifié dans OBS | Vérifie le port dans OBS et mets-le aussi dans **Serveur** (`127.0.0.1:port`) |

> **Remarque** : la connexion est testée et enregistrée au moment où tu cliques **Tester OBS** ou **Enregistrer** sur un mapping OBS. Si tu changes le mot de passe dans OBS plus tard, reviens juste le recopier ici.

---

## 5. MIDI Learn : sans toucher à la souris

Plutôt que de cliquer sur la réplique, appuie **physiquement** sur le contrôle :

1. Clique **Apprendre un contrôle (MIDI Learn)** (le bouton passe en bleu).
2. **Frappe le pad** (ou bouge le fader) sur ton contrôleur : le message MIDI est capté au vol et le contrôle correspondant est identifié.
3. L'éditeur s'ouvre sur ce contrôle : choisis l'action, enregistre.

![MIDI Learn en attente d'un appui](midi-guide/captures/midi-learn.png)

Le Learn fonctionne même s'il a été lancé depuis l'autre fenêtre : **la fenêtre du contrôleur qui a parlé** s'avance toute seule et y sélectionne le contrôle capté.

---

## 6. Les banques A / B / C / D

Chaque contrôle peut avoir **4 actions différentes**, une par banque :

1. Clique **Banque A**, **B**, **C** ou **D** en haut du volet.
2. Assigne les actions de cette banque (même procédure que la section 4).
3. Change de banque quand tu veux depuis le volet : les mappings actifs deviennent ceux de la banque choisie instantanément (le service suit en continu), et le panneau de bureau affiche la banque active.

Exemple classique : banque A = lanceurs de programmes, banque B = raccourcis OBS, banque C = raccourcis FL Studio, banque D = libre.

Dans l'éditeur, la liste **Mappings affichés :** montre la banque en cours (et les profils, voir ci-dessous) — tu peux aussi y basculer.

---

## 7. Profils automatiques par application

Encore plus fort : les mappings peuvent dépendre de **l'application au premier plan**.

1. Dans l'éditeur, liste **Mappings affichés :** → choisis **Profil · nom-app** (ex : `Profil · obs.exe`).
2. Assigne les actions de ce profil.
3. Dès que cette application passe au premier plan, ses mappings **passent devant la banque** automatiquement ; quand tu quittes l'application, retour à la banque active.

Exemple : pad 13 = « Démarrer l'enregistrement » **seulement quand OBS est au premier plan**, et « lancer un jeu » le reste du temps.

---

## 8. Personnaliser les couleurs des pads

Pour que la réplique ressemble à ton matériel (pads RVB du Trigger Finger Pro), deux façons :

**Le plus rapide — clic droit :** **clic droit directement sur le pad** dans la réplique → **« Changer la couleur… »** (ou **« Retirer la couleur »** si le pad a déjà une couleur personnalisée).

**Via l'éditeur :**

1. Sélectionne le contrôle (clic ou MIDI Learn).
2. Dans l'éditeur, ligne **Couleur du contrôle** → **Choisir…** :

![Fenêtre de choix de couleur](midi-guide/captures/fenetre-couleurs.png)

3. Choisis une couleur de la **palette façon pads RVB** (rouge, ambre, vert, cyan, bleu…) ou **Personnalisée…** pour n'importe quelle teinte Windows.
4. **Retirer** ramène le rendu par défaut.

La couleur est dessinée en voile translucide sur le pad et sert aussi de couleur de flash. Elle est mémorisée dans le deck et revient au prochain lancement.

> **Important** : la couleur ne change **rien côté matériel** — les pads RVB du Trigger Finger Pro se règlent uniquement sur le contrôleur lui-même (MIDI Edit → page couleurs), et le KeyLab Essential n'a pas de pads RVB. Ziskbit ne fait que **refléter** tes réglages matériels dans l'interface.

---

## 9. Jouer en même temps dans FL Studio (retransmission MIDI)

Par défaut, les contrôleurs ne parlent qu'à Ziskbit. Pour que ton DAW continue de tout recevoir :

1. Installe [loopMIDI](https://www.tobias-erichsen.de/software/loopmidi.html) et crée **un port virtuel** (bouton **+** de l'appli loopMIDI, dans la zone de notification) — une seule fois.
2. **C'est tout côté Ziskbit** : dès qu'un port loopMIDI existe, il est **choisi automatiquement** et la retransmission démarre (tu peux toujours en choisir un autre dans **Sortie MIDI (FL Studio, DAW…)**, ou « aucune » pour désactiver).
3. Dans FL Studio : Options → MIDI settings → active le port loopMIDI comme **entrée** (et désactive les entrées directes des contrôleurs pour éviter les doublons).

Résultat : **chaque message joué sur tes pads/faders est retransmis tel quel au DAW** pendant que Ziskbit exécute ses mappings — les deux en même temps.

---

## 9 bis. Les pastilles (surcouche visuelle)

Quand un contrôle mappé agit, une **pastille** apparaît brièvement en bas de l'écran : pictogramme de l'action, nom du contrôle, et **pourcentage animé** pour les knobs/faders. Elle s'efface d'elle-même.

**Tout se règle d'un seul endroit** : bouton **Pastilles…** dans l'en-tête du volet.

- **Afficher les pastilles** : active ou désactive complètement la fonctionnalité.
- **Thème** : Nuit (sombre, par défaut), Ardoise, Aurore (clair), Ambre, Rose — l'aperçu montre les couleurs en direct.
- **Taille** : de 50 % à 200 % — curseur, la pastille s'étire dans les deux sens.
- **Son à lancer** : dans **Gérer les pastilles par action**, choisis un fichier **WAV/MP3** pour cette action (par exemple **Minuteur terminé**). Le son suit l’apparition de la pastille, avec un anti-rebond de 2 s.

Le bouton **Tester** affiche une pastille d'exemple immédiatement. **Enregistrer** applique en ~1 s, **sans redémarrage** : tu peux ajuster le thème et la taille en direct.

**Choisir l'icône d'un mapping** : dans l'éditeur d'action, déplie **Plus d'options** → rangée **Pastille** : liste d'icônes (fader, knob, lumière, micro, programme, disquette, OBS, volume, muet, enregistrement, couleur, température…). **Auto** (par défaut) garde l'icône du type d'action ; l'icône choisie s'applique à la vignette de CE mapping, avec sa couleur de badge assortie.

---

## 10. Le journal en direct

Le panneau du bas trace tout :

- `pad_13 → Lancer OBS` : un mapping s'est déclenché ;
- `profil « obs.exe » activé` : un profil d'application a pris la main ;
- `sortie MIDI connectée : loopMIDI Port` : la retransmission est active ;
- les erreurs (fichier introuvable…) apparaissent en clair.

Si une action ne marche pas, **regarde d'abord le journal** : il dit ce qui a été tenté et pourquoi ça a échoué.

---

## 11. Dépannage (FAQ)

| Problème | Solution |
|---|---|
| « Vérification du service... » qui reste | Le service écoute sur le port 8416 ; vérifie qu'il n'est pas bloqué, ou clique **Arrêter/Démarrer le service** |
| Mon contrôleur n'apparaît pas / ne s'illumine pas | Branche-le (USB), vérifie qu'il est reconnu dans Windows ; le service détecte les ports contenant « trigger », « m-audio », « keylab » ou « arturia » |
| Le MIDI Learn ne capte rien | Vérifie que le service est actif (entête) et que le contrôleur est allumé ; réessaie après un appui franc |
| Mon action ne se déclenche pas | Journal : « fichier introuvable » → corrige la cible ; raccourci → l'application cible doit être au premier plan |
| Le DAW reçoit deux fois les notes | Dans FL Studio, désactive les entrées directes du contrôleur, garde uniquement loopMIDI |
| Je veux tout remettre à zéro | Efface le mapping contrôle par contrôle (**Effacer le mapping**) ; le deck complet est dans `%LOCALAPPDATA%\Ziskbit\midi-deck.json` |
| L'ancien `C:\Ziskbit\midi-deck.json` | Il est **importé automatiquement** au premier lancement |

---

## 12. Mémo ultra-court

1. Ouvrir **MIDI** depuis le Lanceur : **deux fenêtres** s'ouvrent (M-Audio et Arturia).
2. **Clic gauche** sur un contrôle (ou **clic droit → Mapper ce contrôle…**, ou **MIDI Learn** + appui physique).
3. Choisir le **type d'action**, la **cible**, **Enregistrer**.
4. Frapper le pad → ça se lance, le pad s'illumine, la **pastille** s'affiche en bas de l'écran, le journal trace.
5. Envie de 4 usages différents ? **Banques A-D**. Par application ? **Profils**.
6. Couleurs de pads : **clic droit sur le pad → Changer la couleur…**.
7. Pour FL Studio en parallèle : **loopMIDI** (port créé = retransmission automatique).
8. Voicemeter en multi-cible : `Strip[3].Gain|Strip[4].Gain` dans la cible. Lampe on/off : **Réglage lumière… → On/Off**.

Bons lancements ! 🎛️

---

## 13. Ports, actualisation et diagnostic

### Assigner un port à un contrôleur

Chaque fenêtre propose, dans la bande de contrôles, une liste déroulante **« Port MIDI de ce contrôleur »** :

- **(automatique)** : le service reconnaît le contrôleur par le nom de son port (mots-clés « trigger », « m-audio », « keylab », « arturia »…).
- **Un port précis** : sélectionne-le dans la liste (ex. `AIR 192 6 0` pour le M-Audio relié en MIDI DIN, `KL Essential 49 mk3 MIDI 3` pour l'Arturia). L'affectation est mémorisée et prioritaire sur l'automatique.

Le port MIDI principal d'un KeyLab est **« MIDI 3 »** (pads, knobs, faders, touches). « MCU/HUI 5 » sert au pilotage d'un DAW, « DINTHRU 4 » relaie le MIDI DIN physique, « ALV 6 » est réservé à Analog Lab V.

### Bouton « Actualiser le matériel »

Branché ou débranché un contrôleur pendant que le volet est ouvert ? Clique sur **Actualiser le matériel** (entête) : le service rescans tous les ports immédiatement, sans redémarrer.

### Lire le diagnostic « Dernier message »

Quand un message MIDI arrive, la ligne de statut affiche pendant 5 secondes :

> Dernier message : `note_on:10:40` (KL Essential 49 mk3 MIDI 3)

- `note_on:10:40` = note 40, canal 10 (un pad).
- `cc:1:80` = contrôleur continu 80, canal 1 (fader, knob, bouton).
- `sysex:[240,…]` = message système brut (le transport Arturia envoie souvent du MMC sous cette forme).

Si tu bouges un knob et que rien ne s'affiche : le contrôleur n'envoie rien sur le port choisi — vérifie le câble ou le port dans la liste déroulante. Si un mauvais contrôle réagit : **clic droit → Mapper ce contrôle…** capte la vraie signature en un appui.

### Transport du KeyLab

Les boutons **play, stop, rec et loop** sont présents dans la réplique (rangée sous les pads). En mode User, le matériel envoie **Play CC 21, Stop CC 20, Rec CC 22, Loop CC 24** (canal 1) et le **gros encoder CC 114** : le layout les écoute déjà par défaut. Si tu reprogrammes le matériel via le MIDI Control Center, fais un **clic droit → Mapper ce contrôle…** sur chacun, puis appuie sur le bouton physique.

### Carte MIDI complète des deux contrôleurs

Les tableaux complets (knobs, faders, pads, notes réelles mesurées sur le matériel) sont dans la fiche technique : [`materiel/MIDI-MATERIEL.md`](materiel/MIDI-MATERIEL.md). En résumé :

| Contrôleur | Knobs | Faders | Transport | Pads |
|---|---|---|---|---|
| **Arturia** (port MIDI 3) | CC 74, 71, 76, 77, 93, 18, 19, 16, 17 | CC 73, 75, 79, 72, 80, 81, 82, 83, 85 | Play 21 · Stop 20 · Rec 22 · Loop 24 | Canal 10, notes 40–43 puis 36–39 |
| **M-Audio** (banque A) | CC 30–33 (constructeur) | CC 20–23 (constructeur) | à capturer au cas par cas | Canal 1, notes 48–55 puis 60–67 |
