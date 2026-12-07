import schedule
import time
import sys
from datetime import datetime
from pathlib import Path

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from utils.logger import app_logger
from main import SchoolFeeSender
from config.settings import settings

class MonthlyScheduler:
    """Schedule monthly fee challan sending"""

    def __init__(self):
        self.is_running = False
        app_logger.info("Monthly scheduler initialized")

    def send_monthly_challans(self):
        """Send fee challans for the current month"""
        try:
            current_month = datetime.now().strftime('%B_%Y')
            app_logger.info(f"Starting monthly challan sending for {current_month}")

            # Look for monthly fee file
            input_folder = settings.INPUT_FOLDER

            # Try different file naming patterns
            possible_files = [
                input_folder / f"fees_{current_month.lower()}.xlsx",
                input_folder / f"{current_month.lower()}_fees.xlsx",
                input_folder / f"monthly_fees.xlsx",
                input_folder / "current_month_fees.xlsx"
            ]

            fee_file = None
            for file_path in possible_files:
                if file_path.exists():
                    fee_file = file_path
                    break

            if not fee_file:
                app_logger.warning(f"No fee file found for {current_month}. Checked: {[str(f) for f in possible_files]}")
                print(f"\n[WARNING] No fee file found for {current_month}")
                print(f"Please place your Excel file in: {input_folder}")
                print(f"Expected filename: fees_{current_month.lower()}.xlsx")
                return

            # Process the file
            print(f"\n{'='*70}")
            print(f"MONTHLY FEE CHALLAN SENDING - {current_month}")
            print(f"{'='*70}")
            print(f"File: {fee_file.name}")
            print(f"Time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
            print(f"{'='*70}\n")

            app = SchoolFeeSender(dry_run=False)
            app.process_file(fee_file)

            app_logger.info(f"Monthly challan sending completed for {current_month}")
            print(f"\n{'='*70}")
            print(f"Monthly sending completed successfully!")
            print(f"{'='*70}\n")

        except Exception as e:
            app_logger.error(f"Error in monthly challan sending: {e}")
            print(f"\n[ERROR] Failed to send monthly challans: {e}")

    def schedule_monthly(self, day=1, hour=9, minute=0):
        """
        Schedule monthly challan sending

        Args:
            day: Day of month (1-31)
            hour: Hour (0-23)
            minute: Minute (0-59)
        """
        # Schedule for specific day of month
        schedule_time = f"{hour:02d}:{minute:02d}"

        # Check every day if it's the target day
        schedule.every().day.at(schedule_time).do(self._check_and_send, target_day=day)

        app_logger.info(f"Scheduled monthly sending for day {day} at {schedule_time}")
        print(f"\n{'='*70}")
        print(f"MONTHLY SCHEDULER CONFIGURED")
        print(f"{'='*70}")
        print(f"Sending Date: {day} of every month")
        print(f"Sending Time: {schedule_time}")
        print(f"{'='*70}\n")

    def _check_and_send(self, target_day):
        """Check if today is the target day and send"""
        today = datetime.now().day

        if today == target_day:
            # Check if already sent today
            last_sent_file = settings.BASE_DIR / "last_monthly_send.txt"
            today_str = datetime.now().strftime('%Y-%m-%d')

            if last_sent_file.exists():
                with open(last_sent_file, 'r') as f:
                    last_sent = f.read().strip()
                    if last_sent == today_str:
                        app_logger.info("Already sent today, skipping")
                        return

            # Send challans
            self.send_monthly_challans()

            # Mark as sent
            with open(last_sent_file, 'w') as f:
                f.write(today_str)

    def start(self, day=1, hour=9, minute=0):
        """
        Start the scheduler

        Args:
            day: Day of month (1-31, default: 1)
            hour: Hour (0-23, default: 9)
            minute: Minute (0-59, default: 0)
        """
        self.schedule_monthly(day, hour, minute)
        self.is_running = True

        print(f"\n{'='*70}")
        print(f"SCHEDULER STARTED")
        print(f"{'='*70}")
        print(f"Monitoring for: Day {day} of every month at {hour:02d}:{minute:02d}")
        print(f"Press Ctrl+C to stop")
        print(f"{'='*70}\n")

        try:
            while self.is_running:
                schedule.run_pending()
                time.sleep(60)  # Check every minute
        except KeyboardInterrupt:
            print("\n\nScheduler stopped by user")
            app_logger.info("Scheduler stopped by user")
            self.is_running = False

    def stop(self):
        """Stop the scheduler"""
        self.is_running = False
        schedule.clear()
        app_logger.info("Scheduler stopped")

def main():
    """Main entry point for scheduler"""
    import argparse

    parser = argparse.ArgumentParser(description='Monthly Fee Challan Scheduler')
    parser.add_argument('--day', type=int, default=1, help='Day of month (1-31, default: 1)')
    parser.add_argument('--hour', type=int, default=9, help='Hour (0-23, default: 9)')
    parser.add_argument('--minute', type=int, default=0, help='Minute (0-59, default: 0)')
    parser.add_argument('--test', action='store_true', help='Test run immediately')

    args = parser.parse_args()

    scheduler = MonthlyScheduler()

    if args.test:
        print("\n[TEST MODE] Running immediate test send...")
        scheduler.send_monthly_challans()
    else:
        scheduler.start(day=args.day, hour=args.hour, minute=args.minute)

if __name__ == '__main__':
    main()
