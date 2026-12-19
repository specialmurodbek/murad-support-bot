import os
import json
import logging
import secrets
from datetime import datetime, timezone

import requests
from flask import Flask, request, jsonify

app = Flask(__name__)
logging.basicConfig(level=logging.INFO)
log = logging.getLogger("murad-support")

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "ikhtiyorov_M").lstrip("@").lower()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "")
TELEGRAM_API = f"https://api.telegram.org/bot{BOT_TOKEN}"
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.0-flash")

# MVP conversation storage. Use DATABASE_URL/PostgreSQL before scaling to multiple instances.
sessions = {}
tickets = {}
ticket_counter = 1000

WELCOME = (
    "Привет! 👋 Меня зовут Мурад, я AI-бот поддержки.\n\n"
    "Я помогу разобраться с вопросами по вашим проектам:\n"
    "• UZNEXT — платформа и её функции\n"
    "• English Game — тесты и обучение\n"
    "• MRHELPER — бот и его возможности\n\n"
    "Просто напишите свой вопрос. Я постараюсь найти точную причину и помочь. "
    "Если потребуется, подключу администратора."
)

SYSTEM_PROMPT = """Ты — Мурад, вежливый и профессиональный AI-помощник поддержки проектов UZNEXT, English Game и MRHELPER.
Отвечай на языке пользователя. Сначала определи, о каком проекте речь; если неясно — спроси.
Не выдумывай функции, факты, причины ошибок, статусы серверов и выполненные действия.
Твоя задача — собрать точную диагностику: проект, что пользователь пытался сделать, ожидаемый результат,
фактический результат, точный текст ошибки, когда началось, устройство/ОС/версия приложения,
повторяется ли проблема, что уже пробовали, скриншот или видео при наличии.
Задавай по одному-два коротких уточняющих вопроса за раз. Не требуй лишнего, если ответ уже дан.
Когда информации достаточно, кратко перескажи проблему и попроси пользователя подтвердить, что всё верно.
Только после явного подтверждения пометь обращение как готовое к администратору, выведи в конце
строку [MURAD_REPORT_READY]. Не говори, что уже уведомил администратора, пока система этого не сделала.
Не проси пароли, коды входа, токены, API-ключи или другие секреты. Не выполняй опасные действия.
Если не знаешь решения — честно скажи и передай администратору после сбора данных."""

def tg(method, payload):
    if not BOT_TOKEN:
        log.error("BOT_TOKEN is not configured")
        return {}
    try:
        response = requests.post(f"{TELEGRAM_API}/{method}", json=payload, timeout=25)
        response.raise_for_status()
        data = response.json()
        if not data.get("ok"):
            log.error("Telegram API error: %s", data)
        return data
    except requests.RequestException:
        log.exception("Telegram request failed")
        return {}

def send_message(chat_id, text, reply_markup=None):
    payload = {"chat_id": chat_id, "text": text[:4000], "disable_web_page_preview": True}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    return tg("sendMessage", payload)

def send_admin(text):
    # Telegram bots cannot message a username directly until the admin has started the bot.
    # Admin chat ID is captured when the configured admin sends /start.
    admin_chat_id = sessions.get("admin_chat_id")
    if admin_chat_id:
        send_message(admin_chat_id, text)

def gemini_reply(history, user_text):
    if not GEMINI_API_KEY:
        return ("Qaysi loyiha haqida yozayotganingizni ayting: UZNEXT, English Game yoki MRHELPER? "
                "Muammoni aniqlash uchun xatolik matnini ham yuboring.")
    contents = []
    for item in history[-12:]:
        role = "user" if item["role"] == "user" else "model"
        contents.append({"role": role, "parts": [{"text": item["text"]}]})
    contents.append({"role": "user", "parts": [{"text": user_text}]})
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
    try:
        response = requests.post(
            url,
            params={"key": GEMINI_API_KEY},
            json={
                "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
                "contents": contents,
                "generationConfig": {"temperature": 0.35, "maxOutputTokens": 700}
            },
            timeout=35
        )
        response.raise_for_status()
        data = response.json()
        return data["candidates"][0]["content"]["parts"][0]["text"].strip()
    except Exception:
        log.exception("Gemini request failed")
        return ("Kechirasiz, hozir AI xizmatiga ulanishda muammo bor. "
                "Iltimos, birozdan keyin qayta yozing yoki xatolik matnini yuboring.")

def user_label(user):
    username = user.get("username")
    name = " ".join(x for x in [user.get("first_name"), user.get("last_name")] if x)
    return f"{name or 'Noma’lum'} (@{username})" if username else (name or f"ID {user.get('id')}")

def create_report(chat_id, user, transcript, summary):
    global ticket_counter
    ticket_counter += 1
    ticket_id = ticket_counter
    ticket = {
        "id": ticket_id,
        "chat_id": chat_id,
        "user_id": user.get("id"),
        "user": user_label(user),
        "username": user.get("username", ""),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "status": "open",
        "summary": summary,
        "transcript": transcript,
    }
    tickets[ticket_id] = ticket
    admin_text = (
        f"🆕 MURAD SUPPORT — #{ticket_id}\n"
        f"👤 Foydalanuvchi: {ticket['user']}\n"
        f"🆔 Telegram ID: {ticket['user_id']}\n"
        f"🕒 Vaqt: {ticket['created_at']}\n\n"
        f"📋 AI xulosasi:\n{summary}\n\n"
        f"💬 Suhbat tarixi:\n{transcript[-2500:]}\n\n"
        f"Javob berish: /reply {ticket_id} javob matni"
    )
    send_admin(admin_text)
    return ticket_id

def handle_text(message):
    chat_id = message["chat"]["id"]
    user = message.get("from", {})
    text = message.get("text", "").strip()
    username = (user.get("username") or "").lower()

    if text.startswith("/start"):
        if username == ADMIN_USERNAME:
            sessions["admin_chat_id"] = chat_id
            send_message(chat_id, "Salom, administrator! ✅ Murad Support boshqaruvi ulandi.\n\n/reports — ochiq murojaatlar")
        else:
            sessions.setdefault(chat_id, {"history": [], "report_sent": False})
            send_message(chat_id, WELCOME)
        return

    if username == ADMIN_USERNAME and text.startswith("/reports"):
        open_tickets = [t for t in tickets.values() if t["status"] == "open"]
        if not open_tickets:
            send_message(chat_id, "Hozircha ochiq murojaatlar yo‘q.")
        else:
            send_message(chat_id, "\n".join(f"#{t['id']} — {t['user']} — {t['summary'][:180]}" for t in open_tickets)[-3900:])
        return

    if username == ADMIN_USERNAME and text.startswith("/reply "):
        parts = text.split(" ", 2)
        if len(parts) < 3 or not parts[1].isdigit():
            send_message(chat_id, "Format: /reply 1001 Javob matni")
            return
        ticket = tickets.get(int(parts[1]))
        if not ticket:
            send_message(chat_id, "Murojaat topilmadi.")
            return
        send_message(ticket["chat_id"], f"👨‍💻 Administrator javobi (#{ticket['id']}):\n\n{parts[2]}")
        send_message(chat_id, "Javob foydalanuvchiga yuborildi.")
        return

    if username == ADMIN_USERNAME and text.startswith("/close "):
        parts = text.split()
        if len(parts) == 2 and parts[1].isdigit() and int(parts[1]) in tickets:
            tickets[int(parts[1])]["status"] = "closed"
            send_message(chat_id, f"#{parts[1]} yopildi.")
        else:
            send_message(chat_id, "Format: /close 1001")
        return

    session = sessions.setdefault(chat_id, {"history": [], "report_sent": False})
    if session.get("report_sent"):
        session["history"] = []
        session["report_sent"] = False

    history = session["history"]
    history.append({"role": "user", "text": text})
    answer = gemini_reply(history[:-1], text)
    history.append({"role": "model", "text": answer})
    send_message(chat_id, answer)

    if "[MURAD_REPORT_READY]" in answer:
        summary = answer.replace("[MURAD_REPORT_READY]", "").strip()
        transcript = "\n".join(
            f"{'Foydalanuvchi' if x['role']=='user' else 'Murad'}: {x['text']}"
            for x in history
        )
        ticket_id = create_report(chat_id, user, transcript, summary)
        session["report_sent"] = True
        send_message(chat_id, f"✅ Rahmat! Murojaatingiz #{ticket_id} raqami bilan administratorga yuborildi. Javob shu chatga keladi.")

@app.get("/")
def home():
    return jsonify({"service": "MURAD SUPPORT", "status": "ok"})

@app.get("/health")
def health():
    return jsonify({"ok": True})

@app.post("/webhook")
def webhook():
    if WEBHOOK_SECRET and request.headers.get("X-Telegram-Bot-Api-Secret-Token") != WEBHOOK_SECRET:
        return jsonify({"ok": False}), 403
    update = request.get_json(silent=True) or {}
    message = update.get("message") or update.get("edited_message")
    if message and message.get("text"):
        handle_text(message)
    elif message and message.get("photo"):
        chat_id = message["chat"]["id"]
        send_message(chat_id, "Rasmni oldim 📷 Iltimos, rasmda ko‘rsatilgan xatolik nima ekanini qisqacha yozib yuboring.")
        user = message.get("from", {})
        caption = message.get("caption", "[Foydalanuvchi rasm yubordi]")
        session = sessions.setdefault(chat_id, {"history": [], "report_sent": False})
        session["history"].append({"role": "user", "text": caption + " [RASM YUBORILDI]"})
        if sessions.get("admin_chat_id"):
            tg("forwardMessage", {"chat_id": sessions["admin_chat_id"], "from_chat_id": chat_id, "message_id": message["message_id"]})
    return jsonify({"ok": True})

@app.post("/set-webhook")
def set_webhook():
    if request.headers.get("X-Setup-Key") != os.getenv("SETUP_KEY"):
        return jsonify({"ok": False, "error": "Unauthorized"}), 403
    base_url = os.getenv("RENDER_EXTERNAL_URL", "").rstrip("/")
    if not base_url:
        return jsonify({"ok": False, "error": "RENDER_EXTERNAL_URL is missing"}), 500
    payload = {"url": base_url + "/webhook"}
    if WEBHOOK_SECRET:
        payload["secret_token"] = WEBHOOK_SECRET
    return jsonify(tg("setWebhook", payload))

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "10000")))
