# Container Doctor (Docker + Ollama / Claude)

Agent IA léger qui surveille les logs de vos conteneurs Docker, détecte les erreurs, génère un **diagnostic structuré en JSON**, redémarre automatiquement les services si cela est sûr (avec limite anti-boucle) et envoie des alertes sur **Discord**.

Pensé pour être **100 % gratuit et local** avec **Ollama** (idéal pour apprendre, tester et garder ses logs sur son serveur), tout en étant prêt pour la production grâce à un **mode hybride compatible Claude (Anthropic)**.

---

## Fonctionnalités

- **Surveillance continue** des logs Docker via le SDK Python `docker`.
- **Détection ciblée** de mots-clés d'erreur (`error`, `exception`, `traceback`, `fatal`, `panic`, `oomkiller`, `connection refused`).
- **Diagnostic IA structuré (JSON)** : cause probable, sévérité, correctif suggéré et évaluation de la sécurité d'un redémarrage (`auto_restart_safe`).
- **Architecture hybride** : basculez entre **Ollama** (local) et **Claude** (API Anthropic) via une simple variable `LLM_PROVIDER`.
- **Garde-fou anti-boucle** : limite de redémarrages par heure (`MAX_RESTARTS_PER_HOUR`).
- **Alertes Discord** via webhook.

---

## Prérequis

- Docker et Docker Compose installés.
- *(Optionnel)* Une clé API Anthropic uniquement si vous utilisez `LLM_PROVIDER=claude`.
- *(Optionnel)* Une URL de webhook Discord pour recevoir les notifications.

---

## Installation et démarrage rapide

1. **Cloner le dépôt**
   ```bash
   git clone [https://github.com/](https://github.com/)<ton-utilisateur>/docker-container-doctor-ollama.git
   cd docker-container-doctor-ollama
