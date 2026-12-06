"""Tkinter reader / editor / writer for NEC ERMES pagers (PA3E6-1B "Kobby").

One tab per group of NEC's .ROM map. Changed settings are marked; "Write to
pager" reads the pager first (saving a backup), lists the differences, asks,
then writes only the areas that changed and verifies them.
"""

import glob
import os
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import app, rommap
from .link import PagerError, PagerLink

CHANGED = "#c25700"
NORMAL = "black"
BAD = "#b00020"
BATCH = "ABCDEFGHIJKLMNOP"


def serial_ports() -> list:
    return sorted(glob.glob("/dev/ttyACM*") + glob.glob("/dev/ttyUSB*")) or ["/dev/ttyACM0"]


class Row:
    """One setting: its widget, and conversion between the widget and the image."""

    def __init__(self, gui, parent, f: rommap.Field, row: int):
        self.gui, self.f = gui, f
        self.var = tk.StringVar()
        self.name = ttk.Label(parent, text=f.name, width=11)
        self.name.grid(row=row, column=0, sticky="w", padx=(6, 2), pady=1)
        ttk.Label(parent, text=f.title, width=42).grid(row=row, column=1, sticky="w")
        state = "normal" if f.writable else "disabled"
        if f.options and f.kind in ("gbit", "1bit") or (f.kind == "nbit" and not f.data_range):
            self.widget = ttk.Combobox(parent, textvariable=self.var, state="readonly" if f.writable else "disabled",
                                       values=[o.label for o in f.options], width=26)
        elif f.kind == "nbit":
            lo, hi = f.data_range
            values = [str(v) for v in range(lo, hi + 1)] + [o.label for o in f.options]
            self.widget = ttk.Combobox(parent, textvariable=self.var, values=values, width=26, state=state)
        else:
            width = 28 if f.kind in ("nbyte", "nbyte-null") else 12
            self.widget = ttk.Entry(parent, textvariable=self.var, width=width, state=state)
        self.widget.grid(row=row, column=2, sticky="w", padx=2)
        self.note = ttk.Label(parent, text="", width=40)
        self.note.grid(row=row, column=3, sticky="w", padx=6)
        self.loading = False
        self.var.trace_add("write", lambda *_: self.edited())

    def show(self, img):
        self.loading = True
        self.var.set(self.text_of(self.f.get(img)))
        self.loading = False
        self.mark()

    def text_of(self, value) -> str:
        f = self.f
        if f.kind == "address":
            return f"{value:06X}"
        if f.kind == "1byte":
            return f"0x{value:02X}"
        if f.kind in ("nbyte", "nbyte-null"):
            return value
        return f.label_of(value)

    def parse(self, text: str):
        f = self.f
        for o in f.options:
            if o.label == text:
                return o.value
        if f.kind == "address":
            return int(text, 16)
        if f.kind == "1byte":
            return int(text, 0)
        if f.kind in ("nbit", "1bit"):
            return int(text)
        if f.kind == "gbit":
            raise ValueError("choose one of the listed values")
        return text

    def edited(self):
        if self.loading:
            return
        try:
            value = self.parse(self.var.get().strip() if self.f.kind not in ("nbyte", "nbyte-null") else self.var.get())
            problem = self.f.validate(value)
            if problem is None:
                trial = bytearray(self.gui.img)
                self.f.set(trial, value)
                self.gui.img[:] = trial
        except ValueError as e:
            problem = str(e) or "invalid"
        self.mark(problem)
        self.gui.update_summary()

    def mark(self, problem=None):
        f = self.f
        base = self.gui.base
        changed = base is not None and f.get(self.gui.img) != f.get(base)
        if problem:
            self.note.configure(text=problem, foreground=BAD)
        elif f.kind == "address":
            v = f.get(self.gui.img)
            self.note.configure(text=f"initial address {v >> 4}, batch {BATCH[v & 15]}",
                                foreground=CHANGED if changed else "gray")
        elif changed:
            self.note.configure(text=f"was {f.label_of(f.get(base))!r}", foreground=CHANGED)
        else:
            self.note.configure(text="" if f.writable else "read-only", foreground="gray")
        self.name.configure(foreground=CHANGED if changed else NORMAL)
        self.problem = problem


class Gui:
    def __init__(self, root, rom_path=None, port=None):
        self.root = root
        self.rm = None
        self.img = bytearray(rommap.IMAGE_SIZE)
        self.base = None  # what the edits are compared with (last read, or opened file)
        self.pager = None  # last image read from the pager in this session
        self.link = None
        self.busy = False
        self.events = queue.Queue()
        self.rows = []

        root.title("Kobby pager programmer")
        bar = ttk.Frame(root, padding=4)
        bar.pack(fill="x")
        ttk.Label(bar, text="Port").pack(side="left")
        self.port = tk.StringVar(value=port or serial_ports()[0])
        self.port_box = ttk.Combobox(bar, textvariable=self.port, values=serial_ports(), width=14,
                                     postcommand=lambda: self.port_box.configure(values=serial_ports()))
        self.port_box.pack(side="left", padx=4)
        self.buttons = []
        for text, cmd in (("Read pager", self.read_pager), ("Write to pager", self.write_pager),
                          ("Open file…", self.open_file), ("Save file…", self.save_file),
                          ("Undo edits", self.revert), ("ROM map…", self.choose_rom)):
            b = ttk.Button(bar, text=text, command=cmd)
            b.pack(side="left", padx=2)
            self.buttons.append(b)
        self.summary = ttk.Label(bar, text="", foreground=CHANGED)
        self.summary.pack(side="left", padx=10)

        self.notebook = ttk.Notebook(root)
        self.notebook.pack(fill="both", expand=True, padx=4)
        bottom = ttk.Frame(root, padding=4)
        bottom.pack(fill="x")
        self.progress = ttk.Progressbar(bottom, length=200, mode="determinate")
        self.progress.pack(side="right")
        self.status = ttk.Label(bottom, text="")
        self.status.pack(side="left", fill="x", expand=True)
        self.logbox = tk.Text(root, height=6, state="disabled", font=("TkFixedFont", 9))
        self.logbox.pack(fill="x", padx=4, pady=(0, 4))

        root.protocol("WM_DELETE_WINDOW", self.quit)
        root.after(100, self.poll)
        try:
            self.load_map(app.find_rom(rom_path))
        except FileNotFoundError:
            self.log("Choose NEC's .ROM map for the pager (ERM1BV3.ROM for a PA3E6-1B) with 'ROM map…'.")

    # --- plumbing -----------------------------------------------------------------

    def log(self, text):
        self.logbox.configure(state="normal")
        self.logbox.insert("end", text + "\n")
        self.logbox.see("end")
        self.logbox.configure(state="disabled")
        self.status.configure(text=text)

    def poll(self):
        while True:
            try:
                fn, args = self.events.get_nowait()
            except queue.Empty:
                break
            fn(*args)
        self.root.after(100, self.poll)

    def call(self, fn, *args):
        """Run fn(*args) on the GUI thread (from a worker)."""
        self.events.put((fn, args))

    def work(self, job, done=None):
        """Run job() in a thread; done(result) or an error box afterwards on the GUI thread."""
        if self.busy:
            return
        self.set_busy(True)

        def run():
            try:
                result = job()
            except Exception as e:  # noqa: BLE001  (any failure must release the busy state)
                self.call(self.failed, e)
                return
            self.call(self.finished, done, result)

        threading.Thread(target=run, daemon=True).start()

    def finished(self, done, result):
        self.set_busy(False)
        self.progress["value"] = 0
        if done:
            done(result)

    def failed(self, e):
        self.set_busy(False)
        self.progress["value"] = 0
        if self.link is not None and isinstance(e, (PagerError, OSError)):
            self.link.close()
            self.link = None
        self.log(f"error: {e}" if isinstance(e, (PagerError, OSError, ValueError)) else f"error: {e!r}")
        messagebox.showerror("Pager", str(e))

    def set_busy(self, busy):
        self.busy = busy
        for b in self.buttons:
            b.configure(state="disabled" if busy else "normal")
        self.root.configure(cursor="watch" if busy else "")

    def thread_log(self, text):
        self.call(self.log, text)

    def thread_progress(self, done, total):
        self.call(self.progress.configure, {"value": 100 * done / total})

    # --- map and display ----------------------------------------------------------

    def load_map(self, path):
        self.rm = rommap.load(path)
        app.remember_rom(path)
        for tab in self.notebook.tabs():
            self.notebook.forget(tab)
        self.rows = []
        frames = {}
        for f in self.rm.fields:
            if f.group not in frames:
                outer = ttk.Frame(self.notebook)
                canvas = tk.Canvas(outer, highlightthickness=0)
                scroll = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
                inner = ttk.Frame(canvas)
                inner.bind("<Configure>", lambda e, c=canvas: c.configure(scrollregion=c.bbox("all")))
                canvas.create_window((0, 0), window=inner, anchor="nw")
                canvas.configure(yscrollcommand=scroll.set)
                canvas.pack(side="left", fill="both", expand=True)
                for seq, step in (("<Button-4>", -1), ("<Button-5>", 1)):
                    canvas.bind_all(seq, lambda e, st=step: self.scroll(st), add="+")
                canvas.bind_all("<MouseWheel>", lambda e: self.scroll(-1 if e.delta > 0 else 1), add="+")
                scroll.pack(side="right", fill="y")
                title = f.group.replace(" Set", "").replace("Parameters", "").strip()
                self.notebook.add(outer, text=title)
                frames[f.group] = [inner, 0]
            inner, n = frames[f.group]
            self.rows.append(Row(self, inner, f, n))
            frames[f.group][1] += 1
        self.img = self.rm.defaults()
        self.base = None
        self.refresh()
        self.root.title(f"Kobby pager programmer: {self.rm.model} ({os.path.basename(path)})")
        self.log(f"ROM map {os.path.basename(path)}: {self.rm.model}, {len(self.rm.fields)} settings, "
                 f"entry code {self.rm.entry_code!r}. Showing NEC defaults until you read a pager or open a file.")

    def scroll(self, step):
        current = self.notebook.nametowidget(self.notebook.select()) if self.notebook.tabs() else None
        for child in current.winfo_children() if current else ():
            if isinstance(child, tk.Canvas):
                child.yview_scroll(step, "units")

    def refresh(self):
        for r in self.rows:
            r.show(self.img)
        self.update_summary()

    def update_summary(self):
        if self.rm is None or self.base is None:
            self.summary.configure(text="")
            return
        n = len(app.changes(self.rm, self.base, self.img))
        bad = sum(1 for r in self.rows if getattr(r, "problem", None))
        text = f"{n} change(s)" if n else ""
        if bad:
            text += f"  {bad} invalid"
        self.summary.configure(text=text)

    # --- pager --------------------------------------------------------------------

    def ensure_link(self, then):
        """Open the port (resetting the Uno), ask for the pager to be switched on, connect."""
        if self.rm is None:
            messagebox.showinfo("Pager", "Choose the .ROM map first.")
            return
        if self.link is not None and self.link.connected:
            then()
            return

        def opened(link):
            self.link = link
            ok = messagebox.askokcancel(
                "Pager", "Switch the pager ON now, with the cable attached.\n\n"
                         "Wait for the three beeps, then press OK.")
            if not ok:
                link.close()
                self.link = None
                return
            self.work(lambda: link.connect(self.rm.entry_code), lambda _: then())

        port = self.port.get()  # Tk variables are read on the GUI thread only

        def open_port():
            link = PagerLink(port, log=self.thread_log)
            self.thread_log(f"{port} open; waiting for the bridge to restart...")
            link.settle()
            return link

        self.work(open_port, opened)

    def read_pager(self):
        def job():
            self.thread_log("reading...")
            return self.link.read_all()

        def done(img):
            self.pager = bytearray(img)
            self.base = bytearray(img)
            self.img = bytearray(img)
            path = app.backup(img)
            self.refresh()
            ok = "" if rommap.checksum_ok(img) else "  WARNING: checksum wrong"
            self.log(f"read OK, backup saved to {path}{ok}")

        self.ensure_link(lambda: self.work(job, done))

    def write_pager(self):
        if self.base is None:
            messagebox.showinfo("Pager", "Read the pager (or open a file) and edit it first.")
            return
        bad = [r.f.name for r in self.rows if getattr(r, "problem", None)]
        if bad:
            messagebox.showerror("Pager", "Fix these first: " + ", ".join(bad))
            return
        new = rommap.with_checksum(self.img)

        def reread():
            self.thread_log("reading the pager before writing...")
            return self.link.read_all()

        def confirm(now):
            path = app.backup(now, "before-write")
            self.log(f"backup of the pager before writing: {path}")
            try:
                app.check_writable(self.rm, now, new)
            except ValueError as e:
                messagebox.showerror("Pager", str(e))
                return
            diff = app.changes(self.rm, now, new)
            if not diff:
                messagebox.showinfo("Pager", "The pager already holds these settings.")
                return
            lines = "\n".join(f"{f.name}: {a!r} → {b!r}" for f, a, b in diff[:30])
            more = f"\n… and {len(diff) - 30} more" if len(diff) > 30 else ""
            if not messagebox.askyesno("Write to pager", f"Write {len(diff)} change(s)?\n\n{lines}{more}"):
                return
            self.work(lambda: app.write_pager(self.link, self.rm, now, new, self.thread_progress), written)

        def written(areas):
            self.pager = bytearray(new)
            self.base = bytearray(new)
            self.img = bytearray(new)
            self.refresh()
            self.log(f"written and verified ({', '.join(a[0] for a in areas)}). "
                     "Disconnect the cable and switch the pager off and on.")
            messagebox.showinfo("Pager", "Written and verified.\n\nDisconnect the presence pin and switch "
                                         "the pager off and on to use the new settings.")

        self.ensure_link(lambda: self.work(reread, confirm))

    # --- files --------------------------------------------------------------------

    def open_file(self):
        path = filedialog.askopenfilename(title="Open pager image", initialdir=app.BACKUPS,
                                          filetypes=[("Pager image", "*.bin"), ("All files", "*")])
        if not path:
            return
        try:
            img = app.load_image(path)
        except (OSError, ValueError) as e:
            messagebox.showerror("Open", str(e))
            return
        self.base = bytearray(self.pager) if self.pager is not None else bytearray(img)
        self.img = img
        self.refresh()
        self.log(f"opened {path}" + ("; changes are shown against the pager read" if self.pager else ""))

    def save_file(self):
        path = filedialog.asksaveasfilename(title="Save pager image", defaultextension=".bin",
                                            filetypes=[("Pager image", "*.bin")])
        if path:
            app.save_image(path, rommap.with_checksum(self.img))
            self.log(f"saved {path}")

    def revert(self):
        if self.base is not None:
            self.img = bytearray(self.base)
            self.refresh()
            self.log("edits undone")

    def choose_rom(self):
        path = filedialog.askopenfilename(title="NEC .ROM map", filetypes=[("NEC ROM map", "*.ROM *.rom")])
        if path:
            self.load_map(path)

    def quit(self):
        if self.rm and self.base is not None and app.changes(self.rm, self.base, self.img):
            if not messagebox.askyesno("Quit", "There are unsaved, unwritten edits. Quit anyway?"):
                return
        if self.link is not None:
            self.link.close()
        self.root.destroy()


def main(rom_path=None, port=None):
    root = tk.Tk()
    root.geometry("1050x640")
    Gui(root, rom_path, port)
    root.mainloop()


if __name__ == "__main__":
    main()
