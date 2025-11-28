from typing import Dict, Any
import random


def search_tenders_by_query(query: str) -> Dict[str, Any]:
    count = random.randint(20, 150)
    high_risk = random.randint(5, 30)

    return {
        "query": query,
        "stats": {
            "total_tenders": count,
            "total_volume": 18_400_000_000,
            "avg_risk": 61,
            "high_risk_count": high_risk,
        },
        "flags": [
            "20% тендеров с одним участником",
            "10% с аномальной ценой",
        ],
        "top_risky_tenders": [
            {
                "id": "2025-000111",
                "customer": "ТОО «АстанаСтрой»",
                "amount": 350_000_000,
                "risk": 92,
            },
            {
                "id": "2025-000112",
                "customer": "ТОО «МедТехСнаб»",
                "amount": 95_000_000,
                "risk": 88,
            },
        ],
    }
