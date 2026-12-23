"""Локальный демо-провайдер: работает без сети и без API-ключа."""

import os
import re
import time

from config import DEMO_MODELS
from providers.base import ProviderError, estimate_tokens

DEMO_NOTICE = (
    "Сейчас включён **демо-режим**: ответ формируется локально, без обращения к Vopros API. "
    "Чтобы общаться с реальными моделями, укажите API-ключ в разделе **Настройки**."
)


def _greeting_reply():
    return (
        "Здравствуйте! Я демо-помощник вашего учебного рабочего места. 👋\n\n"
        + DEMO_NOTICE
        + "\n\n### Что уже можно попробовать\n"
        "- **Чат** — история диалогов, выбор модели и потоковый вывод ответа.\n"
        "- **Проекты** — создание файлов и папок, редактор кода, загрузка файлов и экспорт в ZIP.\n"
        "- **Claude Code** — запуск агента в выбранном проекте через ваш шлюз.\n"
        "- **Настройки** — подключение Vopros API или другого совместимого API.\n\n"
        "Спросите, например: «Покажи пример на Python» или «Как запустить Claude Code?»"
    )


def _python_reply(text):
    low = text.lower()
    if "сортиров" in low or "sort" in low:
        code = (
            "def bubble_sort(items):\n"
            "    \"\"\"Сортировка пузырьком — учебный пример, O(n²).\"\"\"\n"
            "    result = list(items)\n"
            "    n = len(result)\n"
            "    for i in range(n - 1):\n"
            "        swapped = False\n"
            "        for j in range(n - 1 - i):\n"
            "            if result[j] > result[j + 1]:\n"
            "                result[j], result[j + 1] = result[j + 1], result[j]\n"
            "                swapped = True\n"
            "        if not swapped:\n"
            "            break\n"
            "    return result\n\n\n"
            "print(bubble_sort([5, 2, 9, 1, 5, 6]))  # [1, 2, 5, 5, 6, 9]\n"
        )
        title = "Сортировка пузырьком на Python"
        notes = (
            "- Внешний цикл делает не больше `n - 1` проходов.\n"
            "- Флаг `swapped` позволяет остановиться досрочно, если список уже отсортирован.\n"
            "- Для больших массивов используйте встроенную `sorted()` — она работает за `O(n log n)`."
        )
    elif "факториал" in low:
        code = (
            "def factorial(n: int) -> int:\n"
            "    if n < 0:\n"
            "        raise ValueError(\"Факториал определён только для неотрицательных чисел\")\n"
            "    result = 1\n"
            "    for i in range(2, n + 1):\n"
            "        result *= i\n"
            "    return result\n\n\n"
            "for n in range(6):\n"
            "    print(f\"{n}! = {factorial(n)}\")\n"
        )
        title = "Факториал на Python"
        notes = (
            "- Итеративный вариант не упирается в ограничение рекурсии.\n"
            "- Для очень больших чисел подойдёт `math.factorial(n)` — он реализован на C."
        )
    else:
        code = (
            "from pathlib import Path\n\n"
            "def read_numbers(path: str) -> list[float]:\n"
            "    \"\"\"Читает числа из текстового файла — по одному в строке.\"\"\"\n"
            "    numbers = []\n"
            "    for line in Path(path).read_text(encoding=\"utf-8\").splitlines():\n"
            "        line = line.strip()\n"
            "        if line:\n"
            "            numbers.append(float(line))\n"
            "    return numbers\n\n\n"
            "if __name__ == \"__main__\":\n"
            "    data = read_numbers(\"numbers.txt\")\n"
            "    print(f\"Сумма: {sum(data):.2f}, среднее: {sum(data) / len(data):.2f}\")\n"
        )
        title = "Чтение чисел из файла на Python"
        notes = (
            "- `Path.read_text()` сразу декодирует файл в UTF-8.\n"
            "- Пустые строки пропускаются, поэтому лишние переносы в конце файла не сломают программу.\n"
            "- Попробуйте создать `numbers.txt` в разделе **Проекты** и запустить код локально."
        )
    return (
        f"Вот учебный пример: **{title}**.\n\n"
        f"```python\n{code}```\n\n"
        f"### Что здесь важно\n{notes}\n\n"
        "> Это демо-ответ. С подключённым шлюзом модель разберёт именно вашу задачу и поможет с отладкой."
    )


def _js_reply(text):
    return (
        "Пример на JavaScript: загружаем данные с API и обрабатываем ошибки.\n\n"
        "```javascript\n"
        "async function loadUser(id) {\n"
        "  const response = await fetch(`/api/users/${id}`);\n"
        "  if (!response.ok) {\n"
        "    throw new Error(`Ошибка запроса: ${response.status}`);\n"
        "  }\n"
        "  return response.json();\n"
        "}\n\n"
        "loadUser(42)\n"
        "  .then((user) => console.log(user.name))\n"
        "  .catch((error) => console.error(error.message));\n"
        "```\n\n"
        "### Что разобрать\n"
        "1. `fetch` возвращает промис — результат удобно обрабатывать через `async/await`.\n"
        "2. Проверка `response.ok` важна: `fetch` не считает ошибки 4xx и 5xx исключениями.\n"
        "3. Ошибки лучше обрабатывать в `try/catch` или через `.catch()`.\n\n"
        "Сохраните пример в файл `.js` в разделе **Проекты** и попробуйте запустить в браузере или Node.js."
    )


def _error_reply():
    return (
        "Давайте сузим круг поиска ошибки. В демо-режиме я не вижу ваш код, но предлагаю универсальный чек-лист.\n\n"
        "### Чек-лист отладки\n"
        "1. **Прочитайте текст ошибки целиком** — в нём обычно указаны файл и строка.\n"
        "2. **Проверьте последние изменения** — закомментируйте новый код или откатитесь на шаг назад.\n"
        "3. **Воспроизведите минимально** — оставьте только тот код, который всё ещё падает.\n"
        "4. **Выведите промежуточные значения** — `print()` или `console.log()` перед проблемной строкой.\n"
        "5. **Проверьте типы и границы** — пустые списки, `None`/`null`, индексы за пределами массива.\n\n"
        "```python\n"
        "try:\n"
        "    result = 10 / 0\n"
        "except ZeroDivisionError as exc:\n"
        "    print(\"Деление на ноль:\", exc)\n"
        "```\n\n"
        "Опишите ошибку целиком и приложите небольшой фрагмент кода — с реальной моделью разберём конкретную причину."
    )


def _claude_reply():
    return (
        "### Как запустить Claude Code\n\n"
        "1. Установите Claude Code CLI штатным способом и убедитесь, что команда `claude` доступна в терминале.\n"
        "2. В разделе **Настройки** выберите режим **Vopros API** и укажите API-ключ.\n"
        "3. Откройте раздел **Claude Code**, выберите проект и нажмите **«Запустить Claude Code»**.\n\n"
        "Рабочее место откроет отдельное окно консоли в папке проекта и передаст процессу переменные окружения:\n\n"
        "```text\n"
        "ANTHROPIC_BASE_URL=https://api.vopros-ii.ru\n"
        "ANTHROPIC_AUTH_TOKEN=sk-api-••••\n"
        "ANTHROPIC_MODEL=deepseek-flash\n"
        "```\n\n"
        "Системные переменные Windows при этом не меняются — настройки действуют только на запущенный процесс."
    )


def _projects_reply():
    return (
        "### Как работать с проектами\n\n"
        "- **Проекты** — это папки на вашем компьютере. Внутри рабочего места они лежат в `data/projects`.\n"
        "- Кнопка **«Новый файл»** создаёт файл в выбранной папке, **«Загрузить»** добавляет файлы с компьютера.\n"
        "- Редактор сохраняет изменения по кнопке **«Сохранить»** или сочетанием `Ctrl+S`.\n"
        "- Готовый проект можно скачать одним архивом: кнопка со стрелкой вниз в панели файлов.\n\n"
        "```python\n"
        "# Пример: создайте файл examples/hello.py\n"
        "name = input(\"Как вас зовут? \")\n"
        "print(f\"Привет, {name}!\")\n"
        "```\n\n"
        "После сохранения файл сразу доступен Claude Code и другим инструментам в папке проекта."
    )


def _generic_reply(text):
    clean = " ".join(text.split())
    if len(clean) > 260:
        clean = clean[:257].rstrip() + "…"
    return (
        f"Вы спросили: «{clean}»\n\n"
        + DEMO_NOTICE
        + "\n\n### Что я могу показать в демо-режиме\n"
        "- пример кода на **Python** или **JavaScript**;\n"
        "- базовый чек-лист для **поиска ошибки**;\n"
        "- инструкцию по **проектам** и запуску **Claude Code**.\n\n"
        "С подключённым API-ключом выбранная модель ответит на любой вопрос по существу и поможет с вашим кодом."
    )


def build_demo_reply(messages):
    last = ""
    for msg in reversed(messages or []):
        if msg.get("role") == "user":
            last = str(msg.get("content") or "")
            break
    low = last.lower().strip()
    if not low:
        return _generic_reply(last)
    if any(g in low for g in ("привет", "здравств", "добрый день", "добрый вечер", "hello", "hi ")) or low in ("hi", "hello"):
        return _greeting_reply()
    if any(k in low for k in ("claude code", "claude", "клод", "терминал", "агент")):
        return _claude_reply()
    if any(k in low for k in ("проект", "файл", "папк", "редактор", "сохран")):
        return _projects_reply()
    if any(k in low for k in ("ошибк", "error", "exception", "traceback", "не работает", "баг")):
        return _error_reply()
    if any(k in low for k in ("python", "питон", "пайтон", "сортиров", "факториал", "код")):
        return _python_reply(low)
    if any(k in low for k in ("javascript", "джаваскрипт", "js", "fetch", "браузер")):
        return _js_reply(low)
    if any(k in low for k in ("возможност", "что умеешь", "помощь", "help", "как работает", "настрой")):
        return _greeting_reply()
    return _generic_reply(last)


def _delay_seconds():
    raw = os.environ.get("AIWS_DEMO_DELAY", "0.02")
    try:
        value = float(raw)
    except ValueError:
        value = 0.02
    return max(0.0, min(value, 1.0))


class DemoProvider:
    def __init__(self, config):
        self.config = config or {}

    def list_models(self, config=None):
        return list(DEMO_MODELS)

    def stream_chat(self, messages, model, system="", max_tokens=4096, temperature=None, timeout=120):
        reply = build_demo_reply(messages)
        all_text = (system or "") + "".join(str(m.get("content") or "") for m in messages)
        delay = _delay_seconds()
        tokens = re.findall(r"\S+\s*", reply)
        step = 3
        for i in range(0, len(tokens), step):
            chunk = "".join(tokens[i:i + step])
            if delay:
                time.sleep(delay)
            yield {"type": "delta", "text": chunk}
        yield {
            "type": "usage",
            "input_tokens": max(1, estimate_tokens(all_text)),
            "output_tokens": max(1, estimate_tokens(reply)),
        }
