"""Компактное окно с ключевыми показателями портфеля.

Окно (по умолчанию 70x48 мм — внешний размер, с учётом рамки и заголовка)
в правом нижнем углу экрана. Три показателя, кнопка ручного обновления
и таймер до следующего автообновления. Данные обновляются каждые
10 минут в фоновом потоке, поэтому интерфейс не подвисает во время
запросов к API.

Запуск из корня репозитория (нужен .env с INVEST_TOKEN):
    python run.py
"""

from __future__ import annotations

import ctypes
import queue
import sys
import threading
import time
import tkinter as tk
from ctypes import wintypes
from decimal import Decimal
from tkinter import font as tkfont

from invest_sdk.bootstrap import create_client
from main import _get_price_change, load_token

WIDTH_MM = 70
HEIGHT_MM = 48
REFRESH_MS = 5 * 60 * 1000
POLL_MS = 200
TIMER_MS = 500
MARGIN_PX = -5  # отступ от краёв рабочей области экрана

BG = "#1e1e1e"
LABEL_FG = "#9aa0a6"
VALUE_FG = "#f1f3f4"
POSITIVE = "#4caf50"
NEGATIVE = "#ef5350"
BUTTON_BG = "#2f2f2f"
BUTTON_BG_HOVER = "#3d3d3d"
BUTTON_SIZE = 26


def _enable_dpi_awareness() -> None:
    """Включить DPI-awareness, иначе Tk рисует окно не в реальных миллиметрах."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass


def _system_dpi(root: tk.Tk) -> float:
    if sys.platform == "win32":
        try:
            dpi = ctypes.windll.user32.GetDpiForSystem()
            if dpi:
                return float(dpi)
        except (AttributeError, OSError):
            pass
    try:
        return float(root.winfo_fpixels("1i"))
    except tk.TclError:
        return 96.0


def _mm_to_px(mm: float, dpi: float) -> int:
    return round(mm / 25.4 * dpi)


SPI_GETWORKAREA = 0x0030


def _work_area(root: tk.Tk) -> tuple[int, int, int, int]:
    """Рабочая область экрана (без панели задач): left, top, right, bottom."""
    if sys.platform == "win32":
        try:
            rect = wintypes.RECT()
            ok = ctypes.windll.user32.SystemParametersInfoW(
                SPI_GETWORKAREA, 0, ctypes.byref(rect), 0
            )
            if ok:
                return rect.left, rect.top, rect.right, rect.bottom
        except (AttributeError, OSError):
            pass
    return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()


def _fmt_money(value: Decimal) -> str:
    return f"{value:,.2f} ₽".replace(",", " ")


def _fmt_signed(value: Decimal) -> str:
    return f"{value:+,.2f} ₽".replace(",", " ")


def _fmt_index(value: float, change: float) -> str:
    return f"{value:,.0f} ({change:+.2f}%)".replace(",", " ")


def _collect() -> dict[str, object]:
    """Собрать показатели: суммарная стоимость, доход за день, МосБиржа."""
    token = load_token()
    if not token:
        raise RuntimeError(
            "INVEST_TOKEN не найден (.env или переменная окружения)"
        )

    with create_client(token, cache_ttl=30) as client:
        total = Decimal("0")
        daily = Decimal("0")
        for acc in client.get_accounts():
            if acc.type not in (
                "ACCOUNT_TYPE_TINKOFF",
                "ACCOUNT_TYPE_TINKOFF_IIS",
            ):
                continue
            summary = client.portfolio_summary(acc.id)
            total += summary.total_value
            daily += sum(
                (pos.daily_yield for pos in client.get_portfolio(acc.id).positions),
                Decimal("0"),
            )

        # Тот же расчёт, что и в main.py, чтобы цифры совпадали с консолью.
        moex, moex_change = _get_price_change(
            client._sdk, "IMOEXF", "SPBFUT"
        )

    return {
        "total": total,
        "daily": daily,
        "moex": moex,
        "moex_change": moex_change,
    }


class PortfolioWindow:
    """Окно-виджет: три показателя, кнопка обновления и таймер."""

    def __init__(self, root: tk.Tk) -> None:
        self._root = root
        self._queue: queue.Queue[
            tuple[dict[str, object] | None, Exception | None]
        ] = queue.Queue()
        self._busy = False
        self._after_id: str | None = None
        self._poll_id: str | None = None
        self._tick_id: str | None = None
        self._deadline = 0.0
        self._build()
        self._root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._poll_id = self._root.after(POLL_MS, self._poll)
        self._tick_id = self._root.after(TIMER_MS, self._tick)
        self._root.after(0, self.refresh)

    def _build(self) -> None:
        root = self._root
        root.title("Портфель")
        root.configure(bg=BG)
        root.resizable(False, False)
        root.attributes("-topmost", True)
        root.bind("<Escape>", lambda _event: self._on_close())
        root.bind("<F5>", lambda _event: self.refresh())

        self._label_font = tkfont.Font(family="Segoe UI", size=10)
        self._value_font = tkfont.Font(
            family="Segoe UI", size=10, weight="bold"
        )
        self._timer_font = tkfont.Font(family="Segoe UI", size=9)
        self._icon_font = tkfont.Font(family="Segoe UI Symbol", size=14)

        frame = tk.Frame(root, bg=BG)
        frame.place(relx=0.5, rely=0.5, anchor="center")
        self._frame = frame

        rows = (
            ("total", "Стоимость:"),
            ("daily", "Доход за день:"),
            ("moex", "МосБиржа:"),
        )
        self._values: dict[str, tk.Label] = {}
        for index, (key, text) in enumerate(rows):
            tk.Label(
                frame,
                text=text,
                font=self._label_font,
                fg=LABEL_FG,
                bg=BG,
                anchor="w",
            ).grid(row=index, column=0, sticky="w", padx=(0, 4), pady=2)
            value = tk.Label(
                frame,
                text="—",
                font=self._value_font,
                fg=VALUE_FG,
                bg=BG,
                anchor="w",
            )
            value.grid(row=index, column=1, sticky="w", pady=2)
            self._values[key] = value

        bottom = tk.Frame(frame, bg=BG)
        bottom.grid(
            row=len(rows), column=0, columnspan=2, sticky="we", pady=(6, 0)
        )
        bottom.columnconfigure(1, weight=1)

        self._button = tk.Canvas(
            bottom,
            width=BUTTON_SIZE,
            height=BUTTON_SIZE,
            bg=BUTTON_BG,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self._button.grid(row=0, column=0)
        self._icon = self._button.create_text(
            BUTTON_SIZE / 2,
            BUTTON_SIZE / 2,
            text="⟳",
            font=self._icon_font,
            fill=VALUE_FG,
        )
        self._button.bind("<Button-1>", lambda _event: self.refresh())
        self._button.bind("<Enter>", lambda _event: self._button.configure(bg=BUTTON_BG_HOVER))
        self._button.bind("<Leave>", lambda _event: self._button.configure(bg=BUTTON_BG))

        self._timer_label = tk.Label(
            bottom,
            text="До обновления: --:--",
            font=self._timer_font,
            fg=LABEL_FG,
            bg=BG,
            anchor="e",
        )
        self._timer_label.grid(row=0, column=1, sticky="e")

        self._set_geometry()

    def _set_geometry(self) -> None:
        """Внешний размер окна WIDTH_MM x HEIGHT_MM, старт в правом нижнем углу."""
        root = self._root
        dpi = _system_dpi(root)
        width = _mm_to_px(WIDTH_MM, dpi)
        height = _mm_to_px(HEIGHT_MM, dpi)
        left, top, right, bottom = _work_area(root)
        x = max(left, right - width - MARGIN_PX)
        y = max(top, bottom - height - MARGIN_PX)
        root.geometry(f"{width}x{height}+{x}+{y}")

        if sys.platform != "win32":
            return

        root.update_idletasks()
        root.update()
        # winfo_geometry задаёт клиентскую область; вычитаем рамку и заголовок,
        # чтобы снаружи окно было ровно WIDTH_MM x HEIGHT_MM. Левый верхний
        # угол при этом остаётся на месте, поэтому правый нижний край
        # сохраняет отступ.
        border_left = root.winfo_rootx() - root.winfo_x()
        title_height = root.winfo_rooty() - root.winfo_y()
        client_width = max(120, width - 2 * border_left)
        client_height = max(80, height - title_height - border_left)
        root.geometry(f"{client_width}x{client_height}+{x}+{y}")

    def _fit_fonts(self) -> None:
        """Уменьшить шрифты, если значения не помещаются в окно."""
        root = self._root
        root.update_idletasks()
        available_width = root.winfo_width() - 10
        available_height = root.winfo_height() - 10
        for _ in range(8):
            self._frame.update_idletasks()
            fits = (
                self._frame.winfo_reqwidth() <= available_width
                and self._frame.winfo_reqheight() <= available_height
            )
            if fits:
                return
            self._label_font.configure(
                size=max(6, int(self._label_font.cget("size")) - 1)
            )
            self._value_font.configure(
                size=max(6, int(self._value_font.cget("size")) - 1)
            )

    def refresh(self) -> None:
        """Запустить фоновое обновление и заново отсчитать 10 минут."""
        if not self._busy:
            self._busy = True
            self._button.itemconfigure(self._icon, fill=LABEL_FG)
            threading.Thread(target=self._worker, daemon=True).start()
        self._schedule_next()

    def _schedule_next(self) -> None:
        if self._after_id is not None:
            self._root.after_cancel(self._after_id)
        self._after_id = self._root.after(REFRESH_MS, self.refresh)
        self._deadline = time.monotonic() + REFRESH_MS / 1000
        self._update_timer()

    def _tick(self) -> None:
        self._update_timer()
        self._tick_id = self._root.after(TIMER_MS, self._tick)

    def _update_timer(self) -> None:
        """Показать, сколько минут и секунд осталось до автообновления."""
        if not self._deadline:
            return
        left = max(0, int(round(self._deadline - time.monotonic())))
        self._timer_label.configure(
            text=f"До обновления: {left // 60:02d}:{left % 60:02d}"
        )

    def _on_close(self) -> None:
        for name in ("_poll_id", "_tick_id", "_after_id"):
            after_id = getattr(self, name)
            if after_id is not None:
                try:
                    self._root.after_cancel(after_id)
                except tk.TclError:
                    pass
                setattr(self, name, None)
        self._root.destroy()

    def _worker(self) -> None:
        try:
            self._queue.put((_collect(), None))
        except Exception as exc:  # noqa: BLE001 — окно не должно падать
            self._queue.put((None, exc))

    def _poll(self) -> None:
        try:
            while True:
                data, error = self._queue.get_nowait()
                self._apply(data, error)
        except queue.Empty:
            pass
        self._poll_id = self._root.after(POLL_MS, self._poll)

    def _apply(
        self,
        data: dict[str, object] | None,
        error: Exception | None,
    ) -> None:
        self._busy = False
        self._button.itemconfigure(self._icon, fill=VALUE_FG)

        if error is not None or data is None:
            print(f"Ошибка обновления: {error}", file=sys.stderr)
            for label in self._values.values():
                label.configure(text="—", fg=VALUE_FG)
            return

        total = data["total"]
        daily = data["daily"]
        moex = data["moex"]
        moex_change = data["moex_change"]

        assert isinstance(total, Decimal)
        assert isinstance(daily, Decimal)
        self._values["total"].configure(text=_fmt_money(total), fg=VALUE_FG)
        self._values["daily"].configure(
            text=_fmt_signed(daily),
            fg=POSITIVE if daily >= 0 else NEGATIVE,
        )

        if moex is None or moex_change is None:
            self._values["moex"].configure(text="—", fg=VALUE_FG)
        else:
            assert isinstance(moex, float)
            assert isinstance(moex_change, float)
            self._values["moex"].configure(
                text=_fmt_index(moex, moex_change),
                fg=POSITIVE if moex_change >= 0 else NEGATIVE,
            )

        self._fit_fonts()


def main() -> None:
    _enable_dpi_awareness()
    root = tk.Tk()
    PortfolioWindow(root)
    root.mainloop()


if __name__ == "__main__":
    main()
