import hashlib, json, math, os
import psycopg
from psycopg.rows import dict_row
from safety import violation

STAGES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]

def connect():
    return psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row)

def _user(c, uid):
    return c.execute("select * from users where id=%s", (uid,)).fetchone()

def _eta(u, r, prep):
    p1, p2 = math.radians(u["lat"]), math.radians(r["lat"])
    dl = math.radians(r["lng"] - u["lng"])
    h = math.sin((p2-p1)/2)**2 + math.cos(p1)*math.cos(p2)*math.sin(dl/2)**2
    km = 12742 * math.asin(math.sqrt(h))
    return prep + round(km / 20 * 60)  # assumes 20 km/h

def _safe(c, u, rid):
    rows = c.execute("select * from dishes where restaurant_id=%s order by id", (rid,)).fetchall()
    return [d for d in rows if not violation(d, u)]

def search(uid, cuisine, veg_only, max_price, min_rating, max_eta):
    with connect() as c:
        u, out = _user(c, uid), []
        for r in c.execute("select * from restaurants where city=%s and is_open", (u["city"],)).fetchall():
            if cuisine and cuisine.lower() not in r["cuisine"].lower():
                continue
            if min_rating and r["rating"] < min_rating:
                continue
            dishes = [d for d in _safe(c, u, r["id"])
                      if (not veg_only or d["veg_type"] == "veg")
                      and (max_price is None or d["price"] <= max_price)]
            if not dishes:
                continue
            eta = _eta(u, r, min(d["prep_minutes"] for d in dishes))
            if max_eta is None or eta <= max_eta:
                out.append({"id": r["id"], "name": r["name"], "cuisine": r["cuisine"],
                            "rating": r["rating"], "eta_minutes": eta})
        return sorted(out, key=lambda x: -x["rating"])[:10]

def menu(uid, rid):
    with connect() as c:
        u = _user(c, uid)
        r = c.execute("select * from restaurants where id=%s", (rid,)).fetchone()
        if not r:
            raise ValueError("unknown restaurant")
        keys = ("id", "name", "price", "veg_type", "spice_level", "allergens", "rating")
        return [{**{k: d[k] for k in keys}, "eta_minutes": _eta(u, r, d["prep_minutes"])}
                for d in _safe(c, u, rid)]

def _cart(c, u):
    rows = c.execute("""select d.*, i.qty, r.is_open, r.lat, r.lng from cart_items i
        join dishes d on d.id=i.dish_id join restaurants r on r.id=d.restaurant_id
        where i.user_id=%s order by d.id""", (u["id"],)).fetchall()
    items = [{"dish_id": d["id"], "name": d["name"], "qty": d["qty"], "price": d["price"]} for d in rows]
    view = {"items": items, "total": sum(i["qty"]*i["price"] for i in items),
            "eta_minutes": _eta(u, rows[0], max(d["prep_minutes"] for d in rows)) if rows else None}
    return rows, view

def _check(rows, u):
    if not rows:
        raise ValueError("cart is empty")
    for d in rows:
        if not d["is_open"]:
            raise ValueError("restaurant is closed")
        if v := violation(d, u):
            raise ValueError(f"{d['name']} {v}")

def _hash(view):
    return hashlib.sha256(json.dumps(view["items"]).encode()).hexdigest()

def cart(uid):
    with connect() as c:
        return _cart(c, _user(c, uid))[1]

def set_item(uid, dish_id, qty):
    if qty < 0:
        raise ValueError("qty cannot be negative")
    with connect() as c:
        u = _user(c, uid)
        if qty == 0:
            c.execute("delete from cart_items where user_id=%s and dish_id=%s", (uid, dish_id))
        else:
            d = c.execute("""select d.*, r.is_open from dishes d join restaurants r
                on r.id=d.restaurant_id where d.id=%s""", (dish_id,)).fetchone()
            if not d:
                raise ValueError("unknown dish")
            _check([d], u)
            rows, _ = _cart(c, u)
            if any(x["restaurant_id"] != d["restaurant_id"] for x in rows):
                raise ValueError("cart has another restaurant; remove those items first")
            c.execute("""insert into cart_items values (%s,%s,%s)
                on conflict (user_id, dish_id) do update set qty=excluded.qty""", (uid, dish_id, qty))
        return _cart(c, u)[1]

def preview(uid):
    with connect() as c:
        u = _user(c, uid)
        rows, view = _cart(c, u)
        _check(rows, u)
        p = c.execute("""insert into previews (user_id, cart_hash, expires_at)
            values (%s,%s, now() + interval '5 minutes') returning id""", (uid, _hash(view))).fetchone()
        return {**view, "confirmation_id": str(p["id"]), "over_budget": view["total"] > u["budget"],
                "needs_extra_confirmation": view["total"] > 2000}

def place(uid, confirmation_id, ack):
    with connect() as c:  # any error rolls everything back
        p = c.execute("""update previews set used=true where id=%s and user_id=%s
            and not used and expires_at > now() returning cart_hash""", (confirmation_id, uid)).fetchone()
        if not p:
            raise ValueError("invalid or expired confirmation_id")
        u = _user(c, uid)
        rows, view = _cart(c, u)
        _check(rows, u)
        if _hash(view) != p["cart_hash"]:
            raise ValueError("cart changed; preview again")
        if view["total"] > 2000 and not ack:
            raise ValueError("over ₹2,000; ask the user to confirm again")
        o = c.execute("""insert into orders (user_id, items, total, eta_minutes)
            values (%s,%s,%s,%s) returning id""",
            (uid, json.dumps(view["items"]), view["total"], view["eta_minutes"])).fetchone()
        c.execute("delete from cart_items where user_id=%s", (uid,))
        return {"order_id": o["id"], "status": "PLACED", "total": view["total"]}

def track(uid, order_id):
    with connect() as c:
        o = c.execute("""select *, extract(epoch from now()-placed_at)::float as age
            from orders where id=%s and user_id=%s""", (order_id, uid)).fetchone()
        if not o:
            raise ValueError("order not found")
        status = "CANCELLED" if o["cancelled_at"] else STAGES[min(int(o["age"] // 60), 4)]
        return {"order_id": order_id, "status": status, "total": o["total"]}

def cancel(uid, order_id):
    if track(uid, order_id)["status"] not in ("PLACED", "ACCEPTED"):
        raise ValueError("too late to cancel")
    with connect() as c:
        c.execute("update orders set cancelled_at=now() where id=%s and user_id=%s", (order_id, uid))
    return {"order_id": order_id, "status": "CANCELLED"}

def search_dishes(uid, query, max_price, min_spice, max_eta):
    sweets = ("rasmalai", "gulab jamun", "custard", "kheer", "halwa", "ice cream",
              "brownie", "kulfi", "jalebi", "rasgulla", "payasam", "cake")
    words = (query or "").lower().split()
    wants_sweet = any(w in ("sweet", "sweets", "dessert", "desserts") for w in words)
    words = [w for w in words if w not in ("sweet", "sweets", "dessert", "desserts")]
    with connect() as c:
        u = _user(c, uid)
        rows = c.execute("""select d.*, r.name as restaurant, r.lat, r.lng
            from dishes d join restaurants r on r.id=d.restaurant_id
            where r.city=%s and r.is_open order by d.rating desc""", (u["city"],)).fetchall()
        out = []
        for d in rows:
            name = d["name"].lower()
            eta = _eta(u, d, d["prep_minutes"])
            if violation(d, u) or not all(w in name for w in words):
                continue
            if wants_sweet and not any(s in name for s in sweets):
                continue
            if (max_price and d["price"] > max_price) or (min_spice and d["spice_level"] < min_spice):
                continue
            if max_eta and eta > max_eta:
                continue
            out.append({"id": d["id"], "name": d["name"], "restaurant": d["restaurant"],
                        "restaurant_id": d["restaurant_id"], "price": d["price"],
                        "spice_level": d["spice_level"], "eta_minutes": eta})
            if len(out) == 10:
                break
        return out