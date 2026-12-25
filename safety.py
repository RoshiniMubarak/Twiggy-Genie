def norm(a: str) -> str:
    return a.strip().lower().rstrip("s")

DIET_OK = {
    "veg":        lambda d: d["veg_type"] == "veg",
    "jain":       lambda d: d["veg_type"] == "veg" and d["jain_friendly"],
    "eggetarian": lambda d: d["veg_type"] in ("veg", "egg"),
    "nonveg":     lambda d: True,
}

def violation(dish: dict, user: dict) -> str | None:
    if not DIET_OK[user["diet"]](dish):
        return "breaks diet"
    hit = {norm(a) for a in dish["allergens"]} & {norm(a) for a in user["allergens"]}
    return f"contains {', '.join(sorted(hit))}" if hit else None