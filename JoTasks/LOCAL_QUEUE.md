# JoControl → JoTasks: vorhandener lokaler Auftragszugang

Dieses Paket veröffentlicht die bestehenden lokalen Auftragsverträge aus
JoTasks: typisiertes Routing, unveränderte Request-ID, bestätigter Rücklesebeleg
und browserseitiger Entwurf. Es verwendet den bereits veröffentlichten
Organizer-Parser. Eine Modell-Empfehlung wird dadurch weiterhin nicht zu einem
Auftrag oder einer Berechtigung.

## Direkter Owner-Aufruf

`control.enqueue(request, existing_owner_callback)` prüft das vollständige
Formular. Der Callback wird vom **bestehenden** JoTasks-Owner bereitgestellt.
`agent_router.dispatch_private` nutzt dessen zwei Schnittstellen
`submit` und `lookup`: Wiederholungen mit identischer Request-ID und Inhalt
geben den vorhandenen Beleg zurück. Eine abweichende Wiederholung,
unklare Ausführung oder fehlender Rücklesebeleg ist kein Erfolg. Der
Owner muss seine Datenbanktransaktion und konkurrierende Aufrufe
über alle Eingänge hinweg serialisieren.

Zugelassen sind die ursprünglichen festen Diagnoseaufträge sowie die
feste Software-Abnahmevorlage (deren tatsächliche Zulassung ist ausschließlich
Aufgabe des bestehenden Owners). Keine beliebigen Befehle, Git-Aktionen,
Hardwareoperationen oder neuen Ausführungsberechtigungen.

## Der bestehende Linux-Socketweg

`QueueEndpoint(private_directory)` benötigt ein ausdrücklich gewähltes,
existierendes Verzeichnis mit Zugriff nur für den aktuellen Nutzer. Es
öffnet nicht selbstständig einen Socket und kennt keine produktiven Pfade.
Der Caller kann `endpoint.open_server(worker=True, submit=existing_owner_callback)`
und `endpoint.open_server(worker=False)` verwenden. Der Sidecar leitet
an den Worker weiter, statt eine Datenbank zu öffnen. Beide Seiten prüfen
die lokale Peer-UID; die Socketpfade erhalten Modus 0600. Vorhandene
Pfade werden nicht überschrieben; ein belegter oder nach Abbruch
zurückgelassener Socket muss zuvor vom zuständigen Owner geprüft werden.
Der Caller startet und beendet die Server bewusst und ruft nach
`shutdown()` `QueueEndpoint.close_server(server)` auf. Die Socket-API ist
für Linux, die Formular- und Routingfunktionen sind unabhängig davon nutzbar.

Die öffentliche Version integriert nicht den lokalen privilegierten
`project_development`-Handler. Sie ist kein zweiter Owner und startet
weder einen Provider noch JoControl-Dienste. Die statische
`provider_status()`-Ausgabe beschreibt nur diesen isolierten Adapter,
nicht die Verfügbarkeit einer laufenden JoTasks-Installation.

## Formulare

`jocontrol_forms.read_form`, `validate_draft`, `draft_cookie` und
`drafts` erhalten die bisherigen begrenzten, skriptfreien Formulare.
Entwürfe sind manipulierbare Nutzereingaben und weisen keine Autorisierung nach.
Ein realer HTTP-Caller muss Session, CSRF, Origin, Berechtigungen und
bestehende Owner-Prüfungen bei jedem POST separat durchsetzen.

Quellcode (MIT), Dokumentation (CC BY 4.0). Die Tests verwenden ausschließlich
synthetische Owner und temporäre private Verzeichnisse, keine aktuelle
Installation, echten Aufträge, privaten Daten oder Provider-Zugänge.
