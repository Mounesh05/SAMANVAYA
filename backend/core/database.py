"""
Motor (async MongoDB) client and collection references.
Single client instance — collections accessed by name.
Client is created lazily on first use, not at import time.
"""

from bson.codec_options import TypeDecoder, TypeRegistry
from bson.int64 import Int64
from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase
from .config import settings

_client: AsyncIOMotorClient = None


class _PlainInt(TypeDecoder):
    """Read 64-bit numbers as int: GitHub IDs no longer fit 32 bits, and evidence checks require a real int."""
    bson_type = Int64

    def transform_bson(self, value):
        return int(value)


def get_client() -> AsyncIOMotorClient:
    """Get or create MongoDB client singleton."""
    global _client
    if _client is None:
        # OPS-04: honour the configured pool bounds and fail fast when MongoDB is unreachable.
        _client = AsyncIOMotorClient(
            settings.MONGO_URI,
            maxPoolSize=settings.DB_MAX_POOL_SIZE,
            minPoolSize=settings.DB_MIN_POOL_SIZE,
            serverSelectionTimeoutMS=5000,
            type_registry=TypeRegistry([_PlainInt()]),
        )
    return _client


def get_db() -> AsyncIOMotorDatabase:
    """Get the Samanvaya database."""
    return get_client()[settings.DB_NAME]


class _DatabaseProxy:
    """Lazy proxy so `db["collection"]` works without eager client creation."""
    def __getitem__(self, name: str):
        return get_db()[name]


db = _DatabaseProxy()


def col(name: str):
    """
    Get a named collection from the database.
    
    Args:
        name: Collection name
    
    Returns:
        AsyncIOMotorCollection
    
    Example:
        users = col("users")
        user = await users.find_one({"employee_id": "E001"})
    """
    return get_db()[name]


async def close_db():
    """Close the MongoDB client connection. Call on app shutdown."""
    global _client
    if _client is not None:
        _client.close()
        _client = None
