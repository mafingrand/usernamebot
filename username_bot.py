import asyncio
import json
import os
import random
import re

import aiohttp
from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

TOKEN = os.getenv("BOT_TOKEN")  # токен от @BotFather

VOWELS = "aeiou"
CONSONANTS = "bcdfghjklmnprstvzkxw"
LETTERS = "abcdefghijklmnopqrstuvwxyz"
RESULTS_WANTED = 10   # сколько свободных показывать
MAX_TRIES = 400       # максимум проверок за один запрос
CONCURRENCY = 8       # параллельных проверок (не ставь много — будут лимиты)

sem = asyncio.Semaphore(CONCURRENCY)

# ---------- генерация ----------
def gen_pronounceable(length: int) -> str:
    """Читаемые имена вида CVCVC: 'melor', 'tavika'."""
    start_with_vowel = random.random() < 0.2
    out = []
    use_vowel = start_with_vowel
    for _ in range(length):
        out.append(random.choice(VOWELS if use_vowel else CONSONANTS))
        use_vowel = not use_vowel
    return "".join(out)


ONSETS = ["b", "d", "f", "g", "k", "l", "m", "n", "p", "r", "s", "t", "v", "z",
          "br", "dr", "fr", "gr", "kr", "pr", "tr", "st", "sl", "pl", "ch", "sh"]
NUCLEI = ["a", "e", "i", "o", "u"]
CODAS = ["", "", "", "n", "r", "m", "l", "s", "k", "d", "nd", "rt", "st", "ng"]


def gen_readable() -> str:
    """Только буквы, читаемые, 6-10 символов: 'mafingrand', 'kolaris'."""
    while True:
        syllables = random.choice([2, 3, 3, 4])
        parts = []
        for i in range(syllables):
            onset = random.choice(ONSETS) if (i > 0 or random.random() < 0.9) else ""
            coda = random.choice(CODAS) if i == syllables - 1 or random.random() < 0.25 else ""
            parts.append(onset + random.choice(NUCLEI) + coda)
        name = "".join(parts)
        if 6 <= len(name) <= 10 and name.isalpha():
            return name


def gen_pretty() -> str:
    """Красивые: палиндромы, повторы, двойные буквы, буква+цифры. Длина 4-8."""
    kind = random.choice(["palindrome", "repeat", "double", "digits", "underscore"])
    n = random.randint(4, 8)
    a, b, c = (random.choice(LETTERS) for _ in range(3))
    if kind == "palindrome":
        half = "".join(random.choice(LETTERS) for _ in range(n // 2))
        mid = random.choice(LETTERS) if n % 2 else ""
        return half + mid + half[::-1]
    if kind == "repeat":
        return (a + b) * (n // 2) + (a if n % 2 else "")
    if kind == "double":
        return a + a + b + b + c + c
    if kind == "digits":
        d = random.choice("0123456789")
        return gen_pronounceable(max(3, n - 3)) + d * 3
    return gen_pronounceable(random.randint(2, 4)) + "_" + gen_pronounceable(random.randint(2, 3))


def valid(name: str) -> bool:
    # правила Telegram: 5-32 символа, a-z 0-9 _, не с цифры/_ и не оканчивается на _
    return (
        5 <= len(name) <= 32
        and name[0].isalpha()
        and name[-1] != "_"
        and "__" not in name
        and all(ch.isalnum() or ch == "_" for ch in name)
    )


# ---------- проверка ----------
async def is_free(session: aiohttp.ClientSession, name: str):
    """True — похоже свободен, False — занят, None — не удалось проверить."""
    async with sem:
        try:
            async with session.get(
                f"https://t.me/{name}", timeout=aiohttp.ClientTimeout(total=10)
            ) as r:
                if r.status != 200:
                    return None
                html = await r.text()
        except Exception:
            return None
    return "tgme_page_title" not in html


async def search(mode: str):
    found, tried = [], set()
    async with aiohttp.ClientSession(headers={"User-Agent": "Mozilla/5.0"}) as session:
        while len(found) < RESULTS_WANTED and len(tried) < MAX_TRIES:
            batch = set()
            while len(batch) < 24:
                if mode == "pretty":
                    name = gen_pretty()
                elif mode == "letters":
                    name = gen_readable()
                else:
                    name = gen_pronounceable(int(mode))
                if valid(name) and name not in tried:
                    batch.add(name)
            tried |= batch
            results = await asyncio.gather(*(is_free(session, n) for n in batch))
            found += [n for n, ok in zip(batch, results) if ok]
    return found[:RESULTS_WANTED], len(tried)


# ---------- бот ----------
dp = Dispatcher()


def keyboard(again: str | None = None) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(text="5 букв", callback_data="find:5"),
            InlineKeyboardButton(text="6 букв", callback_data="find:6"),
            InlineKeyboardButton(text="7 букв", callback_data="find:7"),
        ],
        [InlineKeyboardButton(text="🔤 Искать без символов", callback_data="find:letters")],
        [InlineKeyboardButton(text="✨ Красивые", callback_data="find:pretty")],
    ]
    if again:
        rows.insert(0, [InlineKeyboardButton(text="🔄 Ещё", callback_data=f"find:{again}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@dp.message(CommandStart())
@dp.message(Command("help"))
async def start(m: Message):
    await m.answer(
        "Привет! Я ищу свободные юзернеймы.\n\nВыбери длину или «Красивые» "
        "(палиндромы, повторы, с цифрами и _).\n\n"
        "В группе я запоминаю слова и раз в 30 сообщений пишу что-нибудь сам. "
        "/say — сказать сейчас, /forget — стереть память (для админов).",
        reply_markup=keyboard(),
    )


@dp.callback_query(F.data.startswith("find:"))
async def find(c: CallbackQuery):
    mode = c.data.split(":")[1]
    await c.answer()
    await c.message.edit_text("🔎 Ищу, подожди пару секунд...")
    found, tried = await search(mode)
    if found:
        text = "\n".join(f"<code>@{n}</code>" for n in found)
        text = f"✅ Похоже, свободны (проверено {tried}):\n\n{text}"
    else:
        text = f"😕 Ничего не нашёл за {tried} проверок. Попробуй ещё раз."
    await c.message.edit_text(text, parse_mode="HTML", reply_markup=keyboard(mode))


# ---------- «сглыпа»: учится у чата и иногда пишет ----------
REPLY_EVERY = 30            # писать раз в столько сообщений от других людей
MEMORY_FILE = "memory.json"
SAVE_EVERY = 20             # как часто сохранять память на диск
START, END, SEP = "\x02", "\x03", "\t"
URL_RE = re.compile(r"https?://\S+|t\.me/\S+|@\w+")

memory: dict[str, dict[str, list[str]]] = {}   # id чата -> цепочка слов
counters: dict[str, int] = {}                  # id чата -> сообщений с прошлой фразы
unsaved = 0


def load_memory():
    global memory
    try:
        with open(MEMORY_FILE, encoding="utf-8") as f:
            memory = json.load(f)
    except Exception:
        memory = {}


def save_memory():
    try:
        tmp = MEMORY_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(memory, f, ensure_ascii=False)
        os.replace(tmp, MEMORY_FILE)
    except Exception:
        pass


def learn(chat_id: str, text: str):
    words = URL_RE.sub("", text).lower().split()
    if not words or len(words) > 80:
        return
    tokens = [START, START] + words + [END]
    chain = memory.setdefault(chat_id, {})
    for i in range(len(tokens) - 2):
        options = chain.setdefault(tokens[i] + SEP + tokens[i + 1], [])
        if len(options) < 40:
            options.append(tokens[i + 2])


def generate(chat_id: str):
    chain = memory.get(chat_id)
    if not chain:
        return None
    for _ in range(8):
        a = b = START
        out = []
        while len(out) < 25:
            options = chain.get(a + SEP + b)
            if not options:
                break
            word = random.choice(options)
            if word == END:
                break
            out.append(word)
            a, b = b, word
        if out:
            return " ".join(out)
    return None


@dp.message(Command("say"))
async def say(m: Message):
    phrase = generate(str(m.chat.id))
    await m.answer(phrase or "Пока мало слов, я ещё учусь 🙂")


@dp.message(Command("forget"))
async def forget(m: Message):
    if m.chat.type != "private":
        member = await m.bot.get_chat_member(m.chat.id, m.from_user.id)
        if member.status not in ("administrator", "creator"):
            await m.answer("Стереть память могут только админы.")
            return
    memory.pop(str(m.chat.id), None)
    counters.pop(str(m.chat.id), None)
    await asyncio.to_thread(save_memory)
    await m.answer("🧹 Всё забыл.")


@dp.message(F.text & ~F.text.startswith("/") & F.chat.type.in_({"group", "supergroup"}))
async def chat_learn(m: Message):
    global unsaved
    if not m.from_user or m.from_user.is_bot:
        return
    cid = str(m.chat.id)
    learn(cid, m.text)
    unsaved += 1
    if unsaved >= SAVE_EVERY:
        unsaved = 0
        await asyncio.to_thread(save_memory)
    counters[cid] = counters.get(cid, 0) + 1
    if counters[cid] >= REPLY_EVERY:
        counters[cid] = 0
        phrase = generate(cid)
        if phrase:
            await m.answer(phrase)


async def health(request):
    return web.Response(text="ok")


async def main():
    if not TOKEN:
        raise SystemExit("Задай переменную окружения BOT_TOKEN")
    load_memory()
    # мини-сервер: хостингам (Koyeb и т.п.) нужен открытый порт для проверки
    app = web.Application()
    app.router.add_get("/", health)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", "8000"))).start()
    await dp.start_polling(Bot(TOKEN))


if __name__ == "__main__":
    asyncio.run(main())
    
