import pytest
from core.challan_generator import ChallanGenerator
from datetime import datetime

class TestChallanGenerator:
    """Test challan generation"""

    def test_generate_text_challan(self):
        """Test text challan generation"""
        generator = ChallanGenerator(format_type='text')

        record = {
            'student_name': 'Ahmed Ali',
            'class': '5-A',
            'roll_number': '2024001',
            'parent_phone': '+923001234567',
            'tuition_fee': 5000,
            'transport_fee': 2000,
            'other_fees': 500,
            'total_amount': 7500,
            'outstanding_balance': 7500,
            'due_date': datetime(2026, 5, 15),
            'late_fee': 0,
            'last_payment_amount': 0,
            'last_payment_date': None
        }

        challan_id, challan_text = generator.generate_text_challan(record)

        # Verify challan ID format
        assert challan_id.startswith('CH-')
        assert len(challan_id) > 10

        # Verify challan content
        assert 'Ahmed Ali' in challan_text
        assert '5-A' in challan_text
        assert '2024001' in challan_text
        assert '7,500.00' in challan_text
        assert 'FEE CHALLAN' in challan_text

    def test_create_challan_id(self):
        """Test challan ID generation"""
        generator = ChallanGenerator()

        challan_id1 = generator.create_challan_id()
        challan_id2 = generator.create_challan_id()

        # IDs should be unique
        assert challan_id1 != challan_id2

        # ID format
        assert challan_id1.startswith('CH-')
        assert len(challan_id1.split('-')) == 3

    def test_format_currency(self):
        """Test currency formatting"""
        generator = ChallanGenerator()

        assert generator.format_currency(1000) == '1,000.00'
        assert generator.format_currency(1234.56) == '1,234.56'
        assert generator.format_currency(0) == '0.00'
