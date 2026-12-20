from datetime import datetime, timedelta
import json
import os
from pathlib import Path
from typing import List, Optional
import uuid

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, String, Text, create_engine, or_, text
from sqlalchemy.orm import Session, declarative_base, relationship, sessionmaker

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
UPLOADS_DIR = BASE_DIR / "uploads"
FRONTEND_DIR = BASE_DIR / "frontend"
DATA_DIR.mkdir(parents=True, exist_ok=True)
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)

DATABASE_URL = f"sqlite:///{DATA_DIR / 'auction.db'}"
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

FIXED_AUCTION_HOURS = 48
PLATFORM_COMMISSION_RATE = 0.025  # 2.5%
MIN_PLATFORM_COMMISSION = 1500.0
VALID_AUCTION_TYPES = {"USED", "DEALER", "SPECIAL"}


def normalize_auction_type(value: Optional[str]) -> str:
    if not value:
        return "USED"
    raw = str(value).strip()
    ar_map = {
        "مستعمل": "USED",
        "مزاد السيارات المستعملة": "USED",
        "مزاد مستعمل": "USED",
        "تجار ومعارض": "DEALER",
        "مزادات التجار والمعارض": "DEALER",
        "خاصة": "SPECIAL",
        "مزادات خاصة": "SPECIAL",
        "مزاد خاص": "SPECIAL",
        "مزادات خاصة (شركات/أساطيل)": "SPECIAL",
    }
    normalized = ar_map.get(raw, raw.upper())
    return normalized if normalized in VALID_AUCTION_TYPES else "USED"


def run_schema_migrations():
    with engine.begin() as conn:
        car_cols = [row[1] for row in conn.execute(text("PRAGMA table_info(cars)"))]
        if car_cols:
            if "auction_type" not in car_cols:
                conn.execute(text("ALTER TABLE cars ADD COLUMN auction_type VARCHAR(20) NOT NULL DEFAULT 'USED'"))
            if "color" not in car_cols:
                conn.execute(text("ALTER TABLE cars ADD COLUMN color VARCHAR(40)"))
            if "inspection_center" not in car_cols:
                conn.execute(text("ALTER TABLE cars ADD COLUMN inspection_center VARCHAR(120)"))
            if "inspection_pdf_url" not in car_cols:
                conn.execute(text("ALTER TABLE cars ADD COLUMN inspection_pdf_url VARCHAR(255)"))
            if "video_url" not in car_cols:
                conn.execute(text("ALTER TABLE cars ADD COLUMN video_url VARCHAR(255)"))
            if "vin" not in car_cols:
                conn.execute(text("ALTER TABLE cars ADD COLUMN vin VARCHAR(64)"))
            if "run_status" not in car_cols:
                conn.execute(text("ALTER TABLE cars ADD COLUMN run_status VARCHAR(40) DEFAULT 'Run and Drive'"))
            if "location_url" not in car_cols:
                conn.execute(text("ALTER TABLE cars ADD COLUMN location_url VARCHAR(300)"))

        auc_cols = [row[1] for row in conn.execute(text("PRAGMA table_info(auctions)"))]
        if auc_cols:
            if "commission_rate" not in auc_cols:
                conn.execute(text("ALTER TABLE auctions ADD COLUMN commission_rate FLOAT DEFAULT 0.025"))
            if "platform_commission" not in auc_cols:
                conn.execute(text("ALTER TABLE auctions ADD COLUMN platform_commission FLOAT DEFAULT 0.0"))
            if "total_payable" not in auc_cols:
                conn.execute(text("ALTER TABLE auctions ADD COLUMN total_payable FLOAT DEFAULT 0.0"))
            if "reserve_price" not in auc_cols:
                conn.execute(text("ALTER TABLE auctions ADD COLUMN reserve_price FLOAT"))

        bid_cols = [row[1] for row in conn.execute(text("PRAGMA table_info(bids)"))]
        if bid_cols and "is_auto" not in bid_cols:
            conn.execute(text("ALTER TABLE bids ADD COLUMN is_auto BOOLEAN DEFAULT 0"))


def calculate_commission(final_price: float, rate: float = PLATFORM_COMMISSION_RATE) -> tuple[float, float]:
    price = float(final_price or 0.0)
    if price <= 0:
        return 0.0, 0.0
    comm = round(max(MIN_PLATFORM_COMMISSION, price * float(rate or PLATFORM_COMMISSION_RATE)), 2)
    total = round(price + comm, 2)
    return comm, total


# ==================== ORM Models ====================

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    full_name = Column(String(120), nullable=False)
    phone = Column(String(40), unique=True, nullable=False)
    role = Column(String(20), default="BOTH")
    deposit_balance = Column(Float, default=0.0)
    created_at = Column(DateTime, default=datetime.utcnow)

    cars = relationship("Car", back_populates="seller")
    bids = relationship("Bid", back_populates="bidder")
    auto_bids = relationship("AutoBid", back_populates="bidder", cascade="all, delete-orphan")
    transactions = relationship("WalletTransaction", back_populates="user")


class Car(Base):
    __tablename__ = "cars"

    id = Column(Integer, primary_key=True, index=True)
    seller_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    auction_type = Column(String(20), default="USED", nullable=False, index=True)
    title = Column(String(160), nullable=False)
    brand = Column(String(60), nullable=False)
    model = Column(String(60), nullable=False)
    year = Column(Integer, nullable=False)
    color = Column(String(40), nullable=True)
    vin = Column(String(64), nullable=True)
    run_status = Column(String(40), default="Run and Drive")
    location_url = Column(String(300), nullable=True)
    mileage_km = Column(Integer, default=0)
    fuel_type = Column(String(30), default="بنزين")
    transmission = Column(String(30), default="Automatic")
    city = Column(String(60), default="القاهرة")
    condition_badge = Column(String(60), default="فحص معتمد")
    inspection_center = Column(String(120), nullable=True)
    inspection_pdf_url = Column(String(255), nullable=True)
    video_url = Column(String(255), nullable=True)
    inspection_notes = Column(Text, default="")
    images_json = Column(Text, default="[]")
    main_image_url = Column(String(255), nullable=True)

    seller = relationship("User", back_populates="cars")
    auction = relationship("Auction", back_populates="car", uselist=False, cascade="all, delete-orphan")


class Auction(Base):
    __tablename__ = "auctions"

    id = Column(Integer, primary_key=True, index=True)
    car_id = Column(Integer, ForeignKey("cars.id"), unique=True, nullable=False)
    starting_price = Column(Float, nullable=False)
    current_price = Column(Float, nullable=False)
    reserve_price = Column(Float, nullable=True)
    min_increment = Column(Float, default=5000.0)
    required_deposit = Column(Float, default=10000.0)
    buy_now_price = Column(Float, nullable=True)
    commission_rate = Column(Float, default=PLATFORM_COMMISSION_RATE)
    platform_commission = Column(Float, default=0.0)
    total_payable = Column(Float, default=0.0)
    status = Column(String(20), default="LIVE")
    starts_at = Column(DateTime, default=datetime.utcnow)
    ends_at = Column(DateTime, nullable=False)
    winner_id = Column(Integer, ForeignKey("users.id"), nullable=True)

    car = relationship("Car", back_populates="auction")
    bids = relationship("Bid", back_populates="auction", cascade="all, delete-orphan")
    auto_bids = relationship("AutoBid", back_populates="auction", cascade="all, delete-orphan")
    held_deposits = relationship("AuctionDeposit", back_populates="auction", cascade="all, delete-orphan")


class Bid(Base):
    __tablename__ = "bids"

    id = Column(Integer, primary_key=True, index=True)
    auction_id = Column(Integer, ForeignKey("auctions.id"), nullable=False)
    bidder_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    amount = Column(Float, nullable=False)
    is_auto = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    auction = relationship("Auction", back_populates="bids")
    bidder = relationship("User", back_populates="bids")


class AutoBid(Base):
    __tablename__ = "auto_bids"

    id = Column(Integer, primary_key=True, index=True)
    auction_id = Column(Integer, ForeignKey("auctions.id"), nullable=False)
    bidder_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    max_amount = Column(Float, nullable=False)
    is_active = Column(Boolean, default=True)
    updated_at = Column(DateTime, default=datetime.utcnow)

    auction = relationship("Auction", back_populates="auto_bids")
    bidder = relationship("User", back_populates="auto_bids")


class AuctionDeposit(Base):
    __tablename__ = "auction_deposits"

    id = Column(Integer, primary_key=True, index=True)
    auction_id = Column(Integer, ForeignKey("auctions.id"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    amount_held = Column(Float, nullable=False)
    status = Column(String(20), default="HELD")
    created_at = Column(DateTime, default=datetime.utcnow)

    auction = relationship("Auction", back_populates="held_deposits")


class WalletTransaction(Base):
    __tablename__ = "wallet_transactions"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    tx_type = Column(String(30), nullable=False)
    amount = Column(Float, nullable=False)
    balance_after = Column(Float, nullable=False)
    description = Column(String(255), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    user = relationship("User", back_populates="transactions")


Base.metadata.create_all(bind=engine)
run_schema_migrations()


# ==================== WebSocket Connection Manager ====================

class ConnectionManager:
    def __init__(self):
        self.active_connections: List[WebSocket] = []

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)

    def disconnect(self, websocket: WebSocket):
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)

    async def broadcast(self, message: dict):
        stale = []
        for ws in self.active_connections:
            try:
                await ws.send_json(message)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self.disconnect(ws)


manager = ConnectionManager()


# ==================== Pydantic Schemas ====================

class UserCreate(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=120)
    phone: str = Field(..., min_length=6, max_length=40)
    role: str = Field(default="BOTH")
    deposit_balance: float = Field(default=10000.0, ge=0)


class DepositTopUp(BaseModel):
    amount: float = Field(..., gt=0)


class BidCreate(BaseModel):
    bidder_id: int
    amount: float = Field(..., gt=0)


class AutoBidCreate(BaseModel):
    bidder_id: int
    max_amount: float = Field(..., gt=0)


class BuyNowRequest(BaseModel):
    buyer_id: int


class AuctionUpdate(BaseModel):
    starting_price: Optional[float] = None
    current_price: Optional[float] = None
    reserve_price: Optional[float] = None
    buy_now_price: Optional[float] = None
    min_increment: Optional[float] = None
    required_deposit: Optional[float] = None
    inspection_notes: Optional[str] = None
    ends_at: Optional[datetime] = None
    status: Optional[str] = None
    winner_id: Optional[int] = None


# ==================== Helpers & Seed Data ====================

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def add_transaction(db: Session, user: User, tx_type: str, amount: float, description: str):
    user.deposit_balance = round(float(user.deposit_balance or 0.0) + float(amount), 2)
    tx = WalletTransaction(
        user_id=user.id,
        tx_type=tx_type,
        amount=round(float(amount), 2),
        balance_after=user.deposit_balance,
        description=description,
    )
    db.add(tx)


def hold_deposit_if_needed(db: Session, auction: Auction, user: User):
    req = float(auction.required_deposit or 10000.0)
    existing = (
        db.query(AuctionDeposit)
        .filter(
            AuctionDeposit.auction_id == auction.id,
            AuctionDeposit.user_id == user.id,
            AuctionDeposit.status == "HELD",
        )
        .first()
    )
    if existing:
        return
    if float(user.deposit_balance or 0.0) < req:
        raise HTTPException(
            status_code=400,
            detail=f"رصيد التأمين غير كافٍ ({user.deposit_balance:,.0f} ج.م). التأمين المطلوب للمزاد {req:,.0f} ج.م",
        )
    add_transaction(
        db,
        user,
        "HOLD",
        -req,
        f"حجز تأمين جدية للمزاد #{auction.id} ({auction.car.title})",
    )
    db.add(AuctionDeposit(auction_id=auction.id, user_id=user.id, amount_held=req, status="HELD"))


def refund_non_winners(db: Session, auction: Auction, winner_id: Optional[int]):
    holds = (
        db.query(AuctionDeposit)
        .filter(AuctionDeposit.auction_id == auction.id, AuctionDeposit.status == "HELD")
        .all()
    )
    for h in holds:
        if winner_id is not None and h.user_id == winner_id:
            continue
        user = db.query(User).filter(User.id == h.user_id).first()
        if user:
            add_transaction(
                db,
                user,
                "REFUND",
                h.amount_held,
                f"إرجاع تأمين المزاد #{auction.id} ({auction.car.title})",
            )
        h.status = "REFUNDED"


def apply_single_bid_internal(
    db: Session,
    auction: Auction,
    bidder: User,
    amount: float,
    is_auto: bool = False,
) -> tuple[Bid, bool]:
    now = datetime.utcnow()
    hold_deposit_if_needed(db, auction, bidder)

    bid = Bid(
        auction_id=auction.id,
        bidder_id=bidder.id,
        amount=float(amount),
        is_auto=bool(is_auto),
        created_at=now,
    )
    db.add(bid)

    auction.current_price = float(amount)
    auction.winner_id = bidder.id
    comm, total = calculate_commission(auction.current_price, auction.commission_rate or PLATFORM_COMMISSION_RATE)
    auction.platform_commission = comm
    auction.total_payable = total

    time_extended = False
    remaining_seconds = (auction.ends_at - now).total_seconds()
    if 0 < remaining_seconds <= 120:
        auction.ends_at = auction.ends_at + timedelta(minutes=2)
        time_extended = True

    return bid, time_extended


def resolve_auto_bids(db: Session, auction: Auction, last_bidder_id: int) -> tuple[bool, bool]:
    any_auto_triggered = False
    any_extended = False
    inc = float(auction.min_increment or 5000.0)

    for _ in range(50):
        leader_id = auction.winner_id
        if not leader_id:
            break

        challengers = (
            db.query(AutoBid)
            .filter(
                AutoBid.auction_id == auction.id,
                AutoBid.is_active == True,
                AutoBid.bidder_id != leader_id,
            )
            .order_by(AutoBid.max_amount.desc(), AutoBid.updated_at.asc())
            .all()
        )

        valid_challenger = None
        for ch in challengers:
            needed = float(auction.current_price) + inc
            if float(ch.max_amount) >= needed:
                ch_user = db.query(User).filter(User.id == ch.bidder_id).first()
                if ch_user:
                    hold_req = float(auction.required_deposit or 10000.0)
                    already_held = (
                        db.query(AuctionDeposit)
                        .filter(
                            AuctionDeposit.auction_id == auction.id,
                            AuctionDeposit.user_id == ch_user.id,
                            AuctionDeposit.status == "HELD",
                        )
                        .first()
                    )
                    if already_held or float(ch_user.deposit_balance or 0.0) >= hold_req:
                        valid_challenger = (ch, ch_user, needed)
                        break
                    else:
                        ch.is_active = False

        if not valid_challenger:
            break

        ch, ch_user, next_amount = valid_challenger
        _, ext = apply_single_bid_internal(db, auction, ch_user, next_amount, is_auto=True)
        any_auto_triggered = True
        if ext:
            any_extended = True

    return any_auto_triggered, any_extended


def finalize_expired_auctions(db: Session) -> List[Auction]:
    now = datetime.utcnow()
    expired = (
        db.query(Auction)
        .filter(Auction.status == "LIVE", Auction.ends_at <= now)
        .all()
    )
    changed = []
    for auc in expired:
        auc.status = "ENDED"
        if auc.winner_id:
            comm, total = calculate_commission(auc.current_price, auc.commission_rate or PLATFORM_COMMISSION_RATE)
            auc.platform_commission = comm
            auc.total_payable = total
        refund_non_winners(db, auc, auc.winner_id)
        changed.append(auc)
    if changed:
        db.commit()
    return changed


def get_car_images(car: Car) -> List[str]:
    imgs: List[str] = []
    if car.images_json:
        try:
            parsed = json.loads(car.images_json)
            if isinstance(parsed, list):
                imgs = [str(x) for x in parsed if x]
        except Exception:
            imgs = []
    if not imgs and car.main_image_url:
        imgs = [car.main_image_url]
    return imgs


def serialize_user(u: User) -> dict:
    return {
        "id": u.id,
        "full_name": u.full_name,
        "phone": u.phone,
        "role": u.role,
        "deposit_balance": u.deposit_balance,
    }


def serialize_auction(a: Auction, db: Session) -> dict:
    car = a.car
    winner = db.query(User).filter(User.id == a.winner_id).first() if a.winner_id else None
    seller = db.query(User).filter(User.id == car.seller_id).first() if car else None

    winner_deposit_held = 0.0
    if a.winner_id:
        win_hold = (
            db.query(AuctionDeposit)
            .filter(AuctionDeposit.auction_id == a.id, AuctionDeposit.user_id == a.winner_id)
            .order_by(AuctionDeposit.id.desc())
            .first()
        )
        if win_hold:
            winner_deposit_held = float(win_hold.amount_held or 0.0)

    recent_bids_q = (
        db.query(Bid)
        .filter(Bid.auction_id == a.id)
        .order_by(Bid.amount.desc(), Bid.id.desc())
        .limit(5)
        .all()
    )
    recent_bids = []
    for b in recent_bids_q:
        bidder = db.query(User).filter(User.id == b.bidder_id).first()
        recent_bids.append({
            "id": b.id,
            "bidder_id": b.bidder_id,
            "bidder_name": bidder.full_name if bidder else f"User #{b.bidder_id}",
            "amount": b.amount,
            "is_auto": bool(b.is_auto),
            "created_at": b.created_at.isoformat() if b.created_at else None,
        })

    active_auto_q = (
        db.query(AutoBid)
        .filter(AutoBid.auction_id == a.id, AutoBid.is_active == True)
        .all()
    )
    active_auto_bids = [
        {
            "id": ab.id,
            "bidder_id": ab.bidder_id,
            "max_amount": ab.max_amount,
            "is_active": bool(ab.is_active),
        }
        for ab in active_auto_q
    ]

    comm, total = calculate_commission(a.current_price, a.commission_rate or PLATFORM_COMMISSION_RATE)
    net_due = max(0.0, round(total - winner_deposit_held, 2))
    images = get_car_images(car) if car else []
    reserve_met = bool(a.reserve_price and float(a.current_price or 0.0) >= float(a.reserve_price))

    return {
        "id": a.id,
        "car_id": a.car_id,
        "starting_price": a.starting_price,
        "current_price": a.current_price,
        "reserve_price": a.reserve_price,
        "reserve_met": reserve_met,
        "min_increment": a.min_increment,
        "required_deposit": a.required_deposit,
        "buy_now_price": a.buy_now_price,
        "commission_rate": a.commission_rate or PLATFORM_COMMISSION_RATE,
        "platform_commission": a.platform_commission or comm,
        "total_payable": a.total_payable or total,
        "winner_deposit_held": winner_deposit_held,
        "net_due_after_deposit": net_due,
        "status": a.status,
        "starts_at": a.starts_at.isoformat() if a.starts_at else None,
        "ends_at": a.ends_at.isoformat() if a.ends_at else None,
        "winner_id": a.winner_id,
        "winner_name": winner.full_name if winner else None,
        "winner_phone": winner.phone if winner else None,
        "bids_count": len(a.bids),
        "recent_bids": recent_bids,
        "active_auto_bids": active_auto_bids,
        "car": {
            "id": car.id,
            "seller_id": car.seller_id,
            "seller_name": seller.full_name if seller else None,
            "auction_type": normalize_auction_type(car.auction_type),
            "title": car.title,
            "brand": car.brand,
            "model": car.model,
            "year": car.year,
            "color": car.color,
            "vin": car.vin,
            "run_status": car.run_status or "Run and Drive",
            "location_url": car.location_url,
            "mileage_km": car.mileage_km,
            "fuel_type": car.fuel_type,
            "transmission": car.transmission,
            "city": car.city,
            "condition_badge": car.condition_badge,
            "inspection_center": car.inspection_center,
            "inspection_pdf_url": car.inspection_pdf_url,
            "video_url": car.video_url,
            "inspection_notes": car.inspection_notes,
            "images": images,
            "main_image_url": images[0] if images else car.main_image_url,
        } if car else None,
    }


def seed_initial_data(db: Session):
    if db.query(User).count() > 0:
        return

    u1 = User(full_name="إسلام نجيب", phone="01000000001", role="BOTH", deposit_balance=50000.0)
    u2 = User(full_name="محمد", phone="01000000002", role="BUYER", deposit_balance=5000.0)
    db.add_all([u1, u2])
    db.flush()

    add_transaction(db, u1, "DEPOSIT", 50000.0, "رصيد تأمين ابتدائي")
    add_transaction(db, u2, "DEPOSIT", 5000.0, "رصيد تأمين ابتدائي")

    sample_cars = [
        {
            "auction_type": "USED",
            "title": "Hyundai Elantra HD 2024", "brand": "Hyundai", "model": "Elantra HD", "year": 2024, "color": "أبيض",
            "vin": "KMHDH4AE5RU701245", "run_status": "Run and Drive",
            "location_url": "https://maps.google.com/?q=Nasr+City+Cairo",
            "mileage_km": 18000, "fuel_type": "بنزين", "transmission": "Automatic", "city": "القاهرة",
            "condition_badge": "فحص معتمد", "inspection_center": "مركز نصر للفحص الفني",
            "inspection_notes": "فابريكا بالكامل من الداخل والخارج، شاسيه وموتور وفتيس بحالة ممتازة.",
            "start": 680000, "reserve": 720000, "buy_now": 790000, "deposit": 20000, "hours": 48,
        },
        {
            "auction_type": "DEALER",
            "title": "Kia Sportage 2023", "brand": "Kia", "model": "Sportage", "year": 2023, "color": "أسود",
            "vin": "KNAP681ABPK194820", "run_status": "Run and Drive",
            "location_url": "https://maps.google.com/?q=6th+of+October+Giza",
            "mileage_km": 24000, "fuel_type": "بنزين", "transmission": "Automatic", "city": "الجيزة",
            "condition_badge": "فحص معتمد", "inspection_center": "Bosch Car Service Giza",
            "inspection_notes": "صيانة توكيل منتظمة، رفرف أمامي يمين مرمى خفيفة بدون تأثير على الشاسيه.",
            "start": 1150000, "reserve": 1220000, "buy_now": 1350000, "deposit": 30000, "hours": 48,
        },
        {
            "auction_type": "SPECIAL",
            "title": "BYD Song Plus (EV/Hybrid) 2025", "brand": "BYD", "model": "Song Plus (EV/Hybrid)", "year": 2025, "color": "رمادي",
            "vin": "LC0C76C49R0551923", "run_status": "Run and Drive",
            "location_url": "https://maps.google.com/?q=Smouha+Alexandria",
            "mileage_km": 6500, "fuel_type": "كهرباء", "transmission": "Automatic", "city": "الإسكندرية",
            "condition_badge": "جديدة (زيرو)", "inspection_center": "EV Tech Egypt Center",
            "inspection_notes": "بطارية 99%، شاحن منزلي أصلي مرفق، ضمان ساري.",
            "start": 1420000, "reserve": 1480000, "buy_now": 1620000, "deposit": 35000, "hours": 48,
        },
        {
            "auction_type": "USED",
            "title": "Daewoo Lanos 2008", "brand": "Daewoo", "model": "Lanos", "year": 2008, "color": "فضي",
            "vin": "KLATF19Y18B418290", "run_status": "Engine Start",
            "location_url": "https://maps.google.com/?q=Mansoura+Dakahlia",
            "mileage_km": 145000, "fuel_type": "بنزين", "transmission": "Manual", "city": "الدقهلية",
            "condition_badge": "حوادث / تصادم", "inspection_center": "مركز المنصورة للفحص",
            "inspection_notes": "المحرك يعمل بكفاءة، صدمة أمامية خفيفة في الإكصدام والكبوت، رخصة سارية.",
            "start": 145000, "reserve": None, "buy_now": 185000, "deposit": 8000, "hours": 48,
        },
        {
            "auction_type": "DEALER",
            "title": "Toyota Corolla 2022", "brand": "Toyota", "model": "Corolla", "year": 2022, "color": "أحمر",
            "vin": "NMTBZ3BE2NR088412", "run_status": "Run and Drive",
            "location_url": "https://maps.google.com/?q=Shebin+El+Kom+Monufia",
            "mileage_km": 41000, "fuel_type": "بنزين", "transmission": "Automatic", "city": "المنوفية",
            "condition_badge": "فحص معتمد", "inspection_center": "تويوتا مصر للفحص المعتمد",
            "inspection_notes": "حالة عامة ممتازة جداً، كاوتش جديد، جاهزة للنقل فوراً.",
            "start": 890000, "reserve": 930000, "buy_now": 995000, "deposit": 25000, "hours": 48,
        },
        {
            "auction_type": "SPECIAL",
            "title": "MG 5 2024", "brand": "MG", "model": "MG 5", "year": 2024, "color": "أزرق",
            "vin": "LSJA24U66RN112094", "run_status": "Stationary",
            "location_url": "https://maps.google.com/?q=Zagazig+Sharqia",
            "mileage_km": 19000, "fuel_type": "بنزين", "transmission": "Automatic", "city": "الشرقية",
            "condition_badge": "حوادث / تصادم", "inspection_center": "مركز الزقازيق الفني",
            "inspection_notes": "تحتاج ريداتير ومساعد أمامي أيسر؛ الشاسيه سليم بالكامل.",
            "start": 460000, "reserve": None, "buy_now": 530000, "deposit": 15000, "hours": 48,
        },
    ]

    now = datetime.utcnow()
    for item in sample_cars:
        car = Car(
            seller_id=u1.id,
            auction_type=normalize_auction_type(item.get("auction_type")),
            title=item["title"],
            brand=item["brand"],
            model=item["model"],
            year=item["year"],
            color=item.get("color"),
            vin=item["vin"],
            run_status=item["run_status"],
            location_url=item["location_url"],
            mileage_km=item["mileage_km"],
            fuel_type=item["fuel_type"],
            transmission=item["transmission"],
            city=item["city"],
            condition_badge=item["condition_badge"],
            inspection_center=item["inspection_center"],
            inspection_notes=item["inspection_notes"],
            images_json="[]",
            main_image_url=None,
            video_url=None,
        )
        db.add(car)
        db.flush()

        auc = Auction(
            car_id=car.id,
            starting_price=item["start"],
            current_price=item["start"],
            reserve_price=item["reserve"],
            min_increment=5000.0,
            required_deposit=item["deposit"],
            buy_now_price=item["buy_now"],
            commission_rate=PLATFORM_COMMISSION_RATE,
            platform_commission=0.0,
            total_payable=0.0,
            status="LIVE",
            starts_at=now,
            ends_at=now + timedelta(hours=item["hours"]),
        )
        db.add(auc)

    db.commit()


with SessionLocal() as init_db:
    seed_initial_data(init_db)


# ==================== FastAPI App ====================

app = FastAPI(title="Egypt Car Auction API", version="2.4.0")

allowed_origins = os.getenv("CORS_ORIGINS", "*").split(",")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in allowed_origins if o.strip()] or ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/uploads", StaticFiles(directory=str(UPLOADS_DIR)), name="uploads")

if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="frontend_static")

    @app.get("/", include_in_schema=False)
    def serve_index():
        index_file = FRONTEND_DIR / "index.html"
        if not index_file.exists():
            return JSONResponse({"detail": "index.html not found"}, status_code=404)
        return FileResponse(index_file, media_type="text/html; charset=utf-8")

    @app.get("/manifest.json", include_in_schema=False)
    def serve_manifest():
        manifest_file = FRONTEND_DIR / "manifest.json"
        if not manifest_file.exists():
            return JSONResponse({"detail": "manifest.json not found"}, status_code=404)
        return FileResponse(manifest_file, media_type="application/manifest+json")

    @app.get("/sw.js", include_in_schema=False)
    def serve_sw():
        sw_file = FRONTEND_DIR / "sw.js"
        if not sw_file.exists():
            return JSONResponse({"detail": "sw.js not found"}, status_code=404)
        return FileResponse(
            sw_file,
            media_type="application/javascript; charset=utf-8",
            headers={"Service-Worker-Allowed": "/"},
        )

    @app.get("/logo.jpg", include_in_schema=False)
    def serve_logo():
        logo_file = FRONTEND_DIR / "logo.jpg"
        if not logo_file.exists():
            return JSONResponse({"detail": "logo.jpg not found"}, status_code=404)
        return FileResponse(logo_file, media_type="image/jpeg")

    @app.get("/kopart_eg_real.ico", include_in_schema=False)
    def serve_favicon():
        ico_file = FRONTEND_DIR / "kopart_eg_real.ico"
        if not ico_file.exists():
            return JSONResponse({"detail": "kopart_eg_real.ico not found"}, status_code=404)
        return FileResponse(ico_file, media_type="image/x-icon")
else:
    @app.get("/")
    def root():
        return {
            "message": "Egypt Car Auction API is running",
            "fixed_auction_hours": FIXED_AUCTION_HOURS,
            "platform_commission_rate": PLATFORM_COMMISSION_RATE,
            "auction_types": sorted(list(VALID_AUCTION_TYPES)),
            "docs": "/docs",
        }


@app.get("/health", include_in_schema=False)
def health():
    return {
        "status": "ok",
        "fixed_auction_hours": FIXED_AUCTION_HOURS,
        "platform_commission_rate": PLATFORM_COMMISSION_RATE,
        "auction_types": sorted(list(VALID_AUCTION_TYPES)),
        "docs": "/docs",
    }


# ---------------- Users & Deposit Wallet ----------------

@app.post("/users/")
def create_user(payload: UserCreate, db: Session = Depends(get_db)):
    existing = db.query(User).filter(User.phone == payload.phone).first()
    if existing:
        raise HTTPException(status_code=400, detail="رقم الهاتف مسجل بالفعل")
    user = User(
        full_name=payload.full_name,
        phone=payload.phone,
        role=payload.role,
        deposit_balance=round(float(payload.deposit_balance), 2),
    )
    db.add(user)
    db.flush()
    if user.deposit_balance > 0:
        db.add(
            WalletTransaction(
                user_id=user.id,
                tx_type="DEPOSIT",
                amount=user.deposit_balance,
                balance_after=user.deposit_balance,
                description="رصيد تأمين افتتاحي",
            )
        )
    db.commit()
    db.refresh(user)
    return serialize_user(user)


@app.get("/users/")
def list_users(db: Session = Depends(get_db)):
    users = db.query(User).order_by(User.id.asc()).all()
    return [serialize_user(u) for u in users]


@app.post("/users/{user_id}/deposit")
def top_up_deposit(user_id: int, payload: DepositTopUp, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="المستخدم غير موجود")
    add_transaction(db, user, "DEPOSIT", payload.amount, "شحن رصيد تأمين")
    db.commit()
    db.refresh(user)
    return serialize_user(user)


@app.get("/users/{user_id}/transactions")
def get_user_transactions(user_id: int, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="المستخدم غير موجود")
    txs = (
        db.query(WalletTransaction)
        .filter(WalletTransaction.user_id == user_id)
        .order_by(WalletTransaction.id.desc())
        .all()
    )
    return [
        {
            "id": t.id,
            "tx_type": t.tx_type,
            "amount": t.amount,
            "balance_after": t.balance_after,
            "description": t.description,
            "created_at": t.created_at.isoformat() if t.created_at else None,
        }
        for t in txs
    ]


@app.get("/users/{user_id}/seller-dashboard")
def get_seller_dashboard(user_id: int, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="المستخدم غير موجود")

    finalize_expired_auctions(db)

    seller_auctions = (
        db.query(Auction)
        .join(Car, Auction.car_id == Car.id)
        .filter(Car.seller_id == user_id)
        .order_by(Auction.id.desc())
        .all()
    )
    serialized = [serialize_auction(a, db) for a in seller_auctions]

    live_count = sum(1 for a in serialized if a["status"] == "LIVE")
    ended_count = sum(1 for a in serialized if a["status"] == "ENDED")
    sold_items = [a for a in serialized if a["status"] == "ENDED" and a["winner_id"]]
    reserve_met_count = sum(1 for a in serialized if a["reserve_met"])
    gross_sales = sum(float(a["current_price"] or 0.0) for a in sold_items)
    total_bids = sum(int(a["bids_count"] or 0) for a in serialized)

    return {
        "seller": serialize_user(user),
        "stats": {
            "total_cars": len(serialized),
            "live_auctions": live_count,
            "ended_auctions": ended_count,
            "sold_cars": len(sold_items),
            "reserve_met_count": reserve_met_count,
            "gross_sales": gross_sales,
            "total_bids": total_bids,
        },
        "auctions": serialized,
    }


# ---------------- Auctions & Cars ----------------

@app.post("/auctions/with-image")
async def create_auction_with_media(
    seller_id: int = Form(default=1),
    auction_type: str = Form(default="USED"),
    brand: str = Form(...),
    model: str = Form(...),
    year: int = Form(...),
    color: Optional[str] = Form(default=None),
    vin: Optional[str] = Form(default=None),
    run_status: str = Form(default="Run and Drive"),
    location_url: Optional[str] = Form(default=None),
    starting_price: float = Form(...),
    reserve_price: Optional[float] = Form(default=None),
    min_increment: float = Form(default=5000.0),
    required_deposit: float = Form(default=10000.0),
    buy_now_price: Optional[float] = Form(default=None),
    mileage_km: int = Form(default=0),
    fuel_type: str = Form(default="بنزين"),
    transmission: str = Form(default="Automatic"),
    city: str = Form(default="القاهرة"),
    condition_badge: str = Form(default="فحص معتمد"),
    inspection_center: Optional[str] = Form(default=None),
    inspection_notes: str = Form(default=""),
    images: Optional[List[UploadFile]] = File(default=None),
    video: Optional[UploadFile] = File(default=None),
    inspection_pdf: Optional[UploadFile] = File(default=None),
    db: Session = Depends(get_db),
):
    seller = db.query(User).filter(User.id == seller_id).first()
    if not seller:
        seller = db.query(User).first()
    if not seller:
        raise HTTPException(status_code=400, detail="لا يوجد بائع متاح")

    if images and len(images) > 12:
        raise HTTPException(status_code=400, detail="الحد الأقصى المسموح به هو 12 صورة فقط لكل سيارة")

    saved_images: List[str] = []
    if images:
        for img in images:
            if not img or not img.filename:
                continue
            ext = os.path.splitext(img.filename)[1].lower() or ".jpg"
            fname = f"car_{uuid.uuid4().hex}{ext}"
            out_path = UPLOADS_DIR / fname
            content = await img.read()
            if content:
                with open(out_path, "wb") as f:
                    f.write(content)
                saved_images.append(f"/uploads/{fname}")

    saved_video_url: Optional[str] = None
    if video and video.filename:
        vid_ext = os.path.splitext(video.filename)[1].lower() or ".mp4"
        allowed_vid_exts = {".mp4", ".mov", ".webm", ".avi", ".mkv"}
        if vid_ext not in allowed_vid_exts:
            raise HTTPException(status_code=400, detail="صيغة الفيديو غير مدعومة (استخدم MP4 أو MOV أو WEBM)")
        vid_name = f"video_{uuid.uuid4().hex}{vid_ext}"
        vid_path = UPLOADS_DIR / vid_name
        vid_bytes = await video.read()
        if vid_bytes:
            with open(vid_path, "wb") as f:
                f.write(vid_bytes)
            saved_video_url = f"/uploads/{vid_name}"

    saved_pdf_url: Optional[str] = None
    if inspection_pdf and inspection_pdf.filename:
        pdf_ext = os.path.splitext(inspection_pdf.filename)[1].lower()
        if pdf_ext != ".pdf":
            raise HTTPException(status_code=400, detail="ملف تقرير الفحص يجب أن يكون بصيغة PDF")
        pdf_name = f"report_{uuid.uuid4().hex}.pdf"
        pdf_path = UPLOADS_DIR / pdf_name
        pdf_bytes = await inspection_pdf.read()
        if pdf_bytes:
            with open(pdf_path, "wb") as f:
                f.write(pdf_bytes)
            saved_pdf_url = f"/uploads/{pdf_name}"

    title = f"{brand} {model} {year}"
    car = Car(
        seller_id=seller.id,
        auction_type=normalize_auction_type(auction_type),
        title=title,
        brand=brand,
        model=model,
        year=year,
        color=color.strip() if color and color.strip() else None,
        vin=vin.strip().upper() if vin and vin.strip() else None,
        run_status=run_status or "Run and Drive",
        location_url=location_url.strip() if location_url and location_url.strip() else None,
        mileage_km=mileage_km,
        fuel_type=fuel_type,
        transmission=transmission,
        city=city,
        condition_badge=condition_badge,
        inspection_center=inspection_center.strip() if inspection_center and inspection_center.strip() else None,
        inspection_pdf_url=saved_pdf_url,
        video_url=saved_video_url,
        inspection_notes=inspection_notes,
        images_json=json.dumps(saved_images),
        main_image_url=saved_images[0] if saved_images else None,
    )
    db.add(car)
    db.flush()

    now = datetime.utcnow()
    auction = Auction(
        car_id=car.id,
        starting_price=float(starting_price),
        current_price=float(starting_price),
        reserve_price=float(reserve_price) if reserve_price and float(reserve_price) > 0 else None,
        min_increment=float(min_increment),
        required_deposit=float(required_deposit),
        buy_now_price=float(buy_now_price) if buy_now_price else None,
        commission_rate=PLATFORM_COMMISSION_RATE,
        platform_commission=0.0,
        total_payable=0.0,
        status="LIVE",
        starts_at=now,
        ends_at=now + timedelta(hours=FIXED_AUCTION_HOURS),
    )
    db.add(auction)
    db.commit()
    db.refresh(auction)

    result = serialize_auction(auction, db)
    await manager.broadcast({"event": "auction_created", "auction": result})
    return result


@app.get("/auctions/")
def list_auctions(
    q: Optional[str] = Query(default=None),
    auction_type: Optional[str] = Query(default=None),
    brand: Optional[str] = Query(default=None),
    city: Optional[str] = Query(default=None),
    fuel_type: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    run_status: Optional[str] = Query(default=None),
    condition_badge: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
):
    finalize_expired_auctions(db)

    query = db.query(Auction).join(Car, Auction.car_id == Car.id)
    if auction_type and auction_type.strip():
        query = query.filter(Car.auction_type == normalize_auction_type(auction_type))
    if brand:
        query = query.filter(Car.brand.ilike(f"%{brand}%"))
    if city:
        query = query.filter(Car.city.ilike(f"%{city}%"))
    if fuel_type:
        query = query.filter(Car.fuel_type.ilike(f"%{fuel_type}%"))
    if run_status:
        query = query.filter(Car.run_status == run_status)
    if condition_badge:
        query = query.filter(Car.condition_badge.ilike(f"%{condition_badge}%"))
    if status:
        query = query.filter(Auction.status == status)

    if q and q.strip():
        term = q.strip().lstrip("#")
        conditions = [
            Car.title.ilike(f"%{term}%"),
            Car.brand.ilike(f"%{term}%"),
            Car.model.ilike(f"%{term}%"),
            Car.vin.ilike(f"%{term}%"),
            Car.city.ilike(f"%{term}%"),
        ]
        if term.isdigit():
            num = int(term)
            conditions.append(Auction.id == num)
            conditions.append(Car.year == num)
        query = query.filter(or_(*conditions))

    auctions = query.order_by(Auction.id.desc()).all()
    return [serialize_auction(a, db) for a in auctions]


@app.get("/auctions/{auction_id}")
def get_auction(auction_id: int, db: Session = Depends(get_db)):
    finalize_expired_auctions(db)
    auction = db.query(Auction).filter(Auction.id == auction_id).first()
    if not auction:
        raise HTTPException(status_code=404, detail="المزاد غير موجود")
    return serialize_auction(auction, db)


@app.patch("/auctions/{auction_id}")
async def update_auction(auction_id: int, payload: AuctionUpdate, db: Session = Depends(get_db)):
    auction = db.query(Auction).filter(Auction.id == auction_id).first()
    if not auction:
        raise HTTPException(status_code=404, detail="المزاد غير موجود")

    data = payload.model_dump(exclude_unset=True)
    for key, val in data.items():
        if key == "inspection_notes" and auction.car:
            auction.car.inspection_notes = val
        elif hasattr(auction, key):
            setattr(auction, key, val)

    if auction.status == "ENDED" and auction.winner_id:
        comm, total = calculate_commission(auction.current_price, auction.commission_rate or PLATFORM_COMMISSION_RATE)
        auction.platform_commission = comm
        auction.total_payable = total

    db.commit()
    db.refresh(auction)
    result = serialize_auction(auction, db)
    await manager.broadcast({"event": "auction_updated", "auction": result})
    return result


@app.post("/auctions/{auction_id}/end-now")
async def end_auction_now(auction_id: int, db: Session = Depends(get_db)):
    auction = db.query(Auction).filter(Auction.id == auction_id).first()
    if not auction:
        raise HTTPException(status_code=404, detail="المزاد غير موجود")

    auction.status = "ENDED"
    auction.ends_at = datetime.utcnow()
    if auction.winner_id:
        comm, total = calculate_commission(auction.current_price, auction.commission_rate or PLATFORM_COMMISSION_RATE)
        auction.platform_commission = comm
        auction.total_payable = total
    refund_non_winners(db, auction, auction.winner_id)
    db.commit()
    db.refresh(auction)

    result = serialize_auction(auction, db)
    await manager.broadcast({"event": "auction_ended", "auction": result})
    return result


@app.delete("/auctions/{auction_id}")
async def delete_auction(auction_id: int, db: Session = Depends(get_db)):
    auction = db.query(Auction).filter(Auction.id == auction_id).first()
    if not auction:
        raise HTTPException(status_code=404, detail="المزاد غير موجود")

    refund_non_winners(db, auction, winner_id=None)
    car = auction.car
    db.delete(auction)
    if car:
        db.delete(car)
    db.commit()

    await manager.broadcast({"event": "auction_deleted", "auction_id": auction_id})
    return {"deleted": True, "auction_id": auction_id}


# ---------------- Bidding & Auto-Bid ----------------

@app.post("/auctions/{auction_id}/bid")
async def place_bid(auction_id: int, payload: BidCreate, db: Session = Depends(get_db)):
    finalize_expired_auctions(db)

    auction = db.query(Auction).filter(Auction.id == auction_id).first()
    if not auction:
        raise HTTPException(status_code=404, detail="المزاد غير موجود")
    if auction.status != "LIVE" or datetime.utcnow() >= auction.ends_at:
        raise HTTPException(status_code=400, detail="انتهى وقت المزاد")

    bidder = db.query(User).filter(User.id == payload.bidder_id).first()
    if not bidder:
        raise HTTPException(status_code=404, detail="المزايد غير موجود")

    has_bids = len(auction.bids) > 0
    min_allowed = float(auction.current_price) + float(auction.min_increment) if has_bids else float(auction.starting_price)
    if float(payload.amount) < min_allowed:
        raise HTTPException(status_code=400, detail=f"أقل مزايدة مقبولة هي {min_allowed:,.0f} ج.م")

    bid, time_extended = apply_single_bid_internal(db, auction, bidder, float(payload.amount), is_auto=False)
    auto_triggered, auto_extended = resolve_auto_bids(db, auction, bidder.id)
    if auto_extended:
        time_extended = True

    db.commit()
    db.refresh(auction)

    result = serialize_auction(auction, db)
    await manager.broadcast({
        "event": "bid_placed",
        "auction": result,
        "bid": {
            "id": bid.id,
            "bidder_id": bidder.id,
            "bidder_name": bidder.full_name,
            "amount": bid.amount,
            "is_auto": bool(bid.is_auto),
        },
        "auto_bid_triggered": auto_triggered,
        "time_extended": time_extended,
    })
    return result


@app.post("/auctions/{auction_id}/auto-bid")
async def set_auto_bid(auction_id: int, payload: AutoBidCreate, db: Session = Depends(get_db)):
    finalize_expired_auctions(db)

    auction = db.query(Auction).filter(Auction.id == auction_id).first()
    if not auction:
        raise HTTPException(status_code=404, detail="المزاد غير موجود")
    if auction.status != "LIVE" or datetime.utcnow() >= auction.ends_at:
        raise HTTPException(status_code=400, detail="انتهى وقت المزاد")

    bidder = db.query(User).filter(User.id == payload.bidder_id).first()
    if not bidder:
        raise HTTPException(status_code=404, detail="المزايد غير موجود")

    has_bids = len(auction.bids) > 0
    min_allowed = float(auction.current_price) + float(auction.min_increment) if has_bids else float(auction.starting_price)
    if float(payload.max_amount) < min_allowed:
        raise HTTPException(
            status_code=400,
            detail=f"الحد الأقصى للمزايدة التلقائية يجب أن يكون {min_allowed:,.0f} ج.م على الأقل",
        )

    hold_deposit_if_needed(db, auction, bidder)

    auto_bid = (
        db.query(AutoBid)
        .filter(AutoBid.auction_id == auction.id, AutoBid.bidder_id == bidder.id)
        .first()
    )
    if auto_bid:
        auto_bid.max_amount = float(payload.max_amount)
        auto_bid.is_active = True
        auto_bid.updated_at = datetime.utcnow()
    else:
        auto_bid = AutoBid(
            auction_id=auction.id,
            bidder_id=bidder.id,
            max_amount=float(payload.max_amount),
            is_active=True,
            updated_at=datetime.utcnow(),
        )
        db.add(auto_bid)

    time_extended = False
    if auction.winner_id != bidder.id:
        _, ext = apply_single_bid_internal(db, auction, bidder, min_allowed, is_auto=True)
        if ext:
            time_extended = True

    auto_triggered, auto_ext = resolve_auto_bids(db, auction, bidder.id)
    if auto_ext:
        time_extended = True

    db.commit()
    db.refresh(auction)

    result = serialize_auction(auction, db)
    await manager.broadcast({
        "event": "bid_placed",
        "auction": result,
        "auto_bid_triggered": True,
        "time_extended": time_extended,
    })
    return result


@app.delete("/auctions/{auction_id}/auto-bid/{bidder_id}")
async def cancel_auto_bid(auction_id: int, bidder_id: int, db: Session = Depends(get_db)):
    auto_bid = (
        db.query(AutoBid)
        .filter(AutoBid.auction_id == auction_id, AutoBid.bidder_id == bidder_id)
        .first()
    )
    if not auto_bid:
        raise HTTPException(status_code=404, detail="لا يوجد حد أقصى نشط لهذا الحساب")
    auto_bid.is_active = False
    db.commit()

    auction = db.query(Auction).filter(Auction.id == auction_id).first()
    if auction:
        result = serialize_auction(auction, db)
        await manager.broadcast({"event": "auction_updated", "auction": result})
    return {"cancelled": True}


@app.post("/auctions/{auction_id}/buy-now")
async def buy_now(auction_id: int, payload: BuyNowRequest, db: Session = Depends(get_db)):
    finalize_expired_auctions(db)

    auction = db.query(Auction).filter(Auction.id == auction_id).first()
    if not auction:
        raise HTTPException(status_code=404, detail="المزاد غير موجود")
    if auction.status != "LIVE":
        raise HTTPException(status_code=400, detail="المزاد منتهٍ بالفعل")
    if not auction.buy_now_price:
        raise HTTPException(status_code=400, detail="هذه السيارة لا تدعم الشراء الفوري")

    buyer = db.query(User).filter(User.id == payload.buyer_id).first()
    if not buyer:
        raise HTTPException(status_code=404, detail="المشتري غير موجود")

    hold_deposit_if_needed(db, auction, buyer)

    price = float(auction.buy_now_price)
    comm, total = calculate_commission(price, auction.commission_rate or PLATFORM_COMMISSION_RATE)

    bid = Bid(auction_id=auction.id, bidder_id=buyer.id, amount=price, is_auto=False)
    db.add(bid)

    auction.current_price = price
    auction.platform_commission = comm
    auction.total_payable = total
    auction.winner_id = buyer.id
    auction.status = "ENDED"
    auction.ends_at = datetime.utcnow()

    refund_non_winners(db, auction, buyer.id)
    db.commit()
    db.refresh(auction)

    result = serialize_auction(auction, db)
    await manager.broadcast({"event": "auction_ended", "auction": result})
    return result


# ---------------- WebSocket Endpoint ----------------

@app.websocket("/ws/auctions")
async def websocket_endpoint(websocket: WebSocket):
    await manager.connect(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket)
    except Exception:
        manager.disconnect(websocket)