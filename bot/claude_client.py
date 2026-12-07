from __future__ import annotations

import base64
from datetime import date

from anthropic import AsyncAnthropic

from bot.config import (
    ANTHROPIC_API_KEY,
    ANTHROPIC_MODEL,
    CHILD_BIRTH_DATE,
    CHILD_NAME,
    CLASSIFIER_MODEL,
)

_client = AsyncAnthropic(api_key=ANTHROPIC_API_KEY)


def _extract_text(content_blocks) -> str:
    """response.content[0] не всегда текстовый блок — например, с thinking-блоком
    впереди content[0] оказывается ThinkingBlock без .text, и .text кидает
    AttributeError. Берём именно текстовые блоки, откуда бы они ни шли в списке."""
    parts = [block.text for block in content_blocks if getattr(block, "type", None) == "text"]
    return "\n".join(parts).strip()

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


# "growth" сюда намеренно не входит: эта категория должна попадать в БД только
# через явный числовой разбор (parse_growth в logs.py), иначе weight_kg/
# height_cm останутся пустыми и запись не попадёт в график.
_CLASSIFIABLE_CATEGORIES = {"health", "milestone", "behavior", "sleep"}

_CATEGORY_HINTS = """\
health — самочувствие, болезнь, симптомы
milestone — новый навык, что-то получилось впервые, веха развития
behavior — поведение, настроение, свободная заметка
sleep — сон, засыпание, пробуждение, качество сна\
"""


async def classify_category(text: str) -> str:
    """Дешёвая и быстрая классификация свободного текста в одну из категорий.

    Отдельная модель (CLASSIFIER_MODEL, по умолчанию Haiku) — задача тривиальная,
    Sonnet для неё избыточен и дороже. При неожиданном ответе модели откатываемся
    на "behavior" как самый безопасный общий вариант."""
    response = await _client.messages.create(
        model=CLASSIFIER_MODEL,
        max_tokens=64,
        system=(
            "Ты классифицируешь короткую заметку родителей о ребёнке в ровно одну "
            f"категорию:\n{_CATEGORY_HINTS}\n\n"
            "Ответь ОДНИМ словом — ключом категории, без пояснений и знаков препинания."
        ),
        messages=[{"role": "user", "content": text}],
    )
    guess = _extract_text(response.content).strip().lower()
    return guess if guess in _CLASSIFIABLE_CATEGORIES else "behavior"


async def describe_photo(image_bytes: bytes, caption: str | None = None) -> str:
    """Отдаёт фото Клоду с просьбой коротко описать, что на нём видно, по-русски.

    Используется как замена текстовой заметке — результат сохраняется как note,
    без хранения самого файла (проще и не требует отдельного места в Volume)."""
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
