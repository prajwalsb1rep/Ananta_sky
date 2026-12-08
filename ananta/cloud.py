"""Single-operator PostgreSQL worker. No network activity at import time."""
import argparse
import hashlib
import os
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
from urllib.parse import urlsplit, parse_qs
import psycopg
from psycopg.rows import dict_row
from .core import Hunt, Offer, decide
from .providers import fetch, notify, search_link

IST = ZoneInfo("Asia/Kolkata")
LOCK = 704562109
SCHEMA = """
CREATE TABLE IF NOT EXISTS sky_hunts (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 origin text NOT NULL, destination text NOT NULL, departure date NOT NULL,
 deadline date NOT NULL CHECK(deadline<departure), nonstop boolean NOT NULL,
 target integer CHECK(target>0), status text NOT NULL DEFAULT 'active'
 CHECK(status IN ('active','booked','deadline_reached','expired','deadline_missed')),
 next_check timestamptz NOT NULL DEFAULT now(), last_check timestamptz,
 last_result text NOT NULL DEFAULT 'not checked', CHECK(origin<>destination)
);
CREATE UNIQUE INDEX IF NOT EXISTS sky_hunts_active_key ON sky_hunts(origin,destination,departure,nonstop)
 WHERE status='active';
CREATE INDEX IF NOT EXISTS sky_hunts_due ON sky_hunts(status,next_check,deadline);
CREATE TABLE IF NOT EXISTS sky_usage (
 month text PRIMARY KEY, attempts integer NOT NULL CHECK(attempts>=0)
);
CREATE TABLE IF NOT EXISTS sky_checks (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 hunt_id bigint NOT NULL REFERENCES sky_hunts(id), attempted_at timestamptz NOT NULL,
 status text NOT NULL CHECK(status IN ('reserved','success','provider_error','no_offers','abandoned')),
 completed_at timestamptz
);
CREATE TABLE IF NOT EXISTS sky_observations (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 hunt_id bigint NOT NULL REFERENCES sky_hunts(id), check_id bigint NOT NULL UNIQUE REFERENCES sky_checks(id),
 observed_at timestamptz NOT NULL, price integer NOT NULL CHECK(price>0),
 currency text NOT NULL DEFAULT 'INR' CHECK(currency='INR'),
 airline text NOT NULL, flight text NOT NULL, departure_time text NOT NULL,
 stops integer NOT NULL CHECK(stops>=0), provider text NOT NULL DEFAULT 'serpapi',
 historical_estimate integer, model_sha text,
 source_url text, provider_search_id text
);
ALTER TABLE sky_observations ADD COLUMN IF NOT EXISTS source_url text;
ALTER TABLE sky_observations ADD COLUMN IF NOT EXISTS provider_search_id text;
CREATE INDEX IF NOT EXISTS sky_observations_history ON sky_observations(hunt_id,observed_at DESC);
CREATE TABLE IF NOT EXISTS sky_alerts (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 hunt_id bigint NOT NULL REFERENCES sky_hunts(id), event text NOT NULL, message text NOT NULL,
 created_at timestamptz NOT NULL, expires_at timestamptz NOT NULL,
 status text NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','sent','expired','cancelled')),
 attempts integer NOT NULL DEFAULT 0, sent_at timestamptz, UNIQUE(hunt_id,event)
);
CREATE INDEX IF NOT EXISTS sky_alerts_pending ON sky_alerts(status,expires_at);
CREATE TABLE IF NOT EXISTS sky_telegram_recipient (
 singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
 chat_id bigint NOT NULL CHECK(chat_id>0),
 bot_id bigint NOT NULL CHECK(bot_id>0),
 paired_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS sky_model (
 singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
 content bytea NOT NULL, sha text NOT NULL, loaded_at timestamptz NOT NULL
);
"""
def now_utc():
    return datetime.now(timezone.utc)

def connect():
    url = os.environ.get("ANANTA_DATABASE_URL","")
    parsed = urlsplit(url)
    # Use direct connection; transaction poolers cannot preserve session locks.
    if parsed.scheme not in ("postgresql","postgres") or not parsed.hostname or "-pooler" in parsed.hostname:
        raise ValueError("Set ANANTA_DATABASE_URL to a direct PostgreSQL connection")
    if os.environ.get("ANANTA_TEST_LOCAL") != "1" and parse_qs(parsed.query).get("sslmode") not in (["verify-full"],):
        raise ValueError("Use sslmode=verify-full for Neon")
    return psycopg.connect(url, autocommit=True, row_factory=dict_row, connect_timeout=15)

def init(db):
    with db.transaction():
        db.execute(SCHEMA)

def configure_recipient(db):
    row=db.execute("SELECT chat_id,bot_id FROM sky_telegram_recipient WHERE singleton").fetchone()
    if row:
        token=os.environ.get("TELEGRAM_BOT_TOKEN","")
        if token.split(":",1)[0]!=str(row["bot_id"]):
            raise ValueError("Configured bot differs from paired bot")
        existing=os.environ.get("TELEGRAM_CHAT_ID","")
        if existing and existing!=str(row["chat_id"]):
            raise ValueError("Telegram recipient conflicts with verified pairing")
        os.environ["TELEGRAM_CHAT_ID"]=str(row["chat_id"])
    if not os.environ.get("TELEGRAM_CHAT_ID","").isdigit() or int(os.environ["TELEGRAM_CHAT_ID"])<=0:
        raise ValueError("Private Telegram recipient not configured")

def read_hunt(row):
    return Hunt(row["origin"],row["destination"],row["departure"],row["deadline"],row["nonstop"],row["target"])

def add(db,hunt,now):
    hunt.validate(now.astimezone(IST).date())
    return db.execute("""INSERT INTO sky_hunts(origin,destination,departure,deadline,nonstop,target,next_check)
        VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
        (hunt.origin,hunt.destination,hunt.departure,hunt.deadline,hunt.nonstop,hunt.target,now)).fetchone()["id"]

def close(db,hid):
    # Serialize operator changes with active tick (including notification sending).
    if not db.execute("SELECT pg_try_advisory_lock(%s) AS locked",(LOCK,)).fetchone()["locked"]:
        raise ValueError("Worker active; retry booking confirmation after it exits")
    try:
        with db.transaction():
            changed=db.execute("""UPDATE sky_hunts SET status='booked'
               WHERE id=%s AND status IN ('active','deadline_reached','deadline_missed')""",(hid,)).rowcount
            db.execute("UPDATE sky_alerts SET status='cancelled' WHERE hunt_id=%s AND status='pending'",(hid,))
        return bool(changed)
    finally:
        db.execute("SELECT pg_advisory_unlock(%s)",(LOCK,))

def queue(db,hid,event,message,now,ttl=timedelta(hours=6)):
    db.execute("""INSERT INTO sky_alerts(hunt_id,event,message,created_at,expires_at)
      VALUES (%s,%s,%s,%s,%s) ON CONFLICT(hunt_id,event) DO NOTHING""",
      (hid,event,message,now,now+ttl))

def reserve(db,row,now,limit):
    """Reserve exactly one attempt before a network request. Never refund uncertain attempts."""
    with db.transaction():
        month=now.strftime("%Y-%m")
        db.execute("INSERT INTO sky_usage VALUES (%s,0) ON CONFLICT DO NOTHING",(month,))
        count=db.execute("""UPDATE sky_usage SET attempts=attempts+1
         WHERE month=%s AND attempts<%s RETURNING attempts""",(month,limit)).fetchone()
        if not count:
            db.execute("UPDATE sky_hunts SET last_result='quota exhausted' WHERE id=%s",(row["id"],))
            return None
        check=db.execute("""INSERT INTO sky_checks(hunt_id,attempted_at,status)
             VALUES (%s,%s,'reserved') RETURNING id""",(row["id"],now)).fetchone()["id"]
        # Final check must occur on deadline day; never move the departure date.
        tomorrow=now+timedelta(hours=24)
        deadline_start=datetime.combine(row["deadline"],datetime.min.time(),IST).astimezone(timezone.utc)
        next_check=min(tomorrow,deadline_start) if now<deadline_start else tomorrow
        db.execute("UPDATE sky_hunts SET next_check=%s,last_check=%s,last_result='check started' WHERE id=%s",
                   (next_check,now,row["id"]))
        return check

def miss(db,row,now,reason):
    hid=row["id"]; h=read_hunt(row)
    db.execute("UPDATE sky_hunts SET status='deadline_missed',last_result=%s WHERE id=%s",(reason,hid))
    db.execute("UPDATE sky_alerts SET status='cancelled' WHERE hunt_id=%s AND status='pending'",(hid,))
    queue(db,hid,"deadline_unavailable",
          f"Ananta Sky | {h.origin} → {h.destination} | {h.departure}\n"
          f"Booking deadline reached without a fresh eligible fare ({reason}). "
          f"Please search directly now; no current price is verified.\n{search_link(h)}",now)

class HistoricalModel:
    """Historical reference only; no future probability or live alert threshold."""
    CITIES={"BLR":"Bangalore","DEL":"Delhi","BOM":"Mumbai","HYD":"Hyderabad","CCU":"Kolkata","MAA":"Chennai"}
    AIRLINES={"air india":"Air_India","indigo":"Indigo","spicejet":"SpiceJet",
              "vistara":"Vistara","airasia":"AirAsia","go first":"GO_FIRST"}
    def __init__(self,db):
        self.model=None; self.sha=None
        row=db.execute("SELECT content,sha FROM sky_model WHERE singleton").fetchone()
        if not row:
            return
        content=bytes(row["content"])
        if hashlib.sha256(content).hexdigest()!=row["sha"]:
            raise ValueError("Stored model checksum mismatch")
        from catboost import CatBoostRegressor
        with tempfile.TemporaryDirectory() as folder:
            file=Path(folder)/"fair.cbm"; file.write_bytes(content)
            model=CatBoostRegressor(); model.load_model(str(file))
        self.model=model; self.sha=row["sha"]
    def estimate(self,hunt,offer,day):
        import math
        if self.model is None:
            return None,None
        origin=self.CITIES.get(hunt.origin); dest=self.CITIES.get(hunt.destination)
        airline=self.AIRLINES.get(offer.airline.casefold())
        lead=(hunt.departure-day).days
        if not origin or not dest or not airline or not 1<=lead<=49:
            return None,None
        try:
            hour=int(offer.departure_time[11:13])
            if not 0<=hour<=23: return None,None
            period=("Late_Night" if hour<5 else "Early_Morning" if hour<8 else "Morning" if hour<12
                    else "Afternoon" if hour<16 else "Evening" if hour<20 else "Night")
            stops="zero" if offer.stops==0 else "one" if offer.stops==1 else "two_or_more"
            value=float(self.model.predict([[origin,dest,airline,period,stops,lead]])[0])
            return (round(value),self.sha) if math.isfinite(value) and value>0 else (None,None)
        except (ValueError,TypeError,IndexError):
            return None,None

def load_model(db,path):
    # Operator-supplied, trusted artifact only. Do not download arbitrary models.
    content=Path(path).read_bytes()
    if not 0<len(content)<=10_000_000:
        raise ValueError("Model must be at most 10 MB")
    from catboost import CatBoostRegressor
    model=CatBoostRegressor(); model.load_model(str(path))
    expected=["source_city","destination_city","airline","departure_time","stops","days_left"]
    if model.feature_names_!=expected:
        raise ValueError("Model features do not match historical estimator contract")
    sha=hashlib.sha256(content).hexdigest()
    db.execute("""INSERT INTO sky_model(singleton,content,sha,loaded_at) VALUES (true,%s,%s,now())
     ON CONFLICT(singleton) DO UPDATE SET content=excluded.content,sha=excluded.sha,loaded_at=excluded.loaded_at""",(content,sha))
    return sha

def tick(db,fetcher=fetch,sender=notify,clock=now_utc,limit=200,model_factory=HistoricalModel, only_hunt=None):
    if not 1<=limit<=250: raise ValueError("Monthly limit must be 1..250")
    if not db.execute("SELECT pg_try_advisory_lock(%s) AS locked",(LOCK,)).fetchone()["locked"]:
        return {"status":"busy"}
    counts={"checks":0,"observations":0,"sent":0,"delivery_errors":0,"model_errors":0,"model_evaluated":0}
    try:
        now=clock(); day=now.astimezone(IST).date()
        with db.transaction():
            # A prior crashed worker may have spent quota. Never repeat its reservation.
            db.execute("UPDATE sky_checks SET status='abandoned',completed_at=%s WHERE status='reserved'",(now,))
            db.execute("UPDATE sky_alerts SET status='expired' WHERE status='pending' AND expires_at<=%s",(now,))
            db.execute("UPDATE sky_hunts SET status='expired' WHERE status='active' AND departure<=%s",(day,))
            overdue=db.execute("SELECT * FROM sky_hunts WHERE status='active' AND deadline<%s AND (%s::bigint IS NULL OR id=%s::bigint)",(day,only_hunt,only_hunt)).fetchall()
            for row in overdue: miss(db,row,now,"monitoring deadline missed")
        try:
            model=model_factory(db)
        except Exception:
            model=None; counts["model_errors"]+=1
        rows=db.execute("""SELECT * FROM sky_hunts WHERE status='active' AND next_check<=%s
             AND (%s::bigint IS NULL OR id=%s::bigint)
             ORDER BY deadline,next_check,id LIMIT 5""",(now,only_hunt,only_hunt)).fetchall()
        for row in rows:
            h=read_hunt(row); hid=row["id"]; now=clock(); day=now.astimezone(IST).date()
            if day>=h.departure:
                db.execute("UPDATE sky_hunts SET status='expired' WHERE id=%s",(hid,))
                continue
            if day>h.deadline:
                with db.transaction(): miss(db,row,now,"monitoring deadline missed")
                continue
            check=reserve(db,row,now,limit)
            if check is None:
                if day>=h.deadline:
                    with db.transaction(): miss(db,row,now,"quota exhausted")
                continue
            counts["checks"]+=1
            try:
                offer=fetcher(h); outcome="success" if offer else "no_offers"
            except Exception:
                offer=None; outcome="provider_error"
            now=clock(); day=now.astimezone(IST).date()
            estimate=sha=None
            if offer and model:
                try: estimate,sha=model.estimate(h,offer,day)
                except Exception: counts["model_errors"]+=1
            with db.transaction():
                db.execute("UPDATE sky_checks SET status=%s,completed_at=%s WHERE id=%s",(outcome,now,check))
                db.execute("UPDATE sky_hunts SET last_result=%s WHERE id=%s",(outcome,hid))
                if day>=h.departure:
                    db.execute("UPDATE sky_hunts SET status='expired' WHERE id=%s",(hid,))
                    continue
                if not offer:
                    if day>=h.deadline: miss(db,row,now,outcome)
                    continue
                prior=db.execute("SELECT min(price) AS low FROM sky_observations WHERE hunt_id=%s",(hid,)).fetchone()["low"]
                db.execute("""INSERT INTO sky_observations(hunt_id,check_id,observed_at,price,airline,flight,departure_time,stops,historical_estimate,model_sha,source_url,provider_search_id)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (hid,check,now,offer.price,offer.airline,offer.flight,offer.departure_time,offer.stops,estimate,sha,offer.source_url,offer.provider_search_id))
                counts["observations"]+=1
                if estimate is not None: counts["model_evaluated"]+=1
                # Supersede pending fare messages on every new check; do not send obsolete quotes.
                db.execute("UPDATE sky_alerts SET status='cancelled' WHERE hunt_id=%s AND status='pending'",(hid,))
                reason=decide(h,offer,prior,day)
                if reason:
                    event="deadline" if day>=h.deadline else ("low:"+str(offer.price) if prior is not None and prior-offer.price>=max(300,(prior+9)//10) else "target")
                    msg=(f"Ananta Sky · {h.origin} → {h.destination} | {h.departure}\n"
                         f"INR {offer.price:,} | {offer.airline} {offer.flight} | {offer.departure_time} | {offer.stops} stops\n"
                         f"{reason}\nObserved {now.astimezone(IST):%d %b %H:%M IST}. Price may change.\n"
                         f"Search & book: {offer.source_url or search_link(h)}")
                    queue(db,hid,event,msg,now)
                if day>=h.deadline:
                    db.execute("UPDATE sky_hunts SET status='deadline_reached' WHERE id=%s",(hid,))
        # At-least-once delivery. Freshness enforced even during retries.
        now=clock(); day=now.astimezone(IST).date()
        pending=db.execute("""SELECT a.* FROM sky_alerts a JOIN sky_hunts h ON a.hunt_id=h.id
          WHERE a.status='pending' AND a.expires_at>%s AND h.departure>%s
          AND (%s::bigint IS NULL OR h.id=%s::bigint)
          AND h.status IN ('active','deadline_reached','deadline_missed') ORDER BY a.id LIMIT 20""",(now,day,only_hunt,only_hunt)).fetchall()
        for alert in pending:
            now=clock()
            if now>=alert["expires_at"]:
                db.execute("UPDATE sky_alerts SET status='expired' WHERE id=%s",(alert["id"],)); continue
            db.execute("UPDATE sky_alerts SET attempts=attempts+1 WHERE id=%s",(alert["id"],))
            try: sender(alert["message"])
            except Exception:
                counts["delivery_errors"]+=1; continue
            db.execute("UPDATE sky_alerts SET status='sent',sent_at=%s WHERE id=%s",(clock(),alert["id"]))
            counts["sent"]+=1
        return counts
    finally:
        db.execute("SELECT pg_advisory_unlock(%s)",(LOCK,))

def main():
    p=argparse.ArgumentParser(prog="ananta.cloud")
    sub=p.add_subparsers(dest="cmd",required=True)
    for cmd in ("init","tick","list","telegram-test"): sub.add_parser(cmd)
    a=sub.add_parser("add"); a.add_argument("origin"); a.add_argument("destination")
    a.add_argument("departure",type=date.fromisoformat); a.add_argument("--deadline",type=date.fromisoformat)
    a.add_argument("--target",type=int); a.add_argument("--nonstop",action="store_true")
    b=sub.add_parser("booked"); b.add_argument("id",type=int)
    m=sub.add_parser("model-load"); m.add_argument("path")
    args=p.parse_args()
    try:
        if args.cmd=="telegram-test":
            with connect() as db:
                configure_recipient(db)
                notify("Ananta Sky setup test. No fare search or booking was performed.")
            print("Telegram accepted setup test."); return
        if args.cmd=="tick":
            for key in ("SERPAPI_API_KEY","TELEGRAM_BOT_TOKEN"):
                if not os.environ.get(key): raise ValueError("Missing "+key)
        with connect() as db:
            if args.cmd=="init": init(db); print("Schema initialized")
            elif args.cmd=="add":
                h=Hunt(args.origin.upper(),args.destination.upper(),args.departure,
                       args.deadline or args.departure-timedelta(days=1),args.nonstop,args.target)
                print("Hunt created:",add(db,h,now_utc()))
            elif args.cmd=="tick":
                configure_recipient(db)
                print(tick(db,limit=int(os.environ.get("ANANTA_MONTHLY_LIMIT","200"))))
            elif args.cmd=="booked": print("Closed:",close(db,args.id))
            elif args.cmd=="model-load": print("Model SHA256:",load_model(db,args.path))
            elif args.cmd=="list":
                for row in db.execute("""SELECT h.*,
                  (SELECT min(price) FROM sky_observations WHERE hunt_id=h.id) AS observed_low,
                  (SELECT price FROM sky_observations WHERE hunt_id=h.id ORDER BY id DESC LIMIT 1) AS latest_price,
                  (SELECT observed_at FROM sky_observations WHERE hunt_id=h.id ORDER BY id DESC LIMIT 1) AS observed_at,
                  (SELECT historical_estimate FROM sky_observations WHERE hunt_id=h.id ORDER BY id DESC LIMIT 1) AS historical_estimate
                  FROM sky_hunts h ORDER BY h.id"""):
                    print(row)
    except ValueError as exc:
        p.error(str(exc))
    except Exception:
        # No traceback, DSN, provider key or personal data in public CI logs.
        p.exit(1,"Operation failed; check configuration and database privately.\n")

if __name__=="__main__": main()
