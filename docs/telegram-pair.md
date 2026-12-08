# One-time private Telegram pairing

Revoke the previously shared token using BotFather /revoke and save the replacement as TELEGRAM_BOT_TOKEN in repository Actions secrets. Do not expose it in chat, source code, URLs, or workflow inputs.

Choose a unique random code of at least 16 characters, no whitespace, and save it as a temporary Actions secret ANANTA_PAIR_CODE. Send /pair followed by one space and that exact code in your private @AnantaSkyBot chat. No immediate reply is expected. Open the Ananta Telegram private pairing workflow run from the rebuild branch and re-run all jobs; the first push-triggered run may fail because secrets were missing. The runner reads Telegram updates without printing them, matches an exact fresh private-chat pairing message, and sends the numeric chat ID privately to that same chat. It refuses ambiguous matches or active webhooks. It does not consume flight API quota. Save the received number as TELEGRAM_CHAT_ID in GitHub Actions secrets; then delete the temporary ANANTA_PAIR_CODE and optionally delete your pairing message from your Telegram chat. Keep the bot token secret. The pairing message is a connection test, not a fare alert.

Do not merge or activate scheduled monitoring until security and provider terms/quota are confirmed and the live pilot configuration is ready. Existing bot webhooks are never removed by pairing.
