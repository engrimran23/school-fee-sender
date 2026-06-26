"""Database models for the License Server.

Three tables only — accounts, the trial counter (folded into the school row),
and the license keys you issue.
"""
from datetime import datetime
from sqlalchemy import (create_engine, Column, Integer, String, DateTime,
                        ForeignKey)
from sqlalchemy.orm import declarative_base, sessionmaker, relationship

import config

Base = declarative_base()


class School(Base):
    __tablename__ = "schools"

    id = Column(Integer, primary_key=True)
    email = Column(String(255), unique=True, nullable=False, index=True)
    password_hash = Column(String(255), nullable=False)
    school_name = Column(String(255))
    hardware_id = Column(String(255))          # for PC-binding (added in Phase 3)
    trial_used = Column(Integer, default=0)    # free trial counter (0..TRIAL_LIMIT)
    created_at = Column(DateTime, default=datetime.utcnow)

    licenses = relationship("License", back_populates="school")


class License(Base):
    __tablename__ = "licenses"

    id = Column(Integer, primary_key=True)
    key = Column(String(40), unique=True, nullable=False, index=True)
    plan = Column(String(20), default="yearly")    # monthly | yearly | trial
    status = Column(String(20), default="unused")  # unused | active | suspended | expired
    expiry_date = Column(DateTime)
    school_id = Column(Integer, ForeignKey("schools.id"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    activated_at = Column(DateTime)

    school = relationship("School", back_populates="licenses")


engine = create_engine(config.DATABASE_URL, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine)


def init_db():
    Base.metadata.create_all(engine)
