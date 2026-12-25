import csv, os, psycopg
from dotenv import load_dotenv
load_dotenv()

COLS = {
 "restaurants": "id name city cuisine description lat lng rating open_hours is_open price_band",
 "dishes": "id restaurant_id name veg_type jain_friendly spice_level allergens price prep_minutes rating"}

def clean(key, value):
    if key == "allergens":
        return [a.strip() for a in value.split(";") if a.strip()]
    return value if value != "" else None

with psycopg.connect(os.environ["DATABASE_URL"]) as c:
    for table, cols in COLS.items():
        cols = cols.split()
        with open(f"data/{table}.csv", encoding="utf-8-sig", newline="") as f:
            values = [[clean(k, row[k]) for k in cols] for row in csv.DictReader(f)]
        c.cursor().executemany(
            f"insert into {table} ({','.join(cols)}) values ({','.join(['%s']*len(cols))})", values)
        print(table, len(values))