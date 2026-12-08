"""Private single-hunt onboarding. Never print trip details or credentials."""
import argparse
import json
import os
from datetime import date, timedelta
from .core import Hunt
from .cloud import connect, init, add, now_utc, tick, load_model, HistoricalModel, IST, LOCK, close, configure_recipient
from .providers import notify

def parse_trip(raw, today, require_future=True):
    data=json.loads(raw)
    if not isinstance(data,dict) or set(data)-{"origin","destination","departure","deadline","nonstop","target"}:
        raise ValueError("Invalid pilot trip fields")
    departure=date.fromisoformat(data["departure"])
    deadline=date.fromisoformat(data["deadline"]) if data.get("deadline") else departure-timedelta(days=1)
    nonstop=data.get("nonstop",False); target=data.get("target")
    if type(nonstop) is not bool or (target is not None and type(target) is not int):
        raise ValueError("Invalid nonstop or target")
    h=Hunt(data["origin"].strip().upper(),data["destination"].strip().upper(),departure,deadline,nonstop,target)
    if require_future:
        h.validate(today)
        if h.origin not in HistoricalModel.CITIES or h.destination not in HistoricalModel.CITIES or not 1<=(departure-today).days<=49:
            raise ValueError("Pilot requires supported metro route and 1–49 days lead")
    return h

def get_or_create(db,h,now):
    if not db.execute("SELECT pg_try_advisory_lock(%s) AS locked",(LOCK,)).fetchone()["locked"]:
        raise RuntimeError("Worker busy")
    try:
        row=db.execute("""SELECT * FROM sky_hunts WHERE origin=%s AND destination=%s AND departure=%s
          AND nonstop=%s ORDER BY id DESC LIMIT 1""",(h.origin,h.destination,h.departure,h.nonstop)).fetchone()
        if row:
            if row["target"]!=h.target or row["deadline"]!=h.deadline:
                raise ValueError("Existing hunt has different constraints")
            if row["status"]!="active":
                raise ValueError("Existing hunt is closed")
            return row["id"],False
        return add(db,h,now),True
    finally:
        db.execute("SELECT pg_advisory_unlock(%s)",(LOCK,))

def preflight(require_future=True):
    names=("ANANTA_DATABASE_URL","SERPAPI_API_KEY","TELEGRAM_BOT_TOKEN","ANANTA_PILOT_TRIP")
    missing=[key for key in names if not os.environ.get(key)]
    if missing:
        print("Missing configuration:",", ".join(missing))
        raise SystemExit(2)
    limit=int(os.environ.get("ANANTA_MONTHLY_LIMIT","200"))
    if not 1<=limit<=250: raise ValueError("Invalid quota")
    return parse_trip(os.environ["ANANTA_PILOT_TRIP"],now_utc().astimezone(IST).date(),require_future),limit

def main():
    p=argparse.ArgumentParser()
    p.add_argument("mode",choices=["preflight","start","telegram-test","booked"])
    p.add_argument("--model",default="models/fair.cbm")
    args=p.parse_args()
    try:
        h,limit=preflight(args.mode!="booked")
        if args.mode=="preflight":
            print("Required configuration present; external connectivity not tested."); return
        if args.mode=="telegram-test":
            with connect() as db:
                configure_recipient(db)
                notify("Ananta Sky: Telegram connection test. No airfare search or recommendation was made.")
            print("Telegram accepted connection test."); return
        with connect() as db:
            if args.mode=="booked":
                row=db.execute("""SELECT id FROM sky_hunts WHERE origin=%s AND destination=%s AND departure=%s AND nonstop=%s
                   ORDER BY id DESC LIMIT 1""",(h.origin,h.destination,h.departure,h.nonstop)).fetchone()
                print("Hunt closed:",bool(row and close(db,row["id"]))); return
            init(db)
            configure_recipient(db)
            load_model(db,args.model)
            if HistoricalModel(db).model is None: raise RuntimeError("Model missing")
            hid,created=get_or_create(db,h,now_utc())
            print("Database and historical model verified; hunt created:",created)
            result=tick(db,limit=limit,only_hunt=hid)
            print("Pilot outcome:",result)
            if result.get("checks",0) and not result.get("observations",0):
                raise RuntimeError("No eligible verified fare stored")
            if result.get("delivery_errors",0): raise RuntimeError("Notification delivery failed")
            if result.get("observations",0) and not result.get("model_evaluated",0):
                raise RuntimeError("Fare stored but historical model did not cover offer")
            if not result.get("checks",0):
                print("No check performed; review due time, quota and worker status privately.")
    except Exception:
        p.exit(1,"Pilot action failed. Review safe status lines; inspect private database if needed. No credentials or trip details logged.\n")

if __name__=="__main__": main()
