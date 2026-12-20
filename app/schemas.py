from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel


class UserCreate(BaseModel):
    full_name: str
    phone: str
    role: str = "BOTH"  # BUYER, SELLER, BOTH


class UserResponse(BaseModel):
    id: int
    full_name: str
    phone: str
    role: str = "BOTH"
    is_verified: bool
    deposit_balance: float

    class Config:
        from_attributes = True


class DepositAdd(BaseModel):
    amount: float


class BidCreate(BaseModel):
    bidder_id: int
    amount: float


class BuyNowRequest(BaseModel):
    buyer_id: int


class AuctionPatchRequest(BaseModel):
    actor_id: Optional[int] = None
    required_deposit: Optional[float] = None
    buy_now_price: Optional[float] = None
    clear_buy_now: bool = False
    duration_minutes: Optional[int] = None


class BidHistoryItem(BaseModel):
    bidder_name: str
    amount: float
    created_at: datetime


class AuctionCardResponse(BaseModel):
    auction_id: int
    car_id: int
    seller_id: int
    title: str
    brand: str
    model: str
    year: int
    mileage_km: int
    transmission: str
    fuel_type: str
    city: str
    condition_badge: str
    inspection_notes: Optional[str] = None
    main_image_url: Optional[str] = None
    starting_price: float
    current_price: float
    buy_now_price: Optional[float] = None
    min_increment: float
    required_deposit: float
    status: str
    ends_at: datetime
    bids_count: int
    winner_name: Optional[str] = None
    recent_bids: List[BidHistoryItem] = []