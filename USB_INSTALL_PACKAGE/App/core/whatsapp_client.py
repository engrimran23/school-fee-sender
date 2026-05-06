import requests
import time
from collections import deque
from datetime import datetime
from config.settings import settings
from utils.logger import whatsapp_logger, error_logger

class RateLimiter:
    """Rate limiter for WhatsApp API calls"""

    def __init__(self, max_calls=80, period=60):
        self.max_calls = max_calls
        self.period = period
        self.calls = deque()

    def wait_if_needed(self):
        """Wait if rate limit would be exceeded"""
        now = time.time()

        # Remove old calls outside the time window
        while self.calls and self.calls[0] < now - self.period:
            self.calls.popleft()

        # If at limit, wait
        if len(self.calls) >= self.max_calls:
            sleep_time = self.period - (now - self.calls[0])
            if sleep_time > 0:
                whatsapp_logger.info(f"Rate limit reached, waiting {sleep_time:.2f} seconds")
                time.sleep(sleep_time)

        self.calls.append(time.time())

class WhatsAppClient:
    """WhatsApp Business API client"""

    def __init__(self):
        self.api_url = settings.WHATSAPP_API_URL
        self.phone_number_id = settings.WHATSAPP_PHONE_NUMBER_ID
        self.access_token = settings.WHATSAPP_API_TOKEN
        self.rate_limiter = RateLimiter(
            max_calls=settings.RATE_LIMIT_MAX_CALLS,
            period=settings.RATE_LIMIT_PERIOD
        )

        if not self.access_token or not self.phone_number_id:
            raise ValueError("WhatsApp API credentials not configured")

    def send_text_message(self, phone_number, message):
        """
        Send text message via WhatsApp

        Args:
            phone_number: Recipient phone number (E.164 format)
            message: Message text

        Returns:
            Dictionary with response data
        """
        # Apply rate limiting
        self.rate_limiter.wait_if_needed()

        url = f"{self.api_url}/{self.phone_number_id}/messages"
        headers = {
            "Authorization": f"Bearer {self.access_token}",
            "Content-Type": "application/json"
        }

        payload = {
            "messaging_product": "whatsapp",
            "to": phone_number,
            "type": "text",
            "text": {
                "body": message
            }
        }

        try:
            whatsapp_logger.info(f"Sending message to {phone_number}")
            response = requests.post(url, json=payload, headers=headers, timeout=30)

            if response.status_code == 200:
                result = response.json()
                message_id = result.get('messages', [{}])[0].get('id')
                whatsapp_logger.info(f"Message sent successfully to {phone_number}, ID: {message_id}")
                return {
                    'success': True,
                    'message_id': message_id,
                    'phone_number': phone_number
                }
            else:
                error_msg = response.json().get('error', {}).get('message', 'Unknown error')
                error_logger.error(f"Failed to send message to {phone_number}: {error_msg}")
                return {
                    'success': False,
                    'error': error_msg,
                    'status_code': response.status_code,
                    'phone_number': phone_number
                }

        except requests.exceptions.Timeout:
            error_msg = "Request timeout"
            error_logger.error(f"Timeout sending message to {phone_number}")
            return {
                'success': False,
                'error': error_msg,
                'phone_number': phone_number
            }

        except requests.exceptions.RequestException as e:
            error_msg = f"Network error: {str(e)}"
            error_logger.error(f"Network error sending message to {phone_number}: {e}")
            return {
                'success': False,
                'error': error_msg,
                'phone_number': phone_number
            }

        except Exception as e:
            error_msg = f"Unexpected error: {str(e)}"
            error_logger.error(f"Unexpected error sending message to {phone_number}: {e}")
            return {
                'success': False,
                'error': error_msg,
                'phone_number': phone_number
            }

    def send_image_message(self, phone_number, image_url, caption=None):
        """
        Send image message via WhatsApp

        Args:
            phone_number: Recipient phone number (E.164 format)
            image_url: URL of the image to send
            caption: Optional caption for the image

        Returns:
            Dictionary with response data
        """
        # Apply rate limiting
        self.rate_limiter.wait_if_needed()

        url = f"{self.api_url}/{self.phone_number_id}/messages"
        headers = {
            "Authorization": f"Bearer {self.access_token}",
            "Content-Type": "application/json"
        }

        payload = {
            "messaging_product": "whatsapp",
            "to": phone_number,
            "type": "image",
            "image": {
                "link": image_url
            }
        }

        if caption:
            payload["image"]["caption"] = caption

        try:
            whatsapp_logger.info(f"Sending image to {phone_number}")
            response = requests.post(url, json=payload, headers=headers, timeout=30)

            if response.status_code == 200:
                result = response.json()
                message_id = result.get('messages', [{}])[0].get('id')
                whatsapp_logger.info(f"Image sent successfully to {phone_number}, ID: {message_id}")
                return {
                    'success': True,
                    'message_id': message_id,
                    'phone_number': phone_number
                }
            else:
                error_msg = response.json().get('error', {}).get('message', 'Unknown error')
                error_logger.error(f"Failed to send image to {phone_number}: {error_msg}")
                return {
                    'success': False,
                    'error': error_msg,
                    'status_code': response.status_code,
                    'phone_number': phone_number
                }

        except Exception as e:
            error_msg = f"Error: {str(e)}"
            error_logger.error(f"Error sending image to {phone_number}: {e}")
            return {
                'success': False,
                'error': error_msg,
                'phone_number': phone_number
            }

    def retry_with_backoff(self, phone_number, message, max_retries=3):
        """
        Retry sending message with exponential backoff

        Args:
            phone_number: Recipient phone number
            message: Message text
            max_retries: Maximum number of retry attempts

        Returns:
            Dictionary with response data
        """
        for attempt in range(max_retries):
            result = self.send_text_message(phone_number, message)

            if result['success']:
                return result

            # Exponential backoff
            if attempt < max_retries - 1:
                wait_time = (2 ** attempt) * settings.RATE_LIMIT_DELAY
                whatsapp_logger.info(f"Retry attempt {attempt + 1}/{max_retries} for {phone_number}, waiting {wait_time}s")
                time.sleep(wait_time)

        return result

    def validate_phone_number(self, phone_number):
        """
        Validate phone number format

        Args:
            phone_number: Phone number to validate

        Returns:
            Boolean indicating if valid
        """
        # E.164 format: +[country code][number]
        if not phone_number or not isinstance(phone_number, str):
            return False

        if not phone_number.startswith('+'):
            return False

        if len(phone_number) < 10 or len(phone_number) > 16:
            return False

        # Check if rest is numeric
        if not phone_number[1:].isdigit():
            return False

        return True

    def test_connection(self):
        """
        Test WhatsApp API connection

        Returns:
            Boolean indicating if connection is successful
        """
        try:
            url = f"{self.api_url}/{self.phone_number_id}"
            headers = {
                "Authorization": f"Bearer {self.access_token}"
            }

            response = requests.get(url, headers=headers, timeout=10)

            if response.status_code == 200:
                whatsapp_logger.info("WhatsApp API connection successful")
                return True
            else:
                error_logger.error(f"WhatsApp API connection failed: {response.status_code}")
                return False

        except Exception as e:
            error_logger.error(f"WhatsApp API connection test failed: {e}")
            return False
