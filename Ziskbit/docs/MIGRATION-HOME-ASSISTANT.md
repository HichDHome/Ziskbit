# Migration progressive de l’éclairage vers Home Assistant

> Statut : cadrage validé — migration non destructive.
>
> Décisions utilisateur : Home Assistant deviendra à terme le moteur domotique ; le volet Éclairage reste présent et opérationnel jusqu’à validation explicite ; MIDI = **both** (conserver les commandes existantes et ajouter le déclenchement de scènes Home Assistant).

## Objectifs non négociables

1. **Aucune suppression du volet Éclairage** pendant l’audit, l’import, les essais ou la période de comparaison.
2. **Aucune perte de configuration** : les fichiers utilisateur sont sauvegardés avant toute conversion et ne sont jamais écrasés par défaut.
3. **Rétrocompatibilité MIDI** : les mappings historiques de type `lampe`, les banques, profils, contrôles continus, sélections de lampes et comportements existants doivent continuer à fonctionner.
4. **Migration réversible** : un mode legacy permet de revenir au moteur d’éclairage actuel tant que Home Assistant n’a pas été validé.
5. **Secrets hors Git** : aucun jeton Home Assistant, identifiant Tuya, mot de passe, adresse privée ou export personnel ne doit être commité.
6. Les modifications sont commitées et poussées directement sur la branche dédiée `feat/home-assistant-migration` ; pas de pull request.

## Éléments existants identifiés dans le dépôt

L’audit initial a identifié les composants suivants, à considérer comme périmètre à préserver :

- `Ziskbit/apps/lampe.py` — moteur et paramètres d’éclairage (Tuya et OpenRGB).
- `Ziskbit/apps/lampe_gui.py` — interface du volet Éclairage et configuration des appareils.
- `Ziskbit/apps/tuya_buttons.py` — réception des événements des interrupteurs Tuya.
- `Ziskbit/apps/button_actions.py` — actions liées aux boutons et transitions.
- `Ziskbit/apps/midi-nexus.py` — dispatch et exécution des actions MIDI, dont les actions historiques `lampe`.
- `Ziskbit/apps/midi_gui.py` — configuration et édition des mappings MIDI.
- `Ziskbit/apps/ambilight.py` — logique Ambilight et association aux lampes.

Cette liste est un point de départ d’audit, pas une autorisation de réécrire ces modules. Avant de coder les adaptateurs, relever précisément les schémas de configuration, les signatures d’actions et les flux de démarrage.

## Architecture cible

- **Home Assistant** : source d’état et moteur des entités, pièces/zones, scènes et automatisations.
- **Ziskbit** : conserve les interfaces Windows, le volet Éclairage pendant la transition, l’intégration MIDI et les outils propres au PC.
- **Adaptateur Home Assistant** : client isolé (API REST/WebSocket selon les besoins), avec délai d’attente, erreurs explicites, reconnexion et journalisation sans secrets.
- **Adaptateur legacy** : traduit les anciennes actions Ziskbit/MIDI vers le moteur historique pendant la transition ou vers Home Assistant après activation.
- **Routage explicite** : mode `legacy`, `home_assistant` ou éventuellement `mirror` (comparaison non destructive). Ne jamais envoyer une même commande aux deux moteurs en écriture simultanément sans mécanisme anti-boucle clairement défini.

L’interface graphique ne doit pas appeler directement l’API Home Assistant. Elle passe par une couche de service testable.

## Contrat de compatibilité MIDI — choix « both »

### À conserver sans changement de sémantique

- Les mappings et identifiants MIDI déjà enregistrés.
- Les banques, profils et affectations de contrôleurs.
- Le MIDI Learn et les paramètres de calibration.
- Les actions historiques d’allumage/extinction et de sélection de lampe.
- Les contrôles continus déjà utilisés : intensité, température de couleur, teinte, saturation et transitions, selon les capacités de chaque appareil.
- Les comportements de boutons et de faders, y compris les actions maintenues/relâchées lorsqu’elles existent.

Ne pas renommer ou supprimer les types d’action existants. Ajouter une couche d’adaptation plutôt que migrer brutalement les fichiers de mappings.

### Nouvelles fonctions à ajouter

Permettre à un pad/bouton MIDI de déclencher une scène Home Assistant (par exemple via `scene.turn_on`) ou un script explicitement configuré. La nouvelle action doit avoir son propre type/version de schéma et ne doit pas détourner un mapping historique.

Prévoir dans l’éditeur MIDI :
- sélection d’une scène/script Home Assistant ;
- affichage du nom et de l’identifiant d’entité ;
- test explicite de la commande ;
- état d’indisponibilité si Home Assistant est hors ligne ;
- possibilité de supprimer le nouveau mapping sans affecter les mappings legacy.

### Dégradation contrôlée

Si Home Assistant est indisponible, les anciennes actions doivent rester disponibles en mode legacy. Une nouvelle action liée à une scène HA doit afficher/consigner l’échec clairement, sans arrêter le traitement MIDI global.

## Migration des données

Créer un exporteur en lecture seule qui :
1. localise les configurations réellement utilisées par l’installation ;
2. en produit une copie horodatée ;
3. détecte le format et la version de chaque fichier ;
4. exporte appareils, noms, pièces, préférences, scènes/préréglages et associations d’interrupteurs dans un format neutre versionné ;
5. produit un rapport des éléments importables, ambigus ou non pris en charge ;
6. n’écrit jamais dans Home Assistant et ne modifie jamais les originaux lors de cette première étape.

Les emplacements déjà repérés dans le code ou les échanges doivent être confirmés sur la machine avant utilisation ; ne pas supposer qu’un chemin existe. Les fichiers de configuration utilisateur restent locaux et exclus de Git.

### Correspondance des données à étudier

| Donnée Ziskbit | Destination / traitement |
|---|---|
| Identifiants d’appareils Tuya | Associer aux entités HA correspondantes, sans supposer que les IDs sont identiques |
| Noms et pièces | Noms et zones/pièces HA |
| Luminosité, couleur, température | Capacités de l’entité lumière, avec conversion d’unités vérifiée |
| Préréglages et ambiances | Scènes HA ou scripts lorsque la sémantique correspond |
| Actions d’interrupteurs | Automatisations HA, en préservant simple/double/long appui |
| Associations Ambilight | Conserver dans Ziskbit tant que le support HA équivalent n’est pas validé |
| Appareils OpenRGB/PC | Garder dans leur moteur dédié si HA ne fournit pas une intégration équivalente |

Ne pas importer une fonction en prétendant qu’elle est équivalente si Home Assistant ou l’intégration de l’appareil ne l’expose pas.

## Phases et critères de validation

### Phase 0 — Audit et sauvegarde
- Cartographier les fichiers, structures, valeurs par défaut et chemins actifs.
- Ajouter des tests de lecture des configurations existantes.
- Définir un export de sauvegarde restaurable.
- Aucun changement fonctionnel.

**Acceptation :** inventaire documenté, sauvegarde vérifiée, aucun fichier original modifié.

### Phase 1 — Export neutre
- Exporter les données vers un format versionné.
- Produire un rapport de différences et de couverture.
- Détecter les doublons et les appareils non résolus.

**Acceptation :** export reproductible, secrets masqués, aucun import ni écriture.

### Phase 2 — Adaptateur Home Assistant
- Ajouter le client HA isolé et sa configuration locale.
- Tester disponibilité, authentification, liste d’entités, lecture d’état et commandes de base.
- Gérer les capacités réelles de chaque entité.

**Acceptation :** tests unitaires avec réponses simulées ; erreurs réseau/authentification gérées.

### Phase 3 — Pont MIDI rétrocompatible
- Garder le dispatcher historique et les schémas existants.
- Ajouter les actions de scènes/scripts HA.
- Tester chaque ancien type d’action et les nouveaux déclencheurs de scènes.
- Ajouter un mode legacy explicite et un basculement contrôlé.

**Acceptation :** jeux de mappings historiques inchangés passent les tests ; aucune réinitialisation de MIDI Learn ; les scènes HA fonctionnent indépendamment.

### Phase 4 — Essais en parallèle
- Pour cette passe, limiter strictement les essais à la **pièce Bureau** : une lampe Bureau et ses mappings associés.
- Ne tester une scène ou un script que s’il est strictement réservé au Bureau ; sinon le marquer non applicable.
- Ne pas tester les autres pièces, lampes, interrupteurs, préréglages ou mappings pendant cette passe.
- Ne pas faire de double écriture non maîtrisée et documenter les écarts.
- L’extension à d’autres pièces sera demandée séparément après validation.

**Acceptation :** checklist Bureau validée par l’utilisateur sur son installation réelle.

### Phase 5 — Basculement facultatif
Uniquement après accord explicite de l’utilisateur :
- activer HA comme moteur par défaut ;
- conserver le mode legacy et les sauvegardes pendant une période de retour arrière ;
- retirer le volet Éclairage seulement après une validation séparée et explicite.

**Sans cette validation, le volet Éclairage reste dans Ziskbit.**

## Plan de retour arrière

- Désactiver le routage Home Assistant.
- Réactiver le moteur legacy sans conversion des mappings MIDI.
- Restaurer uniquement depuis une sauvegarde vérifiée si une configuration locale a été modifiée.
- Conserver le rapport de migration pour corriger l’import sans recommencer l’audit.

## Tests attendus

- Lecture/écriture des configurations historiques sans perte de clés.
- Compatibilité des anciens mappings MIDI (allumage, extinction, variation et actions de bouton).
- Déclenchement d’une scène HA depuis un mapping MIDI dédié.
- Home Assistant indisponible : les fonctions legacy continuent de marcher.
- Aucun secret dans les logs, rapports exportés ou fichiers suivis par Git.
- Aucune suppression du volet Éclairage avant validation explicite.

## Prochaine étape de développement

Les **Phases 0, 1, 2 et 3** sont livrées, ainsi que le **panneau Home Assistant de la Phase 4**. La suite est la checklist d’essais en parallèle limitée à la **pièce Bureau**, avec ta validation. Ne pas remplacer le moteur Tuya, modifier les mappings MIDI existants, tester une autre pièce ou supprimer des interfaces avant validation.


## Phase 0 — premier lot livré

- `Ziskbit/apps/inventaire_eclairage.py` recense les emplacements explicitement identifiés dans le code : fichiers Tuya du profil utilisateur (dont `lampe_gui_config.json`, utilisé par le volet Éclairage), préférences et deck MIDI dans `%LOCALAPPDATA%\\Ziskbit`, ainsi que les JSON runtime connus dans `Ziskbit/apps`.
- L’outil ne charge aucun module métier, ne se connecte à aucun appareil et ne modifie aucun fichier source. Il copie les fichiers présents octet pour octet dans un dossier horodaté, puis vérifie les empreintes SHA-256 de la copie et de l’original.
- `manifest.json` (format version 2) contient uniquement les métadonnées de fichier, le statut de lecture JSON, le type racine et, pour les objets, le nombre de clés de premier niveau ; il ne recopie ni noms de clés ni valeurs de configuration, car certains fichiers sont indexés par des adresses IP ou des identifiants. Les copies brutes peuvent contenir des secrets : elles restent locales et ne doivent jamais être partagées ni commitées.
- Exécution sur le PC Ziskbit : `python Ziskbit/apps/inventaire_eclairage.py`. Par défaut, la sortie est sous `%LOCALAPPDATA%\\Ziskbit\\migration-home-assistant`.
- Tests : `python -m unittest discover -s tests -p test_inventaire_eclairage.py`.

Cette première livraison constitue un inventaire des chemins documentés, pas encore la preuve que chaque fichier est utilisé sur chaque installation. Les fichiers absents sont signalés et les chemins devront être confirmés sur la machine d’exécution.

## Phase 1 — export neutre livré

- `Ziskbit/apps/export_eclairage.py` lit les configurations présentes sans charger les moteurs Tuya/MIDI et sans accès réseau.
- `export.json` contient un format versionné avec des identifiants neutres `app-xxx` et `inter-xxx`, les pièces/étages, les appareils, les interrupteurs, les mappings MIDI, les préférences et Ambilight.
- Les identifiants Tuya, clés, adresses IP, chemins, URL, commandes et arguments libres des actions MIDI ne sont pas copiés. Les détails non nécessaires sont masqués ; les références de lampes sont résolues en IDs neutres.
- `rapport.json` donne les comptages, les sources et empreintes, les doublons, les appareils non résolus, les références MIDI non résolues et les détails masqués.
- Exécution : `python Ziskbit/apps/export_eclairage.py`. La sortie par défaut est `%LOCALAPPDATA%\\Ziskbit\\migration-home-assistant/export-<horodatage>`.
- Tests : `python -m unittest discover -s tests -p 'test_*eclairage.py'`. Les originaux sont vérifiés par empreintes avant/après et ne sont jamais réécrits.

## Phase 2 — adaptateur Home Assistant livré

- `Ziskbit/apps/home_assistant_client.py` est un client REST isolé, sans import des moteurs Tuya/MIDI et sans dépendance externe.
- Configuration locale uniquement : `%LOCALAPPDATA%\\Ziskbit\\home-assistant.json` avec `url`, `token` et `timeout`. Le fichier est exclu de Git et ne doit jamais être commité ou partagé.
- Le client couvre la disponibilité, l’authentification Bearer, `/api/states`, la lecture d’une entité, `/api/services`, les scènes, les scripts, les capacités génériques et les appels de services.
- Les erreurs 401/403 sont des erreurs d’authentification ; les erreurs réseau et HTTP 502/503/504 alimentent un circuit temporaire. `reconnect()` réinitialise ce circuit et refait un test.
- Les messages d’erreur ne contiennent ni jeton ni réponse brute. Les tests utilisent un transport simulé et ne contactent pas de serveur réel.
- Exécution de contrôle : `python Ziskbit/apps/home_assistant_client.py --action check` ; listes avec `--action scenes` ou `--action scripts`.
- Tests : `python -m unittest discover -s tests -p 'test_home_assistant_client.py'`. Aucun test sur un vrai Home Assistant n’est prétendu : seule la simulation est validée ici.

## Phase 3 — pont MIDI rétrocompatible livré

- `Ziskbit/apps/midi_ha_bridge.py` ajoute les types `home_assistant_scene`, `home_assistant_script` et `home_assistant_service` sans renommer ni convertir les anciens types.
- Les modes sont `legacy`, `home_assistant` et `mirror`. Le mode par défaut en l’absence de configuration est `legacy`.
- Les anciennes actions `lampe` ne sont traduites en HA que pour des commandes discrètes `onoff`/`luminosite`, avec sélection explicite, correspondances HA complètes et toggle limité à une entité. Les faders continus, sélections globales/partielles et autres paramètres restent en legacy.
- En mode `home_assistant`, un repli legacy n’a lieu qu’avant l’envoi HA. Après l’envoi, aucune seconde commande legacy n’est faite pour éviter une double exécution ambiguë.
- Le mode `mirror` exige `"mirror": true` en booléen sur l’action `lampe` ; sinon legacy seul. Il ne s’active jamais pour les faders continus et doit être validé séparément.
- L’éditeur MIDI propose les trois nouvelles actions, le sélecteur de mode et la case mirror avancée. Les champs `cible` et `args` existants sont réutilisés : JSON pour les options, variables ou données de service.
- La configuration `midi.mode` et `midi.lampes` est dans `%LOCALAPPDATA%\\Ziskbit\\home-assistant.json`, jamais dans Git. Les mappings et le MIDI Learn existant ne sont pas réinitialisés.
- Tests : `python -m unittest discover -s tests -p 'test_*.py'`, dont les tests du pont et l’intégration du dispatcher avec configuration temporaire. Aucun test matériel MIDI ou serveur HA réel n’est prétendu.

## Phase 4 — panneau Home Assistant et essais manuels

- `Ziskbit/apps/home_assistant_gui.py` fournit le volet `Ziskbit · Home Assistant` dans un thème sombre avec halos animés très lentement, avec les onglets **Connexion**, **Lampes**, **Bureau** et **Scènes** et une navigation basse inspirée d’iOS. La version simplifiée utilise des cartes et boutons **Glass HD**, des tuiles de synthèse et un graphique de répartition des entités ; l’onglet **Scripts/JSON** est masqué. Deux dispositions maximisées sont disponibles : **Vertical** (cartes empilées et défilement) et **WQHD** (cartes Lampes et vue Bureau en deux colonnes), avec détection automatique de l’orientation et choix manuel.
- L’onglet **Connexion** permet de saisir l’URL et le jeton localement, avec saisie masquée. **Enregistrer et tester** crée une sauvegarde `.bak` horodatée, conserve les réglages MIDI et réinitialise le client avant le test. Le jeton existant n’est jamais recopié dans le formulaire ou les logs.
- L’onglet **Bureau** est en lecture seule : grande tuile avec jauge circulaire, état actuel, pourcentage d’intensité et courbe des 24 dernières heures à partir de `/api/history/period`. En WQHD, la tuile et le graphique sont côte à côte ; en vertical, ils sont empilés avec défilement. Seule l’entité Bureau saisie est lue ; aucune donnée inconnue n’est inventée et aucun autre attribut n’est affiché.
- La carte **Home Assistant** du panneau de bureau ouvre ce volet via `apps/launch.py`. Le picto animé `home_assistant` est dédié afin de ne pas réutiliser ni écraser le picto Éclairage.
- L’onglet **Lampes** reproduce les commandes HA équivalentes au volet Éclairage : cartes par lampe et pièce, lampes reliées affichées en premier, allumage/extinction, luminosité, température de couleur et couleur selon les capacités réellement exposées, palette de teintes et couleur personnalisée, scènes HA et commandes groupées sur la vue filtrée ; une confirmation est demandée si la vue contient toutes les pièces. Les lampes Ziskbit sans correspondance restent clairement « à relier » ; seule une correspondance exacte nom + identifiant est active automatiquement, et toute suggestion dont le nom diffère exige un lien explicite. Les liens sont stockés dans `%LOCALAPPDATA%\Ziskbit\home-assistant-lampes.json`, avec sauvegarde avant modification, sans toucher aux originaux Tuya.
- Les fonctions propres à Tuya/OpenRGB (ajout/suppression d’appareils, conversion local/cloud, surveillance des interrupteurs, Ambilight et modes musique/minuteur) restent dans l’ancien volet Éclairage ; elles ne sont pas simulées dans le panneau HA. Le client conserve la prise en charge des scripts pour la suite, mais l’onglet Scripts/JSON est masqué. Le moteur Tuya, le volet Éclairage et les mappings MIDI ne sont pas modifiés.
- Les tests automatiques du panneau sont simulés. Les essais sur le vrai serveur HA restent limités à la **pièce Bureau** pour cette passe ; aucune autre pièce n’est testée.
- La checklist Bureau est dans [`TESTS-MANUELS-HOME-ASSISTANT.md`](TESTS-MANUELS-HOME-ASSISTANT.md). Commencer en `legacy`, sans `mirror`, sans modifier les mappings ou le MIDI Learn.
- La Phase 5, l’extension à d’autres pièces et toute suppression du volet Éclairage restent soumises à ta validation explicite.

## Import local depuis Ziskbit

- `Ziskbit/apps/import_eclairage.py` réutilise l’export neutre Phase 1 pour produire `import.json` et `rapport-import.json` dans un nouveau dossier `export-<horodatage>` sous `%LOCALAPPDATA%\\Ziskbit\\migration-home-assistant`.
- Le plan réutilise les noms, pièces, types et mappings neutres existants. Il propose des `entity_id` HA seulement comme suggestions ; sans connexion HA, aucune correspondance réelle n’est affirmée.
- Avec `--ha` ou le bouton **Importer mes lampes Ziskbit** du volet, le client lit les entités HA en lecture seule pour rapprocher les noms. Il ne crée aucune entité, scène, automatisation ou mapping et ne modifie aucun fichier source.
- Les commandes continues, les sélections incomplètes et les toggles multi-entités restent en `legacy`. Seuls les cas discrets parfaitement résolus peuvent recevoir une proposition HA.
- La sous-sélection `phase4` est limitée à la pièce **Bureau**. Les autres appareils restent dans le plan neutre pour une extension ultérieure, sans essai pendant cette passe.
- Commande locale : `python Ziskbit/apps/import_eclairage.py` ; avec lecture HA optionnelle : `python Ziskbit/apps/import_eclairage.py --ha`. Les originaux et les mappings MIDI restent inchangés.
