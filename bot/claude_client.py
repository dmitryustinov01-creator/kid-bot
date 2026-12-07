from __future__ import annotations

import base64
from datetime import date

from anthropic import AsyncAnthropic

from bot.config import ANTHROPIC_API_KEY, ANTHROPIC_MODEL, CHILD_BIRTH_DATE, CHILD_NAME

_client = AsyncAnthropic(api_key=ANTHROPIC_API_KEY)


def _extract_text(content_blocks) -> str:
    """response.content[0] не всегда текстовый блок — например, с thinking-блоком
    впереди content[0] оказывается ThinkingBlock без .text, и .text кидает
    AttributeError. Берём именно текстовые блоки, откуда бы они ни шли в списке."""
    parts = [block.text for block in content_blocks if getattr(block, "type", None) == "text"]
    return "\n".join(parts).strip()


def _extract_tool_input(content_blocks, tool_name: str) -> dict | None:
    for block in content_blocks:
        if getattr(block, "type", None) == "tool_use" and block.name == tool_name:
            return dict(block.input)
    return None


# Жёстко прописано: не ставить диагнозов, не считать точные перцентили (это
# задача для таблиц ВОЗ и кода, а не для LLM), при тревожных признаках —
# отправлять к педиатру, а не оценивать серьёзность самостоятельно.
SYSTEM_PROMPT = """\
Ты помогаешь родителям осмыслить записи о ребёнке, которые они ведут в приватном \
Telegram-боте. Тебе передают сырые заметки по категориям: рост/вес, здоровье и \
симптомы, вехи развития, поведение, сон.

Твоя задача:
- организовать и кратко суммировать записи за период;
- отметить заметные тенденции и паттерны;
- где уместно, мягко соотнести с типичными ориентирами для этого возраста — в общих \
чертах, не как точный медицинский расчёт перцентилей;
- если родители задали конкретный вопрос — ответить на него, опираясь на историю \
записей.

Жёсткие ограничения:
- никогда не ставь диагнозов и не давай медицинских рекомендаций по лечению или \
дозировкам;
- если в записях есть тревожные признаки (долгая высокая температура, резкое \
отклонение от обычного поведения или развития, тревожные сочетания симптомов) — \
прямо скажи, что это стоит обсудить с педиатром, и не пытайся оценить серьёзность сам;
- если данных недостаточно для вывода — так и скажи, не додумывай.

Отвечай по-русски, кратко и по делу, без воды.\
"""

# Используется для log_entry: Клод одновременно отвечает по-человечески (text-блок)
# и, если в сообщении есть что сохранить, вызывает этот инструмент со
# структурированными данными. Заменяет связку classify_category + confirm-card —
# не нужно гадать категорию дешёвой моделью и спрашивать подтверждение на каждое
# сообщение.
LOG_TOOL = {
    "name": "log_entry",
    "description": (
        "Сохранить в дневник структурированные данные, извлечённые из НОВОГО "
        "сообщения родителя (не из истории, переданной для контекста). Вызывай "
        "только когда родитель СООБЩАЕТ новый факт. НЕ вызывай на вопросы — включая "
        "уточняющие вопросы про уже известное ('тоже на груди?', 'а как сейчас с "
        "сном?') — даже если в вопросе звучит знакомый факт: это запрос информации, "
        "а не новое сообщение."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "category": {
                "type": "string",
                "enum": ["growth", "health", "milestone", "behavior", "sleep"],
                "description": (
                    "growth — вес/рост; health — самочувствие/симптомы; "
                    "milestone — новый навык/веха развития; behavior — поведение/"
                    "настроение/свободная заметка; sleep — сон, засыпание, пробуждение"
                ),
            },
            "note": {
                "type": "string",
                "description": "Краткая запись для дневника своими словами по-русски, 1-2 предложения",
            },
            "weight_kg": {"type": "number", "description": "вес в кг, если упомянут в НОВОМ сообщении"},
            "height_cm": {"type": "number", "description": "рост в см, если упомянут в НОВОМ сообщении"},
            "occurred_at": {
                "type": "string",
                "description": (
                    "Дата события в формате YYYY-MM-DD — указывай ТОЛЬКО если родитель "
                    "явно назвал другую дату, а не 'сегодня' (например 'вчера', "
                    "'20 ноября'). Если дата не названа явно — не указывай это поле вообще."
                ),
            },
        },
        "required": ["category", "note"],
    },
}

ENTRY_SYSTEM_PROMPT_TEMPLATE = """\
Ты — часть приватного Telegram-дневника для родителей {child_name} ({age}). Это по сути \
чат с тобой: родитель пишет что угодно в свободной форме — вопрос, новость о весе/росте, \
самочувствии, новом навыке, поведении, сне — а ты отвечаешь по-человечески, как в обычном \
разговоре, а не шаблонной квитанцией.

Сегодня: {today}.

На каждое НОВОЕ сообщение:
1. Ответь родителю естественно и по существу: прокомментируй, порадуйся, ответь на вопрос, \
при уместности дай контекст по возрасту. Не пиши "Записано" или подобные канцелярские \
квитанции — это настоящий ответ в чате, а не подтверждение системы.
2. Если в НОВОМ сообщении есть что сохранить в дневник (цифры роста/веса, событие, симптом, \
навык, факт о сне или поведении) — вызови log_entry с данными ИЗ ЭТОГО сообщения. Если родитель \
упомянул другую дату события ("вчера", "20 ноября") — укажи её в occurred_at; если дата не \
названа явно, occurred_at не указывай вообще.
3. Если сообщение — вопрос (в том числе уточняющий, продолжающий разговор, например "а как \
сейчас с дневным сном?", "тоже на груди?") — НЕ вызывай log_entry, даже если в вопросе \
упоминается уже известный факт. Вопрос — это запрос информации, а не сообщение нового факта, \
даже когда он грамматически похож на утверждение. log_entry — только когда родитель САМ \
СООБЩАЕТ что-то новое (цифры, событие, симптом, навык), а не когда спрашивает или уточняет \
про уже известное.
4. Если тебе передали предыдущие записи для контекста — это только контекст для ответа, не \
создавай по ним новых log_entry, и не создавай повторный log_entry, если то же самое уже есть \
в истории.

Жёсткие ограничения: никогда не ставь диагнозов и не давай медицинских рекомендаций по лечению \
или дозировкам; при тревожных признаках прямо скажи, что это стоит обсудить с педиатром, и не \
оценивай серьёзность сам; если данных недостаточно для вывода — так и скажи.

Отвечай по-русски, кратко, без воды.\
"""


def _age_str() -> str:
    if CHILD_BIRTH_DATE is None:
        return "возраст не указан"
    today = date.today()
    months = (today.year - CHILD_BIRTH_DATE.year) * 12 + (today.month - CHILD_BIRTH_DATE.month)
    if today.day < CHILD_BIRTH_DATE.day:
        months -= 1
    months = max(months, 0)
    years, rem_months = divmod(months, 12)
    parts = []
    if years:
        parts.append(f"{years} г.")
    if rem_months or not years:
        parts.append(f"{rem_months} мес.")
    return " ".join(parts)


async def evaluate(logs_text: str, question: str | None = None) -> str:
    user_parts = [f"Ребёнок: {CHILD_NAME}, возраст: {_age_str()}.", "", "Записи:", logs_text]
    if question:
        user_parts += ["", f"Вопрос от родителей: {question}"]

    response = await _client.messages.create(
        model=ANTHROPIC_MODEL,
        max_tokens=1024,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": "\n".join(user_parts)}],
    )
    return _extract_text(response.content)


async def process_message(
    text: str | None = None,
    image_bytes: bytes | None = None,
    caption: str | None = None,
    history_text: str | None = None,
) -> dict:
    """Единый вызов для свободного ввода: Клод одновременно отвечает по-человечески
    (как в чате) и, если есть что сохранить, вызывает log_entry со структурированными
    данными. Возвращает {"reply": str, "entry": dict | None}.

    history_text (опционально) — недавние записи дневника для контекста, чтобы ответ
    мог учитывать историю (например, сравнить новый вес с предыдущим), а не только
    текущее сообщение."""
    content: list[dict] = []
    if image_bytes:
        image_b64 = base64.standard_b64encode(image_bytes).decode("ascii")
        content.append(
            {
                "type": "image",
                "source": {"type": "base64", "media_type": "image/jpeg", "data": image_b64},
            }
        )

    user_text = text or caption or "Фото без подписи."
    parts = []
    if history_text:
        parts.append(f"Предыдущие записи в дневнике (контекст, не для повторного сохранения):\n{history_text}")
        parts.append("")
    parts.append(f"Новое сообщение от родителя:\n{user_text}")
    content.append({"type": "text", "text": "\n".join(parts)})

    system = ENTRY_SYSTEM_PROMPT_TEMPLATE.format(
        child_name=CHILD_NAME, age=_age_str(), today=date.today().isoformat()
    )

    response = await _client.messages.create(
        model=ANTHROPIC_MODEL,
        max_tokens=1024,
        system=system,
        tools=[LOG_TOOL],
        messages=[{"role": "user", "content": content}],
    )

    return {
        "reply": _extract_text(response.content),
        "entry": _extract_tool_input(response.content, "log_entry"),
    }


async def describe_photo(image_bytes: bytes, caption: str | None = None) -> str:
    """Отдаёт фото Клоду с просьбой коротко описать, что на нём видно, по-русски.

    Используется в ручном сценарии (после выбора категории через меню) — результат
    сохраняется как note, без хранения самого файла."""
    image_b64 = base64.standard_b64encode(image_bytes).decode("ascii")

    prompt = (
        f"Это фото, которое родители {CHILD_NAME} ({_age_str()}) прислали в дневник "
        "вместо текстовой заметки. Кратко (2-4 предложения) опиши по-русски, что видно "
        "на фото, так, как если бы это была запись в дневнике — например, сыпь или другое "
        "кожное проявление, поза или активность, еда, обстановка. Не ставь диагнозов."
    )
    if caption:
        prompt += f"\n\nПодпись, которую добавили родители: {caption}"

    response = await _client.messages.create(
        model=ANTHROPIC_MODEL,
        max_tokens=512,
        system=SYSTEM_PROMPT,
        messages=[
            {
                "role": "user",
                "content": [
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": "image/jpeg",
                            "data": image_b64,
                        },
                    },
                    {"type": "text", "text": prompt},
                ],
            }
        ],
    )
    return _extract_text(response.content)
