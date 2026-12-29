import argparse
import json
import os
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from pathlib import Path

from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure

from .rew_client import REWClient, REWError
from .analyzer import analyze_response, compare_delay
from .frd import load_frd
from .exporter import export_result


ROOT = Path(__file__).resolve().parents[1]


class JoTuneApp(tk.Tk):
    def __init__(self, setup_path=None):
        super().__init__()
        self.title("JoTune 0.1 - REW / DriveRack PA2 Messassistent")
        self.geometry("1180x760")
        self.minsize(980, 650)
        self.setup = json.loads(Path(setup_path or ROOT / "config" / "setup.example.json").read_text(encoding="utf-8"))
        self.client = REWClient()
        self.measurements = []
        self.current_fr = None
        self.current_result = None
        self.current_title = ""
        self._build()
        self.role.trace_add("write", lambda *_: self._invalidate_result())

    def _build(self):
        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")
        ttk.Label(top, text="JoTune 0.1", font=("Segoe UI", 16, "bold")).pack(side="left")
        self.status = ttk.Label(top, text="REW: nicht verbunden")
        self.status.pack(side="left", padx=18)
        ttk.Button(top, text="Mit REW verbinden", command=self.connect_rew).pack(side="right")
        ttk.Button(top, text="FRD/TXT laden", command=self.load_file).pack(side="right", padx=6)

        paned = ttk.Panedwindow(self, orient="horizontal")
        paned.pack(fill="both", expand=True, padx=8, pady=(0,8))

        left = ttk.Frame(paned, padding=6)
        right = ttk.Frame(paned, padding=6)
        paned.add(left, weight=1)
        paned.add(right, weight=3)

        ttk.Label(left, text="REW-Messungen", font=("Segoe UI", 11, "bold")).pack(anchor="w")
        self.listbox = tk.Listbox(left, exportselection=False, height=20)
        self.listbox.pack(fill="both", expand=True, pady=5)
        self.listbox.bind("<<ListboxSelect>>", lambda _e: self.fetch_selected())

        role_box = ttk.LabelFrame(left, text="Messrolle", padding=6)
        role_box.pack(fill="x", pady=6)
        self.role = tk.StringVar(value="HIGH")
        ttk.Combobox(role_box, textvariable=self.role, values=["LOW", "MID", "HIGH"], state="readonly").pack(fill="x")
        ttk.Button(role_box, text="Messung analysieren", command=self.analyze).pack(fill="x", pady=(6,0))

        align = ttk.LabelFrame(left, text="Laufzeitvergleich", padding=6)
        align.pack(fill="x", pady=6)
        self.combo_a = ttk.Combobox(align, state="readonly")
        self.combo_b = ttk.Combobox(align, state="readonly")
        self.combo_a.pack(fill="x", pady=2)
        self.combo_b.pack(fill="x", pady=2)
        ttk.Button(align, text="A ↔ B vergleichen", command=self.delay_compare).pack(fill="x", pady=(5,0))

        ttk.Button(left, text="Vorschlag exportieren…", command=self.export).pack(fill="x", pady=8)

        self.figure = Figure(figsize=(8, 4.5), dpi=100)
        self.ax = self.figure.add_subplot(111)
        self.ax.set_xlabel("Frequenz [Hz]")
        self.ax.set_ylabel("Pegel [dB]")
        self.ax.set_xscale("log")
        self.ax.grid(True, which="both", alpha=0.25)
        self.canvas = FigureCanvasTkAgg(self.figure, master=right)
        self.canvas.get_tk_widget().pack(fill="both", expand=True)

        result_frame = ttk.LabelFrame(right, text="JoTune-Empfehlung", padding=6)
        result_frame.pack(fill="x", pady=(6,0))
        self.output = tk.Text(result_frame, height=13, wrap="word")
        self.output.pack(fill="both", expand=True)
        self._write_intro()

    def _write_intro(self):
        self.output.delete("1.0", "end")
        self.output.insert("end", "V0.1 ist absichtlich nur lesend.\n\n")
        self.output.insert("end", "1. REW 5.40 mit gestarteter API verwenden oder eine REW-FRD/TXT-Datei laden.\n")
        self.output.insert("end", "2. Messrolle LOW, MID oder HIGH wählen.\n")
        self.output.insert("end", "3. JoTune schlägt zunächst nur konservative PEQ-Cuts vor.\n")
        self.output.insert("end", "4. Crossover-/Phasen-/Delay-Automatik wird mit echten getrennten Messungen erweitert.\n")

    def _invalidate_result(self):
        self.current_result = None
        self._write_intro()

    def _clear_measurement(self):
        self.current_fr = None
        self.current_title = ""
        self._invalidate_result()
        self.ax.clear()
        self.ax.set_xscale("log")
        self.canvas.draw_idle()

    def connect_rew(self):
        self._clear_measurement()
        self.measurements = []
        self.listbox.delete(0, "end")
        self.combo_a["values"] = []
        self.combo_a.set("")
        self.combo_b["values"] = []
        self.combo_b.set("")
        try:
            self.measurements = self.client.measurements()
            self.status.config(text=f"REW: verbunden ({len(self.measurements)} Messungen)")
            self.listbox.delete(0, "end")
            names = []
            for i, m in enumerate(self.measurements, 1):
                label = f"{i:02d}  {m.title}"
                self.listbox.insert("end", label)
                names.append(label)
            self.combo_a["values"] = names
            self.combo_b["values"] = names
            if names:
                self.combo_a.current(0)
                self.combo_b.current(min(1, len(names)-1))
        except Exception as e:
            self.status.config(text="REW: nicht verbunden")
            messagebox.showerror("REW-Verbindung", f"Keine Verbindung zur REW-API.\n\n{e}\n\nREW 5.40 starten und unter Preferences > API den API-Server aktivieren.")

    def fetch_selected(self):
        sel = self.listbox.curselection()
        if not sel:
            return
        m = self.measurements[sel[0]]
        self._clear_measurement()
        try:
            fr = self.client.frequency_response(m.uuid)
            self._plot(fr, m.title)
            self.current_fr = fr
            self.current_title = m.title
        except Exception as e:
            messagebox.showerror("Messung laden", str(e))

    def load_file(self):
        path = filedialog.askopenfilename(filetypes=[("REW/FRD Text", "*.frd *.txt"), ("Alle Dateien", "*.*")])
        if not path:
            return
        self._clear_measurement()
        try:
            fr = load_frd(path)
            title = os.path.basename(path)
            self._plot(fr, title)
            self.current_fr = fr
            self.current_title = title
            self.status.config(text="Offline-Datei geladen")
        except Exception as e:
            messagebox.showerror("Datei laden", str(e))

    def _plot(self, fr, title):
        self.ax.clear()
        self.ax.plot(fr.frequency_hz, fr.magnitude_db, linewidth=1.0)
        self.ax.set_xscale("log")
        self.ax.set_xlim(fr.frequency_hz[0], fr.frequency_hz[-1])
        self.ax.set_xlabel("Frequenz [Hz]")
        self.ax.set_ylabel("Pegel [dB]")
        self.ax.set_title(title)
        self.ax.grid(True, which="both", alpha=0.25)
        self.canvas.draw_idle()

    def analyze(self):
        if self.current_fr is None:
            messagebox.showinfo("JoTune", "Zuerst eine REW-Messung oder FRD-Datei laden.")
            return
        self._invalidate_result()
        try:
            res = analyze_response(self.current_fr, self.role.get(), self.setup)
            res.measurement_title = self.current_title
            self.current_result = res
            self.output.delete("1.0", "end")
            self.output.insert("end", f"Messung: {res.measurement_title}\nRolle: {res.role}\n")
            self.output.insert("end", f"Median im Analyseband: {res.median_level_db:.2f} dB\n")
            self.output.insert("end", f"Robuste Spreizung (5–95 %): {res.peak_to_peak_db:.2f} dB\n\n")
            if res.peq:
                self.output.insert("end", "PEQ-Vorschläge (nur Cuts):\n")
                for n, p in enumerate(res.peq, 1):
                    self.output.insert("end", f"  {n}. {p.frequency_hz:.1f} Hz | {p.gain_db:+.1f} dB | Q {p.q:.2f} | Vertrauen {p.confidence}\n      {p.reason}\n")
            else:
                self.output.insert("end", "Keine PEQ-Cuts vorgeschlagen.\n")
            self.output.insert("end", "\nHinweise:\n")
            for w in res.warnings:
                self.output.insert("end", f"• {w}\n")
        except Exception as e:
            messagebox.showerror("Analyse", str(e))

    def delay_compare(self):
        if not self.measurements:
            messagebox.showinfo("Laufzeit", "Der Laufzeitvergleich benötigt Messungen direkt aus REW.")
            return
        ia = self.combo_a.current(); ib = self.combo_b.current()
        if ia < 0 or ib < 0:
            return
        delta, note = compare_delay(self.measurements[ia], self.measurements[ib])
        if delta is None:
            messagebox.showwarning("Laufzeit", note)
            return
        direction = "B kommt später" if delta > 0 else "B kommt früher" if delta < 0 else "Gleiche IR-Peakzeit"
        messagebox.showinfo("Laufzeitvergleich", f"Δt B-A = {delta:+.3f} ms\n{direction}.\n\n{note}")

    def export(self):
        if self.current_result is None:
            messagebox.showinfo("Export", "Zuerst eine Messung analysieren.")
            return
        path = filedialog.asksaveasfilename(defaultextension=".json", filetypes=[("JoTune JSON", "*.json")])
        if path:
            try:
                export_result(path, self.current_result, self.setup["name"])
            except (OSError, ValueError) as exc:
                messagebox.showerror("Export", f"Kein neuer Export erstellt: {exc}")
                return
            messagebox.showinfo("Export", "Vorschlag gespeichert. Der Export verändert den PA2 nicht.")


def main(argv=None):
    parser = argparse.ArgumentParser(description="JoTune: read-only REW analysis and proposal export")
    parser.add_argument("--setup", type=Path, help="Optional private local setup JSON")
    args = parser.parse_args(argv)
    app = JoTuneApp(args.setup)
    app.mainloop()


if __name__ == "__main__":
    main()
