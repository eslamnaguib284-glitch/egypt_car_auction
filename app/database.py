from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base

# في البداية نستخدم SQLite للتجربة الفورية، وعند الرفع نغير الرابط إلى PostgreSQL
DATABASE_URL = "sqlite:///./car_auction.db"

engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False}  # خاص بـ SQLite فقط
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()