import os
import re
import io
from typing import Literal, Dict, Any, Optional

from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from dotenv import load_dotenv
from openai import OpenAI
from PyPDF2 import PdfReader

from services.bin_insights import get_bin_insights
from services.tender_analysis import analyze_tender_url
from services.search_analytics import search_tenders_by_query

# Загружаем .env
load_dotenv()

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")

client: Optional[OpenAI] = (
    OpenAI(api_key=OPENAI_API_KEY) if OPENAI_API_KEY else None
)

app = FastAPI(title="TenderBot MVP – AI-Procure")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

BIN_RE = re.compile(r"^\d{12}$")


class ChatRequest(BaseModel):
    message: str


class ChatResponse(BaseModel):
    kind: Literal["bin", "tender_url", "search"]
    raw_data: Dict[str, Any]
    summary: str


class DocAnalysisResponse(BaseModel):
    filename: str
    content_type: str
    size_bytes: int
    summary: str


def detect_kind(message: str) -> Literal["bin", "tender_url", "search"]:
    msg = message.strip()
    if BIN_RE.match(msg):
        return "bin"
    if msg.startswith("http://") or msg.startswith("https://"):
        return "tender_url"
    return "search"


def fallback_summary(kind: str, data: Dict[str, Any]) -> str:
    """Простейшее резервное summary, если нет OpenAI."""
    if kind == "bin":
        name = data.get("legal", {}).get("name", "Заказчик")
        total = data.get("stats", {}).get("total_tenders", 0)
        risk = data.get("risk", {}).get("overall", "—")
        return f"{name}. Тендеров: {total}. Интегральный риск-скор: {risk}/100."
    elif kind == "tender_url":
        t = data.get("tender", {})
        subj = t.get("subject", "Тендер")
        amt = t.get("amount", "—")
        risk = data.get("risk", {}).get("overall", "—")
        return f"{subj} на сумму {amt}. Оценка риска тендера: {risk}/100."
    else:
        stats = data.get("stats", {})
        total = stats.get("total_tenders", 0)
        avg_risk = stats.get("avg_risk", "—")
        return f"По вашему запросу найдено {total} тендеров. Средний риск: {avg_risk}/100."


def build_prompt(kind: str, data: Dict[str, Any]) -> str:
    """Формируем промпт под тип запроса."""
    base_instr = """
Ты — аналитик тендерных закупок и рисков банка.
Проанализируй данные и выдай короткое резюме для risk-офицера.
Формат ответа (без Markdown, просто текст):

1) Контекст запроса (что за объект анализа).
2) Ключевые показатели (объем, количество тендеров, характер конкуренции).
3) Основные риски (аффилированность, повторные победители, аномальная цена).
4) Вывод: уровень риска (низкий/средний/высокий) и стоит ли углубляться дальше.
"""

    if kind == "bin":
        kind_txt = "АНАЛИЗ ЗАКАЗЧИКА ПО БИН"
    elif kind == "tender_url":
        kind_txt = "АНАЛИЗ КОНКРЕТНОГО ТЕНДЕРА"
    else:
        kind_txt = "АНАЛИТИКА ВЫБОРКИ ТЕНДЕРОВ ПО ЗАПРОСУ"

    return (
        base_instr
        + f"\nТип запроса: {kind_txt}.\n"
        + "Структурированные данные анализа в JSON-формате:\n"
        + str(data)
        + "\nСделай аккуратное резюме на русском языке, 4–7 предложений."
    )


def llm_summary(kind: str, data: Dict[str, Any]) -> str:
    """Генерация summary через OpenAI, с безопасным fallback."""
    if client is None or not OPENAI_API_KEY:
        return fallback_summary(kind, data)

    prompt = build_prompt(kind, data)

    try:
        resp = client.responses.create(
            model=OPENAI_MODEL,
            input=prompt,
            max_output_tokens=300,
        )
        return resp.output[0].content[0].text
    except Exception as e:
        return fallback_summary(kind, data) + f" (LLM недоступен: {e})"


@app.post("/api/chat", response_model=ChatResponse)
def chat(req: ChatRequest):
    kind = detect_kind(req.message)

    if kind == "bin":
        data = get_bin_insights(req.message)
    elif kind == "tender_url":
        data = analyze_tender_url(req.message)
    else:
        data = search_tenders_by_query(req.message)

    summary = llm_summary(kind, data)
    return ChatResponse(kind=kind, raw_data=data, summary=summary)


@app.post("/api/analyze-doc", response_model=DocAnalysisResponse)
async def analyze_doc(file: UploadFile = File(...)):
    """
    Анализ прикреплённого документа (PDF / текст).
    Извлекаем текст и просим OpenAI дать резюме с точки зрения тендерных рисков.
    """
    raw = await file.read()
    size = len(raw)

    if size == 0:
        raise HTTPException(status_code=400, detail="Файл пустой")

    text = ""

    # Простейшая обработка PDF
    if file.content_type == "application/pdf" or file.filename.lower().endswith(".pdf"):
        try:
            reader = PdfReader(io.BytesIO(raw))
            pages_text = []
            for i, page in enumerate(reader.pages[:3]):  # Первые 3 страницы
                try:
                    pages_text.append(page.extract_text() or "")
                except Exception:
                    continue
            text = "\n".join(pages_text).strip()
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Ошибка чтения PDF: {e}")
    else:
        # пробуем как текст
        try:
            text = raw.decode("utf-8", errors="ignore")
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Ошибка декодирования файла: {e}")

    if not text:
        raise HTTPException(status_code=400, detail="Не удалось извлечь текст из файла")

    # ограничиваем объём текста
    short_text = text[:4000]

    if client is None:
        summary = (
            "Документ загружен. Обнаружено примерно "
            f"{len(short_text.split())} слов. Для детального анализа подключите AI (OpenAI_API_KEY)."
        )
    else:
        prompt = f"""
Ты — аналитик тендерных закупок банка.

Тебе дан текст документа (тендерная документация, ТЗ, контракт или другой связанный документ).
Текст (обрезан до первых 4000 символов):
\"\"\"{short_text}\"\"\"

Сделай краткое резюме (4–7 предложений) на русском языке:
- Определи тип документа (ТЗ, договор, техспецификация и т.п.).
- Кратко опиши предмет закупки и ключевые условия (объёмы, сроки, требования).
- Выдели потенциальные риск-факторы: завышенные/ограничивающие требования, признаки заточки под конкретного поставщика, аномальные условия.
- Дай вывод: стоит ли отнести закупку к повышенному риску и почему.

Пиши без Markdown, только связный текст.
"""
        try:
            resp = client.responses.create(
                model=OPENAI_MODEL,
                input=prompt,
                max_output_tokens=350,
            )
            summary = resp.output[0].content[0].text
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Ошибка LLM: {e}")

    return DocAnalysisResponse(
        filename=file.filename,
        content_type=file.content_type or "application/octet-stream",
        size_bytes=size,
        summary=summary,
    )