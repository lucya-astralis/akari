# Akari OS

**Dein eigener Server. Verwaltet im Browser. Und wenn du willst, auch ein PC.**

Akari OS ist ein Server auf Debian 13 (trixie), den man ganz im Browser verwaltet:
was er tut (Rollen wie Container-Host oder Dateiserver), seine Dienste, Updates,
Konten und den Rechner selbst. Die Oberfläche ist einfach, die Verwaltung
vollständig, gebaut in [Facet](../facet). Dieselbe Oberfläche ist auch ein Desktop
mit Fenstern, Terminal, Dateien, Browser, Musik und Linux-Programmen: so kann der Server
auch als PC dienen. Teil von lucya.systems; Lucent kann ihn mitverwalten, Akari OS
braucht es nicht.

## Wofür

- **Zuerst ein Server.** Rollen hinzufügen und wieder entfernen wie bei Windows
  Server (Server-Manager), Dienste mit Protokoll, Updates mit apt, Konten, Name,
  Zeit, Tastatur, Netzwerk. Alles im Browser, nichts davon verlangt die Konsole.
- **Auch ein PC.** Der Desktop im Browser gehört dazu und ist vorinstalliert: jedes
  Konto hat seine eigenen Desktops, Linux-Programme laufen als Fenster. Zum
  Surfen hat Akari einen eigenen Browser: Chromium läuft auf dem Server ohne
  Bildschirm, Tabs, Adressleiste, Dialoge und Downloads sind Akaris Oberfläche.
- **Auch ohne Oberfläche.** Die Oberfläche im Browser ist selbst eine Rolle,
  *Desktop*, und lässt sich entfernen. Dann verwaltet `akari` den Rechner an der
  Konsole und über SSH: ein Manager im Vollbild (Maus und Tastatur) und Befehle für
  alles, was die Oberfläche kann.

## Aufbau in Paketen

| Paket | Was | |
|---|---|---|
| `akari` | der Kern: Rollen, Dienste, Updates, Konten, System; der Befehl `akari`, die Begrüßung, die Konsole | immer |
| `akari-server` | Werkzeuge und Einstellungen für einen Server: fail2ban, zram, BBR, Journal, Editor, git, curl, Netzwerk-Werkzeuge, Netzlaufwerke (SMB, NFS, iSCSI) | immer |
| `akari-shell` | zsh mit oh-my-zsh, powerlevel10k und fastfetch; Microsoft Edit (`msedit`) als Editor | immer |
| `akari-web` | akarid, die Anmeldung, die Sitzungen, die Oberfläche, Caddy | Rolle *Desktop* |
| `akari-desktop` | die Rolle *Desktop*: `akari-web` und der PC-Teil (TigerVNC, Chromium für den Browser, Schriften) | vorinstalliert |
| `akari-role-*` | die übrigen Rollen: `container` (Docker, Compose), `files` (Samba), `vpn` (WireGuard) | wählbar |

### Versionen

Jedes Paket hat seine eigene Version (`debian/versions`) und steigt nur in
einem Release, das etwas in ihm geändert hat; ein Update lädt also nur, was
sich geändert hat. Das Release selbst ist die Version in `debian/changelog`;
ein Rechner steht auf der neuesten seiner Akari-Pakete (Einstellungen →
Allgemein zeigt sie und jedes Paket). Vor einem Release sagt

```bash
tools/release.py 1.2.3 --dry
```

welche Pakete steigen (nach den Dateien seit dem letzten Tag `v*`, Tabelle
`OWNERS` im Skript); ohne `--dry` schreibt es `debian/versions`.

## akari in der Konsole

```
akari                        der Manager im Vollbild: Übersicht, Rollen, Dienste, Updates, Konten, System
akari roles | role add|remove ID
akari user list | add NAME [--admin] | remove NAME | passwd NAME | admin NAME on|off | ssh-password NAME on|off
akari service list [--failed] | status | start | stop | restart | enable | disable | log NAME
akari update [status] | check | install | auto on|off
akari host [name NEU] · akari time [--zone ZONE] [--ntp on|off] · akari keyboard [LAYOUT]
akari share list | set NAME [--users a,b] [--read-only on] [--guest on] | remove NAME
akari vpn [status] | add NAME [--route lan|all] | remove NAME | set [--endpoint E] [--port P] [--dns D]
akari drive list | set NAME --type smb|nfs|iscsi --server S --remote R [--user U] | on|off|remove NAME | scan TYP --server S
akari network [set PORT --dhcp | --address A/24 --gateway G] [--dns D] · keep · revert
akari compose [list] | set NAME compose.yaml [--env .env] | up|down|restart|update|backup|logs NAME | restore NAME DATEI
akari compose adopt PROJEKT | accept NAME [--accept FP] | auto NAME update|backup on|off | forget NAME [--delete] | maint
akari proxy [list] | add NAME PORT [--tls internal|public] [--access lan|any] | remove NAME | external ADRESSE…|off
akari firewall [on|off] · allow PORT [--from lan] · deny PORT · container PORT|default --from any|lan|proxy|closed|NETZ · keep · revert
akari plan [show] | diff DATEI | apply DATEI      der Bauplan des Rechners (docs/bauplan-und-flotte.md)
akari stack show | diff | apply STACK.toml [--only NAME]   mehrere Rechner aus einer Datei, über SSH
akari fleet [list] | accept CODE | reject | remove NAME · hier: sudo akari fleet join LEITER | leave
akari status · akari reboot · akari poweroff
```

Schauen darf jeder, ändern braucht Root (`sudo akari …`). Es ist derselbe Code wie
im Browser: ein apt-Auftrag aus der Konsole erscheint auch dort und umgekehrt.

## Starten

```bash
docker compose pull && docker compose up -d     # das fertige Image von ghcr.io
docker compose logs akari                       # beim ersten Start: der Einrichtungslink
```

Selbst bauen statt ziehen: `docker compose up -d --build`. Zum Entwickeln
mit eingehängtem Code: `docker compose -f compose.yaml -f compose.dev.yaml up -d --build`
(oder `COMPOSE_FILE=compose.yaml:compose.dev.yaml` in `.env`, unter Windows mit `;`).

Der Link `http://127.0.0.1:8130/?token=…` führt zur Einrichtung des ersten
Kontos. Danach meldet man sich am Login-Bildschirm an; weitere Konten legt
ein Konto, das verwalten darf, unter **Einstellungen → Konten** an.

## Entwickeln

Akari OS wird zur echten Distribution ([docs/distro.md](docs/distro.md)); gearbeitet
wird deshalb in einer Debian-13-VM in QEMU, ohne Fenster, nur über SSH:

```bash
tools/devvm.sh init && tools/devvm.sh start && tools/devvm.sh wait
tools/devvm.sh build              # die Pakete (.deb) aus diesem Checkout, gebaut in der VM
tools/devvm.sh install            # … und mit apt in die VM installiert
tools/devvm.sh deploy             # danach: nur den Code über das Paket legen, akarid startet neu
tools/devvm.sh ssh                # eine Shell in der VM
```

Im Browser auf dem Mac: `https://127.0.0.1:8443` (eigenes Zertifikat, der Browser
fragt einmal). Prüfen von außen: `tools/devvm.sh ssh sudo /opt/akari/src/tools/e2e-system.sh`.

Die Pakete: `akari` (akarid, Agent, Oberfläche, Units, PAM, Caddy-Konfiguration),
`akari-shell` (zsh mit oh-my-zsh, powerlevel10k, Schriften, fastfetch) und
`akari-desktop` (alles zusammen mit Apps, Schriften, Zeigern und Gast-Werkzeugen).
Was Debian nicht hat, holt `tools/vendor.sh` auf festen Ständen (`vendor.lock`).
Systemidentität und Paketquelle liegen im Repo `akari-distro`.

## Installieren

Auf einem Debian 13, aus der Paketquelle (Anleitung und Schlüssel:
[apt.lucya.systems](https://apt.lucya.systems/)):

```bash
sudo curl -fsSLo /usr/share/keyrings/akari-archive-keyring.gpg https://apt.lucya.systems/akari-archive-keyring.gpg
sudo curl -fsSLo /etc/apt/sources.list.d/akari.sources https://apt.lucya.systems/akari.sources
sudo apt update && sudo apt install akari-desktop akari-base
```

Gebraucht wird QEMU (macOS: MacPorts `sudo port install qemu`, Linux: `apt install
qemu-system-x86`) und in `.devvm/` das Image `debian-13-genericcloud-amd64.qcow2`
von cloud.debian.org. Die Tests: `python -m pytest`.

## Aufbau

```
Browser ──► akarid (root im Container, 6 Capabilities)
              Login, Konten, Sitzungen, Oberfläche
              │  Unix-Socket /tmp/akari/<uid>/agent.sock (0700)
              ▼
            Session-Agent, einer pro angemeldetem Konto, läuft als dieser Benutzer
              Terminal (zsh) · Dateien · Editor · Einstellungen
              Linux-Apps: Xvnc + matchbox + App, VNC nur über Unix-Socket (0600)
```

| Datei | |
|---|---|
| `akari/gateway.py` | akarid: Tür, Login, Konten-API, Weiterleitung an den Agenten (HTTP und WebSocket) |
| `akari/accounts.py` | Konten → `/etc/passwd`, `group`, `shadow` (liegen im Volume, `/etc` verweist dorthin) |
| `akari/agents.py` | startet und beendet Session-Agenten als der jeweilige Benutzer |
| `akari/agent.py` | der Agent: `term.py`, `files.py`, `display.py`, `system.py` |
| `akari/static/` | `login.html` (Login), `index.html` (Desktop), `apps/*.js` |
| `image/rootfs/` | was Akari OS zur Distro macht: `os-release`, zsh, fastfetch, `/etc/skel` |
| `tools/logo.py` | rechnet den Adler aus dem SVG in Blockzeichen für fastfetch um |

## Konten und Trennung

- Jedes Konto ist ein Linux-Benutzer (UID ab 1000) mit Home `/data/homes/<name>` (0700).
- Alles, was ein Konto startet, läuft unter seiner UID: Shell, Browser, Dateioperationen.
- Ein Display einer Linux-App ist nur für seinen Besitzer erreichbar: VNC über einen
  Unix-Socket mit 0600, X nur mit MIT-Cookie.
- **Benutzer wechseln** beendet nur die Sitzung im Browser, die Apps laufen weiter.
  **Abmelden** beendet alles, was unter dieser UID läuft.
- Passwörter prüft akarid (scrypt). `su` und `sudo` gehen nicht, `no-new-privileges`
  verbietet Setuid-Programme.

## Desktops

Ein Konto kann mehrere Desktops haben ("Arbeit", "Spielwiese"). Nach dem
Passwort fragt der Login-Bildschirm, welcher; mit nur einem geht es direkt
hinein. Jeder Desktop hat eigene laufende Apps, einen eigenen Browser (Profil und
Tabs) und ein eigenes Aussehen (`~/.config/akari/desktops/<id>/`). Oben rechts steht der
Name; ein Klick darauf wechselt, die Apps laufen weiter. **Desktop beenden**
beendet nur seine Apps.

## Einstellungen

Wie in macOS eine App für alles, oben das eigene Konto, darunter in Gruppen:

- **Persönlich:** Darstellung, Schreibtisch & Leiste
- **Netzwerk & Freigaben:** Netzwerk, Firewall, Netzlaufwerke, Dateifreigabe, Fernzugriff (SSH)
- **System:** Allgemein (Gerätename, Version, Bauplan, Neustart), Datum & Uhrzeit, Tastatur, Updates, Software, Konten
- **Verbunden:** Lucent

Seiten, die den Rechner ändern, sehen nur Konten, die verwalten.

## Was eine Rolle ist und was nicht

- **Keine Rolle** ist, was jeder Server braucht, um verwaltet und erreicht zu werden
  oder fremde Dinge zu nutzen: Netzwerk, Firewall, Fernzugriff (SSH), Netzlaufwerke,
  Updates, Konten, Zeit. Das ist immer da, ohne Schalter.
- **Eine Rolle** ist ein Dienst, den der Rechner anderen anbietet, mit eigener
  Server-Software und eigenen Ports, den nicht jeder Rechner braucht.
- **Jede Rolle erscheint dort, wo man sie benutzt**, auch bevor sie hinzugefügt ist:
  als Seite der Einstellungen, wenn sie Einstellungssache ist, sonst in ihrer App.
  Fehlt sie, steht dort ein Schalter, der genau diese Rolle hinzufügt. Entfernt wird
  im Server-Manager, der alle zeigt und bei jeder sagt, wo sie zu finden ist.
- **Eine Rolle bringt ihre Widgets mit** (`widgets` in `akari/roles.py`): der
  Container-Host das Widget Container, der Dateiserver das Widget Freigaben (wer
  gerade verbunden ist, wie voll sie sind). In der Widget-Galerie stehen sie unter
  „Von Rollen“; fehlt die Rolle, fügt der Knopf dort sie hinzu. Geht die Rolle,
  verschwindet ihr Widget vom Schreibtisch und kommt mit ihr an seinen Platz zurück.

| Rolle | zu finden |
|---|---|
| Dateiserver (Samba) | Einstellungen → Dateifreigabe |
| Container-Host (Docker) | App Docker |
| VPN (WireGuard) | Einstellungen → VPN |
| Desktop | nur im Server-Manager: die Oberfläche schaltet sich nicht selbst ab |
| Medienserver *(geplant)* | Einstellungen → Medienfreigabe |
| Spieleserver, Cloud Gaming *(geplant)* | ihre eigenen Apps |

Eine geplante Rolle bekommt ihre Seite oder App, wenn sie gebaut ist.

## Dateien

Die App Dateien zeigt das Home, die Netzlaufwerke und die Freigaben dieses
Rechners, jeweils mit den Rechten des angemeldeten Kontos (der Agent läuft
als dieses Konto; ein Pfad muss außerdem in einem dieser Orte liegen, auch
über Links).

- Seitenleiste mit Favoriten (Home, Schreibtisch, Dokumente …), Netzwerk
  (Laufwerke, getrennte ausgegraut, und Freigaben) und Papierkorb.
- Liste mit sortierbaren Spalten oder Symbole mit Vorschaubildern;
  Vorschau rechts (Bilder, Video, Audio, Text), Leertaste für eine große
  Vorschau, auch PDF.
- Mehrfachauswahl (Klick, ⌘/Strg, Umschalt, ⌘A), Umbenennen direkt im
  Namen (F2), Duplizieren, Komprimieren zu ZIP, Entpacken von zip und tar
  (nichts landet außerhalb des neuen Ordners), mehrere Einträge oder Ordner
  als ZIP laden.
- Ziehen auf Ordner, Orte oder den Pfad verschiebt, mit Strg/Alt oder auf
  ein anderes Laufwerk wird kopiert. Dateien und ganze Ordner vom Computer
  hineinziehen lädt sie hoch, mit Fortschritt.
- Suchen: Tippen filtert den Ordner, Enter sucht in allen Unterordnern.
- Papierkorb nach freedesktop (`~/.local/share/Trash`, mit `.trashinfo`),
  Wiederherstellen an den alten Ort. Auf Netzlaufwerken und Freigaben gibt
  es keinen Papierkorb: dort wird nach Rückfrage endgültig gelöscht.
- Informationen (⌘I): Größe eines Ordners, Besitzer, Rechte, Typ.
  *Im Terminal öffnen* startet ein Terminal in dem Ordner.

Vorschauen liefert `/api/fs/view` nur für Bilder, Video, Audio und PDF, mit
festem Typ, nosniff und Sandbox; HTML aus einem Home läuft nie auf diesem
Origin.

## Netzlaufwerke

Akari hängt von Haus aus Speicher anderer Rechner ein (die Werkzeuge kommen mit `akari-server`): Freigaben
von Windows, Samba und NAS (SMB), NFS-Exporte und iSCSI-Platten. Unter
**Einstellungen → Netzlaufwerke** (oder `akari drive`) trägt man den Server ein, **Suchen** fragt
ihn, was er anbietet, und ein Klick wählt es aus. Jedes Laufwerk wird zu einer
systemd-Mount-Unit in `/etc/systemd/system` (`_netdev`, `nofail`, nach
`remote-fs.target`): es kommt nach jedem Start wieder, und ein fehlender Server
hält den Start nicht auf. Gespeichert wird nur, was sich auch einhängen lässt;
sonst steht in der Meldung, warum nicht (falsches Passwort, Freigabe fehlt, Server
nicht erreichbar).

- Die Liste liegt in `/etc/akari/drives.json` (ohne Passwörter), die Passwörter für
  SMB und CHAP in `/etc/akari/drives/<Name>.cred` (nur root, 0600).
- SMB: die Dateien gehören einem Konto hier (oder root); *Alle Konten dürfen* gibt
  sie der Gruppe `akari-drives`, in der jedes Konto ist. NFS behält die Rechte des
  Servers.
- iSCSI: Akari meldet sich mit open-iscsi an (auf Wunsch mit CHAP) und hängt das
  Dateisystem der LUN ein. Eine leere Platte formatiert es mit ext4, nur wenn man
  es ankreuzt und nur, wenn wirklich nichts darauf ist (`wipefs`).
- Ein Ordner, in dem schon Dateien liegen, wird nicht verdeckt.
- `rpcbind`, das der NFS-Client mitbringt, lauscht nur auf diesem Rechner (127.0.0.1),
  nicht im Netz; NFSv4 braucht es gar nicht.

## VPN

Die Rolle VPN (`akari-role-vpn`: WireGuard und qrencode) bringt Handys und
Laptops von unterwegs ins eigene Netz. Unter **Einstellungen → VPN** (oder
`akari vpn`) stehen die Adresse von außen, der Port (UDP, 51820; die Firewall
öffnet ihn mit der Rolle) und ein DNS-Server; **Gerät hinzufügen** zeigt einen
QR-Code für die WireGuard-App und die Datei dazu, *einmal*: Akari behält nur den
öffentlichen Schlüssel des Geräts. Je Gerät: nur das Heimnetz oder alles über
diesen Rechner.

- `/etc/akari/vpn.json` ist der Plan (Port, Netz, Geräte mit öffentlichem
  Schlüssel), daraus wird `/etc/wireguard/akari0.conf` (nur root), das
  `wg-quick@akari0` startet; neue Geräte liest WireGuard mit `wg syncconf`,
  verbundene bleiben verbunden.
- Weiterleitung kommt mit dem Paket (`/usr/lib/sysctl.d/60-akari-vpn.conf`), das
  Maskieren in einer eigenen nft-Tabelle `inet akari_vpn`, die mit dem Interface
  kommt und geht; mit Docker lässt `DOCKER-USER` das VPN durch.
- Rolle entfernen hält WireGuard an; Geräte und Schlüssel bleiben.

## Docker: Stacks, Adressen, Container-Ports

Wofür die meisten Server da sind: ein Debian mit Docker und ein paar
Compose-Projekten. Die Docker-App (und `akari compose`, `akari proxy`) macht das
ohne Handarbeit und sicher.

- **Stacks** sind Compose-Projekte unter `/srv/stacks/NAME` (Datei `0640`,
  `.env` `0600`, Ordner `0750`). Neu anlegen, bearbeiten, starten, anhalten,
  aktualisieren; ein Projekt, das schon von Hand läuft, **übernehmen**: seine
  Dateien bleiben, wo sie sind. Aufträge laufen in einer eigenen Unit
  (`akari-stack-NAME`), das Fenster darf zu.
- **Prüfung vor allem anderen.** Akari liest die Datei, wie Compose sie liest
  (`compose config`), und sucht, was den Stack zu root auf dem Rechner macht:
  `privileged`, gefährliche `cap_add`, `network_mode`/`pid`/`ipc: host`,
  Geräte, abgeschaltete Schutzprofile, der Docker-Socket, Ordner wie `/etc`,
  `/home`, `/var/lib/docker`. So ein Stack wird weder gesichert noch gestartet,
  bevor ein Admin genau diese Funde abhakt (ihr Fingerabdruck steht im Stack;
  ändert sich die Datei, wird neu gefragt, auch bei übernommenen). Aus Lucent
  lässt sich so etwas nie erlauben. Hinweise ohne Gefahr: offene Ports, Ordner
  außerhalb des Stacks, `latest`, kein `restart`.
- **Updates**: nachts (`akari-stacks.timer`, 04:30) lädt Akari neue Images und
  meldet sie (Docker-App, Lucent-Ereignis `stack.update_available`); Stacks mit
  *Aktualisiert sich selbst* starten damit neu (`stack.updated`, bei Fehlern
  `stack.failed`).
- **Sicherungen**: *Nachts sichern* oder *Jetzt sichern* hält den Stack kurz an
  und packt Ordner und benannte Volumes nach `/srv/backups/stacks/NAME/`
  (`0600`, die letzten sieben). Wiederherstellen ersetzt beides; das Auspacken
  lässt nichts außerhalb seines Platzes zu (keine Geräte, kein `..`, nichts
  durch Verweise, kein setuid), Besitzer bleiben. Bevor etwas anhält, prüft
  Akari die Compose-Datei der Sicherung wie jede andere (Gefahren nur, wenn sie
  erlaubt sind) und ob die Volumes darin zu diesem Stack gehören; nach dem
  Auspacken prüft es noch einmal, was jetzt wirklich im Ordner liegt.
- **Adressen**: ein Name mit HTTPS für einen Container-Port, von Caddy (Let's
  Encrypt oder Caddys eigenes Zertifikat), für alle oder nur das lokale Netz.
  Ein Name führt nur zu `127.0.0.1:PORT`, nie zu Akaris eigenen Türen; was Akari
  schreibt (`/etc/akari/caddy/`), prüft `caddy validate` vor dem Neuladen.
- **Ein anderer Server ist der Reverse Proxy** (Nginx Proxy Manager, Traefik,
  ein anderer Akari): seine Adressen eintragen. Caddy glaubt dann nur ihm das
  `X-Forwarded-For`, und in der Firewall lässt sich ein Container-Port nur für
  ihn öffnen (`--from proxy`).
- **Container-Ports in der Firewall**: Docker veröffentlicht Ports per NAT an
  der Eingangskette vorbei. Ist die Firewall an, entscheidet eine eigene
  Forward-Kette vor Dockers Regeln über jede neue Verbindung zu einem
  veröffentlichten Port: von überall, aus dem lokalen Netz (Standard), nur vom
  Reverse Proxy, ein Netz, oder gesperrt. Container untereinander und Antworten
  laufen durch; Ports nur auf `127.0.0.1` sind ohnehin nie von außen erreichbar.

Lucent sieht unter **Stacks** jeden Stack mit Zustand, Updates, Containern und
Sicherungen; es kann starten, anhalten, aktualisieren, sichern,
wiederherstellen, übernehmen und neue Stacks ohne Gefahren anlegen. Dateien und
`.env` zeigt es nie. Ereignisse: `container.died`, `container.unhealthy`.

## SSH

Ein Konto, das verwaltet, schaltet SSH unter **Einstellungen → Fernzugriff (SSH)** ein
(Port 2222, in `compose.yaml` an `127.0.0.1` gebunden). Jedes Konto legt dort
seine öffentlichen Schlüssel ab (`~/.ssh/authorized_keys`) und entscheidet
selbst, ob sein Passwort über SSH gilt. Ohne diese Wahl steht im `shadow` `*`:
Schlüssel gehen, Passwörter nicht. sshd läuft ohne PAM, ohne Weiterleitungen,
root darf nicht. Die Host-Schlüssel liegen in `/data/system/ssh/`.

## Akari OS als Distro

- `/etc/os-release`: `NAME="Akari OS"`, `ID=akari`, `ID_LIKE=debian`.
- zsh ist die Shell jedes Kontos: oh-my-zsh mit powerlevel10k (Stil "lean" in
  Facets Farben), Autosuggestions, Syntax-Hervorhebung, git, z. Beides liegt nur
  lesbar in `/usr/share`, systemweit eingerichtet in `/usr/share/akari/zsh/`;
  eigene Zeilen in `~/.zshrc`, eigener Prompt mit `p10k configure`.
  Das Web-Terminal nutzt MesloLGS NF, die Schrift, für die p10k gemacht ist.
- fastfetch begrüßt jedes neue Terminal mit dem Adler (`/etc/xdg/fastfetch/config.jsonc`).
  `AKARI_QUIET=1` in `~/.zshrc` schaltet das ab.
- Die Konsole am Rechner selbst läuft in kmscon (aus trixie-backports, über Akaris
  Paketquelle) mit MesloLGS NF: p10k-Symbole, 256 Farben, Akaris Zeichen und der
  QR-Code vor der Anmeldung, danach die Begrüßung (`update-motd.d/10-akari`).
  Ohne DRM (serielle Konsole) übernimmt agetty mit akari-bases Begrüßung.

## Grenzen gegenüber lucya-aio

Die anderen Tools laufen unter aio ohne Capabilities. Akari OS braucht als
Login-Manager sieben (`compose.yaml`): SETUID, SETGID, CHOWN, FOWNER, DAC_OVERRIDE,
KILL und SYS_CHROOT (für sshd). Dazu `shm_size: 512m` für Chromium (den Browser) und ein tmpfs auf
`/run` für sshd. Das muss die aio-Vorlage für Akari bekommen.

Weiterhin: Root-Dateisystem nur lesbar, kein `apt install` zur Laufzeit,
Programme kommen ins Image.

## sudo und Software

Konten, die verwalten, sind in der Gruppe `akari-admin` und dürfen `sudo`, mit
ihrem Akari-Passwort. Dafür ist das Root-Dateisystem beschreibbar und
Setuid-Programme gehen. Ein apt-Hook (`/usr/local/sbin/akari-apt-record`) schreibt
nach jedem dpkg-Lauf die zusätzlich installierten Pakete nach
`/data/system/apt/packages.list`; nach einem Image-Update spielt akarid sie beim
Start wieder ein (`akari/software.py`, Log in `/data/system/logs/apt-restore.log`).
Was von Hand unter `/etc`, `/usr` oder `/opt` geändert wird, überlebt ein Update
nicht. Ohne sudo: `docker compose -f compose.yaml -f compose.locked.yaml up -d`.

## Sprache

Deutsch ist die Quelle, `akari/static/i18n/en.js` die englische Fassung
(genaue Texte und Muster für Texte mit Werten). Gewählt wird unter Einstellungen →
Darstellung → Sprache, sonst gilt die Sprache des Browsers.

## Wer verwaltet was

Damit nichts doppelt verwaltet wird, hat jedes Ding genau einen Chef. Für die ganze
Suite steht das samt den Abläufen in `ROLLEN.md` im lucent-Repo, für diesen Rechner gilt:

| Was | Chef | die anderen |
|---|---|---|
| der Rechner: Pakete, Updates, Konten, SSH, die Docker Engine, eigene Container | **Akari OS** | Lucent zeigt Akaris Seiten und löst über den Connector Aktionen aus; die Daten bleiben bei Akari |
| Lucent und seine Tools (Container mit dem Label `systems.lucya.aio`) | **lucya-aio**, im Auftrag von Lucent | Akaris Docker-App zeigt sie nur an |
| der Helfer `lucya-aio` selbst | **Akari OS**, das ihn gestartet hat | er aktualisiert sich nicht selbst; Akari bringt ihn unter Docker → Lucent auf den neuesten Stand |
| Tools, Store, Anmeldung über alle Tools | **Lucent** | Akari ist für Lucent ein Server: Er steht mit strata unter **Server**, ohne strata als eigener Tab |
| Messen und Alarme | **strata** | Akari meldet über Lucent, wie es ihm geht |

Akari OS ist kein Container des Stacks mehr: Es kommt nicht aus Lucents Store,
sondern ist das System, auf dem der Stack läuft. Akari koppelt mit genau einem
Lucent; ist es mit einem auf einem anderen Rechner gekoppelt, bietet die
Docker-App keinen zweiten an.

## Lucent

Koppeln: in Lucent unter **Hinzufügen → Server mit Akari OS** einen Code erzeugen, dann in Akari unter
**Einstellungen → Lucent** (Konten, die verwalten) Lucents Adresse, den Code und
Akaris Adresse eintragen. Oder an der Konsole:

```bash
sudo env PYTHONPATH=/usr/lib/akari python3 -m akari --lucent-join https://lucent.example ABCD-EFGH-JKLM --ui-url https://akari.example
```

Lucent auf demselben Rechner richtet die Docker-App ein (Docker → Lucent) und
trägt die Adressen fürs Koppeln schon ein. Dieser Lucent erreicht Akari über
Caddys Tür auf Port 8131: unverschlüsselt, nur Lucents Tool-API und nur aus
Docker-Netzen. Die Kopplung liegt in `/var/lib/akari/lucent.json` (nur root):
das OIDC-Client-Geheimnis und ein Hash des Connector-Geheimnisses.

Ist auch strata mit diesem Lucent gekoppelt, steht der Rechner dort von selbst unter
**Server**, und Akaris Seiten hängen in Lucent an diesem Server: Lucent fragt einmal pro Minute, wie es ihm geht (`akari/machine.py`:
CPU, Speicher, Platten, Netz, Dienste, Updates, Container), und gibt es an strata
weiter. Ein Agent ist auf Akari OS nicht nötig.

Sperrt Lucent eine Person oder nimmt ihr Rechte an Akari, enden hier die
Anmeldungen, die sie über Lucent geöffnet hat, samt offenen Terminals.
Anmeldungen mit dem Akari-Passwort bleiben: Das Konto sperrt man in Akari.

Was Lucent von Akari sieht und tut (alles über den Connector): Übersicht,
**Rollen** (der Server-Manager: hinzufügen, entfernen, apt-Fortschritt),
**Dienste** (fehlgeschlagene und die der Rollen, neu starten, Protokoll, Fehler
seit dem Start), **Stacks** (siehe Docker), **VPN** (Geräte, Einstellungen; ein neues Gerät gibt es als
Datei, einmal und zehn Minuten lang), Konten und System. Dazu die Aktionen
*Alle abmelden*, *Updates installieren* und *Fehlgeschlagene Dienste neu
starten*, und Ereignisse (`outbox.py`, Vertrag Abschnitt 4): eine Rolle kam,
ging oder scheiterte, Updates installiert, ein Dienst fiel aus oder läuft
wieder, ein VPN-Gerät kam oder ging. Der Status steht auf *warn*, sobald ein
Dienst fehlgeschlagen ist.

Wer ist wer: Akari-Konten sind Linux-Benutzer, deshalb legt eine Anmeldung über
Lucent nie ein Konto an. Man verknüpft sein Konto einmal, angemeldet, unter
Einstellungen → Lucent. Was Lucent auf Akaris Seiten ändert (Konten, SSH), führt
Akari nur aus, wenn die Lucent-Person mit einem Akari-Konto verknüpft ist, das
verwalten darf, egal was Lucent selbst erlaubt.

## Roadmap

1. **Echtes ISO-Image.** Akari OS als installierbares System: Debian-Basis mit
   eigenem Installer, nach der Installation bootet es in die Konsole (kein
   grafischer Desktop auf dem Rechner selbst), akarid startet als Dienst, bedient
   wird es über den Browser wie heute. Bausteine: `live-build` oder `mmdebstrap`
   für das Image, systemd-Units für akarid und die Agenten statt Docker, die
   Paketliste dieses Images als `akari-desktop`-Metapaket, später eine eigene
   apt-Quelle für Akari-Pakete.
2. Ton aus Linux-Apps (der Medien-Teil der Leiste steht schon), HiDPI.
3. Eigene Fenster pro Linux-Programm auch aus dem Terminal (Xpra „seamless“).
