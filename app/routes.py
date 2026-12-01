import re
from datetime import date, datetime

from flask import Blueprint, jsonify, request
from flask_jwt_extended import create_access_token, get_jwt_identity, jwt_required
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from . import db
from .models import DoseLog, Medicine, Schedule, User, utcnow

api = Blueprint("api", __name__)
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def error(message, status=400):
    return jsonify({"error": message}), status


def current_user():
    return db.session.get(User, int(get_jwt_identity()))


def owned_medicine(medicine_id):
    return Medicine.query.filter_by(id=medicine_id, user_id=int(get_jwt_identity())).first()


def parse_date(value, field, required=False):
    if not value:
        return None if not required else False
    try:
        return date.fromisoformat(value)
    except (ValueError, TypeError):
        return False


def build_doses(user_id, day):
    meds = Medicine.query.filter_by(user_id=user_id, active=True).filter(Medicine.start_date <= day).all()
    for med in meds:
        if med.end_date and med.end_date < day:
            continue
        for schedule in med.schedules:
            if not schedule.active:
                continue
            existing = DoseLog.query.filter_by(schedule_id=schedule.id, due_date=day).first()
            if not existing:
                db.session.add(DoseLog(medicine_id=med.id, schedule_id=schedule.id, due_date=day, due_time=schedule.time))
    # Unrecorded doses after their scheduled time are shown as missed. Users can
    # still correct a record later if they forgot to log the dose at the time.
    if day <= date.today():
        now_time = datetime.now().strftime("%H:%M") if day == date.today() else "23:59"
        overdue = DoseLog.query.join(Medicine).filter(
            Medicine.user_id == user_id,
            DoseLog.due_date == day,
            DoseLog.status == "upcoming",
            DoseLog.due_time < now_time,
        ).all()
        for dose in overdue:
            dose.status = "missed"
            dose.action_at = utcnow()
    db.session.commit()


@api.post("/auth/register")
def register():
    data = request.get_json(silent=True) or {}
    name, email, password = (str(data.get(k, "")).strip() for k in ("name", "email", "password"))
    if not name or len(name) > 100 or not email or len(email) > 255 or "@" not in email:
        return error("Enter a name and valid email address.")
    if len(password) < 8:
        return error("Password must contain at least 8 characters.")
    normalized = email.lower()
    if User.query.filter(func.lower(User.email) == normalized).first():
        return error("An account with this email already exists.", 409)
    user = User(name=name, email=normalized)
    user.set_password(password)
    db.session.add(user)
    db.session.commit()
    return jsonify({"access_token": create_access_token(identity=str(user.id)), "user": user.to_dict()}), 201


@api.post("/auth/login")
def login():
    data = request.get_json(silent=True) or {}
    user = User.query.filter(func.lower(User.email) == str(data.get("email", "")).strip().lower()).first()
    if not user or not user.check_password(str(data.get("password", ""))):
        return error("Email or password is incorrect.", 401)
    return jsonify({"access_token": create_access_token(identity=str(user.id)), "user": user.to_dict()})


@api.get("/profile")
@jwt_required()
def get_profile():
    return jsonify(current_user().to_dict())


@api.patch("/profile")
@jwt_required()
def update_profile():
    data = request.get_json(silent=True) or {}
    user = current_user()
    name = str(data.get("name", "")).strip()
    if not name or len(name) > 100:
        return error("Name is required and must be at most 100 characters.")
    user.name = name
    db.session.commit()
    return jsonify(user.to_dict())


@api.get("/medicines")
@jwt_required()
def list_medicines():
    return jsonify([m.to_dict() for m in Medicine.query.filter_by(user_id=int(get_jwt_identity())).order_by(Medicine.active.desc(), Medicine.name).all()])


def medicine_data(data, medicine=None):
    name = str(data.get("name", medicine.name if medicine else "")).strip()
    dosage = str(data.get("dosage", medicine.dosage if medicine else "")).strip()
    instructions = str(data.get("instructions", medicine.instructions if medicine else "")).strip()
    start = parse_date(data.get("start_date", medicine.start_date.isoformat() if medicine else None), "start_date", True)
    end = parse_date(data.get("end_date", medicine.end_date.isoformat() if medicine and medicine.end_date else None), "end_date")
    quantity = data.get("quantity", medicine.quantity if medicine else 0)
    try:
        quantity = int(quantity)
    except (ValueError, TypeError):
        quantity = -1
    if not name or len(name) > 120 or not dosage or len(dosage) > 100:
        return None, "Medicine name and dosage are required."
    if start is False or end is False or (end and start and end < start):
        return None, "Enter valid dates; end date must be on or after start date."
    if quantity < 0:
        return None, "Quantity must be zero or greater."
    return {"name": name, "dosage": dosage, "instructions": instructions, "start_date": start, "end_date": end, "quantity": quantity}, None


@api.post("/medicines")
@jwt_required()
def create_medicine():
    data = request.get_json(silent=True) or {}
    values, problem = medicine_data(data)
    if problem:
        return error(problem)
    med = Medicine(user_id=int(get_jwt_identity()), **values)
    db.session.add(med)
    db.session.flush()
    times = data.get("times", [])
    if not isinstance(times, list) or len(times) > 12 or any(not isinstance(t, str) or not TIME_RE.fullmatch(t) for t in times):
        db.session.rollback()
        return error("Enter up to 12 valid daily times in HH:MM format.")
    for time in sorted(set(times)):
        db.session.add(Schedule(medicine_id=med.id, time=time))
    db.session.commit()
    return jsonify(med.to_dict()), 201


@api.get("/medicines/<int:medicine_id>")
@jwt_required()
def get_medicine(medicine_id):
    med = owned_medicine(medicine_id)
    return jsonify(med.to_dict()) if med else error("Medicine not found.", 404)


@api.patch("/medicines/<int:medicine_id>")
@jwt_required()
def update_medicine(medicine_id):
    med = owned_medicine(medicine_id)
    if not med:
        return error("Medicine not found.", 404)
    data = request.get_json(silent=True) or {}
    values, problem = medicine_data(data, med)
    if problem:
        return error(problem)
    med.name, med.dosage, med.instructions = values["name"], values["dosage"], values["instructions"]
    med.start_date, med.end_date, med.quantity = values["start_date"], values["end_date"], values["quantity"]
    if "active" in data:
        med.active = bool(data["active"])
    if "times" in data:
        times = data["times"]
        if not isinstance(times, list) or len(times) > 12 or any(not isinstance(t, str) or not TIME_RE.fullmatch(t) for t in times):
            return error("Enter up to 12 valid daily times in HH:MM format.")
        # Reuse schedule rows to preserve references from dose history.
        # Temporary values avoid conflicts with the unique (medicine_id, time) constraint.
        existing = list(med.schedules)
        original_times = {s.id: s.time for s in existing}
        for schedule in existing:
            schedule.time = f"~{schedule.id}"[-5:]
            schedule.active = False
        db.session.flush()
        used_ids = set()
        for time in sorted(set(times)):
            schedule = next((s for s in existing if original_times[s.id] == time), None)
            if schedule is None:
                schedule = Schedule(medicine_id=med.id, time=time, active=True)
                db.session.add(schedule)
            else:
                schedule.time = time
                schedule.active = True
                used_ids.add(schedule.id)
        for schedule in existing:
            if schedule.id not in used_ids and schedule.time.startswith("~"):
                schedule.time = original_times[schedule.id]
    db.session.commit()
    return jsonify(med.to_dict())


@api.delete("/medicines/<int:medicine_id>")
@jwt_required()
def delete_medicine(medicine_id):
    med = owned_medicine(medicine_id)
    if not med:
        return error("Medicine not found.", 404)
    # Logs are kept as a history snapshot; deleting the medicine would orphan them, so remove its logs too.
    DoseLog.query.filter_by(medicine_id=med.id).delete()
    db.session.delete(med)
    db.session.commit()
    return "", 204


@api.get("/medicines/<int:medicine_id>/schedules")
@jwt_required()
def list_schedules(medicine_id):
    med = owned_medicine(medicine_id)
    return jsonify([s.to_dict() for s in med.schedules if s.active]) if med else error("Medicine not found.", 404)


@api.post("/medicines/<int:medicine_id>/schedules")
@jwt_required()
def add_schedule(medicine_id):
    med = owned_medicine(medicine_id)
    if not med:
        return error("Medicine not found.", 404)
    time = (request.get_json(silent=True) or {}).get("time", "")
    if not isinstance(time, str) or not TIME_RE.fullmatch(time):
        return error("Time must use 24-hour HH:MM format.")
    existing = Schedule.query.filter_by(medicine_id=med.id, time=time).first()
    if existing and existing.active:
        return error("That schedule time already exists.", 409)
    if existing:
        existing.active = True
        db.session.commit()
        return jsonify(existing.to_dict()), 200
    schedule = Schedule(medicine_id=med.id, time=time)
    db.session.add(schedule)
    db.session.commit()
    return jsonify(schedule.to_dict()), 201


def doses_for_date(day):
    user_id = int(get_jwt_identity())
    build_doses(user_id, day)
    rows = DoseLog.query.join(Medicine).filter(Medicine.user_id == user_id, DoseLog.due_date == day).order_by(DoseLog.due_time).all()
    return rows


@api.get("/doses")
@jwt_required()
def list_doses():
    day = parse_date(request.args.get("date", date.today().isoformat()), "date", True)
    if day is False:
        return error("Date must use YYYY-MM-DD format.")
    return jsonify([d.to_dict() for d in doses_for_date(day)])


@api.post("/doses/<int:dose_id>/status")
@jwt_required()
def update_dose_status(dose_id):
    user_id = int(get_jwt_identity())
    dose = DoseLog.query.join(Medicine).filter(DoseLog.id == dose_id, Medicine.user_id == user_id).first()
    if not dose:
        return error("Dose not found.", 404)
    status = (request.get_json(silent=True) or {}).get("status")
    if status not in ("taken", "skipped", "missed"):
        return error("Status must be taken, skipped, or missed.")
    dose.status = status
    dose.action_at = utcnow()
    db.session.commit()
    return jsonify(dose.to_dict())


@api.get("/dashboard")
@jwt_required()
def dashboard():
    user_id = int(get_jwt_identity())
    today = date.today()
    doses = doses_for_date(today)
    meds = Medicine.query.filter_by(user_id=user_id, active=True).all()
    total = len(doses)
    done = sum(d.status == "taken" for d in doses)
    closed = sum(d.status in ("taken", "missed", "skipped") for d in doses)
    return jsonify({
        "date": today.isoformat(), "active_medicines": len(meds), "scheduled_today": total,
        "taken_today": done, "missed_today": sum(d.status == "missed" for d in doses),
        "upcoming": [d.to_dict() for d in doses if d.status == "upcoming"],
        "adherence": round(done / closed * 100) if closed else 0,
        "low_stock": [m.to_dict() for m in meds if m.quantity <= 7],
    })


@api.get("/history")
@jwt_required()
def history():
    user_id = int(get_jwt_identity())
    today = date.today()
    for offset in range(30):
        build_doses(user_id, today.fromordinal(today.toordinal() - offset))
    rows = DoseLog.query.join(Medicine).filter(Medicine.user_id == user_id).order_by(DoseLog.due_date.desc(), DoseLog.due_time.desc()).limit(250).all()
    return jsonify([d.to_dict() for d in rows])
