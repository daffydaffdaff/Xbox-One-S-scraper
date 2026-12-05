# Xbox-One-S-Bot (Kleinanzeigen)

## Dateien
    scraper.py                    Suche, Filter, Benachrichtigung
    requirements.txt              Python-Pakete
    seen_ads.json                 Gedächtnis (bereits geprüfte/gemeldete IDs)
    .github/workflows/main.yml    GitHub Actions

## 1. Einrichtung
1. Neues Repository anlegen, alle Dateien hochladen (Ordner .github/workflows beibehalten).
2. Settings > Secrets and variables > Actions > New repository secret:

| Secret          | Inhalt |
|-----------------|--------|
| NTFY_TOPIC      | langer, zufälliger Name, z. B. xbox-8fk2q9zr7m (wer ihn kennt, kann mitlesen) |
| SMTP_USER       | deine Absender-Mailadresse |
| SMTP_PASSWORD   | App-Passwort (Gmail: 2-Faktor aktivieren, dann App-Passwort erzeugen) |
| EMAIL_TO        | Empfängeradresse |
| SMTP_HOST       | optional, Standard smtp.gmail.com |
| SMTP_PORT       | optional, Standard 465 (587 = STARTTLS) |
| NTFY_SERVER     | optional, Standard https://ntfy.sh |

3. In der ntfy-App dasselbe Topic abonnieren.
4. Actions > Xbox-Scraper > Run workflow, dry_run = 1. Im Log müssen bei "Suche ..." Anzeigen erscheinen.
5. Danach mit dry_run = 0 laufen lassen. Der erste echte Lauf meldet auch bereits vorhandene Treffer.

## 2. cron-job.org
- URL: https://api.github.com/repos/DEIN_NAME/DEIN_REPO/actions/workflows/main.yml/dispatches
- Methode: POST
- Header: `Authorization: Bearer DEIN_TOKEN`, `Accept: application/vnd.github+json`, `Content-Type: application/json`
- Body: `{"ref":"main"}`
- Token: Fine-grained Personal Access Token, nur dieses Repo, Berechtigung "Actions: Read and write"
- Intervall: alle 10 Minuten. Erfolg = Status 2xx.

Achtung Freiminuten: Private Repos haben im Free-Plan 2.000 Actions-Minuten pro Monat.
Alle 10 Minuten sind ca. 4.300 Läufe. Entweder das Repo öffentlich machen (Standard-Runner
kostenlos, Secrets bleiben geheim, Code und Logs sind sichtbar) oder nur alle 30 Minuten starten.

## 3. Checkliste Such-URL

    Abholung: https://www.kleinanzeigen.de/s-konsolen/bielefeld/preis::60/xbox-one-s/k0c279l1056r50
    Versand:  https://www.kleinanzeigen.de/s-konsolen/preis::60/xbox-one-s/k0c279+konsolen.versand_s:ja

| Teil im Pfad            | Bedeutung |
|-------------------------|-----------|
| s-konsolen, c279        | Kategorie Konsolen |
| bielefeld, l1056        | Ort Bielefeld (Orts-ID, nicht die PLZ) |
| r50                     | Umkreis 50 km |
| preis::60               | Höchstpreis 60 € |
| xbox-one-s              | Suchbegriff |
| +konsolen.versand_s:ja  | Versand möglich |

- [ ] Beide URLs öffnen und prüfen: Preis, Umkreis bzw. Versand als Filter aktiv?
- [ ] Falls nicht: Filter auf der Seite selbst setzen, URL kopieren, in SEARCHES (scraper.py) einsetzen.
- Preis und Versand prüft der Code zusätzlich selbst.

## 4. Filter anpassen
Oben in scraper.py: MAX_PRICE, MIN_PRICE, RADIUS_KM, NEGATIVE, CONTROLLER.
Das Log zeigt bei jeder geprüften Anzeige den Ablehnungsgrund.
Anzeigen nur mit "VB" ohne Zahl werden nicht gemeldet, weil der Preis unbekannt ist.

## 5. Sperren
- Bei HTTP 403/429 oder IP-Sperre pausiert der Bot 2 Stunden. Der Lauf wird rot.
- Der Bot umgeht keine Sperren. Header und Pausen senken das Risiko, garantieren nichts.
- Bleibt GitHub dauerhaft gesperrt: Skript zu Hause laufen lassen (PC/Raspberry Pi) oder den
  Suchauftrag mit Benachrichtigung in der Kleinanzeigen-App nutzen.
- Die Nutzungsbedingungen von Kleinanzeigen untersagen automatisiertes Auslesen ohne Erlaubnis.
  Auch die robots.txt schließt solche Filter-URLs für Bots aus.
  Nutzung auf eigenes Risiko, Intervall moderat halten.
