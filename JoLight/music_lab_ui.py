# SPDX-License-Identifier: EUPL-1.2
"""Desktop entry to the existing private, read-only Music Lab.

Only an explicit file or corpus selection starts the already published offline
CLI. Its own temporary snapshot/report directory belongs to this window; no
device, audio playback, network, active preferences or training is started.
"""
from __future__ import annotations

from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import tkinter as tk
from tkinter import filedialog, ttk

from .music_lab import evaluate_batch
from .setup_model import _unique_pairs, _reject_constant, select_virtual_setup

# Display is bounded independently of the complete saved report. The child
# writes to a private regular file so even a long batch never fills a pipe.
MAX_DISPLAY_BYTES = 64*1024*1024
MAX_SUMMARY_BYTES = 4*1024*1024


class MusicLabWindow(tk.Toplevel):
    def __init__(self,parent,setup,*,can_start=None):
        # Detach the current session once. Summary scoring does not
        # need a renderable setup; validate only before actual audio analysis.
        setup=deepcopy(setup)
        super().__init__(parent)
        self._setup=setup
        self._can_start=can_start or (lambda:True)
        self._process=None
        self._temp=None
        self._result_path=None
        self._poll_id=None
        self._closed=False
        self.report=None
        self.title("JoLight – Music Lab (offline)")
        self.geometry("850x600")
        self.minsize(580,400)
        self.protocol("WM_DELETE_WINDOW",self.close)
        top=ttk.Frame(self,padding=10)
        top.pack(fill="x")
        ttk.Label(top,text="Music Lab",font=("Segoe UI",18,"bold")).pack(anchor="w")
        ttk.Label(top,text="Aufbaukopie dieser Sitzung zum Öffnungszeitpunkt · keine Audio- oder Lichtausgabe",
                  wraplength=780).pack(anchor="w",pady=(0,8))
        choices=ttk.Frame(top)
        choices.pack(fill="x")
        ttk.Label(choices,text="Modus (Einzeldatei):").pack(side="left")
        self.mode_var=tk.StringVar(value="Auto")
        ttk.Combobox(choices,textvariable=self.mode_var,state="readonly",
                     values=("Auto","Dinner","Rock","Party","Arbeitslicht"),width=14).pack(side="left",padx=5)
        ttk.Label(choices,text="Korpusbestand:").pack(side="left",padx=(10,0))
        self.split_var=tk.StringVar(value="comparison")
        ttk.Combobox(choices,textvariable=self.split_var,state="readonly",
                     values=("comparison","training"),width=14).pack(side="left",padx=5)
        row=ttk.Frame(top)
        row.pack(fill="x",pady=8)
        self.audio_button=ttk.Button(row,text="Audiodatei auswerten",command=self.choose_audio)
        self.audio_button.pack(side="left")
        self.corpus_button=ttk.Button(row,text="Korpus auswerten",command=self.choose_corpus)
        self.corpus_button.pack(side="left",padx=5)
        self.summary_button=ttk.Button(row,text="Zusammenfassung öffnen",command=self.choose_summary)
        self.summary_button.pack(side="left",padx=5)
        self.cancel_button=ttk.Button(row,text="Abbrechen",command=self.cancel,state="disabled")
        self.cancel_button.pack(side="right")
        self.status_var=tk.StringVar(value="Lokale Datei oder Korpus wählen.")
        ttk.Label(top,textvariable=self.status_var,wraplength=780).pack(anchor="w")
        body=ttk.Frame(self,padding=(10,0,10,6));body.pack(fill="both",expand=True)
        self.result_view=tk.Text(body,wrap="word",state="disabled")
        bar=ttk.Scrollbar(body,orient="vertical",command=self.result_view.yview)
        self.result_view.configure(yscrollcommand=bar.set)
        bar.pack(side="right",fill="y");self.result_view.pack(side="left",fill="both",expand=True)
        bottom=ttk.Frame(self,padding=10);bottom.pack(fill="x")
        self.save_button=ttk.Button(bottom,text="Bericht als neue JSON-Datei speichern",command=self.save_result,state="disabled")
        self.save_button.pack(side="left")
        ttk.Button(bottom,text="Schließen",command=self.close).pack(side="right")

    def _set_busy(self,busy):
        for button in (self.audio_button,self.corpus_button,self.summary_button):
            button.configure(state="disabled" if busy else "normal")
        self.cancel_button.configure(state="normal" if busy else "disabled")
        self.save_button.configure(state="normal" if not busy and self._result_path is not None else "disabled")

    def _text(self,text):
        self.result_view.configure(state="normal")
        self.result_view.delete("1.0","end")
        self.result_view.insert("1.0",text)
        self.result_view.configure(state="disabled")

    def _drop_report(self):
        self.report=None
        self._result_path=None
        if self._temp is not None:
            self._temp.cleanup()
            self._temp=None
        self._text("")
        self._set_busy(False)

    def choose_audio(self):
        path=filedialog.askopenfilename(parent=self,title="Eigene lokale Audiodatei",
            filetypes=[("Audio",("*.wav","*.flac","*.ogg","*.mp3","*.aif","*.aiff")),("Alle Dateien","*")])
        if path:
            self.start_analysis("audio",path)

    def choose_corpus(self):
        path=filedialog.askdirectory(parent=self,title="Eigener Ordner mit training_music")
        if path:
            self.start_analysis("corpus",path)

    def start_analysis(self,kind,path):
        if self._closed or self._process is not None:
            return False
        if not self._can_start():
            return False
        if kind not in {"audio","corpus"}:
            raise ValueError("unknown Music Lab operation")
        try:
            select_virtual_setup(self._setup)
        except (ValueError,TypeError,KeyError):
            self.status_var.set("Aufbaukopie nicht virtuell auswertbar. Zusammenfassungen bleiben verfügbar.")
            return False
        self._drop_report()
        try:
            self._temp=tempfile.TemporaryDirectory(prefix="jolight-music-lab-")
            folder=Path(self._temp.name)
            snapshot=folder/"setup.json"
            snapshot.write_text(json.dumps(self._setup,ensure_ascii=False,allow_nan=False),encoding="utf-8")
            output=folder/"result.json"
            module="JoLight.music_lab_wav" if kind=="audio" else "JoLight.music_lab_batch"
            args=["--mode",self.mode_var.get()] if kind=="audio" else ["--split",self.split_var.get()]
            command=[sys.executable,"-B","-m",module,str(Path(path).absolute()),
                     *args,"--setup-copy",str(snapshot)]
            # The fixed published CLI only receives explicit local inputs.
            with output.open("xb") as out:
                self._process=subprocess.Popen(command,cwd=str(Path(__file__).resolve().parents[1]),
                    stdout=out,stderr=subprocess.DEVNULL,stdin=subprocess.DEVNULL)
            self.status_var.set("Lokale virtuelle Auswertung läuft …")
            self._set_busy(True)
            self._poll_id=self.after(75,self._poll)
            return True
        except (OSError,ValueError,TypeError):
            if self._stop_process():
                self._drop_report()
                self.status_var.set("Lokale Auswertung konnte nicht gestartet werden.")
            return False

    def _cancel_poll(self):
        if self._poll_id is not None:
            try:self.after_cancel(self._poll_id)
            except tk.TclError:pass
            self._poll_id=None

    def _poll(self):
        self._poll_id=None
        if self._closed or self._process is None:
            return
        code=self._process.poll()
        if code is None:
            self._poll_id=self.after(75,self._poll)
            return
        self._process=None
        if code!=0:
            self._drop_report()
            self.status_var.set("Auswertung nicht bestätigt. Lokale Eingaben prüfen.")
            return
        try:
            path=Path(self._temp.name)/"result.json"
            if path.stat().st_size>MAX_DISPLAY_BYTES:
                self._result_path=path
                self.status_var.set("Auswertung beendet; Bericht zu groß für Prüfung in der Ansicht. JSON speichern.")
                self._set_busy(False)
                return
            with path.open("rb") as stream:
                raw=stream.read(MAX_DISPLAY_BYTES+1)
            if len(raw)>MAX_DISPLAY_BYTES:
                raise ValueError("report grew")
            report=json.loads(raw,object_pairs_hook=_unique_pairs,parse_constant=_reject_constant)
            if (not isinstance(report,dict) or report.get("setup_scope")!="local_copy"
                    or report.get("hardware_verified") is not False
                    or report.get("output_enabled") is not False):
                raise ValueError("unexpected report envelope")
            self.report=report
            self._result_path=path
            if "tracks" in report:
                view={k:v for k,v in report.items() if k!="tracks"}
                view["tracks"]=[{k:r[k] for k in ("id","status","score") if k in r}
                                for r in report["tracks"][:200]]
                if len(report["tracks"])>200:
                    view["Hinweis"]="Vollständige Titelliste im speicherbaren JSON-Bericht"
                self.status_var.set(f"Virtueller Korpusbericht: {report['scored']}/{report['listed']} bewertet.")
            else:
                view=report
                self.status_var.set(f"Virtuelle Audioanalyse: {report['status']}.")
            self._text(json.dumps(view,ensure_ascii=False,allow_nan=False,indent=2))
            self._set_busy(False)
        except (OSError,ValueError,TypeError,KeyError,RecursionError):
            self._drop_report()
            self.status_var.set("Ergebnis konnte nicht verlässlich gelesen werden.")

    def choose_summary(self):
        if self._closed or self._process is not None:
            return
        path=filedialog.askopenfilename(parent=self,title="Lokale Music-Lab-Zusammenfassung",filetypes=[("JSON","*.json")])
        if not path:
            return
        try:
            path=Path(path)
            if not stat.S_ISREG(path.lstat().st_mode):
                raise ValueError("regular summary required")
            with path.open("rb") as stream:
                raw=stream.read(MAX_SUMMARY_BYTES+1)
            if len(raw)>MAX_SUMMARY_BYTES:
                raise ValueError("summary too large")
            data=json.loads(raw,object_pairs_hook=_unique_pairs,parse_constant=_reject_constant)
            if type(data) is not dict or set(data)!={"tracks","training_only"}:
                raise ValueError("invalid summary")
            result=evaluate_batch(data["tracks"],training_only=data["training_only"])
            self._drop_report()
            self._temp=tempfile.TemporaryDirectory(prefix="jolight-music-lab-")
            output=Path(self._temp.name)/"result.json"
            text=json.dumps(result,ensure_ascii=False,allow_nan=False,indent=2)
            output.write_text(text,encoding="utf-8")
            self._result_path=output
            self.report=result
            self._text(text)
            self.status_var.set("Lokale Zusammenfassung bewertet; kein neuer Audio- oder Aufbaunachweis.")
            self._set_busy(False)
        except (OSError,ValueError,TypeError,RecursionError):
            self.status_var.set("Zusammenfassung ungültig oder nicht verfügbar.")

    def save_result(self,path=None):
        if self._process is not None or self._result_path is None:
            return False
        if path is None:
            path=filedialog.asksaveasfilename(parent=self,title="Neuer lokaler Bericht",
                defaultextension=".json",filetypes=[("JSON","*.json")])
        if not path:
            return False
        try:
            # Exclusive destination: never overwrite existing user data.
            with self._result_path.open("rb") as data, Path(path).open("xb") as target:
                shutil.copyfileobj(data,target)
                target.flush()
                os.fsync(target.fileno())
            self.status_var.set("Neuer lokaler JSON-Bericht gespeichert.")
            return True
        except FileExistsError:
            self.status_var.set("Datei existiert bereits; neuen Namen wählen.")
        except OSError:
            self.status_var.set("Speichern nicht bestätigt; Zieldatei prüfen.")
        return False

    def _stop_process(self):
        process=self._process
        if process is not None:
            try:
                if process.poll() is None:
                    process.terminate()
                    try:process.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=1)
            except (OSError,subprocess.TimeoutExpired):
                if process.poll() is None:
                    self.status_var.set("Abbruch noch nicht bestätigt.")
                    return False
        self._process=None
        self._cancel_poll()
        return True

    def cancel(self):
        if not self._stop_process():
            return False
        self._drop_report()
        self.status_var.set("Lokale Auswertung abgebrochen.")
        return True

    def close(self):
        if self._closed:
            return True
        if not self._stop_process():
            return False
        self._closed=True
        self._drop_report()
        super().destroy()
        return True

    def destroy(self):
        self.close()
