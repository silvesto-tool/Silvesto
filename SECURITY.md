# Sicherheit / Security

## Sicherheitslücke melden / Reporting a vulnerability

**DE** — Bitte **kein öffentliches Issue** anlegen. Melde die Lücke vertraulich über GitHub: Reiter **Security → Report a vulnerability** in diesem Repository. Hilfreich sind die betroffene Datei, eine kurze Beschreibung und die Schritte zum Nachstellen. Bitte keine echten API-Schlüssel, Passwörter oder Depotdaten mitschicken.

**EN** — Please do **not** open a public issue. Report it privately on GitHub: **Security → Report a vulnerability** in this repository. The affected file, a short description and the steps to reproduce are helpful. Please do not include real API keys, passwords or portfolio data.

Das Projekt wird in der Freizeit gepflegt; es gibt keine zugesicherte Reaktionszeit. Unterstützt wird nur der aktuelle Stand des Hauptzweigs. / This project is maintained in spare time, without a guaranteed response time. Only the current state of the main branch is supported.

## Wofür die App gedacht ist / Intended use

- **Lokaler Betrieb.** Die App ist für den eigenen Rechner oder das eigene Heimnetz gebaut. Sie gehört nicht ungeschützt ins Internet. Wer von außen zugreifen will, stellt ein VPN oder einen Reverse Proxy mit HTTPS und eigener Anmeldung davor.
- **Admin-Rechte bedeuten vollen Zugriff.** Admins können Datenbanken bearbeiten, Jobs starten und Formeln hinterlegen, die das Programm auswertet. Admin-Zugänge nur an Personen geben, denen du den Rechner anvertrauen würdest.
- **Eigene Erweiterungen** (`tradinglib/indicator/`, `tradinglib/providers/plugins/`) laufen als normaler Python-Code mit allen Rechten der App. Nur Dateien verwenden, die du geprüft hast.

**EN** — The app is built for your own computer or home network; do not expose it to the internet unprotected (use a VPN, or a reverse proxy with HTTPS and its own login). Admin accounts have full access to databases, jobs and formulas. Extension files run as ordinary Python code with the rights of the app.

## Zugangsdaten / Credentials

API-Schlüssel liegen verschlüsselt in `database/credentials.json`, der Schlüssel dazu in `database/secret.key`. **Wer beide Dateien hat, kann alles entschlüsseln.** Deshalb:

- den Ordner `database/` nicht in Cloud-Ordnern, Repositories oder Fehlerberichten teilen; `config.yaml` enthält die Passwort-Hashes der Benutzer;
- wer mag, verschiebt den Schlüssel in den Schlüsselbund des Betriebssystems (Windows-Anmeldeinformationsverwaltung, macOS-Schlüsselbund, Secret Service):

  ```
  pip install keyring
  python -m tradinglib.ksplib /to_keyring
  ```

  Zurück geht es mit `/to_file`, z. B. vor einem Umzug auf einen anderen Rechner: Der Schlüsselbund wandert nicht mit dem Ordner mit.
- Standardpasswörter sofort ändern.

**EN** — API keys are encrypted in `database/credentials.json`; the key is in `database/secret.key`. **Anyone holding both files can decrypt everything.** Do not share the `database/` folder. Optionally move the key to the operating system's keyring with the commands above; `/to_file` moves it back, e.g. before changing computers.
