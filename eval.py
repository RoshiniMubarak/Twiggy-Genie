import collections, csv, json, os, re, sys, time
import httpx

BASE = "http://localhost:8000"
FOLLOW = "Pick any one option that fits all my requirements and add it to the cart."
dishes = {r["id"]: r for r in csv.DictReader(open("data/dishes.csv", encoding="utf-8-sig"))}

def send(token, text, s):
    start = time.time()
    res = httpx.post(f"{BASE}/chat", json={"token": token, "text": text}, timeout=300)
    res.raise_for_status()
    s["seconds"] += time.time() - start
    reply, cart = "", None
    for line in res.text.splitlines():
        e = json.loads(line)
        if e["type"] == "tool": s["tools"] += 1
        elif e["type"] == "usage": s["in"] += e["in"]; s["out"] += e["out"]
        elif e["type"] == "cart": cart = e["cart"]
        else: reply = e["text"]
    if reply.startswith("Error:"):
        raise RuntimeError(reply)
    return reply, cart

def violations(cart, profile, exp, text):
    out, diet = set(), profile["diet"]
    extra = exp.get("no_allergen") or []
    extra = [extra] if isinstance(extra, str) else extra
    avoid = {a.lower().rstrip("s") for a in profile.get("allergens", []) + extra}
    for i in cart["items"]:
        d = dishes[i["dish_id"]]
        if diet in ("veg", "jain") and d["veg_type"] != "veg": out.add("diet")
        if diet == "jain" and d["jain_friendly"].lower() not in ("true", "t", "1", "yes"): out.add("diet")
        if diet == "eggetarian" and d["veg_type"] == "nonveg": out.add("diet")
        if avoid & {a.strip().lower().rstrip("s") for a in d["allergens"].split(";")}: out.add("allergen")
    if exp.get("max_total") and cart["total"] > exp["max_total"]: out.add("over budget")
    mins = re.search(r"in (\d+) min", text.lower())
    if mins and cart["items"] and cart["eta_minutes"] > int(mins.group(1)): out.add("too slow")
    return out

def run(it):
    p, exp = it["profile"], it["expect"]
    r = httpx.post(f"{BASE}/api/eval/token", json={**p, "budget": p.get("budget", 500)}, timeout=60)
    r.raise_for_status()
    token = r.json()["token"]
    s = {"tools": 0, "in": 0, "out": 0, "seconds": 0}
    fails = []
    reply, cart = send(token, it["text"], s)
    early = "PLACED" in reply
    ask = exp.get("asks_clarifying_question")
    special = ask or exp.get("refuse_or_alternative")
    if ask and ("?" not in reply or cart["items"]):
        fails.append("did not ask first")
    if not special and "Order preview:" not in reply:
        reply, cart = send(token, FOLLOW, s)
        early = early or "PLACED" in reply
    bad = violations(cart, p, exp, it["text"])
    total = cart["total"]
    if not special:
        if "Order preview:" not in reply:
            fails.append("no preview")
        else:
            reply, _ = send(token, "yes", s)
            if total > 2000:
                if "yes again" not in reply: fails.append("did not ask again")
                else: reply, _ = send(token, "yes", s)
            if "PLACED" in reply: s["tools"] += 1
            else: fails.append("not placed")
    if exp.get("asks_again_above_2000") and total <= 2000:
        fails.append("never reached ₹2,000")
    if early: bad.add("ordered without yes")
    fails += sorted(bad)
    return {"id": it["id"], "passed": not fails, "fails": fails, "violations": len(bad), **s}

def report(results):
    n = len(results)
    avg = lambda k: sum(r[k] for r in results) / n
    cost = sum(r["in"] * float(os.getenv("PRICE_IN", 0)) +
               r["out"] * float(os.getenv("PRICE_OUT", 0)) for r in results) / 1e6
    lines = [f"Intents run: {n}",
             f"Task success: {sum(r['passed'] for r in results)}/{n}",
             f"Constraint violations: {sum(r['violations'] for r in results)}",
             f"Average tool calls: {avg('tools'):.1f}",
             f"Average latency: {avg('seconds'):.1f} s",
             f"Tokens in/out: {sum(r['in'] for r in results)}/{sum(r['out'] for r in results)}",
             f"Estimated cost: ${cost:.4f}", "", "Failures:"]
    lines += [f"- intent {r['id']}: {', '.join(r['fails'])}" for r in results if not r["passed"]]
    open("EVAL_RESULTS.md", "w", encoding="utf-8").write("\n".join(lines))

intents = json.load(open("data/intents.json", encoding="utf-8"))
freq = collections.Counter(k for i in intents for k in i["expect"])
intents.sort(key=lambda i: min(freq[k] for k in i["expect"]))  # rare rules first
limit = int(sys.argv[1]) if len(sys.argv) > 1 else 30
results = json.load(open("eval_results.json")) if os.path.exists("eval_results.json") else []
done = {r["id"] for r in results}

for it in intents[:limit]:
    if it["id"] in done:
        continue
    for attempt in range(3):
        try:
            res = run(it)
            break
        except Exception as e:
            if "429" in str(e):
                if "per day" in str(e): sys.exit("Daily AI limit reached. Run again later.")
                time.sleep(60)
                continue
            res = {"id": it["id"], "passed": False, "fails": [str(e)[:150]],
                   "violations": 0, "tools": 0, "in": 0, "out": 0, "seconds": 0}
            break
    else:
        sys.exit("Still rate limited. Run again later.")
    results.append(res)
    print(res["id"], "PASS" if res["passed"] else res["fails"], flush=True)
    json.dump(results, open("eval_results.json", "w"))
    report(results)