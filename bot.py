from dataclasses import dataclass
import json
import os
import time
import telebot
from telebot import types

BOT_TOKEN = os.getenv("BOT_TOKEN", "9191001776:AAGDDUZBrGpOiDqRnhFF5ZVNloaci8LGleE")
SAVINGS_FILE = "savings.json"

bot = telebot.TeleBot(BOT_TOKEN)


@dataclass
class PurchaseRequest:
    item_name: str
    price: float
    monthly_budget: float
    goal_name: str
    goal_price: float
    mood: str
    urgency: str
    has_similar: bool


@dataclass
class DraftPurchase:
    step: str = "item_name"
    item_name: str = ""
    price: float = 0.0
    monthly_budget: float = 0.0
    goal_name: str = "важная цель"
    goal_price: float = 0.0
    mood: str = "обычное"
    urgency: str = "обычно"
    has_similar: bool = False


user_drafts: dict[int, DraftPurchase] = {}
last_checked: dict[int, PurchaseRequest] = {}


def parse_positive_float(raw: str) -> float | None:
    cleaned = raw.replace(",", ".").replace(" ", "").replace("₽", "")
    try:
        value = float(cleaned)
    except ValueError:
        return None
    return value if value > 0 else None


def parse_non_negative_float(raw: str) -> float | None:
    cleaned = raw.strip().lower().replace(",", ".").replace(" ", "").replace("₽", "")
    if cleaned in {"0", "нет", "не знаю", "пропустить", "-"}:
        return 0.0
    try:
        value = float(cleaned)
    except ValueError:
        return None
    return value if value >= 0 else None


def load_savings() -> dict[str, float]:
    if not os.path.exists(SAVINGS_FILE):
        return {}
    try:
        with open(SAVINGS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError):
        return {}


def add_saving(user_id: int, amount: float) -> float:
    data = load_savings()
    key = str(user_id)
    current = float(data.get(key, 0.0))
    updated = current + max(amount, 0.0)
    data[key] = updated
    with open(SAVINGS_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return updated


def calculate_impulse_score(req: PurchaseRequest, saved_amount: float) -> tuple[int, list[str], str]:
    score = 0
    reasons: list[str] = []
    goal_verdict = ""

    if req.monthly_budget > 0:
        share = (req.price / req.monthly_budget) * 100
        if share >= 30:
            score += 35
            reasons.append(f"Покупка занимает {share:.0f}% месячного бюджета — это крупная трата.")
        elif share >= 15:
            score += 20
            reasons.append(f"Покупка составляет {share:.0f}% месячного бюджета.")

    emotional_moods = {"устал", "стресс", "скучно", "грустно", "злой", "на эмоциях"}
    if req.mood.strip().lower() in emotional_moods:
        score += 25
        reasons.append(f"Состояние «{req.mood}» часто провоцирует эмоциональные покупки.")

    if any(word in req.urgency.lower() for word in ["скидк", "сроч", "последн", "акци"]):
        score += 20
        reasons.append("Таймер скидки или «срочность» часто подталкивают к спешке.")

    if req.has_similar:
        score += 20
        reasons.append("У тебя уже есть похожий предмет — стоит проверить, нужен ли ещё один.")

    # Оценка влияния на цель и накопления
    if req.goal_price > 0:
        remaining_to_goal = max(req.goal_price - saved_amount, 0.0)
        if remaining_to_goal == 0:
            goal_verdict = f"На цель «{req.goal_name}» ({req.goal_price:.0f} ₽) уже хватает накоплений в копилке."
        elif req.price >= remaining_to_goal:
            score += 25
            reasons.append(
                f"Покупка ({req.price:.0f} ₽) равна или больше остатка до цели «{req.goal_name}» "
                f"(не хватает {remaining_to_goal:.0f} ₽ из {req.goal_price:.0f} ₽)."
            )
            goal_verdict = f"Покупка сейчас не нужна: эти деньги могут закрыть остаток на «{req.goal_name}»."
        elif req.price > req.monthly_budget * 0.25:
            score += 15
            reasons.append(
                f"Трата оттянет ресурсы от цели «{req.goal_name}» "
                f"(в копилке {saved_amount:.0f} ₽ из {req.goal_price:.0f} ₽, не хватает {remaining_to_goal:.0f} ₽)."
            )
            goal_verdict = f"Лучше отложить покупку и приблизиться к цели «{req.goal_name}»."
        else:
            goal_verdict = (
                f"Покупка не критична для цели «{req.goal_name}» "
                f"(в копилке {saved_amount:.0f} ₽ из {req.goal_price:.0f} ₽)."
            )

    return min(score, 100), reasons, goal_verdict


def ai_coach_verdict(req: PurchaseRequest, score: int, reasons: list[str], goal_verdict: str) -> str:
    if score >= 65:
        verdict = "🛑 ПОКУПКА СЕЙЧАС НЕ НУЖНА — ПАУЗА 24–48 ЧАСОВ"
        advice = (
            f"Не бери «{req.item_name}» прямо сейчас. "
            + (f"{goal_verdict} " if goal_verdict else "")
            + f"Вернись к идее через сутки, если желание не пропадёт."
        )
    elif score >= 35:
        verdict = "⚠️ СКОРЕЕ НЕ НУЖНА — ПРОВЕРЬ АЛЬТЕРНАТИВУ"
        advice = (
            f"Риск импульса средний. "
            + (f"{goal_verdict} " if goal_verdict else "")
            + f"Поищи вариант дешевле или проверь, оправдана ли трата «{req.item_name}»."
        )
    else:
        verdict = "✅ ПОКУПКА ВЫГЛЯДИТ ОБОСНОВАННОЙ"
        advice = (
            f"«{req.item_name}» выглядит продуманной тратой. "
            + (f"{goal_verdict} " if goal_verdict else "")
            + "Главное — не выходить за рамки бюджета."
        )

    bullets = "\n".join(f"• {r}" for r in reasons) if reasons else "• Явных триггеров импульсивности не найдено."
    return f"{verdict} (Индекс импульсивности: {score}/100)\n\nПочему так:\n{bullets}\n\nВывод:\n{advice}"


def main_menu_keyboard() -> types.ReplyKeyboardMarkup:
    kb = types.ReplyKeyboardMarkup(resize_keyboard=True)
    kb.row("🛒 Проверить покупку", "💰 Моя копилка")
    return kb


def mood_keyboard() -> types.InlineKeyboardMarkup:
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton("😌 Обычное", callback_data="mood:обычное"),
        types.InlineKeyboardButton("😫 Устал", callback_data="mood:устал"),
        types.InlineKeyboardButton("⚡ Стресс", callback_data="mood:стресс"),
        types.InlineKeyboardButton("🥱 Скучно", callback_data="mood:скучно"),
    )
    return kb


def urgency_keyboard() -> types.InlineKeyboardMarkup:
    kb = types.InlineKeyboardMarkup(row_width=1)
    kb.add(
        types.InlineKeyboardButton("🔥 Скидка / горит таймер", callback_data="urg:скидка заканчивается сегодня"),
        types.InlineKeyboardButton("⏳ Можно подождать пару дней", callback_data="urg:обычно"),
        types.InlineKeyboardButton("🌿 Вообще не срочно", callback_data="urg:не срочно"),
    )
    return kb


def similar_keyboard() -> types.InlineKeyboardMarkup:
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton("✅ Да, есть", callback_data="sim:yes"),
        types.InlineKeyboardButton("❌ Нет", callback_data="sim:no"),
    )
    return kb


def decision_keyboard() -> types.InlineKeyboardMarkup:
    kb = types.InlineKeyboardMarkup(row_width=1)
    kb.add(
        types.InlineKeyboardButton("🛑 Отказаться и положить в копилку", callback_data="dec:skip"),
        types.InlineKeyboardButton("🔄 Проверить другую покупку", callback_data="dec:new"),
    )
    return kb


@bot.message_handler(commands=["start"])
def handle_start(message: types.Message) -> None:
    bot.send_message(
        message.chat.id,
        "Привет! Я — Анти-импульс бот для контроля покупок.\n"
        "Помогу понять: покупка правда нужна или это импульс.",
        reply_markup=main_menu_keyboard(),
    )


@bot.message_handler(func=lambda m: m.text == "💰 Моя копилка")
def handle_savings(message: types.Message) -> None:
    total = float(load_savings().get(str(message.from_user.id), 0.0))
    bot.send_message(
        message.chat.id,
        f"В твоей копилке сохранённых импульсов: {total:.0f} ₽",
        reply_markup=main_menu_keyboard(),
    )


@bot.message_handler(func=lambda m: m.text == "🛒 Проверить покупку")
def handle_start_check(message: types.Message) -> None:
    user_drafts[message.from_user.id] = DraftPurchase(step="item_name")
    bot.send_message(message.chat.id, "Что хочешь купить? Напиши название товара.")


@bot.message_handler(func=lambda m: m.from_user.id in user_drafts)
def handle_text_steps(message: types.Message) -> None:
    draft = user_drafts[message.from_user.id]
    text = (message.text or "").strip()

    if draft.step == "item_name":
        if not text:
            bot.send_message(message.chat.id, "Напиши название товара текстом, например: кроссовки.")
            return
        draft.item_name = text
        draft.step = "price"
        bot.send_message(message.chat.id, "Сколько стоит товар (в рублях)? Например: 3500")

    elif draft.step == "price":
        price = parse_positive_float(text)
        if price is None:
            bot.send_message(message.chat.id, "Введи цену числом больше нуля, например: 3500")
            return
        draft.price = price
        draft.step = "monthly_budget"
        bot.send_message(message.chat.id, "Какой у тебя свободный бюджет на месяц (в рублях)?")

    elif draft.step == "monthly_budget":
        budget = parse_positive_float(text)
        if budget is None:
            bot.send_message(message.chat.id, "Введи бюджет числом больше нуля, например: 15000")
            return
        draft.monthly_budget = budget
        draft.step = "goal_name"
        bot.send_message(message.chat.id, "На какую цель копишь? (Например: новый телефон или поездка)")

    elif draft.step == "goal_name":
        draft.goal_name = text or "важная цель"
        draft.step = "goal_price"
        bot.send_message(
            message.chat.id,
            f"Сколько стоит цель «{draft.goal_name}» (в рублях)? Если не знаешь — напиши 0.",
        )

    elif draft.step == "goal_price":
        goal_price = parse_non_negative_float(text)
        if goal_price is None:
            bot.send_message(message.chat.id, "Введи стоимость цели числом (или 0, если пока не определена).")
            return
        draft.goal_price = goal_price
        draft.step = "mood"
        bot.send_message(message.chat.id, "Какое сейчас состояние?", reply_markup=mood_keyboard())


@bot.callback_query_handler(func=lambda c: c.data and c.data.startswith("mood:"))
def on_mood(call: types.CallbackQuery) -> None:
    bot.answer_callback_query(call.id)
    uid = call.from_user.id
    draft = user_drafts.get(uid)
    if not draft or not call.message:
        return
    draft.mood = call.data.split(":", 1)[1]
    draft.step = "urgency"
    bot.edit_message_text(
        f"Настроение: {draft.mood}\nТеперь выбери срочность:",
        chat_id=call.message.chat.id,
        message_id=call.message.message_id,
        reply_markup=urgency_keyboard(),
    )


@bot.callback_query_handler(func=lambda c: c.data and c.data.startswith("urg:"))
def on_urgency(call: types.CallbackQuery) -> None:
    bot.answer_callback_query(call.id)
    uid = call.from_user.id
    draft = user_drafts.get(uid)
    if not draft or not call.message:
        return
    draft.urgency = call.data.split(":", 1)[1]
    draft.step = "similar"
    bot.edit_message_text(
        "Есть ли уже похожая вещь дома?",
        chat_id=call.message.chat.id,
        message_id=call.message.message_id,
        reply_markup=similar_keyboard(),
    )


@bot.callback_query_handler(func=lambda c: c.data and c.data.startswith("sim:"))
def on_similar(call: types.CallbackQuery) -> None:
    bot.answer_callback_query(call.id)
    uid = call.from_user.id
    draft = user_drafts.pop(uid, None)
    if not draft or not call.message:
        return
    draft.has_similar = call.data.endswith(":yes")

    req = PurchaseRequest(
        item_name=draft.item_name,
        price=draft.price,
        monthly_budget=draft.monthly_budget,
        goal_name=draft.goal_name,
        goal_price=draft.goal_price,
        mood=draft.mood,
        urgency=draft.urgency,
        has_similar=draft.has_similar,
    )
    last_checked[uid] = req
    saved_amount = float(load_savings().get(str(uid), 0.0))
    score, reasons, goal_verdict = calculate_impulse_score(req, saved_amount)
    verdict_text = ai_coach_verdict(req, score, reasons, goal_verdict)

    bot.edit_message_text(
        verdict_text,
        chat_id=call.message.chat.id,
        message_id=call.message.message_id,
        reply_markup=decision_keyboard(),
    )


@bot.callback_query_handler(func=lambda c: c.data == "dec:skip")
def on_skip(call: types.CallbackQuery) -> None:
    bot.answer_callback_query(call.id, text="Добавлено в копилку!")
    uid = call.from_user.id
    req = last_checked.get(uid)
    if not req or not call.message:
        return
    new_total = add_saving(uid, req.price)
    bot.send_message(
        call.message.chat.id,
        f"Отличный выбор! Сберегли {req.price:.0f} ₽. Всего в копилке: {new_total:.0f} ₽.",
        reply_markup=main_menu_keyboard(),
    )


@bot.callback_query_handler(func=lambda c: c.data == "dec:new")
def on_new(call: types.CallbackQuery) -> None:
    bot.answer_callback_query(call.id)
    if not call.message:
        return
    user_drafts[call.from_user.id] = DraftPurchase(step="item_name")
    bot.send_message(call.message.chat.id, "Что хочешь купить? Напиши название товара.")


if __name__ == "__main__":
    print("Бот запущен...")
    while True:
        try:
            bot.infinity_polling(none_stop=True, timeout=20, long_polling_timeout=20)
        except Exception as exc:
            print(f"Ошибка polling: {exc}. Перезапуск через 3 сек...")
            time.sleep(3)
