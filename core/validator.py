import phonenumbers
from datetime import datetime
from utils.logger import app_logger

class Validator:
    """Validate student fee records"""

    def __init__(self, default_country='PK'):
        self.default_country = default_country

    def validate_record(self, record):
        """
        Validate a complete student record

        Args:
            record: Dictionary containing student record

        Returns:
            Tuple (is_valid, error_messages)
        """
        errors = []

        # Validate required fields
        if not self.validate_required_fields(record):
            errors.append("Missing required fields")

        # Validate phone number
        if not self.validate_phone_number(record.get('parent_phone')):
            errors.append(f"Invalid phone number: {record.get('parent_phone')}")

        # Validate amounts
        amount_errors = self.validate_amounts(record)
        if amount_errors:
            errors.extend(amount_errors)

        # Validate date
        if not self.validate_date(record.get('due_date')):
            errors.append(f"Invalid due date: {record.get('due_date')}")

        # Validate names
        if not self.validate_name(record.get('student_name')):
            errors.append("Invalid student name")

        is_valid = len(errors) == 0
        return is_valid, errors

    def validate_required_fields(self, record):
        """Check if all required fields are present and non-empty"""
        required_fields = ['student_name', 'class', 'roll_number', 'parent_phone', 'total_amount', 'due_date']

        for field in required_fields:
            if field not in record or not record[field]:
                return False

        return True

    def validate_phone_number(self, phone):
        """
        Validate phone number format

        Args:
            phone: Phone number string (should be E.164 format)

        Returns:
            Boolean indicating if valid
        """
        if not phone:
            return False

        try:
            parsed = phonenumbers.parse(phone, None)
            return phonenumbers.is_valid_number(parsed)
        except Exception:
            return False

    def validate_amounts(self, record):
        """
        Validate all amount fields

        Args:
            record: Student record dictionary

        Returns:
            List of error messages
        """
        errors = []

        # Check total amount
        total_amount = record.get('total_amount', 0)
        if not isinstance(total_amount, (int, float)) or total_amount <= 0:
            errors.append(f"Invalid total amount: {total_amount}")

        # Check individual fees
        tuition = record.get('tuition_fee', 0)
        transport = record.get('transport_fee', 0)
        other = record.get('other_fees', 0)

        if not all(isinstance(x, (int, float)) and x >= 0 for x in [tuition, transport, other]):
            errors.append("Invalid fee amounts (must be non-negative numbers)")

        # Check outstanding balance
        outstanding = record.get('outstanding_balance', 0)
        if not isinstance(outstanding, (int, float)) or outstanding < 0:
            errors.append(f"Invalid outstanding balance: {outstanding}")

        # Outstanding should not exceed total
        if outstanding > total_amount:
            errors.append(f"Outstanding balance ({outstanding}) exceeds total amount ({total_amount})")

        return errors

    def validate_date(self, date_value):
        """
        Validate date value

        Args:
            date_value: Date to validate

        Returns:
            Boolean indicating if valid
        """
        if not date_value:
            return False

        if not isinstance(date_value, datetime):
            return False

        # Date should not be too far in the past (more than 1 year)
        one_year_ago = datetime.now().replace(year=datetime.now().year - 1)
        if date_value < one_year_ago:
            return False

        return True

    def validate_name(self, name):
        """
        Validate student name

        Args:
            name: Student name string

        Returns:
            Boolean indicating if valid
        """
        if not name or not isinstance(name, str):
            return False

        # Name should be at least 2 characters
        if len(name.strip()) < 2:
            return False

        return True

    def validate_batch(self, records):
        """
        Validate a batch of records and check for duplicates

        Args:
            records: List of student records

        Returns:
            Tuple (valid_records, invalid_records)
        """
        valid_records = []
        invalid_records = []
        seen_roll_numbers = set()

        for record in records:
            # Check for duplicate roll numbers
            roll_number = record.get('roll_number')
            if roll_number in seen_roll_numbers:
                app_logger.warning(f"Duplicate roll number found: {roll_number}")
                invalid_records.append({
                    'record': record,
                    'errors': ['Duplicate roll number']
                })
                continue

            # Validate record
            is_valid, errors = self.validate_record(record)

            if is_valid:
                valid_records.append(record)
                seen_roll_numbers.add(roll_number)
            else:
                app_logger.warning(f"Invalid record for roll number {roll_number}: {errors}")
                invalid_records.append({
                    'record': record,
                    'errors': errors
                })

        app_logger.info(f"Validation complete: {len(valid_records)} valid, {len(invalid_records)} invalid")
        return valid_records, invalid_records
