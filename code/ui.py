"""Small Tkinter helpers shared by every SBMS screen."""
import tkinter as tk
from datetime import date
from tkinter import messagebox, ttk

import pymysql
from tkcalendar import DateEntry

from auth import PermissionDenied
from db import ValidationError

PAD = {"padx": 6, "pady": 4}


def run_action(func, *args, success=None, **kwargs):
    """Run a button action and turn any failure into a clear message. Returns the result or None."""
    try:
        result = func(*args, **kwargs)
    except ValidationError as e:
        messagebox.showwarning("Cannot complete", str(e))
    except PermissionDenied as e:
        messagebox.showerror("Access denied", str(e))
    except pymysql.err.OperationalError:
        messagebox.showerror("Database error", "Cannot reach the database. Please check that MySQL is running.")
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


def fill_table(tree, rows, id_key, tag_for=None):
    """Replace the table contents, one row per dict. selected_id() returns the row's id_key value."""
    tree.delete(*tree.get_children())
    for row in rows:
        tag = tag_for(row) if tag_for else None
        values = ["" if row.get(k) is None else row[k] for k in tree["columns"]]
        tree.insert("", "end", iid=str(row[id_key]), values=values, tags=(tag,) if tag else ())


def selected_id(tree):
    sel = tree.selection()
    return int(sel[0]) if sel else None


def labelled(parent, text, widget, row, column=0):
    ttk.Label(parent, text=text).grid(row=row, column=column, sticky="w", **PAD)
    widget.grid(row=row, column=column + 1, sticky="we", **PAD)
    return widget


def date_picker(parent, value=None):
    """Calendar drop-down; .get_date() returns a datetime.date."""
    value = value or date.today()
    return DateEntry(parent, date_pattern="yyyy-mm-dd", width=12, year=value.year, month=value.month, day=value.day)


def setup_style(root):
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure("Title.TLabel", font=("Helvetica", 20, "bold"), foreground="#7a4b1f")
    style.configure("Heading.TLabel", font=("Helvetica", 13, "bold"))
    style.configure("Muted.TLabel", foreground="#666666")
    style.configure("Treeview", rowheight=24)
    style.configure("Accent.TButton", font=("Helvetica", 11, "bold"))
    root.option_add("*Font", ("Helvetica", 11))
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
