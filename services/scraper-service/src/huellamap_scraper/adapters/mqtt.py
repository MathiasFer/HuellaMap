"""Sends the state of a run to MQTT (HM-70). It is only telemetry: a broker that fails never stops a collection."""
import json
import logging
import ssl
import threading
import time
from datetime import datetime, timezone
from urllib.parse import unquote, urlsplit
from uuid import UUID

import paho.mqtt.client as mqtt

from ..application.ports import RunProgress

log = logging.getLogger(__name__)
CLOSE_SECONDS = 5


class MqttTelemetry:
    """Each message stays in the broker (retained), so a monitor that starts later reads the last state."""

    def __init__(self, url: str, run_id: UUID, heartbeat_seconds: float | None = 30):
        address = urlsplit(url)
        self._topic, self._run_id, self._interval = address.path.strip("/"), run_id, heartbeat_seconds
        self._host, self._port = address.hostname, address.port or 8883
        self._client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"scraper-{run_id}", protocol=mqtt.MQTTv5)
        self._client.username_pw_set(unquote(address.username or ""), unquote(address.password or ""))
        if address.scheme == "mqtts":
            self._client.tls_set_context(ssl.create_default_context())
        # The library refuses to wait for a message that was queued before the first connection, so the answers are kept here.
        self._confirmed: set[int] = set()
        self._client.on_publish = lambda _client, _data, mid, reason, _properties: None if reason.is_failure else self._confirmed.add(mid)
        self._stopped, self._last, self._finished = threading.Event(), RunProgress(), False

    def __enter__(self) -> "MqttTelemetry":
        self._client.connect_async(self._host, self._port, keepalive=30)
        self._client.loop_start()
        if self._interval is not None:
            threading.Thread(target=self._heartbeats, daemon=True).start()
        return self

    def __exit__(self, error, *_) -> None:
        self._stopped.set()
        if not self._finished:
            self.report("FINISHED", self._last, "FAILED")
        deadline = time.monotonic() + CLOSE_SECONDS
        while self._sent.mid not in self._confirmed and time.monotonic() < deadline:
            time.sleep(0.05)
        if self._sent.mid not in self._confirmed:
            log.warning("Telemetría: el broker no confirmó el último estado")
        self._client.disconnect()
        self._client.loop_stop()

    def report(self, stage: str, progress: RunProgress, outcome: str | None = None, at: datetime | None = None) -> None:
        self._last, self._finished = progress, stage == "FINISHED"
        message = {"type": stage, "sourcesTotal": progress.sources_total, "sourcesDone": progress.sources_done,
                   "postsFound": progress.posts_found, "postsStored": progress.posts_stored, "failures": progress.failures}
        self._sent = self._publish("run", message | ({"outcome": outcome} if outcome else {}), at)

    def _publish(self, name: str, message: dict, at: datetime | None = None) -> mqtt.MQTTMessageInfo:
        body = {"schemaVersion": 1, "runId": str(self._run_id), "at": (at or datetime.now(timezone.utc)).isoformat()} | message
        return self._client.publish(f"{self._topic}/{name}", json.dumps(body, separators=(",", ":")), qos=1, retain=True)

    def _heartbeats(self) -> None:
        while True:
            self._publish("heartbeat", {"type": "HEARTBEAT"})
            if self._stopped.wait(self._interval):
                return
