"""一次性迁移：products 加视频/源货币列 + 规则改名。"""
import sqlite3

con = sqlite3.connect(r"c:\Users\qiu\Desktop\测试\爬货小站\data\app.db")
cols = [r[1] for r in con.execute("PRAGMA table_info(products)").fetchall()]
if "source_currency" not in cols:
    con.execute("ALTER TABLE products ADD COLUMN source_currency TEXT DEFAULT 'CNY'")
if "source_video_url" not in cols:
    con.execute("ALTER TABLE products ADD COLUMN source_video_url TEXT")
if "local_video_path" not in cols:
    con.execute("ALTER TABLE products ADD COLUMN local_video_path TEXT")
con.execute("UPDATE products SET source_currency='CNY' WHERE source_currency IS NULL")
con.execute("UPDATE pricing_rule_definitions SET name='运费叠加' WHERE system_key='shipping'")
con.commit()
print("cols:", [r[1] for r in con.execute("PRAGMA table_info(products)").fetchall()])
print("rule:", con.execute(
    "SELECT name FROM pricing_rule_definitions WHERE system_key='shipping'").fetchall())
