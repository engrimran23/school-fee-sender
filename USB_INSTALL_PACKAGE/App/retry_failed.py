"""
Script to retry failed PDF messages
"""
import sys
from main import SchoolFeeSender
from utils.logger import app_logger

def main():
    print("\n" + "="*70)
    print("RETRY FAILED MESSAGES")
    print("="*70)
    print("\nThis will retry sending all failed PDF challans.")
    print("Make sure you're ready to scan the WhatsApp Web QR code.\n")

    response = input("Do you want to continue? (yes/no): ")
    if response.lower() not in ['yes', 'y']:
        print("Cancelled.")
        return

    app = SchoolFeeSender(dry_run=False)
    app.retry_failed_messages()

    print("\n" + "="*70)
    print("RETRY COMPLETE")
    print("="*70)

if __name__ == '__main__':
    main()
