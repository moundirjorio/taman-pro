import os
from motor.motor_asyncio import AsyncIOMotorClient
from .config import MONGODB_URL

class Database:
    client: AsyncIOMotorClient = None
    db = None

db = Database()

async def connect_to_mongo():
    """Initializes the MongoDB connection."""
    db.client = AsyncIOMotorClient(MONGODB_URL)
    db.db = db.client.get_database()
    print("Connected to MongoDB Atlas")

async def close_mongo_connection():
    """Closes the MongoDB connection."""
    if db.client:
        db.client.close()
        print("MongoDB connection closed")

def get_db():
    """
    Dependency that returns the MongoDB database instance.
    Note: MongoDB is naturally async, so we return the db object directly.
    """
    return db.db
