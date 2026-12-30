"""MongoDB: records, stored analyses and daily use."""
from datetime import UTC, datetime
from functools import wraps

from pymongo import ASCENDING, DESCENDING, MongoClient, ReturnDocument
from pymongo.errors import DuplicateKeyError, PyMongoError

from ..domain import EnrichedPost, Status
from ..ports import TransientFailure

ANALYSIS_DAYS = 90


def connect(url: str) -> MongoClient:
    return MongoClient(url, serverSelectionTimeoutMS=5000, socketTimeoutMS=20000, appname="huellamap-enrichment", tz_aware=True)


def _transient(method):
    @wraps(method)
    def run(*args, **kwargs):
        try:
            return method(*args, **kwargs)
        except PyMongoError as error:
            raise TransientFailure(f"database_{type(error).__name__}") from None
    return run


class MongoStore:
    def __init__(self, database):
        self.db = database

    def prepare(self) -> None:
        self.db.posts.create_index([("status", ASCENDING), ("enrichedAt", DESCENDING), ("_id", ASCENDING)])
        self.db.analyses.create_index("createdAt", expireAfterSeconds=ANALYSIS_DAYS * 86400)

    @_transient
    def get(self, post_id):
        row = self.db.posts.find_one({"_id": str(post_id)}, {"record": 1})
        return EnrichedPost.model_validate(row["record"]) if row else None

    @_transient
    def add(self, post):
        try:
            self.db.posts.insert_one({"_id": str(post.postId), "status": str(post.status), "enrichedAt": post.enrichedAt,
                                      "publishedAt": None, "record": post.model_dump(mode="json")})
            return post
        except DuplicateKeyError:
            return self.get(post.postId)

    @_transient
    def is_published(self, post_id):
        return self.db.posts.count_documents({"_id": str(post_id), "publishedAt": {"$ne": None}}, limit=1) == 1

    @_transient
    def mark_published(self, post_id):
        self.db.posts.update_one({"_id": str(post_id), "publishedAt": None}, {"$set": {"publishedAt": datetime.now(UTC)}})

    @_transient
    def get_analysis(self, key):
        row = self.db.analyses.find_one({"_id": key})
        return row["answer"] if row else None

    @_transient
    def put_analysis(self, key, answer):
        self.db.analyses.update_one({"_id": key}, {"$setOnInsert": {"answer": answer, "createdAt": datetime.now(UTC)}}, upsert=True)

    @_transient
    def take(self, day, limit):
        if limit < 1:
            return False
        query = {"_id": day.isoformat(), "calls": {"$lt": limit}}
        try:
            self.db.usage.find_one_and_update(query, {"$inc": {"calls": 1}}, upsert=True)
            return True
        except DuplicateKeyError:  # the day is full, or another worker has just created it
            return self.db.usage.find_one_and_update(query, {"$inc": {"calls": 1}}, return_document=ReturnDocument.AFTER) is not None

    @_transient
    def page(self, status: Status | None, limit: int, offset: int) -> tuple[list[EnrichedPost], int]:
        query = {"status": str(status)} if status else {}
        rows = self.db.posts.find(query, {"record": 1}).sort([("enrichedAt", DESCENDING), ("_id", ASCENDING)]).skip(offset).limit(limit)
        return [EnrichedPost.model_validate(row["record"]) for row in rows], self.db.posts.count_documents(query)
