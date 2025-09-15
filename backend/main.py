import os
from typing import List, Optional
from fastapi import FastAPI, Depends, HTTPException, status, File, UploadFile, Form
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from pydantic import BaseModel
from sqlalchemy import create_engine, Column, Integer, String, DateTime, ForeignKey, Text
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, relationship, Session
from passlib.context import CryptContext
from jose import JWTError, jwt
from datetime import datetime, timedelta
import shutil
import openai
import requests

# ============================================================
# CONFIGURATION & DATABASE SETUP
# ============================================================

# Load from environment (fallback defaults)
DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql+psycopg2://nuser:2007@localhost:5432/aihealthapp"
)
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "sk-your-key-here")
GOOGLE_MAPS_API_KEY = os.getenv("GOOGLE_MAPS_API_KEY", "your-google-key")

openai.api_key = OPENAI_API_KEY

# SQLAlchemy setup
engine = create_engine(DATABASE_URL)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

# ============================================================
# SECURITY (JWT + PASSWORD)
# ============================================================

SECRET_KEY = "supersecretkey"  # put in .env in production
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="auth/login")

def verify_password(plain_password, hashed_password):
    return pwd_context.verify(plain_password, hashed_password)

def get_password_hash(password):
    return pwd_context.hash(password)

def create_access_token(data: dict, expires_delta: Optional[timedelta] = None):
    to_encode = data.copy()
    expire = datetime.utcnow() + (expires_delta or timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES))
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

# ============================================================
# DATABASE MODELS
# ============================================================

class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, unique=True, index=True)
    email = Column(String, unique=True, index=True)
    hashed_password = Column(String)
    reminders = relationship("Reminder", back_populates="owner")

class Reminder(Base):
    __tablename__ = "reminders"
    id = Column(Integer, primary_key=True, index=True)
    text = Column(String, index=True)
    time = Column(DateTime)
    owner_id = Column(Integer, ForeignKey("users.id"))
    owner = relationship("User", back_populates="reminders")

class Patient(Base):
    __tablename__ = "patients"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String)
    age = Column(Integer)
    condition = Column(Text)

Base.metadata.create_all(bind=engine)

# ============================================================
# Pydantic Schemas
# ============================================================

class UserCreate(BaseModel):
    username: str
    email: str
    password: str

class UserOut(BaseModel):
    id: int
    username: str
    email: str
    class Config:
        orm_mode = True

class Token(BaseModel):
    access_token: str
    token_type: str

class ReminderCreate(BaseModel):
    text: str
    time: datetime

class ReminderOut(BaseModel):
    id: int
    text: str
    time: datetime
    class Config:
        orm_mode = True

class PatientCreate(BaseModel):
    name: str
    age: int
    condition: str

class PatientOut(BaseModel):
    id: int
    name: str
    age: int
    condition: str
    class Config:
        orm_mode = True

# ============================================================
# AUTH DEPENDENCIES
# ============================================================

def get_user(db: Session, username: str):
    return db.query(User).filter(User.username == username).first()

def authenticate_user(db: Session, username: str, password: str):
    user = get_user(db, username)
    if not user or not verify_password(password, user.hashed_password):
        return False
    return user

async def get_current_user(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)):
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid authentication",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        username: str = payload.get("sub")
        if username is None:
            raise credentials_exception
    except JWTError:
        raise credentials_exception
    user = get_user(db, username=username)
    if user is None:
        raise credentials_exception
    return user

# ============================================================
# APP INIT
# ============================================================

app = FastAPI(title="AI Health Buddy", version="2.0")

# ============================================================
# AUTH ROUTES
# ============================================================

@app.post("/auth/register", response_model=UserOut)
def register(user: UserCreate, db: Session = Depends(get_db)):
    db_user = db.query(User).filter((User.username == user.username) | (User.email == user.email)).first()
    if db_user:
        raise HTTPException(status_code=400, detail="Username or email already registered")
    hashed_pw = get_password_hash(user.password)
    new_user = User(username=user.username, email=user.email, hashed_password=hashed_pw)
    db.add(new_user)
    db.commit()
    db.refresh(new_user)
    return new_user

@app.post("/auth/login", response_model=Token)
def login(form_data: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    user = authenticate_user(db, form_data.username, form_data.password)
    if not user:
        raise HTTPException(status_code=400, detail="Incorrect username or password")
    access_token = create_access_token(data={"sub": user.username})
    return {"access_token": access_token, "token_type": "bearer"}

# ============================================================
# REMINDER ROUTES
# ============================================================

@app.post("/reminders/", response_model=ReminderOut)
def create_reminder(reminder: ReminderCreate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    db_rem = Reminder(text=reminder.text, time=reminder.time, owner_id=current_user.id)
    db.add(db_rem)
    db.commit()
    db.refresh(db_rem)
    return db_rem

@app.get("/reminders/", response_model=List[ReminderOut])
def list_reminders(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return db.query(Reminder).filter(Reminder.owner_id == current_user.id).all()

# ============================================================
# PATIENT ROUTES
# ============================================================

@app.post("/patients/", response_model=PatientOut)
def create_patient(patient: PatientCreate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    db_patient = Patient(name=patient.name, age=patient.age, condition=patient.condition)
    db.add(db_patient)
    db.commit()
    db.refresh(db_patient)
    return db_patient

@app.get("/patients/", response_model=List[PatientOut])
def list_patients(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return db.query(Patient).all()

# ============================================================
# AI ROUTES (OpenAI)
# ============================================================

@app.post("/ai/chat")
def ai_chat(prompt: str = Form(...)):
    response = openai.ChatCompletion.create(
        model="gpt-4o-mini",
        messages=[{"role": "system", "content": "You are a helpful health assistant."},
                  {"role": "user", "content": prompt}]
    )
    return {"response": response.choices[0].message["content"]}

@app.post("/ai/reminder-helper")
def ai_reminder_helper(prompt: str = Form(...)):
    response = openai.ChatCompletion.create(
        model="gpt-4o-mini",
        messages=[{"role": "system", "content": "You help create structured reminders for patients."},
                  {"role": "user", "content": prompt}]
    )
    return {"reminder": response.choices[0].message["content"]}

@app.post("/ai/symptoms")
def ai_symptoms(symptoms: str = Form(...)):
    response = openai.ChatCompletion.create(
        model="gpt-4o-mini",
        messages=[{"role": "system", "content": "You are a doctor AI that diagnoses symptoms."},
                  {"role": "user", "content": f"My symptoms are: {symptoms}"}]
    )
    return {"diagnosis": response.choices[0].message["content"]}

@app.post("/ai/home-remedies")
def ai_home_remedies(issue: str = Form(...)):
    response = openai.ChatCompletion.create(
        model="gpt-4o-mini",
        messages=[{"role": "system", "content": "Suggest natural home remedies."},
                  {"role": "user", "content": f"Give me remedies for: {issue}"}]
    )
    return {"remedies": response.choices[0].message["content"]}

@app.post("/ai/connect-doctor")
def ai_connect_doctor(issue: str = Form(...)):
    response = openai.ChatCompletion.create(
        model="gpt-4o-mini",
        messages=[{"role": "system", "content": "Suggest doctor specialties."},
                  {"role": "user", "content": f"Suggest doctor for: {issue}"}]
    )
    return {"doctor": response.choices[0].message["content"]}

@app.get("/ai/health-camps")
def ai_health_camps():
    return {"camps": ["Free Eye Checkup - 20 Sept", "Blood Donation Camp - 25 Sept"]}

# ============================================================
# NEARBY HOSPITALS (Google Maps API)
# ============================================================

@app.get("/ai/nearby-hospitals")
def nearby_hospitals(lat: float, lng: float):
    url = f"https://maps.googleapis.com/maps/api/place/nearbysearch/json"
    params = {"location": f"{lat},{lng}", "radius": 5000, "type": "hospital", "key": GOOGLE_MAPS_API_KEY}
    res = requests.get(url, params=params).json()
    hospitals = [{"name": h["name"], "vicinity": h.get("vicinity")} for h in res.get("results", [])]
    return {"hospitals": hospitals}
