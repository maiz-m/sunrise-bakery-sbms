"""Small Tkinter helpers shared by every SBMS screen."""
import tkinter as tk
from datetime import date
from decimal import Decimal
from tkinter import font as tkfont, messagebox, ttk

import pymysql
from PIL import Image, ImageOps, ImageTk
from tkcalendar import Calendar

from auth import PermissionDenied
from db import ValidationError, show_qty

PAD = {"padx": 6, "pady": 4}


def db_error_message(e):
    """Plain-English text for the MySQL errors a user can actually cause or fix."""
    code, text = (e.args + ("",))[:2]
    column = text.split("'")[1].replace("_", " ") if "'" in text else "value"
    if code == 1406:
        return f"The {column} is too long. Please shorten it."
    if code == 1264:
        return f"The {column} is too large."
    if code == 1049:
        return "The SBMS database has not been set up yet. Run 'python seed.py' first."
    if isinstance(e, pymysql.err.OperationalError) and code >= 2000:  # client could not connect
        return "Cannot reach the database. Please check that MySQL is running."
    return f"Something went wrong with the database, so nothing was changed.\n\n{e}"


def run_action(func, *args, success=None, **kwargs):
    """Run a button action and turn any failure into a clear message. Returns the result or None."""
    try:
        result = func(*args, **kwargs)
    except ValidationError as e:
        messagebox.showwarning("Cannot complete", str(e))
    except PermissionDenied as e:
        messagebox.showerror("Access denied", str(e))
    except pymysql.err.DataError as e:  # the database refused a value too long or too large for its column
        messagebox.showwarning("Cannot complete", db_error_message(e))
    except pymysql.err.OperationalError as e:
        messagebox.showerror("Database error", db_error_message(e))
    except pymysql.err.IntegrityError:
        messagebox.showerror("Not saved", "This would duplicate an existing record or break a link to another record.")
    except pymysql.MySQLError as e:
        messagebox.showerror("Database error", f"Something went wrong with the database, so nothing was changed.\n\n{e}")
    else:
        if success:
            messagebox.showinfo("Done", success)
        return result
    return None


def make_table(parent, columns, height=12):
    """A Treeview with a vertical scrollbar. columns = [(key, heading, width), ...]."""
    frame = ttk.Frame(parent)
    tree = ttk.Treeview(frame, columns=[c[0] for c in columns], show="headings", height=height, selectmode="browse")
    for key, heading, width in columns:
        tree.heading(key, text=heading)
        tree.column(key, width=width, anchor="w")
    scroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=scroll.set)
    tree.pack(side="left", fill="both", expand=True)
    scroll.pack(side="right", fill="y")
    tree.tag_configure("warning", background="#fff3cd")
    tree.tag_configure("danger", background="#f8d7da")
    tree.tag_configure("muted", foreground="#888888")
    return frame, tree


def cell_text(value):
    """Quantities are stored with 3 decimals; show 180.000 as 180. Money (2 decimals) is left as it is."""
    if isinstance(value, Decimal) and value.as_tuple().exponent == -3:
        return show_qty(value)
    return value


def fill_table(tree, rows, id_key, tag_for=None):
    """Replace the table contents, one row per dict. selected_id() returns the row's id_key value."""
    tree.delete(*tree.get_children())
    for row in rows:
        tag = tag_for(row) if tag_for else None
        values = ["" if row.get(k) is None else cell_text(row[k]) for k in tree["columns"]]
        tree.insert("", "end", iid=str(row[id_key]), values=values, tags=(tag,) if tag else ())


def selected_id(tree):
    sel = tree.selection()
    return int(sel[0]) if sel else None


def labelled(parent, text, widget, row, column=0):
    ttk.Label(parent, text=text).grid(row=row, column=column, sticky="w", **PAD)
    widget.grid(row=row, column=column + 1, sticky="we", **PAD)
    return widget


def photo(data, width, height):
    """Tk image from stored JPEG bytes, cropped to fill width x height. Keep a reference or Tk drops it."""
    from io import BytesIO
    with Image.open(BytesIO(data)) as img:
        return ImageTk.PhotoImage(ImageOps.fit(img, (width, height)))


class DatePicker(ttk.Frame):
    """A yyyy-mm-dd box with a button that opens a month calendar. get_date() returns a datetime.date.

    tkcalendar's own DateEntry drops down a borderless window that ignores clicks on macOS with Tk 9,
    so the calendar opens in a normal small window instead.
    """

    def __init__(self, parent, value):
        super().__init__(parent)
        self.value = value
        self.entry = ttk.Entry(self, width=10)
        self.entry.pack(side="left", fill="x", expand=True)
        ttk.Button(self, text="\u25be", width=2, style="Date.TButton", command=self.open_calendar).pack(side="left")
        self.entry.bind("<FocusOut>", lambda e: self.get_date())
        self.entry.bind("<Return>", lambda e: self.get_date())
        self.show()

    def show(self):
        self.entry.delete(0, "end")
        self.entry.insert(0, self.value.isoformat())

    def set_date(self, value):
        changed = value != self.value
        self.value = value
        self.show()
        if changed:
            self.event_generate("<<DateEntrySelected>>")

    def get_date(self):
        """The typed date if it is a real yyyy-mm-dd date; otherwise put the last good date back."""
        try:
            self.set_date(date.fromisoformat(self.entry.get().strip()))
        except ValueError:
            self.bell()
            self.show()
        return self.value

    def open_calendar(self):
        day = self.get_date()
        old_grab = self.grab_current()  # a form dialog may hold the grab; give it back afterwards
        win = tk.Toplevel(self)
        win.title("Choose a date")
        win.transient(self.winfo_toplevel())
        win.resizable(False, False)
        cal = Calendar(win, selectmode="day", year=day.year, month=day.month, day=day.day,
                       firstweekday="monday", showweeknumbers=False)
        cal.pack(padx=8, pady=8)

        def close(picked=None):
            if picked:
                self.set_date(picked)
            win.destroy()
            if old_grab:
                old_grab.grab_set()

        cal.bind("<<CalendarSelected>>", lambda e: close(cal.selection_get()))
        win.protocol("WM_DELETE_WINDOW", close)
        win.bind("<Escape>", lambda e: close())
        win.geometry(f"+{self.winfo_rootx()}+{self.winfo_rooty() + self.winfo_height() + 4}")
        win.after(50, win.grab_set)


def date_picker(parent, value=None):
    return DatePicker(parent, value or date.today())


# Warm bakery palette used across the app
BRAND = "#7A4B1F"
BRAND_DARK = "#5E3815"
TEXT = "#2B2622"
MUTED = "#7A716A"
BORDER = "#D9D1C7"
ERROR = "#B3261E"
WHITE = "#FFFFFF"


def setup_style(root):
    """clam is the built-in ttk theme whose colours can all be changed, so the app looks the same on every OS."""
    style = ttk.Style(root)
    style.theme_use("clam")
    # change the default fonts themselves; option_add("*Font") would override every style's own font
    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
        tkfont.nametofont(name).configure(family="Helvetica", size=11)
    style.configure("Title.TLabel", font=("Helvetica", 20, "bold"), foreground=BRAND)
    style.configure("Heading.TLabel", font=("Helvetica", 13, "bold"), foreground=TEXT)
    style.configure("Muted.TLabel", foreground=MUTED)
    style.configure("Treeview", rowheight=24)
    style.configure("Date.TButton", padding=(2, 2))  # the small calendar button beside each date box

    # fields: light border that turns brand-coloured when focused
    style.configure("TEntry", padding=6, bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER,
                    fieldbackground=WHITE)
    style.map("TEntry", bordercolor=[("focus", BRAND)], lightcolor=[("focus", BRAND)])

    # main action button: filled brand colour
    style.configure("Accent.TButton", font=("Helvetica", 11, "bold"), padding=(14, 8), foreground=WHITE,
                    background=BRAND, bordercolor=BRAND, lightcolor=BRAND, darkcolor=BRAND, focuscolor=BRAND)
    style.map("Accent.TButton", background=[("pressed", BRAND_DARK), ("active", BRAND_DARK)],
              foreground=[("disabled", BORDER)])

    # login screen
    style.configure("Form.TFrame", background=WHITE)
    style.configure("Form.TLabel", background=WHITE, foreground=TEXT, font=("Helvetica", 11, "bold"))
    style.configure("FormTitle.TLabel", background=WHITE, foreground=TEXT, font=("Helvetica", 22, "bold"))
    style.configure("FormMuted.TLabel", background=WHITE, foreground=MUTED)
    style.configure("Error.TLabel", background=WHITE, foreground=ERROR)
    style.configure("Form.TCheckbutton", background=WHITE, foreground=MUTED, focuscolor=WHITE)
    style.map("Form.TCheckbutton", background=[("active", WHITE)])
    style.configure("Link.TButton", background=WHITE, foreground=BRAND, borderwidth=0, relief="flat",
                    padding=0, font=("Helvetica", 11, "bold"), focuscolor=WHITE)
    style.map("Link.TButton", background=[("active", WHITE)], foreground=[("active", BRAND_DARK)])
    return style


def form_window(parent, title):
    """A modal dialog window with a padded content frame."""
    win = tk.Toplevel(parent)
    win.title(title)
    win.transient(parent.winfo_toplevel())
    win.resizable(False, False)
    body = ttk.Frame(win, padding=12)
    body.pack(fill="both", expand=True)
    body.columnconfigure(1, weight=1)
    win.after(50, win.grab_set)  # grab after the window is visible, or macOS can refuse it
    return win, body
