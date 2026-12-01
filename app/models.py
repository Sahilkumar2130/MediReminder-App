from datetime import datetime, timezone

from werkzeug.security import check_password_hash, generate_password_hash

from . import db


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(255), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    medicines = db.relationship("Medicine", back_populates="user", cascade="all, delete-orphan")

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    def to_dict(self):
        return {"id": self.id, "name": self.name, "email": self.email}


class Medicine(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    dosage = db.Column(db.String(100), nullable=False)
    instructions = db.Column(db.String(500), default="")
    start_date = db.Column(db.Date, nullable=False)
    end_date = db.Column(db.Date)
    quantity = db.Column(db.Integer, nullable=False, default=0)
    active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    user = db.relationship("User", back_populates="medicines")
    schedules = db.relationship("Schedule", back_populates="medicine", cascade="all, delete-orphan")

    def to_dict(self):
        return {
            "id": self.id, "name": self.name, "dosage": self.dosage,
            "instructions": self.instructions or "", "start_date": self.start_date.isoformat(),
            "end_date": self.end_date.isoformat() if self.end_date else None,
            "quantity": self.quantity, "active": self.active,
            "schedules": [s.to_dict() for s in sorted(self.schedules, key=lambda x: x.time) if s.active],
        }


class Schedule(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    medicine_id = db.Column(db.Integer, db.ForeignKey("medicine.id"), nullable=False, index=True)
    time = db.Column(db.String(5), nullable=False)  # 24-hour HH:MM
    active = db.Column(db.Boolean, nullable=False, default=True)
    medicine = db.relationship("Medicine", back_populates="schedules")
    __table_args__ = (db.UniqueConstraint("medicine_id", "time", name="uq_medicine_schedule_time"),)

    def to_dict(self):
        return {"id": self.id, "time": self.time}


class DoseLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    medicine_id = db.Column(db.Integer, db.ForeignKey("medicine.id"), nullable=False, index=True)
    schedule_id = db.Column(db.Integer, db.ForeignKey("schedule.id"), nullable=False)
    due_date = db.Column(db.Date, nullable=False, index=True)
    due_time = db.Column(db.String(5), nullable=False)
    status = db.Column(db.String(10), nullable=False, default="upcoming")
    action_at = db.Column(db.DateTime)
    medicine = db.relationship("Medicine")
    __table_args__ = (db.UniqueConstraint("schedule_id", "due_date", name="uq_schedule_dose_day"),)

    def to_dict(self):
        return {
            "id": self.id, "medicine_id": self.medicine_id,
            "medicine_name": self.medicine.name, "dosage": self.medicine.dosage,
            "instructions": self.medicine.instructions or "", "due_date": self.due_date.isoformat(),
            "due_time": self.due_time, "status": self.status,
            "action_at": self.action_at.isoformat() + "Z" if self.action_at else None,
        }
