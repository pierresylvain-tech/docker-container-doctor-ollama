import os
import json
import time
import logging
from datetime import datetime, timedelta
from collections import defaultdict
import docker
import requests

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("container-doctor")

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://ollama:11434/api/generate")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3.2:3b")
TARGETS = [c.strip() for c in os.getenv("TARGET_CONTAINERS", "").split(",") if c.strip()]
CHECK_INTERVAL = int(os.getenv("CHECK_INTERVAL", "30"))
LOG_LINES = int(os.getenv("LOG_LINES", "50"))
AUTO_FIX = os.getenv("AUTO_FIX", "true").lower() == "true"
MAX_RESTARTS = int(os.getenv("MAX_RESTARTS_PER_HOUR", "3"))
DISCORD_WEBHOOK = os.getenv("DISCORD_WEBHOOK_URL", "")

ERROR_KEYWORDS = ("error", "exception", "traceback", "fatal", "panic", "oomkiller", "connection refused")

client = docker.from_env()
last_seen_hash = {}
restart_history = defaultdict(list)


def get_logs(name: str) -> str | None:
    try:
        container = client.containers.get(name)
        return container.logs(tail=LOG_LINES, timestamps=True).decode("utf-8", errors="replace")
    except Exception as e:
        log.warning(f"Impossible de lire les logs de {name}: {e}")
        return None


def detect_errors(logs: str) -> list[str]:
    lower = logs.lower()
    return [kw for kw in ERROR_KEYWORDS if kw in lower]


def diagnose_with_ollama(name: str, logs: str, keywords: list[str]) -> dict | None:
    prompt = f"""Tu es un expert DevOps. Analyse ces logs Docker et réponds UNIQUEMENT en JSON valide.
Conteneur: {name}
Mots-clés détectés: {', '.join(keywords)}
Logs récents:
{logs}

Format JSON attendu:
{{
  "root_cause": "une phrase claire sur la cause",
  "severity": "low|medium|high",
  "suggested_fix": "action corrective concrète",
  "auto_restart_safe": true
}}"""
    try:
        resp = requests.post(
            OLLAMA_URL,
            json={
                "model": OLLAMA_MODEL,
                "prompt": prompt,
                "format": "json",
                "stream": False,
            },
            timeout=90,
        )
        resp.raise_for_status()
        return json.loads(resp.json().get("response", "{}"))
    except Exception as e:
        log.error(f"Erreur Ollama: {e}")
        return None


def try_restart(name: str, diagnosis: dict) -> bool:
    if not AUTO_FIX or not diagnosis.get("auto_restart_safe"):
        return False

    one_hour_ago = datetime.now() - timedelta(hours=1)
    restart_history[name] = [t for t in restart_history[name] if t > one_hour_ago]
    if len(restart_history[name]) >= MAX_RESTARTS:
        log.warning(f"Limite atteinte ({MAX_RESTARTS}/h) pour {name}. Intervention manuelle requise.")
        return False

    try:
        container = client.containers.get(name)
        container.restart(timeout=20)
        restart_history[name].append(datetime.now())
        log.info(f"Conteneur {name} redémarré automatiquement.")
        return True
    except Exception as e:
        log.error(f"Échec du redémarrage de {name}: {e}")
        return False


def notify_discord(name: str, diagnosis: dict, restarted: bool):
    if not DISCORD_WEBHOOK:
        return
    status = "Redémarré automatiquement" if restarted else "Intervention manuelle recommandée"
    content = (
        f"**Container Doctor — `{name}`**\n"
        f"**Sévérité :** `{diagnosis.get('severity', 'unknown')}`\n"
        f"**Cause :** {diagnosis.get('root_cause', 'N/A')}\n"
        f"**Correctif :** {diagnosis.get('suggested_fix', 'N/A')}\n"
        f"**Action :** {status}"
    )
    try:
        requests.post(DISCORD_WEBHOOK, json={"content": content}, timeout=10)
    except Exception as e:
        log.warning(f"Notification Discord échouée: {e}")


def main():
    log.info(f"Container Doctor démarré. Cibles: {TARGETS} | Modèle: {OLLAMA_MODEL}")
    while True:
        for name in TARGETS:
            logs = get_logs(name)
            if not logs:
                continue
            found = detect_errors(logs)
            if not found:
                continue

            log_hash = hash(logs[-250:])
            if last_seen_hash.get(name) == log_hash:
                continue
            last_seen_hash[name] = log_hash

            log.info(f"Erreur détectée sur {name} ({found}). Diagnostic Ollama en cours...")
            diagnosis = diagnose_with_ollama(name, logs, found)
            if diagnosis:
                log.info(f"Diagnostic: {diagnosis}")
                restarted = try_restart(name, diagnosis)
                notify_discord(name, diagnosis, restarted)

        time.sleep(CHECK_INTERVAL)


if __name__ == "__main__":
    main()
