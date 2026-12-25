"""Resolve writable paths in the account that starts the app."""
import json
from pathlib import Path
import tempfile


def defaults(local):
    root = local / "Abogen"
    return {"cache": str(root / "cache"), "output": str(root / "output")}


def preferences(local):
    return local / "Abogen/settings/storage.json"


def read_paths(local):
    path = preferences(local)
    values = defaults(local)
    if path.exists():
        saved = json.loads(path.read_text(encoding="utf-8"))
        for key in values:
            values[key] = saved[key]
    return values


def prepare(machine, local, values=None, *, review_only=False):
    """Build a private runtime copy, never write user paths to installation.json."""
    data, reviews = local / "Abogen", local / "ChapterReview"
    selected = defaults(local) if review_only else (read_paths(local) if values is None else values)
    meta = dict(machine, data=str(data), reviews=str(reviews),
                cache=selected["cache"], output=selected["output"])
    (data / "logs").mkdir(parents=True, exist_ok=True)
    (data / "run").mkdir(exist_ok=True)
    if review_only:
        (reviews / "Reviews").mkdir(parents=True, exist_ok=True)
        return meta

    def overlap(a, b):
        return a.is_relative_to(b) or b.is_relative_to(a)

    reserved = [Path(machine["install"]), Path(machine["models"]).parent, reviews]
    reserved.extend(data / name for name in ("settings", "logs", "queue", "uploads", "run"))
    cache, output = (Path(meta[key]) for key in ("cache", "output"))
    if not cache.is_absolute() or not output.is_absolute():
        raise ValueError("Choose absolute paths in Abogen storage folders.")
    cache, output = cache.resolve(), output.resolve()
    if overlap(cache, output) or any(overlap(path, item.resolve())
                                    for path in (cache, output) for item in reserved):
        raise ValueError("Choose separate cache and output folders outside program, model and user settings folders.")
    for folder in (data / "settings", data / "queue", data / "uploads", cache, output):
        folder.mkdir(parents=True, exist_ok=True)
    return meta


def save(machine, local, values):
    prepare(machine, local, values)
    for folder in values.values():
        with tempfile.TemporaryFile(dir=folder):
            pass
    path = preferences(local)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        json.dump(values, stream, indent=2)
    Path(stream.name).replace(path)


def choose(machine, local):
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    window = tk.Tk()
    window.title("Abogen storage folders")
    window.columnconfigure(1, weight=1)
    try:
        current = read_paths(local)
    except (OSError, ValueError, TypeError, KeyError):
        current = defaults(local)
    fields = {}
    for index, (key, title) in enumerate((("cache", "Temporary files"), ("output", "Finished audiobooks"))):
        field = fields[key] = tk.StringVar(value=current[key])
        ttk.Label(window, text=title).grid(row=index, column=0, padx=10, pady=10, sticky="w")
        ttk.Entry(window, textvariable=field, width=52).grid(row=index, column=1, sticky="ew")

        def browse(value=field):
            folder = filedialog.askdirectory(parent=window, initialdir=value.get())
            if folder:
                value.set(folder)

        ttk.Button(window, text="Browse...", command=browse).grid(row=index, column=2, padx=10)

    def apply():
        try:
            save(machine, local, {key: field.get().strip() for key, field in fields.items()})
        except (ValueError, OSError) as exc:
            messagebox.showerror(window.title(), str(exc), parent=window)
            return
        window.destroy()

    ttk.Label(window, text="Changes apply next time you start Abogen. Existing files stay where they are.").grid(
        row=2, column=0, columnspan=3, padx=10, pady=8, sticky="w")
    ttk.Button(window, text="Cancel", command=window.destroy).grid(row=3, column=1, sticky="e")
    ttk.Button(window, text="Save", command=apply).grid(row=3, column=2, padx=10, pady=12)
    window.mainloop()
