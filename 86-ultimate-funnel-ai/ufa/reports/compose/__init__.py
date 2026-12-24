"""F48 Weekly and monthly report. The composer is behind the Reports interface (interfaces.py)."""
from .composer import ReportComposer
from .periods import (local_range, month_pair, next_monday_run, previous_comparison, previous_week,
                      scheduled_windows, week_period, month_period)

__all__ = ["ReportComposer", "local_range", "month_pair", "next_monday_run", "previous_comparison",
           "previous_week", "scheduled_windows", "week_period", "month_period"]
