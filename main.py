import contextlib, hashlib, os, secrets
import psycopg
from psycopg.rows import dict_row
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from mcp.server.fastmcp import FastMCP, Context
from mcp.server.transport_security import TransportSecuritySettings
import service  # your business logic

def db():
    return psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row)

def sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()

mcp = FastMCP("twiggy", stateless_http=True, json_response=True,
    transport_security=TransportSecuritySettings(
        allowed_hosts=[os.getenv("HOST", "localhost:8000")]))

def uid(ctx: Context) -> int:
    return ctx.request_context.request.state.user_id

@mcp.tool()
def search_restaurants(ctx: Context, cuisine: str | None = None, veg_only: bool | None = False,
        max_price: int | None = None, min_rating: float | None = None,
        max_eta: int | None = None) -> list[dict]:
    """Find open restaurants in the user's city."""
    return service.search(uid(ctx), cuisine, veg_only, max_price, min_rating, max_eta)

@mcp.tool()
def get_menu(ctx: Context, restaurant_id: str) -> list[dict]:
    """List dishes that are safe for this user."""
    return service.menu(uid(ctx), restaurant_id)

@mcp.tool()
def add_to_cart(ctx: Context, dish_id: str, qty: int | None = 1) -> dict:
    """Set a dish's quantity; 0 removes it."""
    return service.set_item(uid(ctx), dish_id, 1 if qty is None else qty)

@mcp.tool()
def view_cart(ctx: Context) -> dict:
    """Show items and total."""
    return service.cart(uid(ctx))

@mcp.tool()
def preview_order(ctx: Context) -> dict:
    """Show the order and get a confirmation_id. Show this to the user."""
    return service.preview(uid(ctx))

@mcp.tool()
def place_order(ctx: Context, confirmation_id: str,
        acknowledge_high_value: bool = False) -> dict:
    """Call only after the user says yes to the preview."""
    return service.place(uid(ctx), confirmation_id, acknowledge_high_value)

@mcp.tool()
def track_order(ctx: Context, order_id: int) -> dict:
    """Get order status."""
    return service.track(uid(ctx), order_id)

@mcp.tool()
def cancel_order(ctx: Context, order_id: int) -> dict:
    """Cancel an order if it is still allowed."""
    return service.cancel(uid(ctx), order_id)
@mcp.tool()
def search_dishes(ctx: Context, query: str | None = None, max_price: int | None = None,
        min_spice: int | None = None, max_eta: int | None = None) -> list[dict]:
    """Find safe dishes by name, price, spice and delivery time."""
    return service.search_dishes(uid(ctx), query, max_price, min_spice, max_eta)
@contextlib.asynccontextmanager
async def lifespan(app):
    async with mcp.session_manager.run():
        yield

app = FastAPI(lifespan=lifespan)

@app.middleware("http")
async def auth(request: Request, call_next):
    if request.url.path.startswith("/mcp"):
        token = request.headers.get("authorization", "").removeprefix("Bearer ")
        with db() as c:
            row = c.execute("select user_id from tokens where token_hash=%s",
                            (sha(token),)).fetchone()
        if not row:
            return JSONResponse({"error": "unauthorized"}, 401)
        request.state.user_id = row["user_id"]
    return await call_next(request)

CITY = {"Bengaluru": (12.9716, 77.5946), "Mumbai": (19.0760, 72.8777),
        "Delhi": (28.6139, 77.2090), "Hyderabad": (17.3850, 78.4867),
        "Chennai": (13.0827, 80.2707), "Pune": (18.5204, 73.8567)}

class Profile(BaseModel):
    diet: str
    allergens: list[str] = []
    city: str
    budget: int = 500

@app.post("/api/eval/token")
def eval_token(p: Profile):
    token = secrets.token_urlsafe(32)
    with db() as c:
        u = c.execute("""insert into users (diet, allergens, city, lat, lng, budget)
            values (%s,%s,%s,%s,%s,%s) returning id""",
            (p.diet, p.allergens, p.city, *CITY[p.city], p.budget)).fetchone()
        c.execute("insert into tokens values (%s,%s)", (sha(token), u["id"]))
    return {"token": token}

@app.get("/health")
def health():
    return {"ok": True}
import genie
app.include_router(genie.router)
import accounts
app.include_router(accounts.router)

app.mount("/", mcp.streamable_http_app())  # keep last; serves /mcp