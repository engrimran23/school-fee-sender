import pandas as pd
from pathlib import Path
from datetime import datetime
import phonenumbers
from utils.logger import app_logger

class FileParser:
    """Parse Excel/CSV files containing student fee records"""

    REQUIRED_COLUMNS = [
        'Student Name',
        'Class',
        'Roll Number',
        'Parent Phone',
        'Total Amount',
        'Due Date'
    ]

    OPTIONAL_COLUMNS = [
        'Tuition Fee',
        'Transport Fee',
        'Other Fees',
        'Outstanding Balance',
        'Last Payment Amount',
        'Last Payment Date'
    ]

    def __init__(self, default_country='PK'):
        self.default_country = default_country

    def parse_file(self, file_path, column_mapping=None):
        """
        Parse Excel or CSV file and return list of student records.

        column_mapping: optional {internal_field: original_file_column} dict
                        produced by core.column_mapper.auto_detect().
                        When supplied the file's columns are renamed to the
                        standard names before parsing.
        """
        file_path = Path(file_path)

        if not file_path.exists():
            raise FileNotFoundError(f"File not found: {file_path}")

        app_logger.info(f"Parsing file: {file_path}")

        # Read file based on extension
        if file_path.suffix.lower() in ['.xlsx', '.xls']:
            df = pd.read_excel(file_path)
        elif file_path.suffix.lower() == '.csv':
            df = pd.read_csv(file_path)
        else:
            raise ValueError(f"Unsupported file format: {file_path.suffix}")

        # Apply dynamic column mapping if provided
        if column_mapping:
            from core.column_mapper import apply_mapping
            df = apply_mapping(df, column_mapping)

        # Validate columns
        self.validate_columns(df)

        # Parse records
        records = []
        for idx, row in df.iterrows():
            try:
                record = self.parse_row(row, idx + 2)  # +2 for Excel row number (header + 0-index)
                if record:
                    records.append(record)
            except Exception as e:
                app_logger.error(f"Error parsing row {idx + 2}: {e}")
                continue

        app_logger.info(f"Successfully parsed {len(records)} records from {file_path.name}")
        return records

    def validate_columns(self, df):
        """Validate that required columns exist in dataframe"""
        missing_columns = [col for col in self.REQUIRED_COLUMNS if col not in df.columns]

        if missing_columns:
            raise ValueError(f"Missing required columns: {', '.join(missing_columns)}")

        app_logger.debug(f"All required columns present: {self.REQUIRED_COLUMNS}")
        return True

    def parse_row(self, row, row_number):
        """
        Parse a single row into a student record

        Args:
            row: Pandas Series representing a row
            row_number: Row number for error reporting

        Returns:
            Dictionary containing student record
        """
        # Skip empty rows
        if pd.isna(row['Student Name']) or pd.isna(row['Roll Number']):
            app_logger.warning(f"Row {row_number}: Skipping empty row")
            return None

        # Clean and format phone number
        phone = self.clean_phone_number(str(row['Parent Phone']))
        if not phone:
            app_logger.error(f"Row {row_number}: Invalid phone number: {row['Parent Phone']}")
            return None

        # Parse due date
        due_date = self.parse_date(row['Due Date'])
        if not due_date:
            app_logger.error(f"Row {row_number}: Invalid due date: {row['Due Date']}")
            return None

        tuition_fee   = self._safe_float(row.get('Tuition Fee'))
        transport_fee = self._safe_float(row.get('Transport Fee'))
        other_fees    = self._safe_float(row.get('Other Fees'))

        total_amount = self._safe_float(row['Total Amount'])
        # Auto-calculate Total Amount from breakdown when the column is empty
        if total_amount <= 0 and (tuition_fee + transport_fee + other_fees) > 0:
            total_amount = tuition_fee + transport_fee + other_fees
            app_logger.info(f"Row {row_number}: Total Amount auto-calculated as {total_amount}")

        if total_amount <= 0:
            app_logger.error(f"Row {row_number}: Invalid or zero Total Amount")
            return None

        # Calculate late fee after total_amount is known
        late_fee = self.calculate_late_fee(due_date, total_amount)

        # Build record
        record = {
            'student_name': str(row['Student Name']).strip(),
            'class': str(row['Class']).strip(),
            'roll_number': str(row['Roll Number']).strip(),
            'parent_phone': phone,
            'tuition_fee': tuition_fee,
            'transport_fee': transport_fee,
            'other_fees': other_fees,
            'total_amount': total_amount,
            'outstanding_balance': self._safe_float(row.get('Outstanding Balance'), default=total_amount),
            'due_date': due_date,
            'late_fee': late_fee,
            'last_payment_amount': self._safe_float(row.get('Last Payment Amount')),
            'last_payment_date': self.parse_date(row.get('Last Payment Date')) if pd.notna(row.get('Last Payment Date')) else None,
            'row_number': row_number
        }

        return record

    def clean_phone_number(self, phone_str):
        """
        Clean and format phone number to E.164 format

        Args:
            phone_str: Phone number string

        Returns:
            Formatted phone number or None if invalid
        """
        try:
            # Remove common separators
            phone_str = str(phone_str).strip().replace(' ', '').replace('-', '').replace('(', '').replace(')', '')

            # Parse phone number
            parsed = phonenumbers.parse(phone_str, self.default_country)

            # Validate
            if phonenumbers.is_valid_number(parsed):
                return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)
            else:
                return None
        except Exception as e:
            app_logger.debug(f"Phone number parsing error: {e}")
            return None

    def parse_date(self, date_value):
        """
        Parse date from various formats

        Args:
            date_value: Date value (string, datetime, or timestamp)

        Returns:
            datetime object or None if invalid
        """
        if pd.isna(date_value):
            return None

        try:
            # If already datetime
            if isinstance(date_value, datetime):
                return date_value

            # If pandas Timestamp
            if isinstance(date_value, pd.Timestamp):
                return date_value.to_pydatetime()

            # Try parsing string
            if isinstance(date_value, str):
                # Try common formats
                for fmt in ['%Y-%m-%d', '%d/%m/%Y', '%m/%d/%Y', '%d-%m-%Y']:
                    try:
                        return datetime.strptime(date_value, fmt)
                    except ValueError:
                        continue

            return None
        except Exception as e:
            app_logger.debug(f"Date parsing error: {e}")
            return None

    @staticmethod
    def _safe_float(val, default=0.0):
        """Convert val to float, returning default for None/NaN/empty."""
        if val is None:
            return default
        try:
            if pd.isna(val):
                return default
        except (TypeError, ValueError):
            pass
        try:
            return float(val)
        except (ValueError, TypeError):
            return default

    def calculate_late_fee(self, due_date, total_amount, late_fee_percentage=0.05):
        """
        Calculate late fee if past due date

        Args:
            due_date: Due date
            total_amount: Total fee amount
            late_fee_percentage: Late fee percentage (default 5%)

        Returns:
            Late fee amount
        """
        if not due_date:
            return 0.0

        today = datetime.now()
        if today > due_date:
            days_late = (today - due_date).days
            if days_late > 0:
                return round(total_amount * late_fee_percentage, 2)

        return 0.0
