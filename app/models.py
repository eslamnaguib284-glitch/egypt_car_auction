from datetime import datetime
from sqlalchemy import Column, Integer, String, Float, DateTime, ForeignKey, Text, Boolean
from sqlalchemy.orm import relationship
from .database import Base


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    full_name = Column(String(120), nullable=False)
    phone = Column(String(30), unique=True, index=True, nullable=False)
    role = Column(String(20), default="BOTH", nullable=False)
    deposit_balance = Column(Float, default=0.0, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    cars = relationship("Car", back_populates="seller")
    bids = relationship("Bid", back_populates="bidder")
    auto_bids = relationship("AutoBid", back_populates="bidder", cascade="all, delete-orphan")
    transactions = relationship("WalletTransaction", back_populates="user", cascade="all, delete-orphan")


class Car(Base):
    __tablename__ = "cars"

    id = Column(Integer, primary_key=True, index=True)
    seller_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    auction_type = Column(String(20), default="USED", nullable=False, index=True)
    title = Column(String(200), nullable=False)
    brand = Column(String(80), index=True, nullable=False)
    model = Column(String(80), index=True, nullable=False)
    year = Column(Integer, index=True, nullable=False)
    vin = Column(String(50), nullable=True, index=True)
    city = Column(String(80), index=True, nullable=False)
    location_url = Column(String(500), nullable=True)
    mileage_km = Column(Integer, default=0)
    transmission = Column(String(30), default="Automatic")
    fuel_type = Column(String(30), default="بنزين")
    condition_badge = Column(String(60), default="فحص معتمد")
    run_status = Column(String(60), default="Run and Drive")
    inspection_center = Column(String(150), nullable=True)
    inspection_notes = Column(Text, nullable=True)
    inspection_pdf_url = Column(String(500), nullable=True)
    main_image_url = Column(String(500), nullable=True)
    extra_images = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    seller = relationship("User", back_populates="cars")
    auction = relationship("Auction", back_populates="car", uselist=False, cascade="all, delete-orphan")


class Auction(Base):
    __tablename__ = "auctions"

    id = Column(Integer, primary_key=True, index=True)
    car_id = Column(Integer, ForeignKey("cars.id"), unique=True, nullable=False)
    starting_price = Column(Float, nullable=False)
    current_price = Column(Float, nullable=False)
    reserve_price = Column(Float, nullable=True)
    buy_now_price = Column(Float, nullable=True)
    min_increment = Column(Float, default=5000.0, nullable=False)
    required_deposit = Column(Float, default=10000.0, nullable=False)
    commission_rate = Column(Float, default=0.025, nullable=False)
    platform_commission = Column(Float, default=0.0, nullable=False)
    total_payable = Column(Float, default=0.0, nullable=False)
    status = Column(String(20), default="LIVE", index=True)
    winner_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    ends_at = Column(DateTime, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    car = relationship("Car", back_populates="auction")
    bids = relationship("Bid", back_populates="auction", cascade="all, delete-orphan")
    auto_bids = relationship("AutoBid", back_populates="auction", cascade="all, delete-orphan")
    transactions = relationship("WalletTransaction", back_populates="auction")


class Bid(Base):
    __tablename__ = "bids"

    id = Column(Integer, primary_key=True, index=True)
    auction_id = Column(Integer, ForeignKey("auctions.id"), nullable=False, index=True)
    bidder_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    amount = Column(Float, nullable=False)
    deposit_held = Column(Float, default=0.0, nullable=False)
    is_auto = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    auction = relationship("Auction", back_populates="bids")
    bidder = relationship("User", back_populates="bids")


class AutoBid(Base):
    __tablename__ = "auto_bids"

    id = Column(Integer, primary_key=True, index=True)
    auction_id = Column(Integer, ForeignKey("auctions.id"), nullable=False, index=True)
    bidder_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    max_amount = Column(Float, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow)

    auction = relationship("Auction", back_populates="auto_bids")
    bidder = relationship("User", back_populates="auto_bids")


class WalletTransaction(Base):
    __tablename__ = "wallet_transactions"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    auction_id = Column(Integer, ForeignKey("auctions.id"), nullable=True)
    tx_type = Column(String(30), nullable=False)
    amount = Column(Float, nullable=False)
    balance_after = Column(Float, nullable=False)
    description = Column(String(300), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    user = relationship("User", back_populates="transactions")
    auction = relationship("Auction", back_populates="transactions")