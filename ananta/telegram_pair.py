"""One-time private chat discovery, no credential or chat ID in stdout."""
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
        raise ValueError("Send the exact private pairing command to your bot, then rerun")
    return found.pop()

def main():
    token=os.environ.get("TELEGRAM_BOT_TOKEN","")
    code=os.environ.get("ANANTA_PAIR_CODE","")
    if not token or len(code)<16 or any(c.isspace() for c in code):
        print("Add rotated TELEGRAM_BOT_TOKEN and a private ANANTA_PAIR_CODE of at least 16 characters, then rerun.")
        return 2
    base="https://api.telegram.org/bot"+token
    try:
        bot=request_json(base+"/getMe")
        if not bot.get("ok") or bot.get("result",{}).get("username","").casefold()!="anantaskybot":
            raise ValueError("Token not for AnantaSkyBot")
        info=request_json(base+"/getWebhookInfo")
        if not info.get("ok") or info.get("result",{}).get("url"):
            raise ValueError("Webhook active; no changes made")
        updates=request_json(base+"/getUpdates",{"timeout":0,"limit":100,"allowed_updates":["message"]})
        if not updates.get("ok"):
            raise ValueError("Could not retrieve updates")
        chat=find_chat(updates["result"],code,int(time.time()))
        result=request_json(base+"/sendMessage",{"chat_id":chat,"text":
            f"Ananta Sky pairing successful. Your private Telegram chat ID is {chat}. Save it as TELEGRAM_CHAT_ID in Ananta Sky's GitHub Actions secrets. This is a connection test, not a flight-price alert."})
        if not result.get("ok"):
            raise ValueError("Message not accepted")
        print("Telegram accepted private pairing message. Check your bot chat.")
        return 0
    except Exception:
        print("Pairing unsuccessful. Verify rotated token, bot username, pairing message within 24 hours, and that no webhook is active. No credentials or chat IDs logged.")
        return 1

if __name__=="__main__":
    raise SystemExit(main())
