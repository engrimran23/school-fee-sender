from datetime import datetime
from sqlalchemy import create_engine, Column, Integer, String, Float, DateTime, ForeignKey, Text, UniqueConstraint
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import relationship, sessionmaker
from config.settings import settings

Base = declarative_base()

class Student(Base):
    __tablename__ = 'students'

    id = Column(Integer, primary_key=True)
    school_email = Column(String(200), default='', index=True)
    name = Column(String(200), nullable=False)
    class_name = Column(String(50), nullable=False)
    roll_number = Column(String(50), nullable=False)
    parent_phone = Column(String(20), nullable=False)
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    fee_records = relationship('FeeRecord', back_populates='student')
    sent_messages = relationship('SentMessage', back_populates='student')
    payment_history = relationship('PaymentHistory', back_populates='student')

    def __repr__(self):
        return f"<Student(name='{self.name}', roll='{self.roll_number}')>"

class FeeRecord(Base):
    __tablename__ = 'fee_records'
    __table_args__ = (
        UniqueConstraint('student_id', 'month', 'year', name='uq_student_month_year'),
    )

    id = Column(Integer, primary_key=True)
    student_id = Column(Integer, ForeignKey('students.id'), nullable=False)
    month = Column(Integer, nullable=False, default=0)   # 1-12
    year = Column(Integer, nullable=False, default=0)    # e.g. 2026
    status = Column(String(20), default='issued')        # issued | partial | paid | overdue
    tuition_fee = Column(Float, default=0.0)
    transport_fee = Column(Float, default=0.0)
    other_fees = Column(Float, default=0.0)
    total_amount = Column(Float, nullable=False)
    outstanding_balance = Column(Float, default=0.0)
    due_date = Column(DateTime, nullable=False)
    late_fee = Column(Float, default=0.0)
    challan_ref = Column(String(30), default='')
    created_at = Column(DateTime, default=datetime.now)

    student = relationship('Student', back_populates='fee_records')
    sent_messages = relationship('SentMessage', back_populates='fee_record')
    payments = relationship('PaymentHistory', back_populates='fee_record')

    def __repr__(self):
        return f"<FeeRecord(student_id={self.student_id}, {self.month}/{self.year}, status={self.status})>"

class SentMessage(Base):
    __tablename__ = 'sent_messages'

    id = Column(Integer, primary_key=True)
    student_id = Column(Integer, ForeignKey('students.id'), nullable=False)
    fee_record_id = Column(Integer, ForeignKey('fee_records.id'), nullable=False)
    challan_id = Column(String(50), unique=True, nullable=False)
    phone_number = Column(String(20), nullable=False)
    message_content = Column(Text, nullable=False)
    whatsapp_message_id = Column(String(100))
    status = Column(String(20), default='pending')  # pending | sent | failed
    sent_at = Column(DateTime)
    error_message = Column(Text)
    retry_count = Column(Integer, default=0)
    created_at = Column(DateTime, default=datetime.now)

    student = relationship('Student', back_populates='sent_messages')
    fee_record = relationship('FeeRecord', back_populates='sent_messages')

    def __repr__(self):
        return f"<SentMessage(challan_id='{self.challan_id}', status='{self.status}')>"

class PaymentHistory(Base):
    __tablename__ = 'payment_history'

    id = Column(Integer, primary_key=True)
    student_id = Column(Integer, ForeignKey('students.id'), nullable=False)
    fee_record_id = Column(Integer, ForeignKey('fee_records.id'), nullable=True)
    amount_paid = Column(Float, nullable=False)
    payment_date = Column(DateTime, nullable=False)
    payment_method = Column(String(50))
    receipt_number = Column(String(100))
    created_at = Column(DateTime, default=datetime.now)

    student = relationship('Student', back_populates='payment_history')
    fee_record = relationship('FeeRecord', back_populates='payments')

    def __repr__(self):
        return f"<PaymentHistory(student_id={self.student_id}, amount={self.amount_paid})>"


class ReminderLog(Base):
    __tablename__ = 'reminder_logs'
    __table_args__ = (
        UniqueConstraint('fee_record_id', 'reminder_type', name='uq_reminder_fee_type'),
    )

    id            = Column(Integer, primary_key=True)
    student_id    = Column(Integer, ForeignKey('students.id'), nullable=False)
    fee_record_id = Column(Integer, ForeignKey('fee_records.id'), nullable=False)
    reminder_type = Column(String(20), nullable=False)  # '3day' | 'due' | 'overdue'
    phone_number  = Column(String(20), nullable=False)
    status        = Column(String(20), default='sent')  # sent | failed
    sent_at       = Column(DateTime, default=datetime.now)

    student    = relationship('Student')
    fee_record = relationship('FeeRecord')

    def __repr__(self):
        return f"<ReminderLog(student_id={self.student_id}, type={self.reminder_type}, status={self.status})>"


def get_engine():
    db_url = settings.DATABASE_URL
    if db_url.startswith('sqlite:///'):
        db_path = db_url.replace('sqlite:///', '')
        if not db_path.startswith('/'):
            db_path = str(settings.BASE_DIR / db_path)
            db_url = f'sqlite:///{db_path}'
    return create_engine(db_url, echo=False)

def get_session():
    engine = get_engine()
    Session = sessionmaker(bind=engine)
    return Session()

def init_db():
    engine = get_engine()
    Base.metadata.create_all(engine)
    return engine

def upgrade_db():
    """Add new columns to an existing database without destroying data."""
    import sqlite3
    db_url = settings.DATABASE_URL
    if 'sqlite' not in db_url:
        return  # Only handles SQLite

    db_path = db_url.replace('sqlite:///', '')
    if not db_path.startswith('/'):
        db_path = str(settings.BASE_DIR / db_path)

    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        migrations = [
            ("fee_records",    "ALTER TABLE fee_records ADD COLUMN month INTEGER DEFAULT 0"),
            ("fee_records",    "ALTER TABLE fee_records ADD COLUMN year INTEGER DEFAULT 0"),
            ("fee_records",    "ALTER TABLE fee_records ADD COLUMN status VARCHAR(20) DEFAULT 'issued'"),
            ("fee_records",    "ALTER TABLE fee_records ADD COLUMN challan_ref VARCHAR(30) DEFAULT ''"),
            ("payment_history","ALTER TABLE payment_history ADD COLUMN fee_record_id INTEGER REFERENCES fee_records(id)"),
            ("students",       "ALTER TABLE students ADD COLUMN school_email VARCHAR(200) DEFAULT ''"),
            ("reminder_logs",  """CREATE TABLE IF NOT EXISTS reminder_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id INTEGER NOT NULL REFERENCES students(id),
                fee_record_id INTEGER NOT NULL REFERENCES fee_records(id),
                reminder_type VARCHAR(20) NOT NULL,
                phone_number VARCHAR(20) NOT NULL,
                status VARCHAR(20) DEFAULT 'sent',
                sent_at DATETIME,
                UNIQUE(fee_record_id, reminder_type)
            )"""),
        ]
        for _, sql in migrations:
            try:
                cursor.execute(sql)
            except sqlite3.OperationalError:
                pass  # Column already exists

        conn.commit()
        conn.close()
    except Exception:
        pass  # DB may not exist yet — init_db() will create it
