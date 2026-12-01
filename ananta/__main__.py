import argparse
import os
import sqlite3
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from .core import Hunt, Offer, decide
from .providers import fetch, notify, search_link

IST = ZoneInfo("Asia/Kolkata")
SCHEMA = """
CREATE TABLE IF NOT EXISTS hunts(
 id INTEGER PRIMARY KEY, origin TEXT NOT NULL, destination TEXT NOT NULL,
 departure TEXT NOT NULL, deadline TEXT NOT NULL, nonstop INTEGER NOT NULL,
 target INTEGER, status TEXT NOT NULL DEFAULT 'active',
 next_check TEXT NOT NULL DEFAULT '', last_result TEXT NOT NULL DEFAULT 'not checked'
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_hunt ON hunts(origin,destination,departure,nonstop)
 WHERE status='active';
CREATE TABLE IF NOT EXISTS observations(
 id INTEGER PRIMARY KEY, hunt_id INTEGER NOT NULL REFERENCES hunts(id),
 observed_at TEXT NOT NULL, price INTEGER NOT NULL CHECK(price>0),
 airline TEXT NOT NULL, flight TEXT NOT NULL, departure_time TEXT NOT NULL, stops INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS usage(month TEXT PRIMARY KEY, attempts INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS alerts(
 id INTEGER PRIMARY KEY, hunt_id INTEGER NOT NULL REFERENCES hunts(id),
 event TEXT NOT NULL, message TEXT NOT NULL, sent INTEGER NOT NULL DEFAULT 0,
 UNIQUE(hunt_id,event)
);
"""

def utcnow():
    return datetime.now(timezone.utc)

def today():
    return datetime.now(IST).date()

def connect(demo=False):
    path = os.environ.get("ANANTA_DB", "ananta.sqlite")
    if demo:
        path += ".demo.sqlite"
    db = sqlite3.connect(path, timeout=15)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript(SCHEMA)
    return db

def read_hunt(row):
    return Hunt(row["origin"], row["destination"], date.fromisoformat(row["departure"]),
                date.fromisoformat(row["deadline"]), bool(row["nonstop"]), row["target"])

def reserve(db, hunt_id, limit, now, force=False):
    # Commit before external call: a crash still counts against quota.
    db.execute("BEGIN IMMEDIATE")
    try:
        row = db.execute("SELECT status,next_check FROM hunts WHERE id=?", (hunt_id,)).fetchone()
        if not row or row["status"] != "active" or (not force and row["next_check"] > now.isoformat()):
            db.rollback()
            return False
        month = now.strftime("%Y-%m")
        db.execute("INSERT OR IGNORE INTO usage VALUES (?,0)", (month,))
        changed = db.execute("UPDATE usage SET attempts=attempts+1 WHERE month=? AND attempts<?",
                             (month,limit)).rowcount
        if not changed:
            db.execute("UPDATE hunts SET last_result='quota exhausted' WHERE id=?", (hunt_id,))
            db.commit()
            return False
        db.execute("UPDATE hunts SET next_check=?,last_result='check started' WHERE id=?",
                   ((now+timedelta(hours=24)).isoformat(),hunt_id))
        db.commit()
        return True
    except BaseException:
        db.rollback()
        raise

def tick(db, demo=False):
    limit = int(os.environ.get("ANANTA_MONTHLY_LIMIT", "200"))
    if not 1 <= limit <= 250:
        raise ValueError("ANANTA_MONTHLY_LIMIT must be 1..250")
    if not demo:
        for key in ("SERPAPI_API_KEY","TELEGRAM_BOT_TOKEN","TELEGRAM_CHAT_ID"):
            if not os.environ.get(key):
                raise ValueError("Missing environment variable: " + key)
    day, now = today(), utcnow()
    with db:
        db.execute("UPDATE hunts SET status='expired',last_result='booking deadline missed' WHERE status='active' AND deadline<?",
                   (day.isoformat(),))
    rows = db.execute("""SELECT * FROM hunts WHERE status='active'
      AND (next_check<=? OR (deadline=? AND last_result NOT IN ('check started','provider error','no eligible offers','quota exhausted')))
      ORDER BY deadline,next_check LIMIT 5""", (now.isoformat(),day.isoformat())).fetchall()
    for row in rows:
        hunt = read_hunt(row)
        hid = row["id"]
        if not reserve(db,hid,limit,now,force=hunt.deadline==day):
            continue
        try:
            offer = Offer(4500,"Demo airline","DEMO123",hunt.departure.isoformat()+" 09:00",0) if demo else fetch(hunt)
        except Exception:
            with db:
                db.execute("UPDATE hunts SET last_result='provider error' WHERE id=?", (hid,))
            continue
        with db:
            if not offer:
                db.execute("UPDATE hunts SET last_result='no eligible offers' WHERE id=?", (hid,))
                continue
            if not db.execute("SELECT 1 FROM hunts WHERE id=? AND status='active'", (hid,)).fetchone():
                continue
            prior = db.execute("SELECT MIN(price) FROM observations WHERE hunt_id=?", (hid,)).fetchone()[0]
            db.execute("""INSERT INTO observations(hunt_id,observed_at,price,airline,flight,departure_time,stops)
                VALUES (?,?,?,?,?,?,?)""",(hid,utcnow().isoformat(),offer.price,offer.airline,offer.flight,offer.departure_time,offer.stops))
            reason = decide(hunt,offer,prior,day)
            if reason:
                prefix = "[DEMO] " if demo else ""
                msg = (f"{prefix}Ananta Sky · Fare opportunity #{hid}\n"
                       f"{hunt.origin} → {hunt.destination} | {hunt.departure}\n"
                       f"INR {offer.price:,} | {offer.airline} {offer.flight} | {offer.departure_time} | {offer.stops} stops\n"
                       f"{reason}\nObserved {utcnow().isoformat()}. Subject to availability.\n"
                       f"Search and book: {search_link(hunt)}")
                # One alert for target, with subsequent new-low alerts for improvements.
                event = "deadline" if day>=hunt.deadline else ("low:"+str(offer.price) if prior is not None and prior-offer.price>=max(300,(prior+9)//10) else "target")
                db.execute("INSERT OR IGNORE INTO alerts(hunt_id,event,message) VALUES (?,?,?)",(hid,event,msg))
            db.execute("UPDATE hunts SET last_result='success',status=? WHERE id=?",
                       ("deadline_reached" if day>=hunt.deadline else "active",hid))
    # At-least-once delivery; retain unsent alerts for later ticks.
    pending = db.execute("""SELECT a.* FROM alerts a JOIN hunts h ON h.id=a.hunt_id
      WHERE a.sent=0 AND h.status IN ('active','deadline_reached') AND h.departure>? ORDER BY a.id LIMIT 20""",
      (day.isoformat(),)).fetchall()
    for alert in pending:
        try:
            if demo:
                print(alert["message"])
            else:
                notify(alert["message"])
        except Exception:
            print("Telegram delivery failed; alert remains pending")
            continue
        with db:
            db.execute("UPDATE alerts SET sent=1 WHERE id=?", (alert["id"],))

def main():
    parser = argparse.ArgumentParser(prog="ananta")
    parser.add_argument("--demo",action="store_true",help="Use isolated demo database; no live calls")
    sub = parser.add_subparsers(dest="cmd",required=True)
    sub.add_parser("init")
    add = sub.add_parser("add")
    add.add_argument("origin"); add.add_argument("destination"); add.add_argument("departure",type=date.fromisoformat)
    add.add_argument("--deadline",type=date.fromisoformat)
    add.add_argument("--target",type=int); add.add_argument("--nonstop",action="store_true")
    sub.add_parser("list")
    run = sub.add_parser("tick")
    run.add_argument("--demo",action="store_true",dest="tick_demo")
    booked = sub.add_parser("booked"); booked.add_argument("id",type=int)
    args = parser.parse_args()
    demo = args.demo or getattr(args,"tick_demo",False)
    db = connect(demo)
    try:
        if args.cmd == "add":
            hunt = Hunt(args.origin.upper(),args.destination.upper(),args.departure,
                        args.deadline or args.departure-timedelta(days=1),args.nonstop,args.target).validate(today())
            with db:
                cur = db.execute("INSERT INTO hunts(origin,destination,departure,deadline,nonstop,target) VALUES (?,?,?,?,?,?)",
                                 (hunt.origin,hunt.destination,hunt.departure.isoformat(),hunt.deadline.isoformat(),hunt.nonstop,hunt.target))
                print("Hunt created:",cur.lastrowid)
        elif args.cmd == "list":
            for row in db.execute("""SELECT h.*, (SELECT MIN(price) FROM observations WHERE hunt_id=h.id) AS observed_low,
             (SELECT price FROM observations WHERE hunt_id=h.id ORDER BY id DESC LIMIT 1) AS latest_price,
             (SELECT observed_at FROM observations WHERE hunt_id=h.id ORDER BY id DESC LIMIT 1) AS last_observed
             FROM hunts h ORDER BY h.id"""):
                print(dict(row))
        elif args.cmd == "tick":
            tick(db,demo)
        elif args.cmd == "booked":
            with db:
                changed=db.execute("UPDATE hunts SET status='booked' WHERE id=? AND status IN ('active','deadline_reached')",(args.id,)).rowcount
            print("Hunt closed" if changed else "No matching open hunt")
        else:
            print("Initialized", "demo" if demo else "live", "database")
    except (ValueError,sqlite3.IntegrityError) as exc:
        parser.error(str(exc))
    finally:
        db.close()

if __name__=="__main__":
    main()
