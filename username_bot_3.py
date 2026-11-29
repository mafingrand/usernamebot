import asyncio
import json
import os
import random
import re
from datetime import datetime, timedelta, timezone

import aiohttp
from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (
    CallbackQuery,
    ChatPermissions,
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
        "/say — сказать сейчас, /forget — стереть память (для админов).\n"
        "Модерация (для админов): /kick, /ban, /mute, /unban, /unmute — ответом на сообщение или с @username.\n"
        "Удаление (для админов): /del ответом на сообщение, /del 10 — последние 10, /purge ответом — всё от этого сообщения.\n"
        "Из ЛС в чат: напиши /setchat в нужной группе, потом присылай мне в личку текст, фото, гифки или стикеры.",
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
    save_users()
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


# ---------- всё из ЛС (текст, фото, гифки, стикеры...) -> в выбранный чат ----------
SETTINGS_FILE = "settings.json"
settings: dict = {}
# Кому можно пересылать: id через запятую. Плюс всегда тот админ, кто сделал /setchat.
# Свой id: команда /myid в ЛС бота.
ALLOWED_USERS = {int(x) for x in os.getenv("ALLOWED_USERS", "").replace(" ", "").split(",") if x.isdigit()}


def load_settings():
    global settings
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            settings = json.load(f)
    except Exception:
        settings = {}


def save_settings():
    try:
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(settings, f)
    except Exception:
        pass


def target_chat():
    """Куда слать стикеры: из /setchat или из переменной TARGET_CHAT_ID."""
    if settings.get("target_chat"):
        return settings["target_chat"]
    try:
        return int(os.getenv("TARGET_CHAT_ID", ""))
    except ValueError:
        return None


@dp.message(Command("myid"))
async def myid(m: Message):
    await m.answer(f"Твой id: {m.from_user.id}\nId этого чата: {m.chat.id}")


@dp.message(Command("setchat"))
async def setchat(m: Message):
    if m.chat.type not in ("group", "supergroup"):
        await m.answer("Напиши эту команду в группе, куда нужно пересылать стикеры.")
        return
    member = await m.bot.get_chat_member(m.chat.id, m.from_user.id)
    if member.status not in ("administrator", "creator"):
        await m.answer("Это могут только админы.")
        return
    settings["target_chat"] = m.chat.id
    settings["owner"] = m.from_user.id   # только он (и ALLOWED_USERS) сможет слать из ЛС
    save_settings()
    await m.answer(
        "✅ Теперь всё, что ты пришлёшь мне в личку (текст, фото, гифки, стикеры), будет приходить сюда.\n"
        f"Id чата: {m.chat.id}\n"
        "Чтобы настройка не пропадала после перезапуска, добавь в Render переменную "
        f"TARGET_CHAT_ID со значением {m.chat.id}."
    )


@dp.message(F.chat.type == "private")
async def private_to_chat(m: Message):
    if m.text and m.text.startswith("/"):
        return  # команды обрабатываются отдельно
    allowed = set(ALLOWED_USERS)
    if settings.get("owner"):
        allowed.add(settings["owner"])
    if m.from_user.id not in allowed:
        await m.answer(
            "Пересылка в чат отключена для тебя. Владелец должен добавить твой id "
            "в переменную ALLOWED_USERS (узнать id: /myid)."
        )
        return
    chat_id = target_chat()
    if not chat_id:
        await m.answer("Чат не выбран. Добавь меня в группу и напиши там /setchat.")
        return
    try:
        await m.copy_to(chat_id)   # копирует любое сообщение без пометки «переслано»
        await m.answer("✅ Отправил в чат.")
    except (TelegramBadRequest, TelegramForbiddenError):
        await m.answer(
            "Не получилось. Проверь, что я в этом чате и могу там писать, "
            "и что такой тип сообщения можно копировать."
        )


# ---------- модерация: /kick /ban /mute /unban /unmute ----------
USERS_FILE = "users.json"
known_users: dict[str, dict[str, int]] = {}   # id чата -> {username: id пользователя}


def load_users():
    global known_users
    try:
        with open(USERS_FILE, encoding="utf-8") as f:
            known_users = json.load(f)
    except Exception:
        known_users = {}


def save_users():
    try:
        tmp = USERS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(known_users, f, ensure_ascii=False)
        os.replace(tmp, USERS_FILE)
    except Exception:
        pass


def remember_user(chat_id: str, user):
    """Запоминаем @username -> id, чтобы потом находить человека по нику."""
    if user and not user.is_bot and user.username:
        known_users.setdefault(chat_id, {})[user.username.lower()] = user.id


def resolve_target(m: Message, args: list[str]):
    """Кого трогаем: ответ на сообщение или @username. Возвращает (id, имя, остальные аргументы)."""
    cid = str(m.chat.id)
    if m.reply_to_message and m.reply_to_message.from_user:
        user = m.reply_to_message.from_user
        remember_user(cid, user)
        return user.id, user.full_name, args
    if args and args[0].startswith("@"):
        name = args[0][1:].lower()
        uid = known_users.get(cid, {}).get(name)
        if uid:
            return uid, "@" + name, args[1:]
    return None


async def moderate(m: Message, command: CommandObject, action: str):
    if m.chat.type not in ("group", "supergroup"):
        await m.answer("Эта команда работает только в группах.")
        return
    if not m.from_user:
        return
    bot = m.bot
    caller = await bot.get_chat_member(m.chat.id, m.from_user.id)
    allowed = caller.status == "creator" or (
        caller.status == "administrator" and getattr(caller, "can_restrict_members", False)
    )
    if not allowed:
        await m.answer("Это могут только админы с правом блокировки участников.")
        return

    target = resolve_target(m, (command.args or "").split())
    if not target:
        await m.answer(
            f"Не понял, кого. Ответь командой на сообщение человека или напиши /{action} @username "
            "(бот должен был видеть, как этот человек писал в чате)."
        )
        return
    uid, name, rest = target
    if uid == bot.id:
        await m.answer("Себя я не трогаю 🙂")
        return

    try:
        member = await bot.get_chat_member(m.chat.id, uid)
        if member.status in ("creator", "administrator") and action in ("kick", "ban", "mute"):
            await m.answer("Админов я трогать не могу.")
            return

        if action == "kick":
            await bot.ban_chat_member(m.chat.id, uid)
            await bot.unban_chat_member(m.chat.id, uid, only_if_banned=True)
            await m.answer(f"👢 {name} выгнан (вернуться сможет по ссылке).")
        elif action == "ban":
            await bot.ban_chat_member(m.chat.id, uid)
            await m.answer(f"🔨 {name} забанен.")
        elif action == "unban":
            await bot.unban_chat_member(m.chat.id, uid, only_if_banned=True)
            await m.answer(f"✅ {name} разбанен.")
        elif action == "mute":
            minutes = int(rest[0]) if rest and rest[0].isdigit() else None
            until = datetime.now(timezone.utc) + timedelta(minutes=minutes) if minutes else None
            no = dict(
                can_send_messages=False, can_send_audios=False, can_send_documents=False,
                can_send_photos=False, can_send_videos=False, can_send_video_notes=False,
                can_send_voice_notes=False, can_send_polls=False,
                can_send_other_messages=False, can_add_web_page_previews=False,
            )
            await bot.restrict_chat_member(
                m.chat.id, uid, permissions=ChatPermissions(**no), until_date=until
            )
            how = f"на {minutes} мин." if minutes else "навсегда (снять: /unmute)"
            await m.answer(f"🔇 {name} в муте {how}")
        elif action == "unmute":
            chat = await bot.get_chat(m.chat.id)
            perms = chat.permissions or ChatPermissions(
                can_send_messages=True, can_send_other_messages=True,
                can_add_web_page_previews=True, can_send_polls=True,
            )
            await bot.restrict_chat_member(m.chat.id, uid, permissions=perms)
            await m.answer(f"🔊 {name} снова может писать.")
    except (TelegramBadRequest, TelegramForbiddenError) as e:
        await m.answer(
            "Не получилось. Проверь, что бот админ в чате с правом «Блокировка участников».\n"
            f"Ответ Telegram: {getattr(e, 'message', e)}"
        )


@dp.message(Command("kick"))
async def kick_cmd(m: Message, command: CommandObject):
    await moderate(m, command, "kick")


@dp.message(Command("ban"))
async def ban_cmd(m: Message, command: CommandObject):
    await moderate(m, command, "ban")


@dp.message(Command("unban"))
async def unban_cmd(m: Message, command: CommandObject):
    await moderate(m, command, "unban")


@dp.message(Command("mute"))
async def mute_cmd(m: Message, command: CommandObject):
    await moderate(m, command, "mute")


@dp.message(Command("unmute"))
async def unmute_cmd(m: Message, command: CommandObject):
    await moderate(m, command, "unmute")


# ---------- удаление сообщений: /del и /purge ----------
bg_tasks: set = set()


async def notice(m: Message, text: str):
    """Короткое уведомление, которое само исчезает через 5 секунд."""
    msg = await m.answer(text)

    async def remove_later():
        await asyncio.sleep(5)
        try:
            await msg.delete()
        except Exception:
            pass

    task = asyncio.create_task(remove_later())
    bg_tasks.add(task)
    task.add_done_callback(bg_tasks.discard)


async def can_delete(m: Message) -> bool:
    if m.chat.type not in ("group", "supergroup") or not m.from_user:
        return False
    member = await m.bot.get_chat_member(m.chat.id, m.from_user.id)
    return member.status == "creator" or (
        member.status == "administrator" and getattr(member, "can_delete_messages", False)
    )


async def delete_ids(m: Message, ids: list[int]) -> bool:
    ids = sorted({i for i in ids if i > 0})
    try:
        for k in range(0, len(ids), 100):
            await m.bot.delete_messages(m.chat.id, ids[k:k + 100])
        return True
    except (TelegramBadRequest, TelegramForbiddenError) as e:
        await notice(
            m,
            "Не получилось удалить. Сделай бота админом с правом «Удаление сообщений».\n"
            f"Ответ Telegram: {getattr(e, 'message', e)}",
        )
        return False


@dp.message(Command("del"))
async def del_cmd(m: Message, command: CommandObject):
    if m.chat.type not in ("group", "supergroup"):
        await m.answer("Эта команда работает только в группах.")
        return
    if not await can_delete(m):
        await notice(m, "Это могут только админы с правом удаления сообщений.")
        return
    arg = (command.args or "").strip()
    ids = [m.message_id]
    if m.reply_to_message:
        ids.append(m.reply_to_message.message_id)
    elif arg.isdigit() and int(arg) > 0:
        count = min(int(arg), 100)
        ids += [m.message_id - k for k in range(1, count + 1)]
    else:
        await notice(
            m,
            "Ответь командой /del на сообщение "
            "или напиши /del 10.",
        )
        return
    await delete_ids(m, ids)


@dp.message(Command("purge"))
async def purge_cmd(m: Message):
    if m.chat.type not in ("group", "supergroup"):
        await m.answer("Эта команда работает только в группах.")
        return
    if not await can_delete(m):
        await notice(m, "Это могут только админы с правом удаления сообщений.")
        return
    if not m.reply_to_message:
        await notice(
            m,
            "Ответь командой /purge на сообщение, "
            "с которого начать удаление.",
        )
        return
    first = max(m.reply_to_message.message_id, m.message_id - 199)   # не больше 200 за раз
    if await delete_ids(m, list(range(first, m.message_id + 1))):
        await notice(m, "🧹 Удалено.")


@dp.message(F.text & ~F.text.startswith("/") & F.chat.type.in_({"group", "supergroup"}))
async def chat_learn(m: Message):
    global unsaved
    if not m.from_user or m.from_user.is_bot:
        return
    cid = str(m.chat.id)
    remember_user(cid, m.from_user)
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
    load_users()
    load_settings()
    # мини-сервер: хостингам (Koyeb и т.п.) нужен открытый порт для проверки
    app = web.Application()
    app.router.add_get("/", health)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", "8000"))).start()
    await dp.start_polling(Bot(TOKEN))


if __name__ == "__main__":
    asyncio.run(main())
