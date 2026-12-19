# MURAD SUPPORT

Telegram AI support bot for UZNEXT, English Game and MRHELPER.

## Deploy on Render
1. Create a Render Web Service from this repository.
2. Add environment variables: `BOT_TOKEN`, `GEMINI_API_KEY`, `ADMIN_USERNAME=ikhtiyorov_M`.
3. Deploy the service.
4. In Render Shell or a one-time authenticated request, call `POST /set-webhook` with header `X-Setup-Key: <SETUP_KEY>`.
5. Open the bot in Telegram and send `/start` as the admin account so Murad can send you reports.

## Admin commands
- `/reports` — list open tickets
- `/reply TICKET_ID message` — reply to a user
- `/close TICKET_ID` — close a ticket

## Important MVP notes
- This first version stores active conversations and tickets in process memory. Data resets when the service restarts and is not shared across multiple instances. Add PostgreSQL before production use.
- The bot currently handles text and photos; other media types need additional handlers.
- Never share bot tokens, Gemini keys, passwords or login codes in chat.
