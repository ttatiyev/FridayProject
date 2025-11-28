from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import List, Dict, Any, Optional
from urllib.parse import urlparse, urljoin
import re
import time

import requests
from requests import Session
from bs4 import BeautifulSoup


BASE_URL = "https://goszakup.gov.kz"

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Origin": BASE_URL,
    "Referer": BASE_URL + "/",
}

# ================================================================
# DATACLASSES
# ================================================================

@dataclass
class Participant:
    supplier_name: str
    supplier_bin: str
    admitted: Optional[bool] = None
    application_status: Optional[str] = None
    offered_price: Optional[float] = None
    conditional_price: Optional[float] = None
    discount_percent: Optional[float] = None
    is_winner: bool = False
    application_datetime: Optional[str] = None


@dataclass
class BeneficialOwner:
    winner_supplier_name: str
    winner_supplier_bin: str
    beneficial_owner_fio: str
    bo_document_raw: Optional[str] = None
    bo_document_type: Optional[str] = None
    bo_share_percent: Optional[float] = None
    bo_can_appoint_board_majority: Optional[bool] = None
    bo_no_one_meets_criteria: Optional[bool] = None
    attachment_url: Optional[str] = None


@dataclass
class ProtocolData:
    tender_id: Optional[int]
    lot_id: Optional[int]
    lot_name: Optional[str]
    participants: List[Participant]
    beneficial_owners: List[BeneficialOwner]

# --- Краткое представление объявления (лот на уровне объявления) ---

@dataclass
class LotShort:
    announce_id: int                # 15768372
    announce_number: str            # "15768372-1"
    url: str                        # "https://goszakup.gov.kz/ru/announce/index/15768372"
    title: str                      # "Приобретение книг в школу"
    amount: float | None = None     # 124370.50
    method: str | None = None       # "Запрос ценовых предложений"
    status: str | None = None       # "Опубликовано (прием заявок)"
    organizer: str | None = None    # "ГУ 'Аппарат акима ...'"
    start_datetime: str | None = None  # "2025-11-28 07:09:21"
    end_datetime: str | None = None    # "2025-12-02 09:00:21"
    lots_count: int | None = None      # 1, 4, 10 и т.п.


def _parse_amount(text: str) -> float | None:
    """'124 370.50' -> 124370.5; '' -> None."""
    if not text:
        return None
    cleaned = text.replace(" ", "").replace("\u00a0", "")
    try:
        return float(cleaned)
    except ValueError:
        return None


def search_lots_basic(
    *,
    # основные текстовые фильтры
    name: str | None = None,                 # filter[name] — "Наименование объявления"
    customer: str | None = None,             # filter[customer] — БИН/название организатора
    number: str | None = None,               # filter[number] — номер объявления
    year: int | None = None,                 # filter[year] — финансовый год

    # статус и способ закупки (могут быть несколько)
    status: list[int] | None = None,         # filter[status][] — коды из select "Статус"
    method: list[int] | None = None,         # filter[method][] — коды из select "Способ закупки"

    # сумма закупки
    amount_from: float | None = None,        # filter[amount_from]
    amount_to: float | None = None,          # filter[amount_to]

    # признаки закупки
    signs: list[str] | None = None,          # filter[signs][] — значения типа "ref_spec_purchase_type_id", "is_active" и т.п.

    # место поставки (KATO код), предмет и тип закупки
    kato: str | None = None,                 # filter[kato] — реальный код КАТО, который вы можете передать
    trade_type: str | None = None,           # filter[trade_type] — 'g' / 's' / 'r'
    purchase_type: int | None = None,        # filter[type] — 1=первая, 2=повторная

    # даты (строки в формате 'dd.mm.yyyy', как на сайте)
    start_date_from: str | None = None,      # filter[start_date_from]
    start_date_to: str | None = None,        # filter[start_date_to]
    end_date_from: str | None = None,        # filter[end_date_from]
    end_date_to: str | None = None,          # filter[end_date_to]
    itog_date_from: str | None = None,       # filter[itog_date_from]
    itog_date_to: str | None = None,         # filter[itog_date_to]

    # пагинация
    count_record: int = 50,                  # сколько строк на страницу (10/20/30/40/50/70/100/500/2000)
    max_pages: int = 1,                      # сколько страниц максимум пройти
) -> list[LotShort]:
    """
    Поиск объявлений (лотов на уровне объявлений) на https://goszakup.gov.kz/ru/search/announce
    с учетом всех фильтров из формы.

    Возвращает список LotShort.
    """

    base_url = "https://goszakup.gov.kz/ru/search/announce"
    session = authenticate_session(create_session())

    results: list[LotShort] = []

    for page in range(1, max_pages + 1):
        params: dict[str, object] = {
            "count_record": count_record,
            "page": page,
        }

        # --- заполняем фильтры, только если значения переданы ---
        if name:
            params["filter[name]"] = name
        if customer:
            params["filter[customer]"] = customer
        if number:
            params["filter[number]"] = number
        if year is not None:
            params["filter[year]"] = year

        if status:
            # список кодов статусов (например [210, 220, 350])
            params["filter[status][]"] = status
        if method:
            # список кодов способов закупки (например [2, 3, 77])
            params["filter[method][]"] = method

        if amount_from is not None:
            # сайт принимает строку, но float тоже норм — requests приведёт
            params["filter[amount_from]"] = amount_from
        if amount_to is not None:
            params["filter[amount_to]"] = amount_to

        if signs:
            params["filter[signs][]"] = signs

        if kato:
            params["filter[kato]"] = kato
        if trade_type:
            # 'g' — товар, 's' — услуга, 'r' — работа
            params["filter[trade_type]"] = trade_type
        if purchase_type is not None:
            # 1 — первая закупка, 2 — повторная
            params["filter[type]"] = purchase_type

        if start_date_from:
            params["filter[start_date_from]"] = start_date_from
        if start_date_to:
            params["filter[start_date_to]"] = start_date_to
        if end_date_from:
            params["filter[end_date_from]"] = end_date_from
        if end_date_to:
            params["filter[end_date_to]"] = end_date_to
        if itog_date_from:
            params["filter[itog_date_from]"] = itog_date_from
        if itog_date_to:
            params["filter[itog_date_to]"] = itog_date_to

        # --- HTTP-запрос ---
        resp = session.get(base_url, params=params, timeout=30)
        resp.raise_for_status()

        soup = BeautifulSoup(resp.text, "html.parser")
        table = soup.find("table", id="search-result")
        if table is None:
            # Нет таблицы — возможно, фильтры ничего не вернули
            break

        body = table.find("tbody")
        if body is None:
            break

        rows = body.find_all("tr")
        if not rows:
            # Пустая страница — останавливаемся
            break

        for tr in rows:
            tds = tr.find_all("td")
            if len(tds) < 7:
                continue

            # 1) столбец с номером и "Лотов: N"
            number_cell = tds[0]
            strong_num = number_cell.find("strong")
            announce_number = strong_num.get_text(strip=True) if strong_num else ""
            # формат вроде "15768372-1"
            announce_id: int | None = None
            if announce_number:
                main_part = announce_number.split("-")[0]
                try:
                    announce_id = int(main_part)
                except ValueError:
                    announce_id = None

            lots_count = None
            small = number_cell.find("small")
            if small and "Лотов:" in small.get_text():
                # текст вида "Лотов: 4"
                text = small.get_text(strip=True)
                # выдернем число
                parts = text.split()
                for p in parts:
                    if p.isdigit():
                        lots_count = int(p)
                        break

            # 2) столбец с названием и организатором
            title_cell = tds[1]
            link = title_cell.find("a")
            url = ""
            title = ""
            if link and link.get("href"):
                url = urljoin(base_url, link["href"])
                title = link.get_text(strip=True)

            organizer = None
            small_org = title_cell.find("small")
            if small_org:
                org_text = small_org.get_text(" ", strip=True)
                # убираем "Организатор:"
                organizer = org_text.replace("Организатор:", "").strip()

            # 3) способ закупки
            method_text = tds[2].get_text(" ", strip=True)

            # 4) начало приёма заявок
            start_dt = tds[3].get_text(" ", strip=True)  # "2025-11-28 07:09:21"

            # 5) окончание приёма заявок
            end_dt = tds[4].get_text(" ", strip=True)

            # 6) сумма
            amount_text = ""
            strong_amount = tds[5].find("strong")
            if strong_amount:
                amount_text = strong_amount.get_text(strip=True)
            amount_value = _parse_amount(amount_text)

            # 7) статус
            status_text = tds[6].get_text(" ", strip=True)

            if announce_id is None:
                # если номер не распарсился — просто пропустим
                continue

            results.append(
                LotShort(
                    announce_id=announce_id,
                    announce_number=announce_number,
                    url=url,
                    title=title,
                    amount=amount_value,
                    method=method_text,
                    status=status_text,
                    organizer=organizer,
                    start_datetime=start_dt,
                    end_datetime=end_dt,
                    lots_count=lots_count,
                )
            )

    return results


# ================================================================
# HELPERS
# ================================================================

def clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def parse_float(val: str) -> Optional[float]:
    if not val:
        return None
    val = val.replace("\xa0", "").replace(" ", "").replace(",", ".")
    m = re.search(r"\d+(\.\d+)?", val)
    return float(m.group()) if m else None


def _extract_id_from_url(url: str) -> Optional[int]:
    try:
        path = urlparse(url).path
        parts = [p for p in path.split("/") if p]
        for p in reversed(parts):
            if p.isdigit():
                return int(p)
    except:
        pass
    return None


def create_session() -> Session:
    s = Session()
    s.headers.update(DEFAULT_HEADERS)
    return s


def authenticate_session(session: Session) -> Session:
    """
    🔐 Сюда можно вставить авторизацию через help.ecc.kz, если нужно.
    Пока возвращаем сессию как есть.
    """
    return session


# ================================================================
# PARSING FUNCTIONS (прямо из ноутбука)
# ================================================================

def parse_header_info(soup):
    # Ищем заголовок
    h1 = soup.find("h1")
    tender_id = None
    lot_id = None
    lot_name = None

    if h1:
        t = clean_text(h1.get_text())
        m = re.search(r"\b(\d{6,})\b", t)
        if m:
            tender_id = int(m.group(1))

    # Название лота — обычно в h2
    h2 = soup.find("h2")
    if h2:
        lot_name = clean_text(h2.get_text())

    return tender_id, lot_id, lot_name


def parse_applications_table(soup):
    """
    Возвращает dict {BIN: {...}}
    """
    apps = {}
    table = soup.find("table", id="lotApplications")
    if not table:
        return apps

    rows = table.find_all("tr")[1:]
    for r in rows:
        cols = r.find_all("td")
        if len(cols) < 3:
            continue

        name = clean_text(cols[0].get_text())
        BIN = ""
        m = re.search(r"\b\d{12}\b", name)
        if m:
            BIN = m.group()

        status = clean_text(cols[2].get_text())

        apps[BIN] = {
            "name": name,
            "status": status,
        }

    return apps


def parse_discounts_table(soup):
    """
    Таблица скидок — dict {BIN: {...}}
    """
    dis = {}
    table = soup.find("table", id="discounts")
    if not table:
        return dis

    rows = table.find_all("tr")[1:]
    for r in rows:
        cols = r.find_all("td")
        if not cols:
            continue

        name = clean_text(cols[0].get_text())
        m = re.search(r"\b\d{12}\b", name)
        if not m:
            continue
        BIN = m.group()

        crit_experience = parse_float(cols[1].get_text())
        crit_tax_paid = parse_float(cols[2].get_text())
        crit_func_chars = parse_float(cols[3].get_text())

        dis[BIN] = {
            "crit_experience_pct": crit_experience,
            "crit_tax_paid_pct": crit_tax_paid,
            "crit_func_chars_pct": crit_func_chars,
        }

    return dis


def parse_prices_table(soup):
    """
    Таблица условных цен — dict {BIN: {...}}
    """
    prices = {}
    table = soup.find("table", id="prices")
    if not table:
        return prices

    rows = table.find_all("tr")[1:]
    for r in rows:
        cols = r.find_all("td")
        if len(cols) < 3:
            continue

        name = clean_text(cols[0].get_text())
        m = re.search(r"\b\d{12}\b", name)
        if not m:
            continue
        BIN = m.group()

        offered = parse_float(cols[1].get_text())
        conditional = parse_float(cols[2].get_text())

        prices[BIN] = {
            "offered_price": offered,
            "conditional_price": conditional,
        }

    return prices


def parse_beneficial_owners(soup):
    """
    Возвращает (beneficial_owners_list, (winner_name, winner_bin))
    """
    table = soup.find("table", id="beneficialOwners")
    if not table:
        return [], (None, None)

    bos = []
    rows = table.find_all("tr")[1:]
    winner_name = None
    winner_bin = None

    for r in rows:
        cols = r.find_all("td")
        if len(cols) < 2:
            continue

        fio = clean_text(cols[0].get_text())
        doc_raw = clean_text(cols[1].get_text())

        if "победитель" in doc_raw.lower():
            m = re.search(r"\b\d{12}\b", fio)
            if m:
                winner_bin = m.group()
                winner_name = fio

        bos.append(
            {
                "fio": fio,
                "doc_raw": doc_raw,
            }
        )

    return bos, (winner_name, winner_bin)


def parse_second_place(soup):
    table = soup.find("table", id="secondPlace")
    if not table:
        return None, None

    rows = table.find_all("tr")
    if len(rows) < 2:
        return None, None

    cols = rows[1].find_all("td")
    if not cols:
        return None, None

    text = clean_text(cols[0].get_text())
    m = re.search(r"(.+?)\s+(\d{12})", text)
    if m:
        return m.group(1), m.group(2)

    return None, None


# ================================================================
# MAIN: REAL parse_protocol (FULL)
# ================================================================

def parse_protocol(html: str) -> ProtocolData:
    soup = BeautifulSoup(html, "html.parser")

    tender_id, lot_id, lot_name = parse_header_info(soup)
    apps = parse_applications_table(soup)
    discounts = parse_discounts_table(soup)
    prices = parse_prices_table(soup)
    beneficials_raw, winner_from_benefit = parse_beneficial_owners(soup)
    second_name, second_bin = parse_second_place(soup)

    # объединяем BIN
    all_bins = set(apps.keys()) | set(discounts.keys()) | set(prices.keys())

    participants = []

    for bin_ in all_bins:
        p = {
            "supplier_bin": bin_,
            "supplier_name": apps.get(bin_, {}).get("name", ""),
            "application_status": apps.get(bin_, {}).get("status"),
            "offered_price": prices.get(bin_, {}).get("offered_price"),
            "conditional_price": prices.get(bin_, {}).get("conditional_price"),
        }

        # Winner mark
        if winner_from_benefit and winner_from_benefit[1] == bin_:
            p["is_winner"] = True
        else:
            p["is_winner"] = False

        # Merge discount fields
        if bin_ in discounts:
            p.update(discounts[bin_])

        participants.append(Participant(**p))

    beneficial_owners = []
    if winner_from_benefit:
        wname, wbin = winner_from_benefit
        for item in beneficials_raw:
            beneficial_owners.append(
                BeneficialOwner(
                    winner_supplier_name=wname or "",
                    winner_supplier_bin=wbin or "",
                    beneficial_owner_fio=item["fio"],
                    bo_document_raw=item["doc_raw"],
                )
            )

    return ProtocolData(
        tender_id=tender_id,
        lot_id=lot_id,
        lot_name=lot_name,
        participants=participants,
        beneficial_owners=beneficial_owners,
    )


# ================================================================
# PUBLIC API
# ================================================================

def fetch_protocol_html_by_id(zakup_id: int, session: Optional[Session] = None) -> str:
    if session is None:
        session = authenticate_session(create_session())

    url = f"{BASE_URL}/ru/announce/index/{zakup_id}?tab=protocols"
    r = session.get(url, timeout=30)
    r.raise_for_status()
    return r.text


def analyze_tender_by_url(url: str, session: Optional[Session] = None) -> Dict[str, Any]:
    zakup_id = _extract_id_from_url(url)
    if zakup_id is None:
        raise ValueError(f"Не удалось вытащить ID закупки из URL: {url}")

    html = fetch_protocol_html_by_id(zakup_id, session=session)
    proto = parse_protocol(html)

    return {
        "tender_id": proto.tender_id,
        "lot_id": proto.lot_id,
        "lot_name": proto.lot_name,
        "participants": [asdict(p) for p in proto.participants],
        "beneficial_owners": [asdict(b) for b in proto.beneficial_owners],
        "source": {"url": url},
    }