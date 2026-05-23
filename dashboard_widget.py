"""
dashboard_widget.py
PCB Defect Detection System — Dashboard UI (Section 4)
Responsible: Section 4 (Database & Dashboard)

PyQt6 dashboard widget that displays:
  - Summary metric cards (total scanned, faulty count, defect rate, avg inference ms)
  - Daily defect bar chart  (using matplotlib embedded in Qt)
  - Defect type pie chart
  - Weekly trend line chart
  - Live detection log table

Usage (standalone test):
    python dashboard_widget.py

Usage (embed inside main app):
    from dashboard_widget import DashboardWidget
    tab_bar.addTab(DashboardWidget(parent=self), "Dashboard")
"""

import sys
from datetime import date, timedelta

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QColor, QFont
from PyQt6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QFrame, QComboBox, QTableWidget, QTableWidgetItem,
    QHeaderView, QSizePolicy, QScrollArea, QGridLayout,
    QAbstractItemView,
)

# Matplotlib embedded in Qt
import matplotlib
matplotlib.use("QtAgg")
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure

import database as db


# ---------------------------------------------------------------------------
# Colour palette (matches dashboard HTML)
# ---------------------------------------------------------------------------
C_BLUE   = "#378ADD"
C_RED    = "#E24B4A"
C_AMBER  = "#EF9F27"
C_GREEN  = "#639922"
C_GRAY   = "#888780"
C_PURPLE = "#7F77DD"
PIE_COLORS = [C_RED, C_BLUE, C_AMBER, C_GREEN, C_GRAY]

BG_PRIMARY   = "#FFFFFF"
BG_SECONDARY = "#F4F4F2"
TEXT_PRIMARY  = "#1A1A1A"
TEXT_MUTED    = "#6B6B68"
BORDER        = "#E0DFD8"


# ---------------------------------------------------------------------------
# Reusable sub-widgets
# ---------------------------------------------------------------------------

class MetricCard(QFrame):
    """A single KPI card: icon label + big number + subtitle."""

    def __init__(self, icon: str, label: str, value: str,
                 subtitle: str = "", value_color: str = TEXT_PRIMARY,
                 parent=None):
        super().__init__(parent)
        self.setObjectName("MetricCard")
        self.setStyleSheet(f"""
            #MetricCard {{
                background: {BG_SECONDARY};
                border-radius: 8px;
                padding: 4px;
            }}
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(4)

        top = QLabel(f"{icon}  {label}")
        top.setFont(QFont("Segoe UI", 10))
        top.setStyleSheet(f"color: {TEXT_MUTED};")

        self._val_label = QLabel(value)
        self._val_label.setFont(QFont("Segoe UI", 22, QFont.Weight.Medium))
        self._val_label.setStyleSheet(f"color: {value_color};")

        self._sub_label = QLabel(subtitle)
        self._sub_label.setFont(QFont("Segoe UI", 9))
        self._sub_label.setStyleSheet(f"color: {TEXT_MUTED};")

        layout.addWidget(top)
        layout.addWidget(self._val_label)
        layout.addWidget(self._sub_label)

    def update_value(self, value: str, subtitle: str = "") -> None:
        self._val_label.setText(value)
        if subtitle:
            self._sub_label.setText(subtitle)


class MplCanvas(FigureCanvas):
    """Thin wrapper around a matplotlib Figure for embedding in Qt."""

    def __init__(self, width=5, height=3, dpi=100):
        self.fig = Figure(figsize=(width, height), dpi=dpi,
                          facecolor=BG_PRIMARY, tight_layout=True)
        self.ax = self.fig.add_subplot(111)
        self.ax.set_facecolor(BG_PRIMARY)
        super().__init__(self.fig)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Expanding)

    def clear(self):
        self.ax.clear()
        self.ax.set_facecolor(BG_PRIMARY)


# ---------------------------------------------------------------------------
# Main dashboard widget
# ---------------------------------------------------------------------------

class DashboardWidget(QWidget):
    """
    Full dashboard panel.
    Drop this into any QTabWidget or QMainWindow central widget.
    """

    REFRESH_INTERVAL_MS = 5_000   # auto-refresh every 5 s

    def __init__(self, parent=None):
        super().__init__(parent)
        db.init_db()
        self._build_ui()
        self.refresh_all()

        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh_all)
        self._timer.start(self.REFRESH_INTERVAL_MS)

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(14)

        # ── Top bar ──────────────────────────────────────────────────
        top_bar = QHBoxLayout()
        title = QLabel("PCB Defect Detection — Dashboard")
        title.setFont(QFont("Segoe UI", 15, QFont.Weight.Medium))
        title.setStyleSheet(f"color: {TEXT_PRIMARY};")

        self._live_label = QLabel("● LIVE")
        self._live_label.setFont(QFont("Segoe UI", 10))
        self._live_label.setStyleSheet(
            f"color: {C_GREEN}; background: #EAF3DE; "
            "border-radius: 10px; padding: 2px 10px;"
        )

        self._range_combo = QComboBox()
        self._range_combo.addItems(["Today", "This Week", "This Month"])
        self._range_combo.setCurrentIndex(1)
        self._range_combo.currentIndexChanged.connect(self.refresh_metrics)
        self._range_combo.setFixedWidth(130)

        top_bar.addWidget(title)
        top_bar.addWidget(self._live_label)
        top_bar.addStretch()
        top_bar.addWidget(QLabel("Range:"))
        top_bar.addWidget(self._range_combo)
        root.addLayout(top_bar)

        # ── Metric cards ─────────────────────────────────────────────
        cards_row = QGridLayout()
        cards_row.setSpacing(10)

        self._card_scanned  = MetricCard("🔍", "Total Scanned",    "—")
        self._card_faulty   = MetricCard("⚠️", "Faulty PCBs",      "—",
                                         value_color=C_RED)
        self._card_rate     = MetricCard("📊", "Defect Rate",       "—")
        self._card_inf      = MetricCard("⚡", "Avg Inference",     "—")

        for i, card in enumerate([self._card_scanned, self._card_faulty,
                                   self._card_rate,    self._card_inf]):
            cards_row.addWidget(card, 0, i)
        root.addLayout(cards_row)

        # ── Charts row ───────────────────────────────────────────────
        charts_row = QHBoxLayout()
        charts_row.setSpacing(12)

        # Bar chart — daily defects
        bar_frame = self._make_chart_frame("Daily Defect Count (last 7 days)")
        self._bar_canvas = MplCanvas(width=5, height=2.8)
        bar_frame.layout().addWidget(self._bar_canvas)
        charts_row.addWidget(bar_frame, stretch=3)

        # Pie chart — defect type distribution
        pie_frame = self._make_chart_frame("Defect Type Distribution")
        self._pie_canvas = MplCanvas(width=3.5, height=2.8)
        pie_frame.layout().addWidget(self._pie_canvas)
        charts_row.addWidget(pie_frame, stretch=2)

        root.addLayout(charts_row)

        # Line chart — weekly trend
        trend_frame = self._make_chart_frame("Weekly Trend — Scanned vs Faulty (last 4 weeks)")
        self._line_canvas = MplCanvas(width=10, height=2.5)
        trend_frame.layout().addWidget(self._line_canvas)
        root.addWidget(trend_frame)

        # ── Log table ────────────────────────────────────────────────
        log_frame = self._make_chart_frame("Recent Detection Log")
        self._log_table = self._build_log_table()
        log_frame.layout().addWidget(self._log_table)
        root.addWidget(log_frame)

    def _make_chart_frame(self, title: str) -> QFrame:
        frame = QFrame()
        frame.setStyleSheet(f"""
            QFrame {{
                background: {BG_PRIMARY};
                border: 0.5px solid {BORDER};
                border-radius: 10px;
            }}
        """)
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        lbl = QLabel(title.upper())
        lbl.setFont(QFont("Segoe UI", 9, QFont.Weight.Medium))
        lbl.setStyleSheet(f"color: {TEXT_MUTED}; letter-spacing: 0.8px;")
        layout.addWidget(lbl)
        return frame

    def _build_log_table(self) -> QTableWidget:
        cols = ["ID", "Timestamp", "Defect Type", "Confidence",
                "BBox (x,y,w,h)", "Image Path", "Status"]
        t = QTableWidget(0, len(cols))
        t.setHorizontalHeaderLabels(cols)
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        t.setAlternatingRowColors(True)
        t.setMaximumHeight(240)
        t.verticalHeader().setVisible(False)
        t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        t.horizontalHeader().setStretchLastSection(True)
        t.setStyleSheet(f"""
            QTableWidget {{
                font-size: 12px;
                border: none;
                background: {BG_PRIMARY};
            }}
            QTableWidget::item {{ padding: 4px 8px; }}
            QHeaderView::section {{
                background: {BG_SECONDARY};
                font-size: 11px;
                font-weight: 600;
                padding: 4px 8px;
                border: none;
                border-bottom: 1px solid {BORDER};
                color: {TEXT_MUTED};
            }}
            QTableWidget::item:alternate {{ background: #FAFAF8; }}
        """)
        return t

    # ------------------------------------------------------------------
    # Data refresh
    # ------------------------------------------------------------------

    def refresh_all(self):
        self.refresh_metrics()
        self._refresh_bar_chart()
        self._refresh_pie_chart()
        self._refresh_line_chart()
        self._refresh_log_table()

    def refresh_metrics(self):
        idx = self._range_combo.currentIndex()
        if idx == 0:
            data = db.get_daily_stats()
            scanned = data["total_scanned"]
            faulty  = data["total_faulty"]
            rate    = data["defect_rate"]
            avg_ms  = data["avg_inference_ms"]
        elif idx == 1:
            data = db.get_weekly_stats()
            scanned = data["total_scanned"]
            faulty  = data["total_faulty"]
            rate    = data["avg_defect_rate"]
            avg_ms  = data["avg_inference_ms"]
        else:
            today = date.today()
            data = db.get_monthly_summary(today.year, today.month)
            scanned = data["total_scanned"]
            faulty  = data["total_faulty"]
            rate    = data["defect_rate"]
            avg_ms  = 0.0

        self._card_scanned.update_value(f"{scanned:,}")
        self._card_faulty.update_value(f"{faulty:,}")
        self._card_rate.update_value(f"{rate:.1f}%",
            "Target < 10%" if rate > 10 else "Within target ✓")
        self._card_inf.update_value(f"{avg_ms:.1f} ms")

    def _refresh_bar_chart(self):
        series = db.get_daily_series(days=7)
        labels = []
        values = []
        for s in series:
            d = date.fromisoformat(s["date"])
            labels.append(d.strftime("%a"))
            values.append(s["total_faulty"])

        canvas = self._bar_canvas
        canvas.clear()
        ax = canvas.ax

        bars = ax.bar(labels, values, color=C_BLUE, zorder=2, width=0.55)
        for bar, v in zip(bars, values):
            if v:
                ax.text(bar.get_x() + bar.get_width() / 2,
                        bar.get_height() + 0.3,
                        str(v), ha="center", va="bottom",
                        fontsize=9, color=TEXT_PRIMARY)

        ax.set_ylabel("Faulty PCBs", fontsize=9, color=TEXT_MUTED)
        ax.tick_params(colors=TEXT_MUTED, labelsize=9)
        ax.yaxis.set_tick_params(length=0)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        ax.spines["left"].set_color(BORDER)
        ax.spines["bottom"].set_color(BORDER)
        ax.yaxis.grid(True, color=BORDER, linewidth=0.6, zorder=0)
        ax.set_axisbelow(True)
        canvas.draw()

    def _refresh_pie_chart(self):
        dist = db.get_defect_type_distribution(days=7)
        labels = [r["defect_type"] for r in dist]
        sizes  = [r["count"] for r in dist]
        colors = PIE_COLORS[:len(labels)]

        canvas = self._pie_canvas
        canvas.clear()
        ax = canvas.ax

        if sizes:
            wedges, texts, autotexts = ax.pie(
                sizes, labels=None, colors=colors,
                autopct="%1.0f%%", startangle=90,
                wedgeprops={"linewidth": 1.5, "edgecolor": BG_PRIMARY},
                pctdistance=0.78,
            )
            for at in autotexts:
                at.set_fontsize(8)
                at.set_color("white")

            ax.legend(wedges, labels,
                      fontsize=8, loc="lower center",
                      bbox_to_anchor=(0.5, -0.18),
                      ncol=2, frameon=False,
                      labelcolor=TEXT_MUTED)
        else:
            ax.text(0.5, 0.5, "No data yet", ha="center", va="center",
                    transform=ax.transAxes, color=TEXT_MUTED)

        canvas.draw()

    def _refresh_line_chart(self):
        today = date.today()
        weeks = []
        for i in range(3, -1, -1):
            ws = today - timedelta(days=today.weekday() + 7 * i)
            weeks.append(db.get_weekly_stats(week_start=ws))

        x   = [f"W{i+1}" for i in range(4)]
        sc  = [w["total_scanned"] for w in weeks]
        fa  = [w["total_faulty"]  for w in weeks]

        canvas = self._line_canvas
        canvas.clear()
        ax = canvas.ax

        ax.plot(x, sc, marker="o", color=C_BLUE,  linewidth=2,
                markersize=5, label="Scanned")
        ax.plot(x, fa, marker="o", color=C_RED,   linewidth=2,
                linestyle="--", markersize=5, label="Faulty")

        ax.fill_between(x, sc, alpha=0.07, color=C_BLUE)
        ax.legend(fontsize=9, frameon=False, labelcolor=TEXT_MUTED)
        ax.tick_params(colors=TEXT_MUTED, labelsize=9)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        ax.spines["left"].set_color(BORDER)
        ax.spines["bottom"].set_color(BORDER)
        ax.yaxis.grid(True, color=BORDER, linewidth=0.6, zorder=0)
        ax.set_axisbelow(True)
        canvas.draw()

    def _refresh_log_table(self):
        logs = db.get_recent_logs(limit=30)
        t = self._log_table
        t.setRowCount(0)

        SEVERITY_COLOR = {
            "Short Circuit": ("#FCEBEB", "#A32D2D"),
            "Open Circuit":  ("#FCEBEB", "#A32D2D"),
            "Missing Hole":  ("#FAEEDA", "#854F0B"),
            "Spur":          ("#FAEEDA", "#854F0B"),
            "Excess Copper": ("#E6F1FB", "#185FA5"),
        }

        for row_data in logs:
            r = t.rowCount()
            t.insertRow(r)

            t.setItem(r, 0, QTableWidgetItem(str(row_data["id"])))
            t.setItem(r, 1, QTableWidgetItem(str(row_data["timestamp"])))

            dtype = row_data["defect_type"]
            type_item = QTableWidgetItem(dtype)
            bg, fg = SEVERITY_COLOR.get(dtype, (BG_PRIMARY, TEXT_PRIMARY))
            type_item.setBackground(QColor(bg))
            type_item.setForeground(QColor(fg))
            type_item.setFont(QFont("Segoe UI", 10, QFont.Weight.Medium))
            t.setItem(r, 2, type_item)

            conf = row_data["confidence"]
            conf_item = QTableWidgetItem(f"{conf*100:.0f}%")
            conf_item.setForeground(QColor(C_GREEN if conf >= 0.9 else C_AMBER))
            t.setItem(r, 3, conf_item)

            bbox_str = ""
            if row_data["bbox_x"] is not None:
                bbox_str = (f"{row_data['bbox_x']},{row_data['bbox_y']},"
                            f"{row_data['bbox_w']},{row_data['bbox_h']}")
            t.setItem(r, 4, QTableWidgetItem(bbox_str))
            t.setItem(r, 5, QTableWidgetItem(str(row_data["image_path"] or "")))

            status_item = QTableWidgetItem("DEFECTIVE")
            status_item.setBackground(QColor("#FCEBEB"))
            status_item.setForeground(QColor(C_RED))
            status_item.setFont(QFont("Segoe UI", 9, QFont.Weight.Medium))
            t.setItem(r, 6, status_item)

        t.scrollToTop()


# ---------------------------------------------------------------------------
# Standalone test — seeds dummy data then shows the window
# ---------------------------------------------------------------------------

def _seed_demo_data():
    """Insert sample records so the dashboard looks populated on first launch."""
    import random
    from datetime import datetime

    db.init_db()
    defects = ["Short Circuit", "Missing Hole", "Spur", "Excess Copper", "Open Circuit"]
    today = date.today()

    with db.get_connection() as conn:
        already = conn.execute("SELECT COUNT(*) FROM defect_logs").fetchone()[0]
        if already > 0:
            return   # don't double-seed

    for day_offset in range(7):
        d = today - timedelta(days=day_offset)
        scans   = random.randint(150, 220)
        faulty  = random.randint(15, 40)
        avg_ms  = round(random.uniform(28, 45), 1)

        for _ in range(faulty):
            dtype = random.choices(defects, weights=[38, 27, 18, 12, 5])[0]
            ts    = datetime.combine(d, datetime.min.time()).replace(
                hour=random.randint(7, 17),
                minute=random.randint(0, 59),
                second=random.randint(0, 59),
            )
            with db.get_connection() as conn:
                conn.execute(
                    """
                    INSERT INTO defect_logs
                        (timestamp, defect_type, confidence, bbox_x, bbox_y,
                         bbox_w, bbox_h, image_path, camera_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (ts.isoformat(sep=" "), dtype,
                     round(random.uniform(0.75, 0.99), 2),
                     random.randint(10, 400), random.randint(10, 300),
                     random.randint(30, 120),  random.randint(30, 100),
                     f"images/{d}/pcb_{random.randint(1000,9999)}.jpg",
                     1),
                )
                conn.commit()

        with db.get_connection() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO daily_stats
                    (date, total_scanned, total_faulty, defect_rate, avg_inference_ms)
                VALUES (?, ?, ?, ?, ?)
                """,
                (str(d), scans, faulty,
                 round(faulty / scans * 100, 2), avg_ms),
            )
            conn.commit()


if __name__ == "__main__":
    _seed_demo_data()
    app = QApplication(sys.argv)
    app.setStyle("Fusion")

    win = QScrollArea()
    win.setWindowTitle("PCB Defect Detection — Dashboard (Section 4 Demo)")
    win.setWidgetResizable(True)
    win.resize(1100, 820)

    dash = DashboardWidget()
    win.setWidget(dash)
    win.show()

    sys.exit(app.exec())
