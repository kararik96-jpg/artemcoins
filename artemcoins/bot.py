"""Артемкойн — тап-игра в Telegram (бот + мини-приложение).
Запуск:  BOT_TOKEN=... WEBAPP_URL=https://ваш-https-адрес  python bot.py
"""
import asyncio, hashlib, hmac, json, os, sqlite3, time
from pathlib import Path
from urllib.parse import parse_qsl

from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart, CommandObject
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message, WebAppInfo

BOT_TOKEN = os.getenv("BOT_TOKEN", "9040297295:AAGLE7wjO0Gfoc9CZDkFISuWfUCsxaCl9hw")
WEBAPP_URL = os.getenv("WEBAPP_URL", "https://artemcoins.onrender.com")      # публичный https-адрес этого сервера
PORT = int(os.getenv("PORT", "8080"))
CREATOR = "@I_provoke"
REF_BONUS = 5000                              # бонус обоим за приглашение
REF_TXT = f"{REF_BONUS:,}".replace(",", " ")
OFFLINE_CAP_H = 3                             # сколько часов копится доход без захода
BOT_USERNAME = "Artemcoins"

# ---------- Улучшения: kind = tap | energy | regen | pass (пассивный доход в час) ----------
UPG = {
    "multitap": dict(name="Мультитап", icon="👆", kind="tap", base=300, k=1.8, gain=1, desc="+1 Артемкойн за тап"),
    "energy": dict(name="Запас энергии", icon="🔋", kind="energy", base=300, k=1.7, gain=250, desc="+250 к запасу энергии"),
    "regen": dict(name="Быстрая зарядка", icon="⚡", kind="regen", base=600, k=1.9, gain=1, desc="+1 энергия в секунду"),
    "miner": dict(name="Облачный майнер", icon="☁️", kind="pass", base=400, k=1.6, gain=30, desc="+30 в час"),
    "server": dict(name="Сервер", icon="🖥️", kind="pass", base=1500, k=1.6, gain=120, desc="+120 в час"),
    "node": dict(name="Нода", icon="🛰️", kind="pass", base=5000, k=1.65, gain=400, desc="+400 в час"),
    "bank": dict(name="Артем-банк", icon="🏦", kind="pass", base=15000, k=1.7, gain=1200, desc="+1 200 в час"),
    "lab": dict(name="Лаборатория", icon="🔬", kind="pass", base=50000, k=1.75, gain=4000, desc="+4 000 в час"),
}
MAX_LVL = 40

# ---------- База данных ----------
db = sqlite3.connect("artemcoin.db")
db.row_factory = sqlite3.Row
db.execute("""CREATE TABLE IF NOT EXISTS users(
    id INTEGER PRIMARY KEY, name TEXT, coins REAL, energy REAL, ts REAL,
    taps INTEGER DEFAULT 0, ref INTEGER, friends INTEGER DEFAULT 0, lv TEXT DEFAULT '{}')""")
db.commit()


def get_user(uid):
    r = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if not r:
        return None
    d = dict(r)
    d["lv"] = json.loads(d["lv"])
    return d


def create_user(uid, name, ref=None):
    db.execute("INSERT OR IGNORE INTO users(id,name,coins,energy,ts,ref,lv) VALUES(?,?,?,?,?,?,'{}')",
               (uid, name, 0, 1000, time.time(), ref))
    db.commit()
    return get_user(uid)


def save(u):
    db.execute("UPDATE users SET coins=?,energy=?,ts=?,taps=?,friends=?,lv=? WHERE id=?",
               (u["coins"], u["energy"], u["ts"], u["taps"], u["friends"], json.dumps(u["lv"]), u["id"]))
    db.commit()


def stats(u):
    lv = u["lv"]
    pph = sum(UPG[k]["gain"] * lv.get(k, 0) for k in UPG if UPG[k]["kind"] == "pass")
    return dict(
        per_tap=1 + lv.get("multitap", 0),
        max_energy=1000 + 250 * lv.get("energy", 0),
        regen=1 + lv.get("regen", 0),
        pph=pph,
    )


def tick(u):
    """Начисляет энергию и пассивный доход за прошедшее время."""
    now = time.time()
    dt = max(0, now - u["ts"])
    s = stats(u)
    u["energy"] = min(s["max_energy"], u["energy"] + s["regen"] * dt)
    u["coins"] += s["pph"] / 3600 * min(dt, OFFLINE_CAP_H * 3600)
    u["ts"] = now


def cost(key, level):
    return int(UPG[key]["base"] * UPG[key]["k"] ** level)


def view(u):
    s = stats(u)
    ups = [dict(id=k, name=v["name"], icon=v["icon"], kind=v["kind"], desc=v["desc"],
                level=u["lv"].get(k, 0), cost=cost(k, u["lv"].get(k, 0)))
           for k, v in UPG.items()]
    return dict(coins=u["coins"], energy=u["energy"], friends=u["friends"], name=u["name"],
                ref_link=f"https://t.me/{BOT_USERNAME}?start=ref_{u['id']}",
                ref_bonus=REF_BONUS, upgrades=ups, max_lvl=MAX_LVL, **s)


# ---------- Проверка подписи Telegram (защита от подделки) ----------
def check_init(init_data):
    data = dict(parse_qsl(init_data, keep_blank_values=True))
    got = data.pop("hash", "")
    check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    secret = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    good = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(good, got):
        return None
    if time.time() - int(data.get("auth_date", 0)) > 86400:
        return None
    return json.loads(data["user"])


def api(handler):
    async def wrapper(request):
        body = await request.json()
        tg_user = check_init(body.get("initData", ""))
        if not tg_user:
            return web.json_response({"error": "auth"}, status=401)
        u = get_user(tg_user["id"]) or create_user(tg_user["id"], tg_user.get("first_name", "Игрок"))
        tick(u)
        handler(u, body)
        save(u)
        return web.json_response(view(u))
    return wrapper


@api
def h_state(u, body):
    pass


@api
def h_tap(u, body):
    s = stats(u)
    n = max(0, min(int(body.get("taps", 0)), 500, int(u["energy"] // s["per_tap"])))
    u["energy"] -= n * s["per_tap"]
    u["coins"] += n * s["per_tap"]
    u["taps"] += n


@api
def h_buy(u, body):
    key = body.get("id")
    if key not in UPG:
        return
    lvl = u["lv"].get(key, 0)
    c = cost(key, lvl)
    if lvl < MAX_LVL and u["coins"] >= c:
        u["coins"] -= c
        u["lv"][key] = lvl + 1


async def index(request):
    return web.FileResponse(Path(__file__).parent / "webapp" / "index.html")


# ---------- Бот ----------
dp = Dispatcher()

WELCOME = (
    "💎 <b>Добро пожаловать в Артемкойн!</b>\n\n"
    "Это тап-игра: нажимай на синюю монету, копи <b>Артемкойны</b>, прокачивай майнеры, "
    "серверы и ноды, которые приносят доход даже когда тебя нет, и поднимайся по рангам "
    "от Новичка до Легенды.\n\n"
    f"👥 Зови друзей: вы оба получите по <b>{REF_TXT}</b> 🪙\n\n"
    "<i>Артемкойны — игровая валюта. Это не криптовалюта и она не имеет реальной стоимости.</i>\n\n"
    f"Создатель - {CREATOR}"
)


@dp.message(CommandStart())
async def start(message: Message, command: CommandObject):
    me = message.from_user
    arg = command.args or ""
    if arg.startswith("ref_") and arg[4:].isdigit() and not get_user(me.id):
        ref = int(arg[4:])
        if ref != me.id and get_user(ref):
            create_user(me.id, me.first_name, ref)
            db.execute("UPDATE users SET coins=coins+? WHERE id=?", (REF_BONUS, me.id))
            db.execute("UPDATE users SET coins=coins+?, friends=friends+1 WHERE id=?", (REF_BONUS, ref))
            db.commit()
            try:
                await message.bot.send_message(
                    ref, f"🎉 {me.first_name} присоединился по вашей ссылке! +{REF_TXT} 🪙")
            except Exception:
                pass
    if not get_user(me.id):
        create_user(me.id, me.first_name)

    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🎮 Начать играть", web_app=WebAppInfo(url=WEBAPP_URL))]])
    await message.answer(WELCOME, parse_mode="HTML", reply_markup=kb)


async def main():
    global BOT_USERNAME
    if not BOT_TOKEN or not WEBAPP_URL:
        raise SystemExit("Укажите BOT_TOKEN и WEBAPP_URL (https-адрес).")
    bot = Bot(BOT_TOKEN)
    BOT_USERNAME = (await bot.get_me()).username

    app = web.Application()
    app.router.add_get("/", index)
    app.router.add_post("/api/state", h_state)
    app.router.add_post("/api/tap", h_tap)
    app.router.add_post("/api/buy", h_buy)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    print(f"Сервер: http://localhost:{PORT} | бот: @{BOT_USERNAME}")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
