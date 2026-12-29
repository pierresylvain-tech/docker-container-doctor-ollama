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

LLM_PROVIDER = os.getenv("LLM_PROVIDER", "ollama").lower()  # "ollama" ou "claude"
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://ollama:11434/api/generate")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3.2:3b")
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "claude-sonnet-4-20250514")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")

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


def build_prompt(name: str, logs: str, keywords: list[str]) -> str:
    return f"""Tu es un expert DevOps. Analyse ces logs Docker et réponds UNIQUEMENT en JSON valide (sans markdown).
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


def diagnose_with_ollama(prompt: str) -> dict | None:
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


def diagnose_with_claude(prompt: str) -> dict | None:
    if not ANTHROPIC_API_KEY:
        log.error("ANTHROPIC_API_KEY manquante pour LLM_PROVIDER=claude")
        return None
    try:
        from anthropic import Anthropic
        ai = Anthropic(api_key=ANTHROPIC_API_KEY)
        message = ai.messages.create(
            model=CLAUDE_MODEL,
            max_tokens=400,
            messages=[{"role": "user", "content": prompt}],
        )
        text = message.content[0].text
        start, end = text.find("{"), text.rfind("}") + 1
        return json.loads(text[start:end]) if start >= 0 and end > start else None
    except Exception as e:
        log.error(f"Erreur Claude: {e}")
        return None


def diagnose(name: str, logs: str, keywords: list[str]) -> dict | None:
    prompt = build_prompt(name, logs, keywords)
    if LLM_PROVIDER == "claude":
        return diagnose_with_claude(prompt)
    return diagnose_with_ollama(prompt)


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
        f"**Container Doctor ({LLM_PROVIDER.upper()}) — `{name}`**\n"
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
    model = CLAUDE_MODEL if LLM_PROVIDER == "claude" else OLLAMA_MODEL
    log.info(f"Container Doctor démarré | Provider: {LLM_PROVIDER} | Modèle: {model} | Cibles: {TARGETS}")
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

            log.info(f"Erreur détectée sur {name} ({found}). Diagnostic {LLM_PROVIDER} en cours...")
            diagnosis = diagnose(name, logs, found)
            if diagnosis:
                log.info(f"Diagnostic: {diagnosis}")
                restarted = try_restart(name, diagnosis)
                notify_discord(name, diagnosis, restarted)

        time.sleep(CHECK_INTERVAL)


if __name__ == "__main__":
    main()
