"""Original measurement-selection callback; independent of the display toolkit."""

def fetch_selected(self, show_error):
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
        show_error("Messung laden", str(e))

