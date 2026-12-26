import sqlite3

from app.core import runtime
from app.services import budget_ledger as ledger


def db():
    c = sqlite3.connect(runtime.DB, timeout=10)
    c.row_factory = sqlite3.Row
    return c


def init():
    with db() as c:
        c.executescript("""CREATE TABLE IF NOT EXISTS teams(id TEXT PRIMARY KEY, keyhash TEXT UNIQUE,rpm INTEGER,budget REAL,token_budget INTEGER,spent REAL DEFAULT 0,tokens INTEGER DEFAULT 0,policy TEXT,topics TEXT,threshold REAL,ttl INTEGER);
 CREATE TABLE IF NOT EXISTS refunds(team TEXT,order_id TEXT,PRIMARY KEY(team,order_id));
 CREATE TABLE IF NOT EXISTS traces(id TEXT PRIMARY KEY,team TEXT,ts REAL,data TEXT);
 CREATE INDEX IF NOT EXISTS traces_time ON traces(ts,id);
 CREATE TABLE IF NOT EXISTS prompts(name TEXT,version INTEGER,template TEXT,active INTEGER,PRIMARY KEY(name,version));
 CREATE TABLE IF NOT EXISTS datasets(name TEXT PRIMARY KEY,items TEXT);
 CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY,status TEXT,data TEXT);""")
        c.execute(
            "CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,team TEXT,plan TEXT)"
        )
        if not any(r[1] == "ab_gemini_percent" for r in c.execute("PRAGMA table_info(teams)")):
            c.execute("ALTER TABLE teams ADD COLUMN ab_gemini_percent INTEGER")
        c.execute("PRAGMA journal_mode=WAL")
        ledger.initialize(c)
        ledger.reconcile_interrupted(c)
        # Single-worker deployment: interrupted runs must not remain running forever.
        c.execute(
            "UPDATE runs SET status='interrupted' WHERE status='running' AND id NOT IN (SELECT id FROM jobs)"
        )
        c.execute(
            "INSERT OR IGNORE INTO prompts VALUES('refund',1,'Resolve refunds using order tools. Never invent orders. {question}',1)"
        )
        c.execute(
            "INSERT OR IGNORE INTO prompts VALUES('refund',2,'Check the order first. Refund only eligible paid orders. Explain the result. {question}',0)"
        )
