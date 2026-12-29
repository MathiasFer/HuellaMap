"""Adapters for tests and local development, without RabbitMQ, MongoDB, S3 or a model provider."""
from collections import Counter

from ..application import DeadLetter, Done, EnrichPost, Retry


class MemoryPosts:
    def __init__(self):
        self.posts, self.delivered = {}, {}

    def get(self, post_id):
        return self.posts.get(post_id)

    def add(self, post):
        return self.posts.setdefault(post.postId, post)

    def is_delivered(self, post_id):
        return post_id in self.delivered

    def mark_delivered(self, post_id, report_reference):
        self.delivered[post_id] = report_reference


class MemoryUsage:
    def __init__(self):
        self.calls = Counter()

    def take(self, day, limit):
        if self.calls[day] >= limit:
            return False
        self.calls[day] += 1
        return True


class MemoryQueue:
    """Follows the outcomes as the RabbitMQ consumer will. Delays are recorded, not waited."""

    def __init__(self, handler: EnrichPost):
        self.handler, self.messages = handler, []
        self.done, self.delays, self.waiting, self.dead_letters = [], [], [], []

    def publish(self, body: bytes):
        self.messages.append((body, 1))

    def run(self):
        while self.messages:
            body, attempt = self.messages.pop(0)
            match self.handler.handle(body, attempt):
                case Done(result):
                    self.done.append(result)
                case Retry(reason, delay, counts=False):
                    self.waiting.append((body, reason, delay))
                case Retry(_, delay):
                    self.delays.append(delay)
                    self.messages.append((body, attempt + 1))
                case DeadLetter(reason):
                    self.dead_letters.append((body, reason))
