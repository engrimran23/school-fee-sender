from sqlalchemy.orm import Session
from database.models import Student, FeeRecord, SentMessage, PaymentHistory, get_session, init_db
from datetime import datetime
from utils.logger import app_logger

class DatabaseManager:
    """Database operations manager"""

    def __init__(self, db_path=None):
        if db_path:
            from sqlalchemy import create_engine
            from sqlalchemy.orm import sessionmaker
            engine = create_engine(f'sqlite:///{db_path}', echo=False,
                                   connect_args={'check_same_thread': False})
            self.session = sessionmaker(bind=engine)()
        else:
            self.session = get_session()

    def close(self):
        self.session.close()

    # ── Student ──────────────────────────────────────────────────────────────

    def create_student(self, name, class_name, roll_number, parent_phone,
                       school_email=''):
        """Create or update student record, scoped to school_email."""
        try:
            q = self.session.query(Student).filter_by(roll_number=roll_number)
            if school_email:
                q = q.filter_by(school_email=school_email)
            student = q.first()
            if student:
                student.name = name
                student.class_name = class_name
                student.parent_phone = parent_phone
                student.updated_at = datetime.now()
            else:
                student = Student(
                    name=name,
                    class_name=class_name,
                    roll_number=roll_number,
                    parent_phone=parent_phone,
                    school_email=school_email,
                )
                self.session.add(student)
            self.session.commit()
            return student
        except Exception as e:
            self.session.rollback()
            app_logger.error(f"Error creating student: {e}")
            raise

    def get_student_by_roll(self, roll_number, school_email=''):
        q = self.session.query(Student).filter_by(roll_number=roll_number)
        if school_email:
            q = q.filter_by(school_email=school_email)
        return q.first()

    # ── Fee record ───────────────────────────────────────────────────────────

    def get_fee_record_by_month(self, student_id, month, year):
        """Return the fee record for a specific student/month/year, or None."""
        return self.session.query(FeeRecord).filter_by(
            student_id=student_id, month=month, year=year
        ).first()

    def create_fee_record(self, student_id, tuition_fee, transport_fee, other_fees,
                          total_amount, outstanding_balance, due_date, late_fee=0.0,
                          month=None, year=None):
        """
        Upsert a fee record for student/month/year.

        If a record already exists for this month and payments have been made,
        the outstanding_balance from the DB is preserved (not overwritten by Excel).
        """
        try:
            month = month or due_date.month
            year = year or due_date.year

            existing = self.get_fee_record_by_month(student_id, month, year)

            if existing:
                # Update fee amounts (may change between runs)
                existing.tuition_fee = tuition_fee
                existing.transport_fee = transport_fee
                existing.other_fees = other_fees
                existing.total_amount = total_amount
                existing.due_date = due_date
                existing.late_fee = late_fee

                # Only refresh outstanding_balance from Excel if no payment has been made yet
                total_paid = sum(p.amount_paid for p in existing.payments)
                if total_paid == 0:
                    existing.outstanding_balance = outstanding_balance

                # Refresh status
                existing.status = self._compute_status(existing.outstanding_balance, total_amount, due_date)
                self.session.commit()
                return existing

            fee_record = FeeRecord(
                student_id=student_id,
                month=month,
                year=year,
                tuition_fee=tuition_fee,
                transport_fee=transport_fee,
                other_fees=other_fees,
                total_amount=total_amount,
                outstanding_balance=outstanding_balance,
                due_date=due_date,
                late_fee=late_fee,
                status=self._compute_status(outstanding_balance, total_amount, due_date),
            )
            self.session.add(fee_record)
            self.session.commit()
            return fee_record
        except Exception as e:
            self.session.rollback()
            app_logger.error(f"Error creating fee record: {e}")
            raise

    def update_fee_record_after_payment(self, fee_record_id):
        """Recalculate outstanding_balance and status from actual payment history."""
        try:
            fee_record = self.session.query(FeeRecord).filter_by(id=fee_record_id).first()
            if not fee_record:
                return

            total_paid = sum(p.amount_paid for p in fee_record.payments)
            fee_record.outstanding_balance = max(0.0, fee_record.total_amount - total_paid)
            fee_record.status = self._compute_status(
                fee_record.outstanding_balance, fee_record.total_amount, fee_record.due_date
            )
            self.session.commit()
        except Exception as e:
            self.session.rollback()
            app_logger.error(f"Error updating fee record after payment: {e}")
            raise

    @staticmethod
    def _compute_status(outstanding_balance, total_amount, due_date):
        if outstanding_balance <= 0:
            return 'paid'
        if outstanding_balance < total_amount:
            return 'partial'
        if due_date and datetime.now() > due_date:
            return 'overdue'
        return 'issued'

    # ── Sent messages ────────────────────────────────────────────────────────

    def log_sent_message(self, student_id, fee_record_id, challan_id, phone_number,
                         message_content, status='pending'):
        try:
            sent_message = SentMessage(
                student_id=student_id,
                fee_record_id=fee_record_id,
                challan_id=challan_id,
                phone_number=phone_number,
                message_content=message_content,
                status=status
            )
            self.session.add(sent_message)
            self.session.commit()
            return sent_message
        except Exception as e:
            self.session.rollback()
            app_logger.error(f"Error logging sent message: {e}")
            raise

    def update_message_status(self, challan_id, status, whatsapp_message_id=None,
                              error_message=None):
        try:
            message = self.session.query(SentMessage).filter_by(challan_id=challan_id).first()
            if message:
                message.status = status
                if whatsapp_message_id:
                    message.whatsapp_message_id = whatsapp_message_id
                if status == 'sent':
                    message.sent_at = datetime.now()
                elif status == 'failed':
                    message.error_message = error_message
                    message.retry_count += 1
                self.session.commit()
                return message
        except Exception as e:
            self.session.rollback()
            app_logger.error(f"Error updating message status: {e}")
            raise

    def get_pending_messages(self):
        return self.session.query(SentMessage).filter_by(status='pending').all()

    def get_failed_messages(self, max_retries=3):
        return self.session.query(SentMessage).filter(
            SentMessage.status == 'failed',
            SentMessage.retry_count < max_retries
        ).all()

    def check_recent_message_sent(self, student_id, hours=24):
        from datetime import timedelta
        cutoff_time = datetime.now() - timedelta(hours=hours)
        recent = self.session.query(SentMessage).filter(
            SentMessage.student_id == student_id,
            SentMessage.status.in_(['sent', 'pending']),
            SentMessage.created_at >= cutoff_time
        ).first()
        return recent is not None

    def get_last_sent_message(self, student_id):
        return self.session.query(SentMessage).filter(
            SentMessage.student_id == student_id,
            SentMessage.status == 'sent'
        ).order_by(SentMessage.created_at.desc()).first()

    # ── Payment history ──────────────────────────────────────────────────────

    def add_payment(self, student_id, amount_paid, payment_date,
                    payment_method=None, receipt_number=None, fee_record_id=None):
        """Record a payment and immediately update the linked fee record balance."""
        try:
            if amount_paid <= 0:
                raise ValueError(f"Payment amount must be positive, got {amount_paid}")
            if payment_date > datetime.now():
                raise ValueError(f"Payment date {payment_date} cannot be in the future")

            payment = PaymentHistory(
                student_id=student_id,
                fee_record_id=fee_record_id,
                amount_paid=amount_paid,
                payment_date=payment_date,
                payment_method=payment_method,
                receipt_number=receipt_number
            )
            self.session.add(payment)
            self.session.commit()

            # Recalculate balance on the linked voucher
            if fee_record_id:
                self.update_fee_record_after_payment(fee_record_id)

            return payment
        except Exception as e:
            self.session.rollback()
            app_logger.error(f"Error adding payment: {e}")
            raise

    def get_student_payments(self, student_id):
        return self.session.query(PaymentHistory).filter_by(
            student_id=student_id
        ).order_by(PaymentHistory.payment_date.desc()).all()
