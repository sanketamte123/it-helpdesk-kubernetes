from contextlib import asynccontextmanager
from datetime import datetime, timezone
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from starlette.middleware.sessions import SessionMiddleware
from authlib.integrations.starlette_client import OAuth

from app.config import settings, entra_configured
from app.database import Base, engine, get_db
from app.models import Ticket, Employee

CATEGORIES = {"Laptop / Desktop", "Email / Outlook", "Network / Wi-Fi", "Microsoft Teams",
              "Access / Password", "Printer", "Software", "Other"}
PRIORITIES = {"Low", "Medium", "High"}
STATUSES = {"Open", "In Progress", "Resolved"}
ROLES = {"employee", "it_support", "manager", "admin"}
TICKET_MANAGERS = {"it_support", "admin"}

oauth = OAuth()
if entra_configured():
    oauth.register(
        name="entra",
        client_id=settings.entra_client_id,
        client_secret=settings.entra_client_secret,
        server_metadata_url=f"https://login.microsoftonline.com/{settings.entra_tenant_id}/v2.0/.well-known/openid-configuration",
        client_kwargs={"scope": "openid profile email"},
    )

@asynccontextmanager
async def lifespan(app):
    Base.metadata.create_all(bind=engine)
    # Safe additive migration for existing ticket tables. Existing ticket rows are retained.
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE tickets ADD COLUMN IF NOT EXISTS department VARCHAR(120)"))
        # Seed directory entries from historical ticket requesters without overwriting existing profiles.
        conn.execute(text("""
            INSERT INTO employees (name, email, department, role, active, created_at, updated_at)
            SELECT DISTINCT ON (lower(requester_email))
                   requester_name, lower(requester_email),
                   COALESCE(NULLIF(department, ''), 'Unassigned'),
                   'employee', TRUE, NOW(), NOW()
            FROM tickets
            ORDER BY lower(requester_email), created_at DESC
            ON CONFLICT (email) DO NOTHING
        """))
    yield

app = FastAPI(title=settings.app_name, lifespan=lifespan)
app.add_middleware(SessionMiddleware, secret_key=settings.session_secret,
                   same_site="lax", https_only=settings.app_env.lower() == "production",
                   max_age=28800)
app.mount("/static", StaticFiles(directory="app/static"), name="static")

def user_required(request: Request):
    user = request.session.get("user")
    if not user:
        raise HTTPException(401, "Please sign in first.")
    return user

def admin_required(user=Depends(user_required)):
    if user.get("role") != "admin":
        raise HTTPException(403, "IT administrator access required.")
    return user

def support_required(user=Depends(user_required)):
    if user.get("role") not in TICKET_MANAGERS:
        raise HTTPException(403, "IT Support or Admin access required.")
    return user

def clean_email(email: str) -> str:
    value = email.strip().lower()
    if "@" not in value or "." not in value.rsplit("@", 1)[-1] or len(value) > 320:
        raise HTTPException(400, "Enter a valid work email address.")
    return value

def employee_session_record(db: Session, email: str, name: str, *, trusted_admin=False):
    email = clean_email(email)
    record = db.scalar(select(Employee).where(Employee.email == email))
    if not record:
        record = Employee(email=email, name=name[:160], role="admin" if trusted_admin else "employee",
                          department="Unassigned", active=True)
        db.add(record)
        db.commit()
        db.refresh(record)
    else:
        if not record.active:
            raise HTTPException(403, "Your helpdesk account is inactive. Contact IT.")
        if name and (not record.name or record.name == email):
            record.name = name[:160]
        if trusted_admin:
            record.role = "admin"
        db.commit()
        db.refresh(record)
    return {"name": record.name, "email": record.email, "role": record.role,
            "department": record.department, "employee_id": record.employee_id,
            "auth_source": "entra"}

def employee_dict(e):
    return {"id": e.id, "employee_id": e.employee_id, "name": e.name, "email": e.email,
            "department": e.department, "role": e.role, "active": e.active}

class TicketCreate(BaseModel):
    title: str = Field(min_length=3, max_length=160)
    description: str = Field(default="", max_length=5000)
    category: str
    priority: str = "Medium"

class TicketUpdate(BaseModel):
    status: str | None = None
    priority: str | None = None
    assigned_to: str | None = Field(default=None, max_length=320)
    resolution_note: str | None = Field(default=None, max_length=5000)

class EmployeeCreate(BaseModel):
    employee_id: str | None = Field(default=None, max_length=40)
    name: str = Field(min_length=2, max_length=160)
    email: str = Field(min_length=5, max_length=320)
    department: str = Field(min_length=2, max_length=120)
    role: str = "employee"

class EmployeeUpdate(BaseModel):
    employee_id: str | None = Field(default=None, max_length=40)
    name: str | None = Field(default=None, min_length=2, max_length=160)
    department: str | None = Field(default=None, max_length=120)
    role: str | None = None
    active: bool | None = None

def as_dict(t):
    return {k: getattr(t, k) for k in [
        "id", "title", "description", "category", "priority", "status",
        "requester_email", "requester_name", "assigned_to", "resolution_note", "department"
    ]} | {
        "created_at": t.created_at.isoformat() if t.created_at else None,
        "updated_at": t.updated_at.isoformat() if t.updated_at else None,
    }

@app.get("/")
def home():
    return FileResponse("app/static/index.html")

@app.get("/healthz")
def healthz():
    return {"status": "ok"}

@app.get("/api/config")
def config():
    return {"app_name": settings.app_name, "sso_configured": entra_configured(),
            "demo_auth_enabled": settings.demo_auth_enabled and settings.app_env.lower() != "production",
            "environment": settings.app_env}

@app.get("/api/me")
def me(request: Request):
    user = request.session.get("user")
    return {"authenticated": bool(user), "user": user}

@app.post("/auth/demo/{role}")
def demo_login(role: str, request: Request, db: Session = Depends(get_db)):
    if settings.app_env.lower() == "production" or not settings.demo_auth_enabled:
        raise HTTPException(404, "Demo sign-in is disabled.")
    if role not in ROLES:
        raise HTTPException(400, "Invalid demo role.")
    profiles = {
        "employee": ("Demo Employee", "employee@example.test", "Operations", "EMP-DEMO"),
        "it_support": ("Demo IT Support", "support@example.test", "IT", "IT-DEMO"),
        "manager": ("Demo Manager", "manager@example.test", "Operations", "MGR-DEMO"),
        "admin": ("Demo IT Admin", "it-admin@example.test", "IT", "ADM-DEMO"),
    }
    name, email, department, employee_id = profiles[role]
    record = db.scalar(select(Employee).where(Employee.email == email))
    if not record:
        record = Employee(name=name, email=email, department=department, employee_id=employee_id,
                          role=role, active=True)
        db.add(record)
    else:
        record.name, record.department, record.role, record.active = name, department, role, True
    db.commit()
    request.session.clear()
    request.session["user"] = {"name": name, "email": email, "role": role,
                               "department": department, "employee_id": employee_id,
                               "auth_source": "demo"}
    return {"ok": True}

@app.get("/auth/login")
async def login(request: Request):
    if not entra_configured():
        raise HTTPException(503, "Microsoft Entra SSO is not configured yet.")
    return await oauth.entra.authorize_redirect(request, settings.entra_redirect_uri)

@app.get("/auth/callback")
async def callback(request: Request, db: Session = Depends(get_db)):
    if not entra_configured():
        raise HTTPException(503, "Microsoft Entra SSO is not configured.")
    token = await oauth.entra.authorize_access_token(request)
    info = token.get("userinfo")
    if not info:
        raise HTTPException(401, "Microsoft did not return user information.")
    email = (info.get("preferred_username") or info.get("email") or "").lower().strip()
    if not email:
        raise HTTPException(401, "No email/username claim returned.")
    groups = info.get("groups", [])
    trusted_admin = bool(settings.entra_admin_group_id and settings.entra_admin_group_id in groups)
    request.session.clear()
    request.session["user"] = employee_session_record(
        db, email, info.get("name") or email, trusted_admin=trusted_admin
    )
    return RedirectResponse("/", status_code=303)

@app.post("/auth/logout")
def logout(request: Request):
    request.session.clear()
    return {"ok": True}

@app.get("/api/employees")
def list_employees(db: Session = Depends(get_db), user=Depends(admin_required)):
    records = db.scalars(select(Employee).order_by(Employee.department, Employee.name)).all()
    return {"employees": [employee_dict(e) for e in records]}

@app.post("/api/employees", status_code=201)
def create_employee(p: EmployeeCreate, db: Session = Depends(get_db), user=Depends(admin_required)):
    email = clean_email(p.email)
    if p.role not in ROLES:
        raise HTTPException(400, "Invalid role.")
    if db.scalar(select(Employee).where(Employee.email == email)):
        raise HTTPException(409, "An employee with this email already exists.")
    employee_id = p.employee_id.strip() if p.employee_id else None
    if employee_id and db.scalar(select(Employee).where(Employee.employee_id == employee_id)):
        raise HTTPException(409, "This employee ID already exists.")
    e = Employee(employee_id=employee_id, name=p.name.strip(), email=email,
                 department=p.department.strip(), role=p.role, active=True)
    db.add(e)
    db.commit()
    db.refresh(e)
    return employee_dict(e)

@app.patch("/api/employees/{employee_id}")
def update_employee(employee_id: int, p: EmployeeUpdate, db: Session = Depends(get_db),
                    user=Depends(admin_required)):
    e = db.get(Employee, employee_id)
    if not e:
        raise HTTPException(404, "Employee not found.")
    changes = p.model_dump(exclude_unset=True)
    if "role" in changes and changes["role"] not in ROLES:
        raise HTTPException(400, "Invalid role.")
    if "employee_id" in changes and changes["employee_id"]:
        duplicate = db.scalar(select(Employee).where(
            Employee.employee_id == changes["employee_id"], Employee.id != employee_id))
        if duplicate:
            raise HTTPException(409, "This employee ID already exists.")
    for key, value in changes.items():
        if isinstance(value, str):
            value = value.strip()
        setattr(e, key, value or None if key == "employee_id" else value)
    db.commit()
    db.refresh(e)
    return employee_dict(e)

@app.get("/api/tickets")
def list_tickets(db: Session = Depends(get_db), user=Depends(user_required)):
    q = select(Ticket).order_by(Ticket.created_at.desc())
    role = user.get("role")
    if role == "employee":
        q = q.where(Ticket.requester_email == user["email"].lower())
    elif role == "manager":
        q = q.where(Ticket.department == (user.get("department") or ""))
    elif role not in TICKET_MANAGERS:
        raise HTTPException(403, "You do not have access to tickets.")
    ts = db.scalars(q).all()
    return {"tickets": [as_dict(t) for t in ts], "counts": {
        "total": len(ts), "open": sum(t.status == "Open" for t in ts),
        "in_progress": sum(t.status == "In Progress" for t in ts),
        "resolved": sum(t.status == "Resolved" for t in ts)}}

@app.post("/api/tickets", status_code=201)
def create_ticket(p: TicketCreate, db: Session = Depends(get_db), user=Depends(user_required)):
    if p.category not in CATEGORIES:
        raise HTTPException(400, "Invalid category.")
    if p.priority not in PRIORITIES:
        raise HTTPException(400, "Invalid priority.")
    t = Ticket(title=p.title.strip(), description=p.description.strip(), category=p.category,
               priority=p.priority, status="Open", requester_email=user["email"].lower(),
               requester_name=user["name"], department=user.get("department") or "Unassigned")
    db.add(t)
    db.commit()
    db.refresh(t)
    return as_dict(t)

@app.patch("/api/tickets/{ticket_id}")
def update_ticket(ticket_id: int, p: TicketUpdate, db: Session = Depends(get_db),
                  user=Depends(support_required)):
    t = db.get(Ticket, ticket_id)
    if not t:
        raise HTTPException(404, "Ticket not found.")
    for key, value in p.model_dump(exclude_unset=True).items():
        if key == "status" and value not in STATUSES:
            raise HTTPException(400, "Invalid status.")
        if key == "priority" and value not in PRIORITIES:
            raise HTTPException(400, "Invalid priority.")
        if key == "assigned_to" and value is not None:
            value = value.strip() or None
        setattr(t, key, value)
    t.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(t)
    return as_dict(t)

@app.get("/api/tickets/{ticket_id}")
def get_ticket(ticket_id: int, db: Session = Depends(get_db), user=Depends(user_required)):
    t = db.get(Ticket, ticket_id)
    if not t:
        raise HTTPException(404, "Ticket not found.")
    role = user.get("role")
    allowed = (role in TICKET_MANAGERS or
               (role == "manager" and t.department == (user.get("department") or "")) or
               (role == "employee" and t.requester_email.lower() == user["email"].lower()))
    if not allowed:
        raise HTTPException(403, "You do not have access to this ticket.")
    return as_dict(t)
