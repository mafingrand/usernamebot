import asyncio
import os
import random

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
        "(палиндромы, повторы, с цифрами и _).",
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


async def health(request):
    return web.Response(text="ok")


async def main():
    if not TOKEN:
        raise SystemExit("Задай переменную окружения BOT_TOKEN")
    # мини-сервер: хостингам (Koyeb и т.п.) нужен открытый порт для проверки
    app = web.Application()
    app.router.add_get("/", health)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", "8000"))).start()
    await dp.start_polling(Bot(TOKEN))


if __name__ == "__main__":
    asyncio.run(main())
