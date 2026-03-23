"""Per-tool payload definitions. Deterministic, realistic values."""

from __future__ import annotations

from typing import TypedDict


class ToolPayloadConfig(TypedDict):
    tier_hypothesis: str
    payloads: list[dict[str, object]]


POC_TOOLS: dict[str, ToolPayloadConfig] = {
    # --- LIGHT (hypothesis) ---
    "math-mcp/add": {
        "tier_hypothesis": "light",
        "payloads": [
            {"firstNumber": 42, "secondNumber": 58},
            {"firstNumber": 3.14159, "secondNumber": 2.71828},
            {"firstNumber": -100, "secondNumber": 100},
            {"firstNumber": 0, "secondNumber": 0},
            {"firstNumber": 999999, "secondNumber": 1},
        ],
    },
    "fruityvice-mcp/get_fruit": {
        "tier_hypothesis": "light",
        "payloads": [
            {"name": "banana"},
            {"name": "apple"},
            {"name": "strawberry"},
            {"name": "mango"},
            {"name": "kiwi"},
        ],
    },
    "weather_mcp/get_current_weather": {
        "tier_hypothesis": "light",
        "payloads": [
            {"city": "Detroit"},
            {"city": "New York"},
            {"city": "London"},
            {"city": "Tokyo"},
            {"city": "Sydney"},
        ],
    },
    # --- MEDIUM (hypothesis) ---
    "mcp-server-nationalparks/search_parks": {
        "tier_hypothesis": "medium",
        "payloads": [
            {"query": "Yellowstone"},
            {"query": "Grand Canyon"},
            {"query": "Yosemite"},
            {"query": "Zion"},
            {"query": "Glacier"},
        ],
    },
    "wikipedia-mcp/search_articles": {
        "tier_hypothesis": "medium",
        "payloads": [
            {"query": "machine learning"},
            {"query": "quantum computing"},
            {"query": "renewable energy"},
            {"query": "blockchain technology"},
            {"query": "climate change"},
        ],
    },
    "okx-mcp/get_ticker": {
        "tier_hypothesis": "medium",
        "payloads": [
            {"symbol": "BTC-USDT"},
            {"symbol": "ETH-USDT"},
            {"symbol": "SOL-USDT"},
            {"symbol": "XRP-USDT"},
            {"symbol": "DOGE-USDT"},
        ],
    },
    "huggingface-mcp-server/search_models": {
        "tier_hypothesis": "medium",
        "payloads": [
            {"query": "text-generation"},
            {"query": "image-classification"},
            {"query": "speech-recognition"},
            {"query": "translation"},
            {"query": "summarization"},
        ],
    },
    # --- HEAVY (hypothesis) ---
    "paper-search-mcp/search_papers": {
        "tier_hypothesis": "heavy",
        "payloads": [
            {"query": "transformer attention mechanism", "limit": 20},
            {"query": "reinforcement learning robotics", "limit": 20},
            {"query": "federated learning privacy", "limit": 20},
            {"query": "graph neural networks", "limit": 20},
            {"query": "large language model alignment", "limit": 20},
        ],
    },
    "nasa-mcp/get_apod": {
        "tier_hypothesis": "heavy",
        "payloads": [
            {"count": 5},
            {"count": 10},
            {"count": 3},
            {"count": 7},
            {"count": 1},
        ],
    },
    "biomcp/search_trials": {
        "tier_hypothesis": "heavy",
        "payloads": [
            {"query": "cancer immunotherapy"},
            {"query": "diabetes treatment"},
            {"query": "alzheimer prevention"},
            {"query": "COVID antiviral"},
            {"query": "gene therapy"},
        ],
    },
}
