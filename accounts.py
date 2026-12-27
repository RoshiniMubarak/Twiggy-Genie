import hashlib, hmac, secrets
from typing import Literal
import psycopg
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
import service

router = APIRouter()
CITY = {"Bengaluru": (12.9716, 77.5946), "Mumbai": (19.0760, 72.8777),
        "Delhi": (28.6139, 77.2090), "Hyderabad": (17.3850, 78.4867),
        "Chennai": (13.0827, 80.2707), "Pune": (18.5204, 73.8567)}

class Login(BaseModel):
    email: str = Field(pattern=r"^\S+@\S+\.\S+$")
    password: str = Field(min_length=8)

class Signup(Login):
    address: str = Field(min_length=3)
    city: Literal["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"]
    diet: Literal["veg", "jain", "eggetarian", "nonveg"]
    allergens: list[str] = []
    budget: int = Field(500, gt=0)

def hash_pw(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1).hex()

def new_token(c, user_id):
    token = secrets.token_urlsafe(32)
    c.execute("insert into tokens values (%s,%s)",
              (hashlib.sha256(token.encode()).hexdigest(), user_id))
    return {"token": token}

@router.post("/api/signup")
def signup(s: Signup):
    salt = secrets.token_bytes(16)
    try:
        with service.connect() as c:
            u = c.execute("""insert into users
                (email, password_hash, address, city, lat, lng, diet, allergens, budget)
                values (%s,%s,%s,%s,%s,%s,%s,%s,%s) returning id""",
                (s.email.lower(), salt.hex() + ":" + hash_pw(s.password, salt), s.address,
                 s.city, *CITY[s.city], s.diet, s.allergens, s.budget)).fetchone()
            return new_token(c, u["id"])
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "email already registered")

@router.post("/api/login")
def login(x: Login):
    with service.connect() as c:
        u = c.execute("select id, password_hash from users where email=%s",
                      (x.email.lower(),)).fetchone()
        if u:
            salt, saved = u["password_hash"].split(":")
            if hmac.compare_digest(saved, hash_pw(x.password, bytes.fromhex(salt))):
                return new_token(c, u["id"])
    raise HTTPException(401, "wrong email or password")

@router.get("/account")
def page():
    return FileResponse("account.html")