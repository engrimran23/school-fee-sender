import pytest
from core.file_parser import FileParser
from pathlib import Path
import pandas as pd
from datetime import datetime

class TestFileParser:
    """Test file parser functionality"""

    def test_clean_phone_number(self):
        """Test phone number cleaning"""
        parser = FileParser(default_country='PK')

        # Valid formats
        assert parser.clean_phone_number('+923001234567') == '+923001234567'
        assert parser.clean_phone_number('03001234567') == '+923001234567'
        assert parser.clean_phone_number('0300-1234567') == '+923001234567'
        assert parser.clean_phone_number('0300 123 4567') == '+923001234567'

        # Invalid formats
        assert parser.clean_phone_number('invalid') is None
        assert parser.clean_phone_number('') is None
        assert parser.clean_phone_number('123') is None

    def test_parse_date(self):
        """Test date parsing"""
        parser = FileParser()

        # Valid dates
        date1 = parser.parse_date('2026-05-15')
        assert isinstance(date1, datetime)
        assert date1.year == 2026

        date2 = parser.parse_date('15/05/2026')
        assert isinstance(date2, datetime)

        # Invalid dates
        assert parser.parse_date('invalid') is None
        assert parser.parse_date('') is None

    def test_calculate_late_fee(self):
        """Test late fee calculation"""
        parser = FileParser()

        # Past due date
        past_date = datetime(2026, 1, 1)
        late_fee = parser.calculate_late_fee(past_date, 10000)
        assert late_fee > 0

        # Future due date
        future_date = datetime(2026, 12, 31)
        late_fee = parser.calculate_late_fee(future_date, 10000)
        assert late_fee == 0
