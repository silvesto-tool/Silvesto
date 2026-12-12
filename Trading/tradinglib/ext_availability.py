"""
Checks which optional extension modules are present on this installation.

Usage
-----
    from tradinglib.ext_availability import STRATEGY_ENGINE_AVAILABLE, PAPER_TRADING_AVAILABLE

These flags are True only when the relevant files exist in tradinglib/ext/.
asset_analyzer.py uses them to decide which pages appear in the sidebar.
"""

from pathlib import Path

_p = Path(__file__).parent / "ext"


def _has(*filenames: str) -> bool:
    """Return True when all given filenames exist inside the ext/ package directory."""
    return all((_p / f).exists() for f in filenames)


# Strategy Engine: Multi-Strategy + Strategy Finder
STRATEGY_ENGINE_AVAILABLE: bool = _has("multi_transaction.py", "asset_simulator.py")

# Paper / Live Trading
PAPER_TRADING_AVAILABLE: bool = _has("trading_page.py", "trading_bridge.py")

# Seasonality (yearly trend overlay)
SEASONALITY_AVAILABLE: bool = _has("seasonality.py")

# AI analysis (Groq/Gemini/Claude/Ollama client, trading tip, batch reports)
AI_AVAILABLE: bool = _has("ai_client.py")

# Scalable order basket, order staging job, broker tradability filter
ORDERS_AVAILABLE: bool = _has("scalable_orders.py")

# Live ticker: page, tick ingest (?stream=api), file download for the collector
LIVETICKER_AVAILABLE: bool = _has("live_ticker.py", "tick_ingest.py", "tick_stream.py")

# Index membership sync (admin)
INDEX_SYNC_AVAILABLE: bool = _has("index_sync_fn.py")
