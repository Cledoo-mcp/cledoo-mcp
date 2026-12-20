# Journal des changements

Ce qui part en production, le plus récent en haut. Lu chaque matin par HootHoot (tableau de suivi de Vincent) pour voir ce qui a été livré depuis la veille et le comparer aux tâches du prompt Product Owner.

**Règle : chaque pull request ajoute sa ligne ici**, sous la date du jour (`## AAAA-MM-JJ`, section créée si absente), dans le même commit que le changement :

```
- Ce qui change pour le visiteur ou l'utilisateur, en une phrase (#numéro de PR)
- … · HootHoot : <début de la tâche du prompt à laquelle la ligne répond>
```

La mention `HootHoot :` ne s'ajoute que si la PR répond à une tâche du prompt. Une ligne dit ce qui change, pas comment c'est codé.
Branches `18.0`, `19.0` et `20.0` : une même ligne vaut pour toutes sauf mention. Une version publiée sur l'Odoo Apps Store prend aussi sa ligne `## <version> (AAAA-MM-JJ)`.

## 2026-12-20
- La page de consentement OAuth ne plante plus (erreur 500) quand l'app Site web est installée : claude.ai peut terminer la connexion (#…)

## 2026-12-07
- Branche `20.0` : le module s'installe et fonctionne sur Odoo 20 Community (417 tests verts sur 18, 19 et 20) ; sur Odoo 20 Enterprise, il est déclaré incompatible avec le serveur MCP d'Odoo (`ai_mcp`) et reste éteint s'il le trouve · HootHoot : version pour Odoo 20 du module
- Le badge « MCP » des messages du chatter fonctionne aussi sur Odoo 20

## 2026-12-03
- Manifeste : site web vers cledoo.com avec UTM ; la fiche du Store liste les 18 outils (branche store-utm, à pousser)

## 2026-12-01
- Fiche du Store : le module est gratuit, l'adresse du code source est donnée ; note d'état du projet retirée du manifeste et de la fiche

## 2026-11-29
- README : note d'état du projet retirée

## 2.0.0 (2026-11-28)
- Couche de gouvernance intégrée au module, tout passe sous LGPL-3, plus de module payant ni de télémétrie
