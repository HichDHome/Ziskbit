# Tests manuels Phase 4 — Ziskbit × Home Assistant

Ces essais se font sur l’installation réelle. Les tests automatiques du dépôt utilisent des réponses simulées : ils ne prouvent ni la connexion à ton serveur Home Assistant, ni le fonctionnement de tes contrôleurs MIDI.

## Sécurité avant de commencer

- Commencer en mode `legacy`, sans `mirror`.
- Choisir une lampe et une scène non critiques.
- Ne pas modifier les mappings MIDI existants, les banques, les profils ou le MIDI Learn pendant cette passe.
- Ne pas désactiver ni supprimer le volet Éclairage.
- Ne jamais coller le jeton Home Assistant dans le chat, un ticket ou Git. La configuration reste dans `%LOCALAPPDATA%\Ziskbit\home-assistant.json`.
- Si une commande semble avoir été envoyée mais que le réseau a échoué, ne pas la rejouer automatiquement : vérifier l’état réel avant toute nouvelle commande.

## Prérequis

1. Home Assistant est démarré et accessible depuis le PC.
2. Le fichier local `%LOCALAPPDATA%\Ziskbit\home-assistant.json` contient `url`, `token` et `timeout`, avec `midi.mode` égal à `legacy` pour le premier essai.
3. La version de Ziskbit contient le client Phase 2, le pont MIDI Phase 3 et le panneau Home Assistant Phase 4.
4. Prévoir une lampe test, une scène test et, si disponible, un script test sans effet critique.

## Checklist

| # | Essai | Résultat attendu | Résultat / observation |
|---|---|---|---|
| 1 | Ouvrir la carte **Home Assistant** du panneau de bureau, ou lancer `python Ziskbit/apps/home_assistant_gui.py`. | La fenêtre `Ziskbit · Home Assistant` s’ouvre avec les onglets États, Scènes et Scripts. | |
| 2 | Cliquer sur **Tester la connexion** puis **Actualiser les données**. | La connexion est confirmée et les entités sont listées, sans afficher le jeton. | |
| 3 | Dans **États**, filtrer par une lampe test. | Son `entity_id` et son état sont lisibles ; les attributs techniques ne sont pas affichés. | |
| 4 | Dans **Scènes**, activer la scène test depuis le panneau. | La scène est demandée une seule fois et son effet est visible dans Home Assistant. | |
| 5 | Dans **Scripts**, exécuter le script test avec `{}` puis, si le script l’accepte, avec des variables JSON simples. | Le script est demandé une seule fois ; une JSON invalide est refusée sans appel réseau. | |
| 6 | En mode `legacy`, piloter la lampe test depuis l’ancien volet Éclairage. | Allumage, extinction et luminosité conservent leur comportement historique. | |
| 7 | Déclencher un ancien mapping MIDI `lampe` discret. | L’action historique fonctionne comme avant, sans double commande. | |
| 8 | Tester un interrupteur existant : clic simple, double-clic et appui long si configurés. | Les associations historiques sont inchangées. | |
| 9 | Tester un fader ou un potentiomètre continu existant. | La commande continue reste en legacy et ne déclenche pas de scène ou de service HA. | |
| 10 | Parcourir les banques et profils MIDI ; activer le MIDI Learn puis l’annuler sans enregistrer. | Les mappings, banques et profils existants restent intacts. | |
| 11 | Si une nouvelle action HA est déjà présente dans un mapping dédié non critique, la déclencher une fois. | La scène, le script ou le service HA est appelé une seule fois. Ne pas créer ou modifier de mapping pendant cette passe. | |
| 12 | Avec ton accord, simuler une indisponibilité de Home Assistant sans modifier les mappings. | Les commandes legacy continuent ; une erreur HA est visible et aucune double commande legacy n’est rejouée après un envoi ambigu. | |
| 13 | Redémarrer Ziskbit puis Home Assistant. | Le panneau se reconnecte et les mappings historiques restent fonctionnels. | |

## Critères de validation

- [ ] Le panneau HA lit les états, les scènes et les scripts sur le vrai serveur.
- [ ] Les scènes et scripts testés agissent une seule fois.
- [ ] Les anciennes commandes Éclairage et MIDI restent fonctionnelles en `legacy`.
- [ ] Les faders continus ne sont pas traduits en commandes HA.
- [ ] Aucun mapping, profil, banque ou MIDI Learn n’a été modifié.
- [ ] Le comportement en cas d’indisponibilité HA est compris et sans double commande involontaire.
- [ ] Les écarts observés sont notés ci-dessus, sans jeton ni donnée sensible.

## Suite

Envoyer les observations en masquant le jeton, les adresses privées et les identifiants. La Phase 5 — bascule facultative vers Home Assistant — ne doit commencer qu’après ta validation explicite. La suppression ou la désactivation du volet Éclairage demande une validation séparée.
