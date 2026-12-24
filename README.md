# Wattbike ANT+ Logger

Registra i **dati raw ANT+** dalla **Wattbike Pro / Trainer** (chiavetta USB ANT+) e li salva in **Excel / CSV**. Include una **GUI** desktop, setup driver automatico e aggiornamenti da GitHub Releases.

Profilo usato: **ANT+ Bicycle Power** (device type 11) — potenza, cadenza, byte grezzi.

## Download (consigliato)

Dalla [pagina Releases](https://github.com/Gianlu1107/wattbike-ant-excel/releases) scarica **un solo installer** per la tua piattaforma:

| File | Piattaforma |
|------|-------------|
| `WattbikeLogger-windows-x64-Setup.exe` | Windows (wizard Inno Setup) |
| `WattbikeLogger-macos-arm64.pkg` | macOS Apple Silicon (Installer.app) |
| `WattbikeLogger-linux-x64.deb` | Linux x64 (Debian/Ubuntu) |

> Su macOS, se l’auto-update da una versione vecchia fallisce, installa il `.pkg` a mano (non usare “Aggiorna” da v1.3.2).

> macOS Intel: i runner GitHub `macos-13` non sono più disponibili; su Intel usa `pip install` + `python -m wattbike_logger`, oppure una macchina Apple Silicon.

### Installazione

**macOS** — doppio click sul `.pkg` e segui i passaggi (Benvenuto → Licenza → Installa). L’app va in **Applicazioni** e si apre senza Terminale.

> **Se compare “Apple could not verify…” / “Not Opened”** (normale: l’installer non è ancora notarizzato da Apple): non cestinare il file.
>
> 1. Clicca **Done** / Fine  
> 2. Apri **Impostazioni di Sistema → Privacy e sicurezza**  
> 3. Scorri in basso: compare un messaggio su `WattbikeLogger-macos-arm64.pkg` → **Apri comunque**  
> 4. Conferma di nuovo **Apri**
>
> In alternativa, una sola riga nel Terminale (sostituisci il percorso se serve):
>
> ```bash
> xattr -cr ~/Downloads/WattbikeLogger-macos-arm64.pkg && open ~/Downloads/WattbikeLogger-macos-arm64.pkg
> ```
>
> La rimozione completa di questo avviso richiede un account **Apple Developer** (firma + notarizzazione). Se lo attivi, si può configurare in CI.

**Windows** — esegui `WattbikeLogger-windows-x64-Setup.exe` e segui il wizard. Lascia spuntata **«Configura subito i driver ANT+»** (chiederà UAC una volta). SmartScreen: Altre info → Esegui comunque.

**Linux (Debian/Ubuntu)** — doppio click sul `.deb` oppure:

```bash
sudo apt install ./WattbikeLogger-linux-x64.deb
# oppure: sudo dpkg -i WattbikeLogger-linux-x64.deb
```

Le regole udev ANT+ vengono installate col pacchetto (eventualmente esci/rientra dalla sessione per il gruppo `plugdev`).

### Plug-and-play

1. Installa l’app  
2. Collega la chiavetta USB ANT+  
3. L’app la rileva e abilita **Start** (all’avvio prepara i driver da sola; su Windows può chiedere admin **una volta**)  
4. Premi **Avvia test** e pedala piano per far rilevare il segnale. In Picco Singolo, attendi il countdown; in Picco Multiplo, l’allenatore preme **VIA!** quando l’atleta è pronto.

Se qualcosa resta bloccato: pulsante **Driver** in alto a destra.

**Device ID:** lascia `0` per ascoltare automaticamente qualsiasi PowerMeter ANT+ (Wattbike o altro). Imposta un ID solo se vuoi filtrare un dispositivo specifico.

Per pubblicare una release: `git tag v1.4.10 && git push origin v1.4.10` (GitHub Actions crea pkg / Setup.exe / deb + zip app).

## Requisiti (da sorgente)

- Python 3.10+
- Chiavetta USB ANT+ (VID `0FCF`, es. Garmin / Decathlon)
- Wattbike accesa

```bash
git clone https://github.com/Gianlu1107/wattbike-ant-excel.git
cd wattbike-ant-excel
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate
pip install -r requirements.txt
```

## Driver ANT+

Plug-and-play all’avvio GUI, oppure:

```bash
python -m wattbike_logger setup-drivers
# exe Windows: WattbikeLogger.exe setup-drivers
```

| OS | Automatico |
|----|------------|
| Windows | Filtro **libusb-win32** per tutti i PID ANT (un solo UAC); fallback Zadig |
| Linux | Regole **udev** nel `.deb` + reload; altrimenti `pkexec`/`sudo` dall’app |
| macOS | **libusb** nel bundle `.app`; da sorgente `brew install libusb` |

Manuale se serve: [Zadig](https://zadig.akeo.ie/) → Options → List All Devices → stick ANT → **libusb-win32**. Chiudi Zwift/TrainerRoad durante la registrazione.

## Uso GUI

```bash
python -m wattbike_logger
# oppure: ./run.sh   |   run.bat
```

1. Device ID (es. `54434`, oppure `0` = qualsiasi)
2. **Avvia test** → attendi il segnale Wattbike. In **Picco Singolo** segui il countdown **3 · 2 · 1 · VIA!**; in **Picco Multiplo** l’allenatore preme **VIA!**.
3. Pedala — metriche e grafici live
4. **Stop** → scegli dove salvare Excel/CSV

## Uso CLI

```bash
python -m wattbike_logger scan
python -m wattbike_logger record -i 54434 -o sessione.xlsx --csv
python -m wattbike_logger record -i 54434 --unique-events -o sessione.xlsx
python -m wattbike_logger demo -d 30 -o prova.xlsx --csv
python -m wattbike_logger setup-drivers
```

Default registrazione: **RX-scan** (radio al 100%). `--mode paired` è più stabile ma perde molti pacchetti.

### Frequenza dati

- Broadcast ANT+ tipico: **~0.25 s** (ritrasmissioni incluse, in RX-scan)
- Watt *nuovi* (`event_count`): circa **1 per giro di pedale** (es. ~0.67 s a 90 rpm)
- **0.20 s** di watt grezzi nuovi non sono previsti dal profilo / dalla Wattbike

## Colonne Excel (`raw`)

| Colonna | Significato |
|--------|-------------|
| `timestamp_iso` / `elapsed_s` | orario e secondi di sessione |
| `device_id` / `device_type` | ID e tipo ANT+ |
| `page` / `page_name` / `event_count` | pagina e contatore aggiornamento |
| `instantaneous_power_w` / `average_power_w` | watt |
| `cadence_rpm` | cadenza |
| `left_power_w` / `right_power_w` | bilanciamento se presente |
| `raw_bytes_hex` | 8 byte payload grezzi |

Foglio `meta`: info sessione e statistiche frequenza.

## Sviluppo

```bash
pip install -r requirements.txt -r requirements-build.txt
python smoke_test.py
pyinstaller --noconfirm WattbikeLogger.spec
```

Installer locali:

```bash
# macOS → out/WattbikeLogger-macos-arm64.pkg
./scripts/macos/pkg/build_pkg.sh

# Linux → out/WattbikeLogger-linux-x64.deb
./scripts/linux/build_deb.sh

# Windows (con Inno Setup 6 installato) → out/WattbikeLogger-windows-x64-Setup.exe
iscc /DMyAppVersion=1.4.1 /DSourceExe=dist\WattbikeLogger-windows-x64.exe /DOutputDir=%cd%\out scripts\windows\WattbikeLogger.iss
```

Vedi [CHANGELOG.md](CHANGELOG.md).

## Licenza

[MIT](LICENSE) — uso libero per allenamento / analisi personale.
