from typing import Dict, Any
import random


def get_bin_insights(bin_: str) -> Dict[str, Any]:
    total_tenders = random.randint(50, 300)
    active_tenders = random.randint(0, 20)
    canceled_tenders = random.randint(0, 30)
    finished_tenders = max(total_tenders - active_tenders - canceled_tenders, 0)

    risk_score = random.randint(20, 95)

    top_winners = [
        {"name": "ТОО «Альфа»", "wins": 36, "volume": 900_000_000},
        {"name": "ТОО «Бета»", "wins": 22, "volume": 520_000_000},
    ]

    return {
        "bin": bin_,
        "legal": {
            "name": "ТОО «Пример Заказчик»",
            "address": "г. Астана, ул. Пример, 10",
            "oked": "46.90",
            "director": "Иванов И.И.",
            "region": "Астана",
        },
        "stats": {
            "total_tenders": total_tenders,
            "total_volume": 4_200_000_000,
            "active_tenders": active_tenders,
            "canceled_tenders": canceled_tenders,
            "finished_tenders": finished_tenders,
        },
        "winners": {
            "top": top_winners,
            "concentration_index": 0.78,
            "single_bid_share": 0.32,
        },
        "risk": {
            "overall": risk_score,
            "x1_competition": 0.63,
            "x3_single_bid": 0.81,
            "x4_repeat_winner": 0.89,
            "x6_price_anomaly": 0.74,
            "x10_affiliation": 0.67,
        },
        "flags": [
            "Высокая концентрация победителей",
            "Частые тендеры с одним участником",
        ],
    }
