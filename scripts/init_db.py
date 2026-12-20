import os
import psycopg2
from dotenv import load_dotenv

load_dotenv()

with open("infra/schema.sql", "r", encoding="utf-8") as f:
    sql = f.read()

if not sql.strip():
    raise SystemExit("infra/schema.sql khali hai, pehle usme tables ka SQL likho")

conn = psycopg2.connect(os.getenv("DATABASE_URL"))
cur = conn.cursor()
cur.execute(sql)
conn.commit()
conn.close()

print("Schema applied")