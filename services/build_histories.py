# build_histories.py
# Скрипт парсит тендеры с goszakup.gov.kz по фильтрам:
# Алматы, 2025 год, статус "Завершено", сумма >= 100 млн
# и заполняет файлы:
#   - tender_history.json
#   - customer_profiles.json
#   - winner_history.json
#
# ПЛЮС: по каждому тендеру дергает parse_protocol из services.goszakup_parser
# и строит историю победителей.

import json
import time
from pathlib import Path
from typing import Dict, Any, List, Optional

import requests
from bs4 import BeautifulSoup

BASE_URL = "https://goszakup.gov.kz"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; AI-Procure Bot/1.0; +https://example.com)"
}

OUTPUT_TENDER_HISTORY = Path("tender_history.json")
OUTPUT_CUSTOMER_PROFILES = Path("customer_profiles.json")
OUTPUT_WINNER_HISTORY = Path("winner_history.json")

# --- пытаемся импортировать твой parse_protocol из ноутбука/сервиса ---
try:
    # предполагаем, что после "вкрутки" он лежит тут
    from services.goszakup_parser import parse_protocol
except Exception as e:
    print(f"[WARN] Не удалось импортировать parse_protocol из services.goszakup_parser: {e}")
    parse_protocol = None  # чтобы код не падал


# ---------- Вспомогательные функции ----------

def get_kato_id_for_city(city_name: str = "Алматы") -> Optional[str]:
    """
    Вызывает /ru/search/getKato и пытается найти KATO по названию города.
    Возвращает id (строка) или None.
    """
    url = f"{BASE_URL}/ru/search/getKato"
    params = {"name": city_name, "page": 1}
    resp = requests.get(url, params=params, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    data = resp.json()
    items = data.get("items", [])
    if not items:
        print(f"[WARN] Не найдено KATO по городу {city_name}")
        return None
    kato_id = str(items[0].get("id"))
    print(f"[INFO] Найден KATO для {city_name}: {kato_id} ({items[0].get('text')})")
    return kato_id


def fetch_announcements_page(
    page: int,
    kato_id: Optional[str],
    year: int = 2025,
    amount_from: int = 100_000_000,
    status_code: int = 350,  # 350 = Завершено
) -> Optional[BeautifulSoup]:
    """
    Загружает одну страницу поиска объявлений с нужными фильтрами.
    Возвращает BeautifulSoup или None, если ошибка / пусто.
    """
    url = f"{BASE_URL}/ru/search/announce"
    params = {
        "count_record": 50,
        "page": page,
        "filter[year]": year,
        "filter[amount_from]": amount_from,
        "filter[status][]": status_code,
    }
    if kato_id:
        params["filter[kato]"] = kato_id

    print(f"[INFO] Загружаю страницу {page} ...")
    resp = requests.get(url, params=params, headers=HEADERS, timeout=30)
    if resp.status_code != 200:
        print(f"[WARN] Страница {page}: HTTP {resp.status_code}")
        return None

    soup = BeautifulSoup(resp.text, "html.parser")
    table = soup.find("table", id="search-result")
    if not table:
        print(f"[INFO] Таблица с результатами не найдена на странице {page}")
        return None

    tbody = table.find("tbody")
    rows = tbody.find_all("tr") if tbody else []
    if not rows:
        print(f"[INFO] На странице {page} нет строк с тендерами")
        return None

    return soup


def parse_announcements_from_page(soup: BeautifulSoup) -> List[Dict[str, Any]]:
    """
    Парсит таблицу #search-result и возвращает список тендеров (минимальный набор полей).
    """
    results = []
    table = soup.find("table", id="search-result")
    if not table:
        return results

    tbody = table.find("tbody")
    rows = tbody.find_all("tr") if tbody else []

    for row in rows:
        cols = row.find_all("td")
        if len(cols) < 7:
            continue

        # Номер объявления (типа 15768349-1)
        number_strong = cols[0].find("strong")
        announce_number = number_strong.get_text(strip=True) if number_strong else None

        # Для простоты достанем "чистый" id объявления до дефиса
        announce_id = None
        if announce_number:
            # "15768349-1" -> "15768349"
            announce_id = announce_number.split("-")[0]

        # Ссылка на объявление
        link_tag = cols[1].find("a", href=True)
        announce_url = BASE_URL + link_tag["href"] if link_tag else None

        # Наименование объявления
        announce_name = link_tag.get_text(strip=True) if link_tag else None

        # Способ закупки
        method = cols[2].get_text(strip=True)

        # Начало / окончание приёма
        start_date = cols[3].get_text(strip=True)
        end_date = cols[4].get_text(strip=True)

        # Сумма закупки
        amount_raw = cols[5].get_text(strip=True)
        amount_clean = (
            amount_raw.replace(" ", "").replace("\u00a0", "").replace(",", ".")
        )
        try:
            amount = float(amount_clean)
        except ValueError:
            amount = None

        # Статус
        status = cols[6].get_text(strip=True)

        # Организатор (из <small><b>Организатор:</b> ...)
        small = cols[1].find("small")
        organizer_name = None
        if small:
            text = small.get_text(" ", strip=True)
            # Пример текста: "Организатор: Коммунальное государственное..."
            organizer_name = text.replace("Организатор:", "").strip()

        results.append(
            {
                "announce_number": announce_number,
                "announce_id": announce_id,
                "announce_url": announce_url,
                "announce_name": announce_name,
                "method": method,
                "start_date": start_date,
                "end_date": end_date,
                "amount": amount,
                "status": status,
                "organizer_name": organizer_name,
            }
        )

    return results


def parse_tender_detail(url: str) -> Dict[str, Any]:
    """
    Заходит в карточку конкретного объявления и пытается достать:
    - БИН организатора
    - регион / адрес (по возможности)
    """
    print(f"    [DETAIL] {url}")
    resp = requests.get(url, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    organizer_bin = None
    organizer_name = None
    region = None

    for row in soup.find_all("tr"):
        cells = row.find_all(["td", "th"])
        if len(cells) < 2:
            continue
        label = cells[0].get_text(strip=True)
        value = cells[1].get_text(" ", strip=True)

        if "Организатор" in label and not organizer_name:
            organizer_name = value
        if ("БИН" in label or "ИИН" in label) and not organizer_bin:
            organizer_bin = "".join(ch for ch in value if ch.isdigit())
        if ("Место поставки" in label or "Адрес" in label) and not region:
            region = value

    return {
        "organizer_bin": organizer_bin,
        "organizer_name_detail": organizer_name,
        "region": region,
    }


# ---------- Разбор победителей из parse_protocol ----------

def extract_winners_from_protocol(protocol_data: Any) -> List[Dict[str, Any]]:
    """
    Пытается вытащить победителей из структуры, возвращаемой parse_protocol.
    Мы не знаем точную схему, поэтому делаем "best effort":
    - если есть ключ 'participants' — ищем там winner/is_winner/place == 1
    - если есть 'lots' — проходим по лотам и их участникам
    Возвращаем список:
      [{ "winner_bin": ..., "winner_name": ..., "win_price": ... }, ...]
    """
    winners: List[Dict[str, Any]] = []

    if not isinstance(protocol_data, dict):
        return winners

    # Вариант 1: плоский список участников
    if "participants" in protocol_data and isinstance(protocol_data["participants"], list):
        for p in protocol_data["participants"]:
            if not isinstance(p, dict):
                continue
            is_winner = (
                p.get("is_winner")
                or p.get("winner")
                or p.get("isWinner")
                or (p.get("place") == 1)
            )
            if not is_winner:
                continue

            bin_val = (
                p.get("bin")
                or p.get("iin")
                or p.get("bin_iin")
                or p.get("supplier_bin")
            )
            name_val = p.get("name") or p.get("supplier_name") or p.get("participant_name")
            price_val = (
                p.get("final_price")
                or p.get("winner_price")
                or p.get("price")
                or p.get("contract_price")
            )

            winners.append(
                {
                    "winner_bin": bin_val,
                    "winner_name": name_val,
                    "win_price": price_val,
                }
            )

    # Вариант 2: winners внутри лотов
    if not winners and "lots" in protocol_data and isinstance(protocol_data["lots"], list):
        for lot in protocol_data["lots"]:
            if not isinstance(lot, dict):
                continue
            parts = lot.get("participants") or lot.get("bids") or []
            for p in parts:
                if not isinstance(p, dict):
                    continue
                is_winner = (
                    p.get("is_winner")
                    or p.get("winner")
                    or p.get("isWinner")
                    or (p.get("place") == 1)
                )
                if not is_winner:
                    continue

                bin_val = (
                    p.get("bin")
                    or p.get("iin")
                    or p.get("bin_iin")
                    or p.get("supplier_bin")
                )
                name_val = p.get("name") or p.get("supplier_name") or p.get("participant_name")
                price_val = (
                    p.get("final_price")
                    or p.get("winner_price")
                    or p.get("price")
                    or p.get("contract_price")
                )

                winners.append(
                    {
                        "winner_bin": bin_val,
                        "winner_name": name_val,
                        "win_price": price_val,
                    }
                )

    return winners


# ---------- Агрегация профилей ----------

def build_customer_profiles(
    tenders: List[Dict[str, Any]]
) -> Dict[str, Dict[str, Any]]:
    """
    Строит customer_profiles по tender_history.
    Если БИН отсутствует, группируем по имени организатора.
    """
    profiles: Dict[str, Dict[str, Any]] = {}

    for t in tenders:
        key = t.get("organizer_bin") or f"name::{t.get('organizer_name')}"
        if not key:
            continue

        prof = profiles.setdefault(
            key,
            {
                "customer_id": key,
                "organizer_bin": t.get("organizer_bin"),
                "organizer_name": t.get("organizer_name"),
                "region": t.get("region"),
                "total_tenders": 0,
                "completed_tenders": 0,
                "total_amount": 0.0,
                "max_tender_amount": 0.0,
                "min_tender_amount": None,
            },
        )

        amount = t.get("amount") or 0.0
        prof["total_tenders"] += 1
        if t.get("status") and "Заверш" in t["status"]:
            prof["completed_tenders"] += 1

        prof["total_amount"] += amount
        if amount > prof["max_tender_amount"]:
            prof["max_tender_amount"] = amount
        if prof["min_tender_amount"] is None or amount < prof["min_tender_amount"]:
            prof["min_tender_amount"] = amount

    return profiles


def build_winner_history(
    winner_records: List[Dict[str, Any]]
) -> Dict[str, Dict[str, Any]]:
    """
    winner_records: записи вида
      {
        "winner_bin": ...,
        "winner_name": ...,
        "win_price": ...,
        "announce_number": ...,
        "customer_bin": ...,
        "customer_name": ...,
        "region": ...,
      }

    Возвращает словарь профилей победителей по winner_id.
    """
    profiles: Dict[str, Dict[str, Any]] = {}

    for rec in winner_records:
        key = rec.get("winner_bin") or f"name::{rec.get('winner_name')}"
        if not key:
            continue

        prof = profiles.setdefault(
            key,
            {
                "winner_id": key,
                "winner_bin": rec.get("winner_bin"),
                "winner_name": rec.get("winner_name"),
                "total_wins": 0,
                "total_win_amount": 0.0,
                "max_win_amount": 0.0,
                "min_win_amount": None,
                "distinct_customers": set(),  # потом переведём в список/количество
                "regions": set(),
            },
        )

        win_amount = rec.get("win_price") or 0.0
        try:
            win_amount = float(str(win_amount).replace(" ", "").replace(",", "."))
        except Exception:
            win_amount = 0.0

        prof["total_wins"] += 1
        prof["total_win_amount"] += win_amount
        if win_amount > prof["max_win_amount"]:
            prof["max_win_amount"] = win_amount
        if prof["min_win_amount"] is None or win_amount < prof["min_win_amount"]:
            prof["min_win_amount"] = win_amount

        customer_key = rec.get("customer_bin") or rec.get("customer_name")
        if customer_key:
            prof["distinct_customers"].add(customer_key)

        if rec.get("region"):
            prof["regions"].add(rec["region"])

    # Приводим множества к количеству/списку
    cleaned_profiles: Dict[str, Dict[str, Any]] = {}
    for key, prof in profiles.items():
        prof_clean = prof.copy()
        regions_set = prof_clean.pop("regions", set())
        customers_set = prof_clean.pop("distinct_customers", set())
        prof_clean["regions"] = list(regions_set)
        prof_clean["distinct_customers_count"] = len(customers_set)
        cleaned_profiles[key] = prof_clean

    return cleaned_profiles


# ---------- Главная функция ----------

def main():
    kato_id = get_kato_id_for_city("Алматы")

    all_tenders: List[Dict[str, Any]] = []
    winner_records: List[Dict[str, Any]] = []

    # Лимит страниц, чтобы не улететь далеко
    MAX_PAGES = 10

    for page in range(1, MAX_PAGES + 1):
        soup = fetch_announcements_page(
            page=page,
            kato_id=kato_id,
            year=2025,
            amount_from=100_000_000,
            status_code=350,
        )
        if soup is None:
            break

        base_tenders = parse_announcements_from_page(soup)
        if not base_tenders:
            break

        # Обогащаем карточкой + дергаем parse_protocol
        for t in base_tenders:
            url = t.get("announce_url")
            if not url:
                continue

            # Детальная карточка
            try:
                detail = parse_tender_detail(url)
                t["organizer_bin"] = detail.get("organizer_bin") or t.get(
                    "organizer_bin"
                )
                if detail.get("organizer_name_detail"):
                    t["organizer_name"] = detail["organizer_name_detail"]
                t["region"] = detail.get("region")
            except Exception as e:
                print(f"    [ERROR] Не удалось разобрать карточку {url}: {e}")

            all_tenders.append(t)

            # Протокол и победители
            if parse_protocol is not None:
                try:
                    protocol_url = url + "?tab=protocols"
                    print(f"    [PROTO] {protocol_url}")
                    protocol_data = parse_protocol(protocol_url)
                    winners = extract_winners_from_protocol(protocol_data)

                    for w in winners:
                        winner_records.append(
                            {
                                "winner_bin": w.get("winner_bin"),
                                "winner_name": w.get("winner_name"),
                                "win_price": w.get("win_price"),
                                "announce_number": t.get("announce_number"),
                                "tender_amount": t.get("amount"),
                                "customer_bin": t.get("organizer_bin"),
                                "customer_name": t.get("organizer_name"),
                                "region": t.get("region"),
                            }
                        )
                except Exception as e:
                    print(f"    [ERROR] parse_protocol для {url}: {e}")

            # пауза, чтобы сильно не душить портал
            time.sleep(0.5)

        time.sleep(1.0)

    print(f"[INFO] Найдено тендеров: {len(all_tenders)}")

    # ---------- Сохраняем tender_history ----------
    print(f"[INFO] Записываю {OUTPUT_TENDER_HISTORY}")
    with OUTPUT_TENDER_HISTORY.open("w", encoding="utf-8") as f:
        json.dump(all_tenders, f, ensure_ascii=False, indent=2)

    # ---------- Строим и сохраняем customer_profiles ----------
    profiles = build_customer_profiles(all_tenders)
    profiles_list = list(profiles.values())
    print(f"[INFO] Профилей заказчиков: {len(profiles_list)}")

    print(f"[INFO] Записываю {OUTPUT_CUSTOMER_PROFILES}")
    with OUTPUT_CUSTOMER_PROFILES.open("w", encoding="utf-8") as f:
        json.dump(profiles_list, f, ensure_ascii=False, indent=2)

    # ---------- Строим и сохраняем winner_history ----------
    if not winner_records:
        print("[WARN] winner_records пуст — либо parse_protocol не импортировался, либо ничего не вернул.")
        winners_profiles = {}
    else:
        winners_profiles = build_winner_history(winner_records)

    winners_list = list(winners_profiles.values())
    print(f"[INFO] Профилей победителей: {len(winners_list)}")

    print(f"[INFO] Записываю {OUTPUT_WINNER_HISTORY}")
    with OUTPUT_WINNER_HISTORY.open("w", encoding="utf-8") as f:
        json.dump(winners_list, f, ensure_ascii=False, indent=2)

    print("[DONE] Готово. JSON-файлы обновлены.")


if __name__ == "__main__":
    main()