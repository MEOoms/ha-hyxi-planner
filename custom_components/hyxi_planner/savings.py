"""Werkelijke besparing door de batterij.

Elke meting van de netmeter telt de kosten van dat stukje tijd twee keer:

- echt: wat er werkelijk van of naar het net ging;
- zonder batterij: wat er van of naar het net was gegaan als de batterij
  niets had gedaan. Dat is het echte netvermogen plus wat de batterij
  leverde (ontladen) of min wat ze opnam (laden).

Beide met de inkoop- en terugleverprijs van dat kwartier. Het verschil is de
besparing. Laadverliezen tellen dus vanzelf mee. Niet meegeteld: de waarde
van de energie die aan het eind van de dag nog in de batterij zit (laden
vandaag voor morgen telt vandaag als kosten, morgen als besparing).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

# Een gat in de metingen langer dan dit telt niet mee (bijvoorbeeld na een herstart).
MAX_GAP_S = 120


def grid_cost_eur(grid_w: float, buy: float, sell: float, seconds: float) -> float:
    """Kosten van een netvermogen (W, + afname) gedurende `seconds`."""
    kwh = grid_w * seconds / 3_600_000
    return kwh * buy if kwh >= 0 else kwh * sell


@dataclass
class SavingsState:
    """Tellerstanden die bewaard blijven over herstarts."""

    day: date
    today_eur: float = 0.0
    total_eur: float = 0.0
    since: datetime | None = None

    def as_dict(self) -> dict:
        return {
            "day": self.day.isoformat(),
            "today_eur": self.today_eur,
            "total_eur": self.total_eur,
            "since": self.since.isoformat() if self.since else None,
        }

    @classmethod
    def from_dict(cls, data: dict, today: date) -> SavingsState:
        try:
            day = date.fromisoformat(data["day"])
            since = datetime.fromisoformat(data["since"]) if data.get("since") else None
            state = cls(
                day=day,
                today_eur=float(data.get("today_eur", 0.0)),
                total_eur=float(data.get("total_eur", 0.0)),
                since=since,
            )
        except (KeyError, TypeError, ValueError):
            return cls(day=today)
        if state.day != today:
            state.day = today
            state.today_eur = 0.0
        return state


class SavingsTracker:
    """Telt de besparing op uit losse metingen."""

    def __init__(self, state: SavingsState) -> None:
        self.state = state
        self._last: tuple[float, float, float, float, float] | None = None
        # (tijd s, netvermogen W, batterijvermogen W (+ ontladen), inkoop, teruglevering)

    def roll_day(self, today: date) -> None:
        """Nieuwe dag: de dagteller terug naar 0."""
        if self.state.day != today:
            self.state.day = today
            self.state.today_eur = 0.0

    def reset_total(self, now: datetime) -> None:
        """Begin de totale teller opnieuw, vanaf nu."""
        self.state.total_eur = 0.0
        self.state.since = now

    def add_sample(
        self,
        t_s: float,
        grid_w: float | None,
        battery_w: float | None,
        buy: float | None,
        sell: float | None,
        now: datetime,
    ) -> float:
        """Verwerk een meting; geeft de besparing van het afgelopen stukje (EUR).

        Het stukje tussen de vorige en deze meting telt met de waarden van de
        vorige meting (die golden in dat stukje).
        """
        gained = 0.0
        last = self._last
        if last is not None:
            dt = t_s - last[0]
            if 0 < dt <= MAX_GAP_S:
                _t, g, b, p_buy, p_sell = last
                actual = grid_cost_eur(g, p_buy, p_sell, dt)
                without = grid_cost_eur(g + b, p_buy, p_sell, dt)
                gained = without - actual
                if self.state.since is None:
                    self.state.since = now
                self.state.today_eur += gained
                self.state.total_eur += gained
        if None in (grid_w, battery_w, buy, sell):
            self._last = None
        else:
            self._last = (t_s, grid_w, battery_w, buy, sell)  # type: ignore[assignment]
        return gained
