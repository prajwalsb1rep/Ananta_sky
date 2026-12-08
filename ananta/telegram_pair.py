"""One-time authenticated private Telegram pairing. Never log credentials or chat IDs."""
import hmac
import os
import time
from .providers import request_json

def find_chat(updates,code,now):
    if not isinstance(code,str) or len(code)<16 or any(c.isspace() for c in code):
        raise ValueError("Pairing code must be at least 16 characters without spaces")
    found=set()
    for update in updates:
        msg=update.get("message") or {}
        chat=msg.get("chat") or {}
        sender=msg.get("from") or {}
        ts=msg.get("date",0)
        if chat.get("type")!="private" or sender.get("is_bot") or sender.get("id")!=chat.get("id"):
            continue
        if not isinstance(ts,int) or not 0<=now-ts<=86400:
            continue
        content=msg.get("text")
        if isinstance(content,str) and hmac.compare_digest(content.encode(),("/pair "+code).encode()):
            if type(chat.get("id")) is int and chat["id"]>0:
                found.add(chat["id"])
    if len(found)!=1:
        raise ValueError("No unique fresh pairing message")
    return found.pop()

def main():
    token=os.environ.get("TELEGRAM_BOT_TOKEN","")
    code=os.environ.get("ANANTA_PAIR_CODE","")
    missing=[key for key in ("TELEGRAM_BOT_TOKEN","ANANTA_DATABASE_URL","ANANTA_PAIR_CODE") if not os.environ.get(key)]
    print("SERPAPI_API_KEY present:",bool(os.environ.get("SERPAPI_API_KEY")))
    if missing:
        print("Missing repository secret(s):",", ".join(missing))
        return 2
    if len(code)<16 or any(c.isspace() for c in code):
        print("ANANTA_PAIR_CODE must be at least 16 characters without spaces.")
        return 2
    base="https://api.telegram.org/bot"+token
    try:
        bot=request_json(base+"/getMe")
        if not bot.get("ok") or bot.get("result",{}).get("username","").casefold()!="anantaskybot":
            print("Token does not identify AnantaSkyBot."); return 1
        print("Telegram bot authentication verified.")
        info=request_json(base+"/getWebhookInfo")
        if not info.get("ok") or info.get("result",{}).get("url"):
            print("Webhook active or unavailable; no changes made."); return 1
        updates=request_json(base+"/getUpdates",{"timeout":0,"limit":100,"allowed_updates":["message"]})
        if not updates.get("ok"):
            raise ValueError("Could not retrieve updates")
        try:
            chat=find_chat(updates["result"],code,int(time.time()))
        except ValueError:
            print("No unique recent private pairing message found. Send /pair followed by your exact secret code in the bot chat.")
            return 1
        from .cloud import connect, init, LOCK
        bot_id=bot["result"]["id"]
        with connect() as db:
            init(db)
            print("Neon connection and schema verified from the worker.")
            if not db.execute("SELECT pg_try_advisory_lock(%s) AS locked",(LOCK,)).fetchone()["locked"]:
                raise RuntimeError("Worker busy")
            try:
                row=db.execute("SELECT chat_id,bot_id FROM sky_telegram_recipient WHERE singleton").fetchone()
                if row and (row["chat_id"]!=chat or row["bot_id"]!=bot_id):
                    print("Existing pairing differs; refusing to replace private recipient.")
                    return 1
                result=request_json(base+"/sendMessage",{"chat_id":chat,"text":
                    "Ananta Sky is connected! Your private chat is linked to the database. This is a connection test, not a fare alert."})
                if not result.get("ok"): raise ValueError("Message not accepted")
                db.execute("""INSERT INTO sky_telegram_recipient(singleton,chat_id,bot_id)
                    VALUES(true,%s,%s) ON CONFLICT(singleton) DO NOTHING""",(chat,bot_id))
            finally:
                db.execute("SELECT pg_advisory_unlock(%s)",(LOCK,))
        print("Telegram connection test accepted and private recipient persisted in Neon.")
        return 0
    except Exception:
        print("Pairing unsuccessful; inspect preceding safe status lines. No credentials or chat IDs logged.")
        return 1

if __name__=="__main__":
    raise SystemExit(main())
