from textual.app import ComposeResult
from textual.containers import Container
from textual.widget import Widget
from textual.widgets import Static

from db.database import get_session
from db.models import Entity


class DashboardPanel(Widget):
    DEFAULT_CSS = """
    DashboardPanel {
        layout: grid;
        grid-size: 2 3;
        grid-gutter: 1 2;
        padding: 2;
    }
    DashboardPanel .stat-box {
        border: solid $primary;
        padding: 1 2;
        height: 7;
        content-align: center middle;
        layout: vertical;
    }
    DashboardPanel .stat-number {
        text-style: bold;
        text-align: center;
        color: $success;
    }
    DashboardPanel .stat-label {
        text-align: center;
        color: $text-muted;
    }
    DashboardPanel .stat-warning .stat-number { color: $warning; }
    DashboardPanel .stat-error   .stat-number { color: $error;   }
    DashboardPanel .stat-success .stat-number { color: $success; }
    """

    def compose(self) -> ComposeResult:
        counts = self._get_counts()
        stats = [
            ("Pending Review", counts["pending"],     "stat-box"),
            ("Flagged",        counts["flagged"],      "stat-box stat-warning"),
            ("Reported",       counts["reported"],     "stat-box stat-warning"),
            ("Taken Down",     counts["taken_down"],   "stat-box stat-success"),
            ("Still Active",   counts["still_active"], "stat-box stat-error"),
            ("Dismissed",      counts["dismissed"],    "stat-box"),
        ]
        for label, value, css_class in stats:
            yield Container(
                Static(str(value), classes="stat-number"),
                Static(label,      classes="stat-label"),
                classes=css_class,
            )

    @staticmethod
    def _get_counts() -> dict:
        statuses = ["pending", "flagged", "reported", "taken_down", "still_active", "dismissed"]
        counts = {s: 0 for s in statuses}
        try:
            with get_session() as session:
                for status in statuses:
                    counts[status] = session.query(Entity).filter_by(status=status).count()
        except Exception:
            pass
        return counts
