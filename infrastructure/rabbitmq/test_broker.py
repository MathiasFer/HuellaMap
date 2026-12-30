"""Run against an empty local RabbitMQ 4.1 broker with the HM-53 definitions installed."""
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest

import pika

from delivery import route_failure
from redrive import replay_one
from topology import STAGES


class BrokerTest(unittest.TestCase):
    def setUp(self):
        self.connection = pika.BlockingConnection(pika.URLParameters(os.environ["AMQP_URL"]))
        self.addCleanup(self.connection.close)
        self.channel = self.connection.channel()
        self.channel.confirm_delivery()

    def publish(self, key, message_id):
        self.channel.basic_publish("local.work", key, b"synthetic",
                                   pika.BasicProperties(message_id=message_id, delivery_mode=2, correlation_id="synthetic",
                                                        headers={"idempotency-key": message_id}), mandatory=True)

    def receive(self, queue, timeout=15):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            item = self.channel.basic_get(queue, auto_ack=False)
            if item[0]:
                return item
            self.connection.sleep(0.05)
        self.fail(f"No message arrived in {queue}")

    def test_confirm_durable_queue_and_idempotent_consumer(self):
        for _ in range(2):
            self.publish(STAGES["deduplication"], "duplicate")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "inbox.sqlite")
            for _ in range(2):
                method, properties, _ = self.receive("local.deduplication.work")
                store = sqlite3.connect(path)
                try:
                    with store:
                        store.execute("CREATE TABLE IF NOT EXISTS inbox (id TEXT PRIMARY KEY)")
                        store.execute("INSERT OR IGNORE INTO inbox VALUES (?)", (properties.headers["idempotency-key"],))
                    self.assertEqual(store.execute("SELECT count(*) FROM inbox").fetchone()[0], 1)
                finally:
                    store.close()
                self.channel.basic_ack(method.delivery_tag)
        with self.assertRaises(pika.exceptions.UnroutableError):
            self.publish("missing.route", "unroutable")

    def test_increasing_retries_dlq_reason_and_confirmed_replay(self):
        self.publish(STAGES["enrichment"], "reviewed")
        for attempt, delay in enumerate((150, 300)):
            method, properties, body = self.receive("local.enrichment.work")
            self.assertEqual(properties.headers.get("x-attempt", 0), attempt)
            started = time.monotonic()
            self.assertTrue(route_failure(self.channel, "local", "enrichment", method.delivery_tag, properties, body,
                                          "synthetic_failure", delays_ms=(150, 300)))
            delivery = self.receive("local.enrichment.work")
            self.assertGreaterEqual(time.monotonic() - started, delay / 1000 - 0.02)
            self.channel.basic_nack(delivery[0].delivery_tag, requeue=True)
        method, properties, body = self.receive("local.enrichment.work")
        self.assertFalse(route_failure(self.channel, "local", "enrichment", method.delivery_tag, properties, body,
                                       "retry_exhausted", delays_ms=(150, 300)))
        dead, metadata, _ = self.receive("local.enrichment.dlq")
        self.assertEqual(metadata.headers["x-failure-reason"], "retry_exhausted")
        self.channel.basic_nack(dead.delivery_tag, requeue=True)
        with self.assertRaises(ValueError):
            replay_one(self.channel, "local", "enrichment", "wrong-id")
        self.assertTrue(replay_one(self.channel, "local", "enrichment", "reviewed"))
        recovered, metadata, body = self.receive("local.enrichment.work")
        self.assertEqual((metadata.message_id, metadata.headers["idempotency-key"], body),
                         ("reviewed", "reviewed", b"synthetic"))
        self.assertNotIn("x-attempt", metadata.headers)
        self.channel.basic_ack(recovered.delivery_tag)
        self.assertIsNone(self.channel.basic_get("local.enrichment.dlq")[0])

    def test_unconfirmed_redrive_preserves_dead_letter(self):
        self.channel.basic_publish("local.dead", "reports", b"synthetic",
                                   pika.BasicProperties(message_id="retained", delivery_mode=2,
                                                        headers={"idempotency-key": "retained"}), mandatory=True)
        self.channel.queue_unbind("local.reports.work", "local.work", STAGES["reports"])
        try:
            with self.assertRaises(pika.exceptions.UnroutableError):
                replay_one(self.channel, "local", "reports", "retained")
        finally:
            self.channel.queue_bind("local.reports.work", "local.work", STAGES["reports"])
        self.assertTrue(replay_one(self.channel, "local", "reports", "retained"))
        method, props, _ = self.receive("local.reports.work")
        self.assertEqual(props.message_id, "retained")
        self.channel.basic_ack(method.delivery_tag)


if __name__ == "__main__":
    unittest.main()
