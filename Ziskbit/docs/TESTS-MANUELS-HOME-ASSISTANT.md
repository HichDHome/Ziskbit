# Tests manuels Phase 4 — Ziskbit × Home Assistant

> **Périmètre de cette passe : pièce Bureau uniquement.** Ne teste aucune autre pièce, lampe, scène, script ou automatisation. L’extension à d’autres pièces viendra plus tard, après validation explicite.

Ces essais se font sur l’installation réelle. Les tests automatiques du dépôt utilisent des réponses simulées : ils ne prouvent ni la connexion à ton serveur Home Assistant, ni le fonctionnement de tes contrôleurs MIDI.

## Sécurité avant de commencer

- Commencer en mode `legacy`, sans `mirror`.
- Ne travailler que sur une lampe et, si disponible, une scène ou un script strictement associés à la pièce **Bureau**.
- Ne pas modifier les mappings MIDI existants, les banques, les profils ou le MIDI Learn pendant cette passe.
- Ne pas désactiver ni supprimer le volet Éclairage.
- Ne jamais coller le jeton Home Assistant dans le chat, un ticket ou Git. Le formulaire du volet le saisit localement et le masque.
- Si une commande semble avoir été envoyée mais que le réseau a échoué, ne pas la rejouer automatiquement : vérifier l’état réel de la lampe Bureau avant toute nouvelle commande.

## Prérequis

1. Home Assistant est démarré et accessible depuis le PC.
2. Prévoir l’identifiant exact d’une lampe de la pièce Bureau et, facultativement, une scène ou un script Bureau non critique.
3. La version de Ziskbit contient le client Phase 2, le pont MIDI Phase 3 et le panneau Home Assistant Phase 4 refondu.
4. Ne pas utiliser une scène ou un script susceptible d’agir sur une autre pièce.

## Checklist Bureau

| # | Essai Bureau | Résultat attendu | Résultat / observation |
|---|---|---|---|
| 1 | Ouvrir la carte **Home Assistant** du panneau de bureau, ou lancer `python Ziskbit/apps/home_assistant_gui.py`. | Le volet Glass HD s’ouvre avec les onglets Connexion, Lampes, Bureau et Scènes, des cartes de lampes, des tuiles de synthèse et un graphique de répartition, sans onglet Scripts/JSON, avec la navigation basse. Le mode Auto, Vertical ou WQHD est maximisé ; si la configuration est absente, l’onglet Connexion est affiché. | |
| 2 | Dans **Connexion**, renseigner l’URL racine et le jeton localement, puis cliquer **Enregistrer et tester**. Laisser le jeton vide pour conserver l’existant. | La configuration est enregistrée, une copie `.bak` est créée et le test ne modifie aucun équipement. Le jeton reste masqué. | |
| 3 bis | Dans **Connexion**, cliquer **Importer mes lampes Ziskbit**. Ne pas réassigner les lampes ou mappings manuellement. | Le plan local est produit avec tes lampes, pièces et mappings ; les originaux restent inchangés et les suggestions HA ne sont pas présentées comme des entités créées. | |
| 3 | Dans **Lampes**, choisir la pièce **Bureau** et vérifier la carte de la lampe. Si elle est « à relier », choisir seulement son entité `light.*` Bureau existante et cliquer **Relier**. | Le nom, la pièce, l’`entity_id` et l’état sont lisibles ; une suggestion dont le nom diffère ne commande rien et aucun attribut sensible n’est affiché. Ne pas piloter une autre entité. | |
| 3 ter | Si une lampe Bureau est reliée, avec ton accord explicite pour une commande réelle, tester allumage/extinction, luminosité puis température/couleur si HA les expose. | Une seule commande est envoyée par action ; les réglages non exposés sont signalés et aucune autre pièce n’est commandée. | |
| 4 | Dans **Bureau**, saisir l’identifiant exact de la lampe Bureau puis cliquer **Charger l’historique**. | La grande tuile Bureau, la jauge circulaire, l’état actuel et la courbe 24 h sont affichés avec des données réelles ; en vertical, le défilement donne accès au graphique. Si l’historique est vide, un message clair l’indique sans créer de points fictifs. | |
| 5 | En mode `legacy`, piloter uniquement la lampe Bureau depuis l’ancien volet Éclairage. | Allumage, extinction et luminosité conservent leur comportement historique. | |
| 6 | Si une scène strictement Bureau existe, l’activer depuis **Scènes**. Sinon, marquer « non applicable » sans choisir une autre scène. | La scène Bureau est demandée une seule fois et n’agit que sur le Bureau. | |
| 7 | Ne pas utiliser l’ancien éditeur JSON de scripts dans ce panneau simplifié. | L’onglet **Scripts** est masqué ; les scripts HA restent disponibles dans le client pour la suite, sans action manuelle dans cette passe. | Non applicable |
| 8 | Déclencher uniquement l’ancien mapping MIDI associé à la lampe Bureau. | L’action historique fonctionne comme avant, sans double commande. | |
| 9 | Tester uniquement le fader ou potentiomètre continu associé au Bureau. | La commande continue reste en legacy et ne déclenche pas de scène ou de service HA. | |
| 10 | Activer le MIDI Learn puis l’annuler sans enregistrer. Ne pas tester les mappings d’autres pièces. | Les mappings, banques et profils existants restent intacts. | |
| 11 | Avec ton accord, simuler une indisponibilité de Home Assistant sans modifier les mappings. | La commande legacy du Bureau continue ; aucune double commande legacy n’est rejouée après un envoi ambigu. | |
| 12 | Redémarrer Ziskbit puis Home Assistant. | Le panneau se reconnecte et seule la lampe Bureau reste testée. | |

## Critères de validation

- [ ] L’import local Ziskbit a été produit sans réassignation manuelle et les originaux sont inchangés.
- [ ] Le formulaire Connexion permet de configurer et tester HA sans exposer le jeton.
- [ ] Une sauvegarde `.bak` est créée avant chaque modification de configuration.
- [ ] Le panneau lit les lampes et, si disponibles, les scènes strictement Bureau, avec des cartes Glass HD et un graphique de répartition.
- [ ] Les lampes sans correspondance restent « à relier » ; seule une correspondance exacte nom + identifiant est active automatiquement ; toute autre suggestion exige un lien explicite et les liens locaux sont sauvegardés.
- [ ] L’onglet Bureau affiche l’état, le pourcentage et la courbe 24 h avec des données réelles, ou un message clair si l’historique est indisponible.
- [ ] Les dispositions Vertical et WQHD sont utilisables en maximisé, avec navigation basse et contenu accessible.
- [ ] Les scènes testées agissent une seule fois et uniquement sur le Bureau ; aucun script JSON n’est exposé dans le panneau simplifié.
- [ ] Les anciennes commandes Éclairage et MIDI du Bureau restent fonctionnelles en `legacy`.
- [ ] Les faders continus du Bureau ne sont pas traduits en commandes HA.
- [ ] Aucun mapping, profil, banque ou MIDI Learn n’a été modifié.
- [ ] Aucune autre pièce n’a été testée ou commandée.
- [ ] Les écarts observés sont notés ci-dessus, sans jeton ni donnée sensible.

## Suite

Envoyer les observations en masquant le jeton, les adresses privées et les identifiants. Ne pas étendre les essais à une autre pièce sans ta demande explicite. La Phase 5 — bascule facultative vers Home Assistant — ne doit commencer qu’après ta validation. La suppression ou la désactivation du volet Éclairage demande une validation séparée.
