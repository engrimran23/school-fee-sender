import pytest
from unittest.mock import Mock, patch
from core.whatsapp_client import WhatsAppClient, RateLimiter
import time

class TestRateLimiter:
    """Test rate limiter"""

    def test_rate_limiter_basic(self):
        """Test basic rate limiting"""
        limiter = RateLimiter(max_calls=3, period=1)

        # Should allow first 3 calls
        for i in range(3):
            limiter.wait_if_needed()

        # 4th call should wait
        start = time.time()
        limiter.wait_if_needed()
        elapsed = time.time() - start

        # Should have waited some time
        assert elapsed > 0

class TestWhatsAppClient:
    """Test WhatsApp client"""

    def test_validate_phone_number(self):
        """Test phone number validation"""
        client = WhatsAppClient()

        # Valid numbers
        assert client.validate_phone_number('+923001234567') == True
        assert client.validate_phone_number('+14155552671') == True

        # Invalid numbers
        assert client.validate_phone_number('invalid') == False
        assert client.validate_phone_number('') == False
        assert client.validate_phone_number('123') == False
        assert client.validate_phone_number('03001234567') == False  # Missing +

    @patch('requests.post')
    def test_send_text_message_success(self, mock_post):
        """Test successful message sending"""
        # Mock successful response
        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            'messages': [{'id': 'wamid.test123'}]
        }
        mock_post.return_value = mock_response

        client = WhatsAppClient()
        result = client.send_text_message('+923001234567', 'Test message')

        assert result['success'] == True
        assert result['message_id'] == 'wamid.test123'

    @patch('requests.post')
    def test_send_text_message_failure(self, mock_post):
        """Test failed message sending"""
        # Mock error response
        mock_response = Mock()
        mock_response.status_code = 400
        mock_response.json.return_value = {
            'error': {'message': 'Invalid phone number'}
        }
        mock_post.return_value = mock_response

        client = WhatsAppClient()
        result = client.send_text_message('+923001234567', 'Test message')

        assert result['success'] == False
        assert 'Invalid phone number' in result['error']
