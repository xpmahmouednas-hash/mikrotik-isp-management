"""Local RouterOS-to-cloud sync agent; run this on a machine that can reach MikroTik."""
import logging
import os
import time
from dataclasses import dataclass

import requests

from router_api import RouterOSApi

log = logging.getLogger("mikrotik_agent")
DEFAULT_CLOUD_SYNC_URL = "https://MahmoudNAS.pythonanywhere.com/api/sync/mikrotik"


@dataclass(frozen=True)
class AgentSettings:
    cloud_sync_url: str
    sync_token: str
    sync_interval: int
    mikrotik_host: str
    mikrotik_port: int
    mikrotik_user: str
    mikrotik_password: str
    mikrotik_use_ssl: bool


def _env_bool(name, default="false"):
    value = os.environ.get(name, default).strip().lower()
    if value not in {"1", "true", "yes", "on", "0", "false", "no", "off"}:
        raise ValueError(f"{name} must be a boolean value")
    return value in {"1", "true", "yes", "on"}


def load_settings():
    token = os.environ.get("SYNC_TOKEN", "").strip()
    if not token:
        raise RuntimeError("SYNC_TOKEN is required; set it in the agent environment.")
    try:
        interval = int(os.environ.get("SYNC_INTERVAL", "60"))
        port = int(os.environ.get("MIKROTIK_DEFAULT_PORT", "8728"))
    except ValueError as exc:
        raise ValueError("SYNC_INTERVAL and MIKROTIK_DEFAULT_PORT must be integers") from exc
    if interval < 1:
        raise ValueError("SYNC_INTERVAL must be at least 1 second")
    if not 1 <= port <= 65535:
        raise ValueError("MIKROTIK_DEFAULT_PORT must be between 1 and 65535")

    return AgentSettings(
        cloud_sync_url=os.environ.get("CLOUD_SYNC_URL", DEFAULT_CLOUD_SYNC_URL).strip(),
        sync_token=token,
        sync_interval=interval,
        mikrotik_host=os.environ.get("MIKROTIK_HOST", "192.168.1.5").strip(),
        mikrotik_port=port,
        mikrotik_user=os.environ.get("MIKROTIK_USER", "admin"),
        mikrotik_password=os.environ.get("MIKROTIK_PASS", ""),
        mikrotik_use_ssl=_env_bool("MIKROTIK_USE_SSL"),
    )


def normalize_rows(result):
    """Normalize RouterOS replies returned as lists or common wrapper dicts."""
    if isinstance(result, list):
        return result
    if isinstance(result, dict):
        for key in ("rows", "data"):
            nested = result.get(key)
            if isinstance(nested, list):
                return nested
            if isinstance(nested, dict):
                return [nested]
        return [result]
    return []


def collect_snapshot(api):
    resources_rows = normalize_rows(api.talk("/system/resource/print"))
    return {
        "resources": resources_rows[0] if resources_rows and isinstance(resources_rows[0], dict) else {},
        "active_users": normalize_rows(api.talk("/ip/hotspot/active/print")),
        "profiles": normalize_rows(api.talk("/ip/hotspot/user/profile/print")),
    }


def sync_once(settings, api_factory=RouterOSApi, post=requests.post):
    api = api_factory(
        settings.mikrotik_host,
        port=settings.mikrotik_port,
        use_ssl=settings.mikrotik_use_ssl,
    )
    try:
        api.connect()
        api.login(settings.mikrotik_user, settings.mikrotik_password)
        snapshot = collect_snapshot(api)
        response = post(
            settings.cloud_sync_url,
            json=snapshot,
            headers={"Authorization": f"Bearer {settings.sync_token}"},
            timeout=15,
        )
        response.raise_for_status()
        log.info(
            "Snapshot sent: active_users=%d profiles=%d",
            len(snapshot["active_users"]),
            len(snapshot["profiles"]),
        )
        return snapshot
    finally:
        api.close()


def run_agent(settings=None):
    settings = settings or load_settings()
    log.info("Starting MikroTik sync agent; interval=%s seconds", settings.sync_interval)
    while True:
        try:
            sync_once(settings)
        except Exception:
            log.exception("MikroTik sync cycle failed")
        time.sleep(settings.sync_interval)


def main():
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    run_agent(load_settings())


if __name__ == "__main__":
    main()
