import sys
from pathlib import Path
import argparse
from datetime import datetime
import pandas as pd

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from database.db_manager import DatabaseManager
from utils.logger import app_logger
from config.settings import settings

class PaymentRecorder:
    """Record student payments and update records"""

    def __init__(self):
        self.db_manager = DatabaseManager()

    def record_payment(self, roll_number, amount, payment_date,
                       payment_method=None, receipt_number=None,
                       fee_month=None, fee_year=None):
        """
        Record a single payment and link it to the matching fee voucher.

        Args:
            roll_number:    Student roll number
            amount:         Payment amount (must be > 0)
            payment_date:   Payment date (datetime or 'YYYY-MM-DD' string, not future)
            payment_method: Optional payment method
            receipt_number: Optional receipt number
            fee_month:      Month (1-12) of the fee voucher to link (defaults to payment month)
            fee_year:       Year of the fee voucher to link (defaults to payment year)
        """
        try:
            # --- Validate amount ---
            if amount <= 0:
                print(f"[ERROR] Payment amount must be positive, got {amount}")
                return False

            # --- Parse / validate date ---
            if isinstance(payment_date, str):
                payment_date = datetime.strptime(payment_date, '%Y-%m-%d')
            if payment_date > datetime.now():
                print(f"[ERROR] Payment date {payment_date.strftime('%Y-%m-%d')} is in the future")
                return False

            # --- Find student ---
            student = self.db_manager.get_student_by_roll(roll_number)
            if not student:
                print(f"[ERROR] Student not found: {roll_number}")
                return False

            # --- Find matching fee voucher ---
            month = fee_month or payment_date.month
            year = fee_year or payment_date.year
            fee_record = self.db_manager.get_fee_record_by_month(student.id, month, year)
            fee_record_id = fee_record.id if fee_record else None

            if fee_record:
                if amount > fee_record.outstanding_balance:
                    print(f"[WARNING] Payment Rs. {amount:,.2f} exceeds outstanding balance "
                          f"Rs. {fee_record.outstanding_balance:,.2f}. Recording anyway.")
            else:
                print(f"[WARNING] No fee voucher found for {month}/{year}. "
                      f"Payment recorded without voucher link.")

            # --- Record payment ---
            self.db_manager.add_payment(
                student_id=student.id,
                amount_paid=amount,
                payment_date=payment_date,
                payment_method=payment_method,
                receipt_number=receipt_number,
                fee_record_id=fee_record_id,
            )

            print(f"[OK] Payment recorded for {student.name} (Roll: {roll_number})")
            print(f"     Amount:  Rs. {amount:,.2f}")
            print(f"     Date:    {payment_date.strftime('%Y-%m-%d')}")
            if fee_record:
                print(f"     Voucher: {month}/{year}  |  New balance: Rs. {fee_record.outstanding_balance:,.2f}")
            if payment_method:
                print(f"     Method:  {payment_method}")
            if receipt_number:
                print(f"     Receipt: {receipt_number}")

            app_logger.info(f"Payment recorded: {roll_number} - Rs. {amount}")
            return True

        except Exception as e:
            print(f"[ERROR] Failed to record payment: {e}")
            app_logger.error(f"Payment recording error: {e}")
            return False

    def record_bulk_payments(self, csv_file):
        """
        Record multiple payments from CSV file

        CSV Format:
        Roll Number, Amount, Date, Payment Method, Receipt Number

        Args:
            csv_file: Path to CSV file
        """
        try:
            df = pd.read_csv(csv_file)

            required_columns = ['Roll Number', 'Amount', 'Date']
            for col in required_columns:
                if col not in df.columns:
                    print(f"[ERROR] Missing required column: {col}")
                    return False

            print(f"\n{'='*70}")
            print(f"BULK PAYMENT RECORDING")
            print(f"{'='*70}")
            print(f"File: {csv_file}")
            print(f"Total Payments: {len(df)}")
            print(f"{'='*70}\n")

            success_count = 0
            failed_count = 0

            for idx, row in df.iterrows():
                roll_number = str(row['Roll Number']).strip()
                amount = float(row['Amount'])
                date = row['Date']
                method = row.get('Payment Method', None)
                receipt = row.get('Receipt Number', None)

                if self.record_payment(roll_number, amount, date, method, receipt):
                    success_count += 1
                else:
                    failed_count += 1

                print()  # Blank line between records

            print(f"{'='*70}")
            print(f"SUMMARY")
            print(f"{'='*70}")
            print(f"Total: {len(df)}")
            print(f"Success: {success_count}")
            print(f"Failed: {failed_count}")
            print(f"{'='*70}\n")

            return True

        except Exception as e:
            print(f"[ERROR] Failed to process bulk payments: {e}")
            app_logger.error(f"Bulk payment error: {e}")
            return False

    def update_excel_file(self, excel_file, roll_number, new_outstanding_balance):
        """
        Update outstanding balance in Excel file

        Args:
            excel_file: Path to Excel file
            roll_number: Student roll number
            new_outstanding_balance: New outstanding balance
        """
        try:
            df = pd.read_excel(excel_file)

            # Find student row
            mask = df['Roll Number'].astype(str) == str(roll_number)
            if not mask.any():
                print(f"[WARNING] Student {roll_number} not found in Excel file")
                return False

            # Update outstanding balance
            df.loc[mask, 'Outstanding Balance'] = new_outstanding_balance

            # Save back to Excel
            df.to_excel(excel_file, index=False, engine='openpyxl')

            print(f"[OK] Excel file updated: {excel_file}")
            return True

        except Exception as e:
            print(f"[ERROR] Failed to update Excel file: {e}")
            return False

    def generate_receipt(self, roll_number, amount, payment_date):
        """Generate payment receipt"""
        try:
            student = self.db_manager.get_student_by_roll(roll_number)
            if not student:
                return None

            receipt = f"""
{'='*70}
PAYMENT RECEIPT
{'='*70}

School: {settings.SCHOOL_NAME}
Address: {settings.SCHOOL_ADDRESS}
Phone: {settings.SCHOOL_PHONE}

Date: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
Receipt No: RCP-{datetime.now().strftime('%Y%m%d')}-{roll_number}

STUDENT DETAILS:
Name: {student.name}
Class: {student.class_name}
Roll Number: {student.roll_number}

PAYMENT DETAILS:
Amount Paid: Rs. {amount:,.2f}
Payment Date: {payment_date.strftime('%Y-%m-%d')}

{'='*70}
Thank you for your payment!
{'='*70}
"""
            return receipt

        except Exception as e:
            print(f"[ERROR] Failed to generate receipt: {e}")
            return None

def main():
    """Main entry point"""
    parser = argparse.ArgumentParser(description='Record Student Payments')

    parser.add_argument('--roll', type=str, help='Student roll number')
    parser.add_argument('--amount', type=float, help='Payment amount')
    parser.add_argument('--date', type=str, help='Payment date (YYYY-MM-DD)')
    parser.add_argument('--method', type=str, help='Payment method (optional)')
    parser.add_argument('--receipt', type=str, help='Receipt number (optional)')
    parser.add_argument('--fee-month', type=int, help='Month (1-12) of the fee voucher to link')
    parser.add_argument('--fee-year', type=int, help='Year of the fee voucher to link')
    parser.add_argument('--file', type=str, help='CSV file with bulk payments')
    parser.add_argument('--excel', type=str, help='Excel file to update (optional)')

    args = parser.parse_args()

    recorder = PaymentRecorder()

    if args.file:
        # Bulk payment recording
        recorder.record_bulk_payments(args.file)
    elif args.roll and args.amount and args.date:
        # Single payment recording
        success = recorder.record_payment(
            roll_number=args.roll,
            amount=args.amount,
            payment_date=args.date,
            payment_method=args.method,
            receipt_number=args.receipt,
            fee_month=args.fee_month,
            fee_year=args.fee_year,
        )

        if success:
            # Generate receipt
            receipt = recorder.generate_receipt(
                roll_number=args.roll,
                amount=args.amount,
                payment_date=datetime.strptime(args.date, '%Y-%m-%d')
            )
            if receipt:
                print(receipt)

                # Save receipt to file
                receipt_file = settings.BASE_DIR / f"receipts/receipt_{args.roll}_{args.date}.txt"
                receipt_file.parent.mkdir(exist_ok=True)
                with open(receipt_file, 'w') as f:
                    f.write(receipt)
                print(f"Receipt saved: {receipt_file}")

            # Update Excel if provided
            if args.excel:
                # Calculate new outstanding balance
                # (This is simplified - in production, fetch from database)
                print(f"\n[INFO] To update Excel file, please manually update Outstanding Balance")
                print(f"       Or use: python tools/update_excel.py --file {args.excel}")
    else:
        parser.print_help()

if __name__ == '__main__':
    main()
