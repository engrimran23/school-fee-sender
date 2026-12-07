import os
import logging
from pathlib import Path
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

class Settings:
    """Application configuration settings"""

    # WhatsApp Web (No API credentials needed!)
    # The system uses WhatsApp Web through browser automation

    # File Paths
    BASE_DIR = Path(__file__).resolve().parent.parent
    INPUT_FOLDER = BASE_DIR / os.getenv('INPUT_FOLDER', 'data/input')
    TEMPLATE_FOLDER = BASE_DIR / os.getenv('TEMPLATE_FOLDER', 'data/templates')
    LOG_FOLDER = BASE_DIR / os.getenv('LOG_FOLDER', 'data/logs')

    # Database
    DATABASE_URL = os.getenv('DATABASE_URL', 'sqlite:///database/school_fees.db')

    # Application Settings
    LOG_LEVEL = os.getenv('LOG_LEVEL', 'INFO')
    CHALLAN_FORMAT = os.getenv('CHALLAN_FORMAT', 'text')
    MAX_RETRY_ATTEMPTS = int(os.getenv('MAX_RETRY_ATTEMPTS', 3))
    RATE_LIMIT_DELAY = float(os.getenv('RATE_LIMIT_DELAY', 1))
    ENABLE_SCHEDULING = os.getenv('ENABLE_SCHEDULING', 'false').lower() == 'true'

    # School Information
    SCHOOL_NAME = os.getenv('SCHOOL_NAME', 'ABC School')
    SCHOOL_ADDRESS = os.getenv('SCHOOL_ADDRESS', '123 Main Street')
    SCHOOL_PHONE = os.getenv('SCHOOL_PHONE', '+92-300-1234567')
    SCHOOL_EMAIL = os.getenv('SCHOOL_EMAIL', 'admin@abcschool.edu')
    SCHOOL_LICENSE_KEY = os.getenv('SCHOOL_LICENSE_KEY', '')

    # Payment Information
    BANK_NAME = os.getenv('BANK_NAME', 'Bank Name')
    ACCOUNT_NUMBER = os.getenv('ACCOUNT_NUMBER', '1234567890')
    ACCOUNT_TITLE = os.getenv('ACCOUNT_TITLE', 'ABC School')

    # Rate Limiting
    RATE_LIMIT_MAX_CALLS = 80  # WhatsApp allows 80 messages per minute
    RATE_LIMIT_PERIOD = 60  # seconds

    @classmethod
    def validate(cls):
        """Warn if school-specific settings are still at factory defaults."""
        warnings = []
        if cls.SCHOOL_NAME in ('', 'ABC School'):
            warnings.append("  - SCHOOL_NAME is not set in .env (currently: 'ABC School')")
        if cls.SCHOOL_EMAIL in ('', 'admin@abcschool.edu'):
            warnings.append("  - SCHOOL_EMAIL is not set in .env")
        if cls.BANK_NAME in ('', 'Bank Name'):
            warnings.append("  - BANK_NAME is not set in .env")
        if cls.ACCOUNT_NUMBER in ('', '1234567890'):
            warnings.append("  - ACCOUNT_NUMBER is not set in .env")
        if warnings:
            import sys
            print("\n[WARNING] Some settings are still at default values. Edit your .env file:")
            for w in warnings:
                print(w)
            print()
        return True

    @classmethod
    def create_directories(cls):
        """Create necessary directories if they don't exist"""
        cls.INPUT_FOLDER.mkdir(parents=True, exist_ok=True)
        cls.TEMPLATE_FOLDER.mkdir(parents=True, exist_ok=True)
        cls.LOG_FOLDER.mkdir(parents=True, exist_ok=True)
        (cls.BASE_DIR / 'database').mkdir(parents=True, exist_ok=True)

settings = Settings()
