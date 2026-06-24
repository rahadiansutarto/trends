"""Data analysis stage for Open Claw Agent."""

from core.analysis.generalizer import GeneralizedProduct, generalize_products
from core.analysis.signal_detector import Signal, SignalType, TrendSignals, detect_signals
from core.analysis.strategist import StrategyReport, generate_strategy

__all__ = [
    "GeneralizedProduct",
    "Signal",
    "SignalType",
    "StrategyReport",
    "TrendSignals",
    "detect_signals",
    "generalize_products",
    "generate_strategy",
]
