# Bauplan und Flotte (Entwurf)

Ziel: einen **Akari-Stack ausrollen**. Ein oder mehrere Rechner werden aus einer
Datei so eingerichtet, wie sie beschrieben sind, und lassen sich danach gemeinsam
überblicken. Die Oberfläche bleibt der Weg für Menschen; der Bauplan ist derselbe
Zustand als Text, für Umzüge, Wiederholungen und mehrere Rechner.

## 1. Der Bauplan eines Rechners

`/etc/akari/machine.toml` beschreibt, was Akari an einem Rechner einstellt. Er ist
**nicht** eine zweite Wahrheit: Die Quellen bleiben, wo sie heute sind
(`shares.json`, `firewall.json`, die networkd-Dateien, Rollen als Pakete, Konten
in `/etc/passwd`). Der Bauplan wird aus ihnen *gelesen* (export) und auf sie
*angewendet* (apply).

```toml
[machine]
name = "atlas"
timezone = "Europe/Berlin"
keyboard = "de"

[roles]
add = ["desktop", "container", "files"]        # was fehlt, kommt dazu
remove = []                                     # nur ausdrücklich: nie aus Versehen

[[accounts]]
name = "lucy"
admin = true
ssh_keys = ["ssh-ed25519 AAAA… lucy@laptop"]    # Passwörter nie im Bauplan

[[shares]]
name = "Fotos"
users = ["lucy"]
guest = true

[firewall]
on = true
rules = [{ port = "25565/tcp", from = "lan", comment = "Minecraft" }]

[network.ens3]
mode = "static"
address = "192.168.1.20/24"
gateway = "192.168.1.1"
dns = ["1.1.1.1"]

[updates]
auto = true
```

Befehle:

| Befehl | Was |
|---|---|
| `akari plan` | der Bauplan dieses Rechners, wie er jetzt ist |
| `akari plan diff DATEI` | was `apply` ändern würde, Zeile für Zeile |
| `akari plan apply DATEI` | anwenden, in fester Reihenfolge: Name, Zeit, Tastatur → Rollen → Konten → Freigaben → Firewall → Netzwerk |

Regeln:

- **Idempotent:** Zweimal anwenden ändert beim zweiten Mal nichts.
- **Nichts verschwindet stillschweigend:** Ein Bauplan ohne ein Konto löscht es
  nicht. Entfernen geht nur ausdrücklich (`remove`).
- **Mit Weg zurück:** Firewall und Netzwerk laufen über dasselbe „Behalten oder in
  90 Sekunden zurück“; `apply` wartet auf die Bestätigung, über SSH oder lokal.
- **Ohne Geheimnisse:** Passwörter stehen nie in der Datei. Neue Konten bekommen
  eins beim Anwenden (abgefragt, oder `--password-stdin`), oder nur SSH-Schlüssel.

In der Oberfläche: **Einstellungen → Allgemein → Bauplan** zeigt die Datei, lädt sie
herunter und nimmt eine hoch; der Unterschied steht vor dem Anwenden da.

## 2. Der Stack: mehrere Rechner aus einer Datei

Eine `stack.toml` nennt die Rechner und für jeden seinen Bauplan, mit gemeinsamen
Teilen, damit Konten und Firewall nicht dreimal geschrieben werden:

```toml
[common]
accounts = [{ name = "lucy", admin = true, ssh_keys = ["ssh-ed25519 AAAA…"] }]
firewall = { on = true }

[machines.atlas]
host = "atlas.local"
roles = ["desktop", "files"]

[machines.nova]
host = "192.168.1.31"
roles = ["container"]
plan = "nova.toml"                 # oder alles von Hand
```

`akari stack apply stack.toml` geht über **SSH** zu jedem Rechner, auf dem Akari
läuft, und führt dort `akari plan apply -` mit dem fertigen Bauplan aus. Das
braucht nichts Neues auf der anderen Seite und funktioniert auch ohne die
Oberfläche (Rolle Desktop entfernt). Ausgabe pro Rechner: was sich geändert hat,
was nicht ging.

## 3. Die Flotte in der Oberfläche

Der Server-Manager bekommt eine Seite **Rechner**: alle Rechner des Stacks mit
Zustand (erreichbar, Updates, Dienste, Rollen), wie die Server-Widgets, aber für
viele. Von dort: Bauplan eines Rechners ansehen, Updates überall, einen Rechner
hinzufügen.

**Woher der Zustand kommt:** Jeder Rechner beantwortet `akari status --json` über
SSH. Kein eigener Dienst, kein offener Port. Der Rechner, auf dem man die
Oberfläche öffnet, ist für diesen Moment die Zentrale; es gibt keine feste.

**Rechner hinzufügen:** Auf dem neuen Rechner `akari fleet join atlas`. Er zeigt
einen Code; auf atlas bestätigt, tauschen beide einen SSH-Schlüssel für das
Konto `akari-fleet` (nur `sudo akari …`, per `sudoers` beschränkt).

**Später mit Lucent:** Lucent kann dieselbe Liste halten und Stacks für Rechner
ausrollen, die einander nicht direkt sehen (anderes Netz). Das ist ein Transport
mehr, kein anderes Modell.

## Stand

- **Schritt 1, Bauplan: gebaut.** `akari plan`, `plan diff`, `plan apply`, die Seite unter Einstellungen → Allgemein.
  Der Bauplan wird bei jedem Aufruf frisch aus dem Rechner gelesen; eine Datei `machine.toml` hält Akari nicht mit.
- **Schritt 2, Stack: gebaut.** `akari stack show|diff|apply STACK.toml [--only NAME]`. Pro Rechner: `host` (oder `local`),
  `user`, `port`, `ssh_options`, `roles` als Kurzform, `plan` als Datei daneben, und jeder Bauplan-Abschnitt.
  Zusammengeführt: `[common]`, dann die Plan-Datei, dann der Eintrag; Konten und Freigaben nach Namen, Rollen addiert.
  Übertragen wird der fertige Bauplan in eine Datei auf dem Rechner, angewendet mit `ssh -t … sudo akari plan apply`,
  damit sudo, Passwörter neuer Konten und das Behalten dort fragen können. Ein Rechner, der nicht erreichbar ist,
  hält die anderen nicht auf.
- **Schritt 3, Flotte: gebaut.** Auf dem neuen Rechner `sudo akari fleet join LEITER`: er holt den öffentlichen
  Flotten-Schlüssel (`GET /api/fleet/key`) und fragt an (`POST /api/fleet/join`). Beide Seiten zeigen einen
  Code aus beiden Schlüsseln (vier Gruppen zu vier Zeichen). Erst wenn am neuen Rechner bestätigt ist, dass der
  Leiter denselben zeigt, richtet er das Konto `akari-fleet` ein (nur dieser Schlüssel, `restrict`,
  erzwungener Befehl `akari-fleet-shell`, der nur `akari status|plan|update|role|service|firewall|network|share|host|user`
  durchlässt, und sudoers nur für `/usr/bin/akari`). Danach angenommen im Server-Manager unter Flotte oder mit `akari fleet accept CODE`. Danach
  fragt der Leiter `akari status --json` über SSH, mit geprüftem Host-Schlüssel (eigene known_hosts), und kann
  Updates anstoßen. `akari fleet remove NAME` beim Leiter, `sudo akari fleet leave` am Rechner.
  Wer den Leiter verwaltet, kann damit auf jedem Rechner der Flotte, was `akari` kann.

## Reihenfolge

1. **Bauplan lokal:** `akari plan`, `diff`, `apply`, dazu die Seite in den
   Einstellungen. Auch allein nützlich: ein Rechner neu aufgesetzt, Datei drauf, fertig.
2. **Stack über SSH:** `akari stack apply`, Ausgabe pro Rechner.
3. **Flotte:** `akari fleet join`, das Konto `akari-fleet`, die Seite Rechner im
   Server-Manager.
4. **Lucent** als Zentrale für Rechner in anderen Netzen.

## Offene Fragen

- **Format:** TOML (gut lesbar, Python liest es seit 3.11 von selbst) oder YAML
  (verbreiteter für Stacks, braucht eine Bibliothek)? Vorschlag: TOML.
- **Container im Bauplan:** nur die Rolle, oder auch Compose-Projekte darin (mit
  Pfad zur `compose.yaml`)? Vorschlag: Compose-Dateien als Verweis in Schritt 2.
- **Wer darf `apply`:** nur Konten, die verwalten (wie heute alles Ändernde).
