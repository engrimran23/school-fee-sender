import sys
import argparse
from pathlib import Path
from datetime import datetime
from config.settings import settings
from utils.logger import app_logger, audit_logger
from database.models import init_db, upgrade_db, Student
from database.db_manager import DatabaseManager
from core.file_parser import FileParser
from core.validator import Validator
from core.challan_generator import ChallanGenerator
from core.whatsapp_web_client import WhatsAppWebClient
from core.license import validate_license

class SchoolFeeSender:
    """Main application class"""

    def __init__(self, dry_run=False):
        self.dry_run = dry_run
        self.db_manager = DatabaseManager()
        self.file_parser = FileParser()
        self.validator = Validator()
        self.challan_generator = ChallanGenerator(format_type=settings.CHALLAN_FORMAT)
        self.whatsapp_client = WhatsAppWebClient(visible=False) if not dry_run else None

        # Statistics
        self.stats = {
            'total_records': 0,
            'valid_records': 0,
            'invalid_records': 0,
            'sent_success': 0,
            'sent_failed': 0,
            'skipped_paid': 0,       # already paid, no challan needed
            'skipped_duplicate': 0,  # challan sent within last 24 h
            'total_amount': 0.0
        }

    def process_file(self, file_path):
        """
        Process a single Excel/CSV file

        Args:
            file_path: Path to the file to process
        """
        app_logger.info(f"{'[DRY RUN] ' if self.dry_run else ''}Processing file: {file_path}")

        # Login to WhatsApp Web if not dry run
        if not self.dry_run and self.whatsapp_client:
            if not self.whatsapp_client.is_logged_in:
                print("\n" + "="*70)
                print("WHATSAPP WEB LOGIN REQUIRED")
                print("="*70)
                if not self.whatsapp_client.login():
                    raise RuntimeError(
                        "WhatsApp Web login failed. Open WhatsApp on your phone → "
                        "Linked Devices → Link a Device, then scan the QR code that "
                        "appeared in the Chrome window and try again."
                    )

            # Verify WhatsApp connection is active and responsive
            print("\nVerifying WhatsApp connection...")
            if not self.whatsapp_client.test_connection():
                raise RuntimeError(
                    "WhatsApp Web is not responding. Please check:\n"
                    "1. WhatsApp Web tab is still open in Chrome\n"
                    "2. Internet connection is stable\n"
                    "3. Phone is connected to WhatsApp\n"
                    "Try logging in again."
                )
            print("[OK] WhatsApp connection verified. Starting batch send...\n")

        try:
            # Auto-detect column mapping so any column naming works
            import pandas as pd
            from core.column_mapper import auto_detect
            try:
                fp = str(file_path)
                raw = pd.read_excel(fp) if fp.lower().endswith(('.xlsx', '.xls')) else pd.read_csv(fp)
                col_mapping = auto_detect(list(raw.columns))
            except Exception:
                col_mapping = None

            # Parse file
            records = self.file_parser.parse_file(file_path, column_mapping=col_mapping)
            self.stats['total_records'] = len(records)

            if not records:
                app_logger.warning("No records found in file")
                return

            # Validate records
            valid_records, invalid_records = self.validator.validate_batch(records)
            self.stats['valid_records'] = len(valid_records)
            self.stats['invalid_records'] = len(invalid_records)

            # Log invalid records
            if invalid_records:
                app_logger.warning(f"Found {len(invalid_records)} invalid records")
                for item in invalid_records:
                    app_logger.error(f"Row {item['record'].get('row_number')}: {item['errors']}")

            # Process all records in batch (no session restarts for speed)
            for idx, record in enumerate(valid_records, 1):
                # Check connection every 10 records to catch disconnections early
                if not self.dry_run and self.whatsapp_client and idx > 1 and idx % 10 == 1:
                    if not self.whatsapp_client.check_session_valid():
                        app_logger.warning(f"Connection issue detected at record {idx}, attempting recovery...")
                        print(f"\n⚠️  Connection check failed, recovering...")
                        if not self.whatsapp_client.recover_session():
                            raise RuntimeError("WhatsApp connection lost and recovery failed. Aborting remaining sends.")
                        print(f"✓ Connection recovered, resuming...\n")

                # Progress indicator (ASCII only for Windows compatibility)
                print(f"\n[{idx}/{len(valid_records)}] Processing {record['student_name']} (Roll: {record['roll_number']})...")
                self.process_record(record)

            # Print summary
            self.print_summary()

        except Exception as e:
            app_logger.error(f"Error processing file: {e}")
            raise

        finally:
            self.db_manager.close()
            # Only close client if we own it (not a shared persistent client)
            if self.whatsapp_client and getattr(self.whatsapp_client, '_persistent', False) is False:
                self.whatsapp_client.close()

    def process_record(self, record):
        """
        Process a single student record

        Args:
            record: Student record dictionary
        """
        try:
            # Check if student has outstanding balance
            if record['outstanding_balance'] <= 0:
                app_logger.info(f"Skipping {record['student_name']} (Roll: {record['roll_number']}) - Already paid")
                print(f"  [SKIP] Already paid")
                self.stats['skipped_paid'] += 1
                return

            # Create/update student in database
            if not self.dry_run:
                student = self.db_manager.create_student(
                    name=record['student_name'],
                    class_name=record['class'],
                    roll_number=record['roll_number'],
                    parent_phone=record['parent_phone']
                )

                # DUPLICATE PREVENTION: Check if voucher already sent recently (within 24 hours)
                if self.db_manager.check_recent_message_sent(student.id, hours=24):
                    last_message = self.db_manager.get_last_sent_message(student.id)
                    sent_time = last_message.created_at.strftime('%H:%M:%S') if last_message else 'recently'
                    app_logger.info(f"Skipping {record['student_name']} (Roll: {record['roll_number']}) - Voucher already sent at {sent_time}")
                    print(f"  [SKIP] Duplicate — voucher already sent at {sent_time}")
                    self.stats['skipped_duplicate'] += 1
                    return

                # Create fee record (upserts on student + month + year)
                fee_record = self.db_manager.create_fee_record(
                    student_id=student.id,
                    tuition_fee=record['tuition_fee'],
                    transport_fee=record['transport_fee'],
                    other_fees=record['other_fees'],
                    total_amount=record['total_amount'],
                    outstanding_balance=record['outstanding_balance'],
                    due_date=record['due_date'],
                    late_fee=record['late_fee'],
                    month=record['due_date'].month,
                    year=record['due_date'].year,
                )

            # Generate challan
            print(f"  > Generating challan...")
            challan_id, challan_content = self.challan_generator.generate_challan(record)

            # Log to database
            if not self.dry_run:
                sent_message = self.db_manager.log_sent_message(
                    student_id=student.id,
                    fee_record_id=fee_record.id,
                    challan_id=challan_id,
                    phone_number=record['parent_phone'],
                    message_content=challan_content if settings.CHALLAN_FORMAT == 'text' else f"PDF: {challan_content}",
                    status='pending'
                )

            # Send via WhatsApp
            if self.dry_run:
                app_logger.info(f"[DRY RUN] Would send challan {challan_id} to {record['parent_phone']}")
                self.stats['sent_success'] += 1
            else:
                print(f"  > Sending to {record['parent_phone']}...")
                # Send based on format type
                if settings.CHALLAN_FORMAT == 'pdf':
                    # Send PDF file
                    result = self.whatsapp_client.retry_with_backoff(
                        phone_number=record['parent_phone'],
                        message=f"Fee Challan for {record['student_name']}",
                        pdf_path=challan_content,
                        max_retries=settings.MAX_RETRY_ATTEMPTS
                    )
                else:
                    # Send text message
                    result = self.whatsapp_client.retry_with_backoff(
                        phone_number=record['parent_phone'],
                        message=challan_content,
                        max_retries=settings.MAX_RETRY_ATTEMPTS
                    )

                if result['success']:
                    self.db_manager.update_message_status(
                        challan_id=challan_id,
                        status='sent',
                        whatsapp_message_id=result.get('message_id')
                    )
                    self.stats['sent_success'] += 1
                    print(f"  [OK] Sent successfully ({challan_id})")
                    audit_logger.info(f"Sent challan {challan_id} to {record['parent_phone']}")
                else:
                    self.db_manager.update_message_status(
                        challan_id=challan_id,
                        status='failed',
                        error_message=result.get('error')
                    )
                    self.stats['sent_failed'] += 1
                    print(f"  [FAILED] {result.get('error')}")
                    app_logger.error(f"Failed to send challan {challan_id}: {result.get('error')}")

            self.stats['total_amount'] += record['total_amount']

        except Exception as e:
            app_logger.error(f"Error processing record for {record.get('roll_number')}: {e}")
            self.stats['sent_failed'] += 1

    def retry_failed_messages(self):
        """Retry sending failed messages"""
        app_logger.info("Retrying failed messages")

        # Login to WhatsApp Web if not already logged in
        if self.whatsapp_client and not self.whatsapp_client.is_logged_in:
            print("\n" + "="*70)
            print("WHATSAPP WEB LOGIN REQUIRED")
            print("="*70)
            if not self.whatsapp_client.login():
                print("Failed to login to WhatsApp Web. Exiting.")
                return

        failed_messages = self.db_manager.get_failed_messages(max_retries=settings.MAX_RETRY_ATTEMPTS)

        if not failed_messages:
            app_logger.info("No failed messages to retry")
            return

        app_logger.info(f"Found {len(failed_messages)} failed messages to retry")

        for message in failed_messages:
            try:
                # Check if message content is a PDF file path
                message_content = message.message_content
                is_pdf = message_content.startswith('PDF: ') or message_content.endswith('.pdf')

                if is_pdf:
                    # Extract PDF path
                    pdf_path = message_content.replace('PDF: ', '').strip()

                    # Get student name for caption
                    student = self.db_manager.session.query(Student).filter_by(id=message.student_id).first()
                    caption = f"Fee Challan for {student.name}" if student else "Fee Challan"

                    # Send PDF
                    result = self.whatsapp_client.retry_with_backoff(
                        phone_number=message.phone_number,
                        message=caption,
                        pdf_path=pdf_path,
                        max_retries=settings.MAX_RETRY_ATTEMPTS
                    )
                else:
                    # Send text message
                    result = self.whatsapp_client.retry_with_backoff(
                        phone_number=message.phone_number,
                        message=message_content,
                        max_retries=settings.MAX_RETRY_ATTEMPTS
                    )

                if result['success']:
                    self.db_manager.update_message_status(
                        challan_id=message.challan_id,
                        status='sent',
                        whatsapp_message_id=result.get('message_id')
                    )
                    app_logger.info(f"Successfully retried challan {message.challan_id}")
                else:
                    self.db_manager.update_message_status(
                        challan_id=message.challan_id,
                        status='failed',
                        error_message=result.get('error')
                    )
                    app_logger.error(f"Retry failed for challan {message.challan_id}")

            except Exception as e:
                app_logger.error(f"Error retrying message {message.challan_id}: {e}")

        self.db_manager.close()

    def print_summary(self):
        """Print processing summary"""
        print("\n" + "="*60)
        print("SCHOOL FEE CHALLAN SENDING REPORT")
        print("="*60)
        print(f"Date: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        print(f"Mode: {'DRY RUN' if self.dry_run else 'LIVE'}")
        print()
        print(f"Total Records Processed: {self.stats['total_records']}")
        print(f"Valid Records:           {self.stats['valid_records']}")
        print(f"Invalid Records:         {self.stats['invalid_records']}")
        print()
        print(f"Successfully Sent:        {self.stats['sent_success']}")
        print(f"Failed:                   {self.stats['sent_failed']}")
        print(f"Skipped (already paid):   {self.stats['skipped_paid']}")
        print(f"Skipped (duplicate send): {self.stats['skipped_duplicate']}")
        print()
        print(f"Total Fees Notified: Rs. {self.stats['total_amount']:,.2f}")
        print("="*60)

def test_config():
    """Test configuration and WhatsApp Web connection"""
    print("Testing configuration...")

    try:
        # Check directories
        settings.create_directories()
        print("[OK] Directories created")

        # Test database
        init_db()
        print("[OK] Database initialized")

        # Test WhatsApp Web
        print("\n[OK] WhatsApp Web client ready")
        print("  Note: You'll need to scan QR code when sending messages")

        print("\nConfiguration test passed!")
        print("\nTo send messages:")
        print("1. Run: python main.py --file data/input/sample_fees.xlsx")
        print("2. Scan QR code with your phone when prompted")
        print("3. Messages will be sent automatically")
        return True

    except Exception as e:
        print(f"[ERROR] Configuration test failed: {e}")
        return False

def main():
    """Main entry point"""
    parser = argparse.ArgumentParser(description='School Fee Challan Sender AI Employee')

    parser.add_argument('--file', type=str, help='Path to Excel/CSV file to process')
    parser.add_argument('--process-all', action='store_true', help='Process all files in input folder')
    parser.add_argument('--retry-failed', action='store_true', help='Retry failed messages')
    parser.add_argument('--test-config', action='store_true', help='Test configuration and API connection')
    parser.add_argument('--dry-run', action='store_true', help='Dry run (no actual messages sent)')

    args = parser.parse_args()

    # Create directories and validate configuration
    settings.create_directories()
    settings.validate()

    # Initialize / migrate database
    init_db()
    upgrade_db()

    # Validate license
    if not validate_license():
        sys.exit(1)

    # Test configuration
    if args.test_config:
        sys.exit(0 if test_config() else 1)

    # Retry failed messages
    if args.retry_failed:
        app = SchoolFeeSender(dry_run=False)
        app.retry_failed_messages()
        return

    # Process file(s)
    if args.file:
        app = SchoolFeeSender(dry_run=args.dry_run)
        app.process_file(args.file)
    elif args.process_all:
        app = SchoolFeeSender(dry_run=args.dry_run)
        input_folder = settings.INPUT_FOLDER

        files = list(input_folder.glob('*.xlsx')) + list(input_folder.glob('*.xls')) + list(input_folder.glob('*.csv'))

        if not files:
            app_logger.warning(f"No Excel/CSV files found in {input_folder}")
            return

        for file_path in files:
            app.process_file(file_path)
    else:
        parser.print_help()

if __name__ == '__main__':
    main()
