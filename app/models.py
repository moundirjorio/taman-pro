from datetime import datetime, timezone
from typing import List, Optional
from pydantic import BaseModel, Field, EmailStr
from bson import ObjectId

def utcnow() -> datetime:
    return datetime.now(timezone.utc)

# Helper to handle MongoDB's _id (ObjectId) in Pydantic
class PyObjectId(ObjectId):
    @classmethod
    def __get_validators__(cls):
        yield cls.validate

    @classmethod
    def validate(cls, v):
        if not ObjectId.is_valid(v):
            raise ValueError("Invalid ObjectId")
        return ObjectId(v)

    @classmethod
    def __get_pydantic_json_schema__(cls, core_schema, handler):
        return {"type": "string"}

class UserBase(BaseModel):
    full_name: str = Field(..., max_length=120)
    email: EmailStr = Field(..., max_length=255)
    phone: str = Field(..., max_length=20)
    city: str = Field(..., max_length=60)
    password_hash: str = Field(..., max_length=100)
    created_at: datetime = Field(default_factory=utcnow)

class User(UserBase):
    id: PyObjectId = Field(default_factory=PyObjectId, alias="_id")

    class Config:
        populate_by_name = True
        arbitrary_types_allowed = True

class ListingPhoto(BaseModel):
    filename: str = Field(..., max_length=64)
    position: int = 0

class ListingBase(BaseModel):
    title: str = Field(..., max_length=120)
    brand: str = Field(..., max_length=40)
    model: str = Field(..., max_length=60)
    year: int
    mileage_km: int
    fuel: str = Field(..., max_length=20)
    gearbox: str = Field(..., max_length=20)
    fiscal_power: Optional[int] = None
    horsepower: Optional[int] = None
    body_type: Optional[str] = Field(None, max_length=20)
    color: Optional[str] = Field(None, max_length=20)
    condition: Optional[str] = Field(None, max_length=20)
    first_hand: bool = False
    price_mad: int
    city: str = Field(..., max_length=60)
    description: str
    status: str = "active" # active | sold
    views: int = 0
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    owner_id: PyObjectId # Reference to User._id

class Listing(ListingBase):
    id: PyObjectId = Field(default_factory=PyObjectId, alias="_id")
    photos: List[ListingPhoto] = []

    class Config:
        populate_by_name = True
        arbitrary_types_allowed = True
