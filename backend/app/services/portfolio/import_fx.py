"""Exchange rates for an import: the rate of each event's date, else the nearest earlier one."""

from decimal import Decimal

from app.core.money import to_decimal
from app.services.market.currency import get_cached_fx_rate, get_fx_rate, normalize_currency
from app.services.market.fx_history import DatedSeries, get_fx_history
from app.services.portfolio.errors import FxRateUnavailableError


class RateBook:
    """Converts amounts to the base currency. Loads each currency's history once."""

    def __init__(self, base: str) -> None:
        self.base = normalize_currency(base)[0]
        self._history: dict[str, DatedSeries] = {}
        self._current: dict[str, Decimal] = {}
        self._loaded: set[str] = set()
        self.approximate = 0  # conversions that had to use today's rate

    async def load(self, currencies: set[str]) -> None:
        for raw in sorted(currencies):
            ccy = normalize_currency(raw)[0]
            if ccy == self.base or ccy in self._loaded:
                continue
            self._loaded.add(ccy)
            data = await get_fx_history(ccy, self.base, "max")
            if data:
                self._history[ccy] = DatedSeries(data)
            rate = await get_fx_rate(ccy, self.base)
            if rate is None:
                rate = get_cached_fx_rate(ccy, self.base)
            if rate is not None:
                self._current[ccy] = to_decimal(rate)

    def to_base(self, amount: Decimal, currency: str, day: str) -> Decimal:
        """`amount` of `currency` in the base currency on `day` (ISO date)."""
        ccy = normalize_currency(currency)[0]
        if ccy == self.base:
            return amount
        series = self._history.get(ccy)
        rate = series.at(day)[0] if series else None
        if rate is None:
            rate = self._current.get(ccy)
            if rate is None:
                raise FxRateUnavailableError(ccy, self.base)
            self.approximate += 1
        return amount * rate
