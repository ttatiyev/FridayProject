from __future__ import annotations

from typing import Dict, Any, List
import os
import json

from .goszakup_parser import analyze_tender_by_url


# Хранилища для истории
STORAGE_WINNERS = "storage/winner_history.json"
STORAGE_TENDERS = "storage/tender_history.json"
STORAGE_CUSTOMERS = "storage/customer_profiles.json"


def load_json(path: str):
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_json(path: str, data: dict):
    folder = os.path.dirname(path)
    if folder and not os.path.exists(folder):
        os.makedirs(folder, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def normalize_fio(fio: str) -> str:
    fio = fio or ""
    fio = fio.replace(".", " ").lower()
    fio = " ".join(fio.split())
    return fio


def fio_tokens(fio: str) -> List[str]:
    return [t for t in normalize_fio(fio).split(" ") if t]


def fio_similarity(f1: str, f2: str) -> float:
    """Грубое сходство ФИО по пересечению токенов."""
    t1 = fio_tokens(f1)
    t2 = fio_tokens(f2)
    if not t1 or not t2:
        return 0.0
    common = set(t1) & set(t2)
    return len(common) / max(len(set(t1)), len(set(t2)))


def compute_risk_scores(raw: Dict[str, Any]) -> Dict[str, Any]:
    """
    Расчёт X1–X10 с учётом:
    - конкуренции и single bid
    - повторных победителей (история)
    - непрозрачности бенефициаров
    - аномалий цен
    - доли отклонённых заявок
    - предметных/региональных рисков
    - дробления (через KATO/ОКЭД, если есть данные)
    - аффилированности (в т.ч. через совпадения ФИО бенефициаров)
    - DuPont-style риск-профиля заказчика (через историю)
    """
    participants: List[Dict[str, Any]] = raw.get("participants", [])
    bowners: List[Dict[str, Any]] = raw.get("beneficial_owners", [])
    tender: Dict[str, Any] = raw.get("tender", {})

    lot_name = (tender.get("lot_name") or "").lower()
    # Эти поля будем заполнять позже, когда начнём их парсить:
    customer_bin = tender.get("customer_bin") or "unknown"
    kato = tender.get("kato") or "unknown"
    oked = tender.get("oked") or "unknown"

    # Победитель
    winner = next((p for p in participants if p.get("is_winner")), None)
    wbin = winner.get("supplier_bin") if winner else None

    submitted = len(participants)
    admitted = sum(
        1
        for p in participants
        if "отклон" not in (p.get("application_status") or "").lower()
    )

    # ---------- X1: Конкуренция ----------
    if admitted <= 1:
        x1 = 1.0          # высокий риск – конкуренции нет
    elif admitted == 2:
        x1 = 0.6
    elif admitted == 3:
        x1 = 0.4
    else:
        x1 = 0.1          # много допущенных – риск низкий

    # Загрузка историй
    winner_history = load_json(STORAGE_WINNERS)
    tender_history = load_json(STORAGE_TENDERS)
    customer_profiles = load_json(STORAGE_CUSTOMERS)

    # ---------- X2: Несостоявшиеся / отменённые ----------
    # В этом MVP статус закупки не парсим, поэтому используем DuPont-профиль заказчика:
    cust_prof = customer_profiles.get(customer_bin, {})
    # Если в истории заказчика много "токсичных" тендеров — повышаем X2
    historical_risk = cust_prof.get("avg_risk", 0.0)  # 0..1
    x2 = historical_risk  # если истории нет — 0

    # ---------- X3: Single Bid ----------
    x3 = 1.0 if admitted == 1 else 0.0

    # ---------- X4: Повторяющийся победитель ----------
    if wbin:
        prev_wins = winner_history.get(wbin, 0)
        if prev_wins >= 5:
            x4 = 1.0
        elif prev_wins >= 3:
            x4 = 0.7
        elif prev_wins >= 2:
            x4 = 0.4
        elif prev_wins == 1:
            x4 = 0.2
        else:
            x4 = 0.1
    else:
        x4 = 0.0

    # ---------- X5: Прозрачность бенефициаров ----------
    suspicious_bo = 0
    if not bowners:
        x5 = 0.8
    else:
        for b in bowners:
            fio = (b.get("beneficial_owner_fio") or "").strip()
            doc_raw = (b.get("bo_document_raw") or "").lower()
            if len(fio) < 5:
                suspicious_bo += 1
            if "нет" in doc_raw or "отсутств" in doc_raw:
                suspicious_bo += 1
        x5 = min(1.0, suspicious_bo / max(1, len(bowners)))

    # ---------- X6: Ценовые аномалии ----------
    prices = [
        p.get("offered_price")
        for p in participants
        if p.get("offered_price") is not None
    ]
    if len(prices) >= 2:
        mn, mx = min(prices), max(prices)
        if mn <= 0:
            x6 = 0.0
        else:
            spread = (mx - mn) / mn
            if spread > 0.8:
                x6 = 1.0
            elif spread > 0.4:
                x6 = 0.6
            elif spread > 0.2:
                x6 = 0.3
            else:
                x6 = 0.1
    else:
        x6 = 0.0

    # ---------- X7: Флаги / отклонения ----------
    rejected_count = sum(
        1
        for p in participants
        if "отклон" in (p.get("application_status") or "").lower()
    )
    if submitted > 0:
        rej_rate = rejected_count / submitted
        x7 = min(1.0, rej_rate)
    else:
        x7 = 0.0

    # ---------- X8: Региональные / предметные риски ----------
    # Если ремонт/строительство — слегка повышаем риск
    if "ремонт" in lot_name or "строител" in lot_name:
        x8 = 0.5
    else:
        x8 = 0.2

    # ---------- X9: Дробление закупок через KATO/ОКЭД ----------
    # Сегментируем по (customer_bin, kato, oked, "первые слова лота")
    lot_segment = " ".join(lot_name.split()[:5])
    seg_key = f"{customer_bin}|{kato}|{oked}|{lot_segment}" if lot_segment else None

    similar_count = 0
    if seg_key:
        similar_count = tender_history.get(seg_key, 0)

    if similar_count >= 5:
        x9 = 1.0
    elif similar_count >= 3:
        x9 = 0.7
    elif similar_count >= 2:
        x9 = 0.4
    elif similar_count == 1:
        x9 = 0.2
    else:
        x9 = 0.0

    # ---------- X10: Аффилированность (2-й уровень) ----------
    # Уровень 1: повторяющиеся BIN участников
    bins = [p.get("supplier_bin") for p in participants if p.get("supplier_bin")]
    duplicates = len(bins) - len(set(bins))

    # Уровень 2: совпадения ФИО бенефициаров между разными компаниями
    owners_by_company = {}
    for b in bowners:
        comp_bin = b.get("winner_supplier_bin") or b.get("company_bin") or ""
        owners_by_company.setdefault(comp_bin, []).append(b)

    company_bins = [cb for cb in owners_by_company.keys() if cb]
    max_fio_aff = 0.0

    for i in range(len(company_bins)):
        for j in range(i + 1, len(company_bins)):
            owners1 = owners_by_company[company_bins[i]]
            owners2 = owners_by_company[company_bins[j]]
            for o1 in owners1:
                for o2 in owners2:
                    sim = fio_similarity(
                        o1.get("beneficial_owner_fio", ""),
                        o2.get("beneficial_owner_fio", ""),
                    )
                    if sim > max_fio_aff:
                        max_fio_aff = sim

    # Пока паспорт, адрес, телефон, email не распарсены структурно —
    # оставляем их как future work. Но архитектура готова.

    if duplicates >= 2 or max_fio_aff > 0.8:
        x10 = 1.0
    elif duplicates == 1 or max_fio_aff > 0.5:
        x10 = 0.6
    else:
        x10 = 0.1 if suspicious_bo > 0 else 0.0

    scores = {
        "x1_competition": x1,
        "x2_non_consisted": x2,
        "x3_single_bid": x3,
        "x4_repeat_winner": x4,
        "x5_bo_opaque": x5,
        "x6_price_anomaly": x6,
        "x7_flagged": x7,
        "x8_region": x8,
        "x9_amount": x9,
        "x10_affiliation": x10,
    }

    # ---------- Весовая модель (DuPont-style агрегирование) ----------
    WEIGHTS = {
        "x1_competition": 0.25,
        "x2_non_consisted": 0.05,
        "x3_single_bid": 0.20,
        "x4_repeat_winner": 0.10,
        "x5_bo_opaque": 0.10,
        "x6_price_anomaly": 0.10,
        "x7_flagged": 0.05,
        "x8_region": 0.05,
        "x9_amount": 0.05,
        "x10_affiliation": 0.15,
    }

    weighted_sum = 0.0
    for k, v in scores.items():
        w = WEIGHTS.get(k, 0.0)
        weighted_sum += w * v

    overall = round(weighted_sum * 100, 1)
    scores["overall"] = overall

    # ---------- Обновляем истории ----------
    # win history
    if wbin:
        winner_history[wbin] = winner_history.get(wbin, 0) + 1
        save_json(STORAGE_WINNERS, winner_history)

    # tender history (для дробления)
    if seg_key:
        tender_history[seg_key] = tender_history.get(seg_key, 0) + 1
        save_json(STORAGE_TENDERS, tender_history)

    # customer profile (DuPont-style)
    # Аггрегируем как средний риск по всем тендерам заказчика
    prof = customer_profiles.get(
        customer_bin, {"tenders": 0, "risk_sum": 0.0, "avg_risk": 0.0}
    )
    prof["tenders"] += 1
    prof["risk_sum"] += overall / 100.0
    prof["avg_risk"] = prof["risk_sum"] / prof["tenders"]
    customer_profiles[customer_bin] = prof
    save_json(STORAGE_CUSTOMERS, customer_profiles)

    return scores


def analyze_tender_url(url: str) -> Dict[str, Any]:
    """
    Главная функция, которую вызывает main.py, когда пользователь кидает ссылку на тендер.
    """
    base = analyze_tender_by_url(url)
    tender = {
        "id": base.get("tender_id"),
        "lot_id": base.get("lot_id"),
        "lot_name": base.get("lot_name"),
        "url": base.get("source", {}).get("url"),
        # customer_bin, kato, oked можно добавить здесь, когда начнём их парсить из протокола
    }

    full = {
        "tender": tender,
        "participants": base.get("participants", []),
        "beneficial_owners": base.get("beneficial_owners", []),
    }

    risk = compute_risk_scores(full)
    full["risk"] = risk
    return full