# Changelog

## 1.7.3

- **Picco Singolo:** il countdown attende il segnale Wattbike e la cattura parte allo zero, senza ritardo dopo il «VIA!».
- **Picco Multiplo:** l'allenatore dà il «VIA!» manualmente; il timer Tabata parte insieme alla cattura.
- **Stabilità:** avviso in caso di segnale assente, diagnostica USB meno invasiva e conservazione dei dati in caso di errore durante l'arresto della radio.
- **Interfaccia:** colori delle schede Live e Report invertiti e reset condiviso delle due viste.

## 1.7.2

- **UI Redesign Cosmetico**:
  - Restyling minimal dell'interfaccia (palette carta/inchiostro, accento verde petrolio, controlli flat) mantenendo la struttura classica a toolbar + schede.
  - Metriche live spostate nel tab **Monitor live**, gerarchia tipografica più chiara e report più leggibile.
- **Grafici Smooth ad Alta Densità**:
  - Interpolazione Catmull-Rom densificata + tratto multi-pass per ridurre gli scalini di aliasing di Tk.
  - Solo linea clean (senza riempimento), con pallini piccoli sui campioni reali e reveal animato all'apertura sessione.
- **Marker Cadenza sul Picco di Potenza**:
  - Sul grafico cadenza viene evidenziata la cadenza all'istante del picco di potenza (`cadence_at_peak` @ `t_peak`), non la cadenza massima in un altro momento.

## 1.7.1

- **Fix Crash macOS Apertura File**:
  - Risolto crash `NSInvalidArgumentException` (`setAllowedFileTypes`) su macOS all'apertura del selettore file (`Apri CSV/Excel…`) sostituendo i pattern con punto e virgola (`*.csv;*.xlsx`) con pattern compatibili (`*.csv *.xlsx`).

## 1.7.0

- **Timer Tabata Integrato (Picco Multiplo)**:
  - Aggiunta barra di configurazione **Timer Tabata** in modalità **Picco Multiplo** con impostazione di `Lavoro (s)`, `Riposo (s)` e `Ripetizioni` (salvate nelle preferenze locali).
  - Banner live ad alto contrasto durante la registrazione con fase (`LAVORO` / `RIPOSO` / `COMPLETATO`), countdown, contatore round (`Round X / N`), segnale acustico ai cambi fase e **auto-stop** al termine dell'ultima ripetizione.
  - Segmentazione dei picchi allineata alle finestre temporali di lavoro del Tabata, garantendo corrispondenza 1:1 tra ripetizioni e picchi rilevati.

## 1.6.12

- **Nuova Segmentazione Multi-Picco (Valli di Recupero)**:
  - Sostituita la separazione rigida tramite zeri con un algoritmo a **valli di recupero**: uno sprint termina quando la potenza scende sotto il 35% del picco corrente (o ≤ 30 W) e il successivo inizia alla risalita dalla valle, rilevando con precisione tutti gli sprint ripetuti anche quando tra uno scatto e l'altro la potenza non scende a `0 W`.

## 1.6.11

- **Affidabilità Connessione ANT+ tra Sessioni**:
  - Aggiunto rilascio pulito delle risorse USB (`usb.util.dispose_resources`) allo **Stop** della sessione per evitare blocchi della chiavetta ANT+ dopo più registrazioni consecutive.
  - Aggiunto reset USB automatico (`dev.reset()`) e retry su `RX-scan` in `open_stick()` se la chiavetta non risponde al primo tentativo.

## 1.6.10

- **Pulsante Pulisci Sessione**:
  - Aggiunto il pulsante **Pulisci** nella toolbar superiore (attivo solo a sessione ferma) per azzerare grafici, metriche live e report in vista della sessione successiva.
  - Se i dati della sessione corrente non sono ancora stati salvati (né in Excel né in CSV), viene mostrata una finestra di conferma prima della pulizia; se già salvati, la pulizia è immediata.

## 1.6.9

- **Fix Grafici Live**:
  - Aggiunto padding destro sull'asse temporale (`xmax`) e margine destro del grafico per evitare il taglio dell'etichetta dell'ultimo punto registrato.

## 1.6.8

- **Indicatori LED ANT+ & BLE**:
  - Sostituita l'etichetta testuale nella barra di stato con due indicatori LED dedicati (`ANT+` e `BLE`) nella toolbar superiore per mostrare a colpo d'occhio lo stato di connessione di ciascun canale.

## 1.6.7

- **Bluetooth LE & Pulizia Sessione**:
  - Stato radio unificato in barra di stato (`ANT+: OK  |  BLE: OK`, `BLE: OK (pronto)`, `ANT+: OK (pronto)`) e visualizzazione del dispositivo BLE rilevato.
  - Migliorato il polling di discovery BLE (2.0 s ogni 6 s) e la sincronizzazione con la checkbox Bluetooth LE.
  - Alla pressione di **Start** vengono azzerati automaticamente i dati, le card e la tabella del test precedente.

## 1.6.6

- **Pulizia Interfaccia Report**:
  - Rimossi `Tempo al Picco (tx)` e `Inizio Spinta (t0)` dalle card del report Picco Singolo e dalle colonne della tabella Picco Multiplo, mantenendo il `Tempo di Applicazione (t_app)` e tutte le altre metriche chiave.

## 1.6.5

- **Peso Atleta & Calcolo W/kg**:
  - Aggiunta casella modificabile per il peso dell'atleta (kg) sia nella barra di configurazione che nelle schermate di report (Picco Singolo e Picco Multiplo), con persistenza nelle preferenze locali.
  - Calcolo e visualizzazione in tempo reale del valore **W/kg** con un decimale:
    - **Picco Singolo**: rapporto tra potenza massima di picco ($P_{\text{peak}}$) e peso atleta.
    - **Picco Multiplo**: rapporto tra potenza media dei picchi e peso atleta, oltre alla colonna `W/kg` per singolo sprint in tabella.
  - Esportazione Excel (`.xlsx`) aggiornata con peso atleta e valori W/kg nei fogli `analisi` e `meta`.
- **Nuova Formula Tenuta & Decadenza (Picco Multiplo)**:
  - Mostrate entrambe le metriche nelle card di riepilogo e nell'export Excel: **Tenuta \%** ($\frac{\text{Media dei picchi}}{\text{Picco max}} \times 100$) e **Decadenza \%** ($100 - \text{Tenuta \%}$).
- **Updater macOS**:
  - Utilizzo di `ditto` al posto di `cp -R` durante l'aggiornamento in-place per preservare correttamente symlink e permessi del bundle `.app`.

## 1.6.4

- **Fix Analisi Sportiva & Grafici Telemetria**:
  - Risolto bug calcolo `t0` e tempo di applicazione `t_app`: eliminata l'uguaglianza non valida $t_0 == t_x$ ($t_{\text{app}} = 0$). Il punto di inizio applicazione $t_0$ rileva correttamente la transizione dal riposo/zero garantendo $t_0 < t_x$ e $t_{\text{app}} > 0$.
  - Ricalcolata la decadenza per i picchi multipli secondo la specifica sportiva: lo Sprint 1 ($n_1$) funge da riferimento base (`— (Base)`); per ogni sprint successivo ($n_2, n_3, \dots$) la decadenza $\Delta\text{Watt}$ e $\%$ è calcolata rispetto a $n_1$, illustrando chiaramente il decremento delle prestazioni nel tempo.
  - Aggiunti i marcatori e label dei picchi di cadenza sul grafico «Cadenza Istantanea» (allineati ai picchi sprint).
  - Eliminati gli artefatti e i cappi grafici (overshoots da interpolazione spline `smooth=True`) nei tracciati di potenza e cadenza, rendendo il rendering fedele e pulito.

## 1.6.3

- **Restyling e Polish Completo UI Windows Classic**:
  - Risolto definitivamente il contrasto e il tema su macOS: forzata l'appearance Light (`NSAppearanceNameAqua`) a livello Cocoa per impedire che la Dark Mode di sistema renda scuri e illeggibili i pannelli e i testi.
  - Rimossi i rozzi glifi bitmap disegnati manualmente dai pulsanti e dalle schede; ripristinata la tipografia pulita ed elegante in stile utility Windows (Windows XP / 2000 dialog beige `#ece9d8`).
  - Riquadri metriche ridisegnati come pannelli digitali bianchi incassati (`#ffffff` con bevel 3D), etichette scure nitide ad alto contrasto e numeri grandi in grassetto puro nero.
  - Schede e tabelle formattate senza sovrapposizioni o testi troncati nelle colonne.

## 1.6.2

- **Auto-updater macOS & Cross-Platform Fixes**:
  - Risolta la verifica certificati SSL su macOS frozen: caricamento automatico delle CA di sistema (`/etc/ssl/cert.pem` e `certifi`) evitando fallimenti silenziosi del controllo release.
  - Sostituito `sys.exit(0)` con `os._exit(0)` nel thread di aggiornamento per consentire l'uscita immediata del processo principale e l'esecuzione corretta dello script di sostituzione.
  - Prioritizzazione del pacchetto nativo `.pkg` quando `/Applications/WattbikeLogger.app` richiede privilegi di root.
  - `postinstall` configurato per garantire i permessi al gruppo `admin` per futuri aggiornamenti diretti in-place senza prompt password.

## 1.6.1

- Sostituite tutte le emoji con icone grafiche native 16x16 pixel in stile Windows classico
- Nomi modalità semplificati in «Picco Singolo» e «Picco Multiplo» (rimosse le parentesi e suffissi)
- Risolto bug e lag nel passaggio tra schede: transizione istantanea senza reflow, rendering immediato dei dati e fix thread driver
- Migliorato auto-updater macOS: supporto per aggiornamenti di bundle `.app` protetti in `/Applications` tramite prompt amministratore nativo

## 1.6.0

- Deduplicazione cross-source in tempo reale tra ANT+ e Bluetooth LE (CPS) sullo stesso evento
- Calcolo matematico automatico della coppia (Torque $\tau = P / \omega$) e velocità angolare anche per ANT+
- Nuove modalità di analisi sportiva: **Picco Singolo** (TTP / Sprint Max) e **Picco Multiplo** (Repeated Sprints con decadenza)
- Riconoscimento e segmentazione dei picchi multipli tramite la fila di zeri (intervallo di recupero)
- Calcolo indice di decadenza (Fatigue Index): differenza in Watt/% dal picco massimo assoluto e dalla cadenza massima; classifiche ordinate cronologicamente e decrescentemente
- Polish UI stile Windows classico: Notebook a 2 schede («Monitor Live & Grafici» e «Report Analisi Risultati»), 6 riquadri metriche live con Coppia (Nm), marcatori dei picchi sul grafico, pulsante «Apri CSV/Excel»
- Foglio «analisi» formattato automaticamente nell'export Excel (`.xlsx`) accanto ai fogli «raw» e «meta»

## 1.5.4

- BLE: max frequenza sui payload nuovi; dedup solo spam identico; zeri a riposo ~4 Hz
- Cadenza BLE non azzerata sui glitch CSC se stai ancora spingendo
- ANT: dedup solo ritrasmissioni bit-identiche (event_count+raw)

## 1.5.3

- macOS `.app`: `CFBundleShortVersionString` preso da `__version__` (non più fisso 1.4.10)

## 1.5.2

- BLE L/R allineati ad ANT+ (balance Wattbike era specchiato)

## 1.5.1

- BLE: stessi campi ANT+ (cadenza CSC, L/R, media, coppia, ω); zeri a riposo
- Dedup notifiche CPS identiche (la Wattbike rinotificava lo stesso payload)

## 1.5.0

- Bluetooth LE in parallelo all'ANT+: CPS/CSC della Wattbike Pro/Trainer (stesso flusso Hub/Zwift)
- GUI: checkbox «Anche Bluetooth»; Start anche solo-BLE se la bici è in radio
- CLI: `ble-scan`, `record --ble`; colonna Excel `source` (`ant+` / `ble`)

## 1.4.10

- Vendor `wdi-simple.exe` + `libusb-1.0.dll` in resources (CI Windows affidabile)

## 1.4.9

- Comando `diagnose` (JSON su file) per verificare chiavetta da remoto/CI
- Console allocata per i comandi CLI su Windows (exe windowed)
- CI: macOS 15; release anche se una piattaforma fallisce

## 1.4.8

- Windows: `wdi-simple` usa `--dest` in AppData (evita Access denied su cartella `usb_driver` in conflitto)

## 1.4.7

- CI: URL libusb Windows corretto (`v1.0.30`); download DLL non blocca se fallisce

## 1.4.6

- CI: `wdi-simple` OK; `libusb-1.0.dll` opzionale (non blocca più la release Windows)

## 1.4.5

- Fix script build `wdi-simple` (parser PowerShell / patch config.h)

## 1.4.4

- Fix build CI di `wdi-simple` (MSBuild quoting / config.h paths)

## 1.4.3

- Windows: `pnputil` con INF non firmati fallisce (`0xE000022F`) — installazione via **libwdi/wdi-simple** (come Zadig), silenziosa
- Reset PnP solo su `VID_0FCF` (non più su device «Participant» ecc.)
- Log driver in-app senza spam dallo stato hotplug
- Bundle `wdi-simple.exe` + `libusb-1.0.dll` nel Setup Windows

## 1.4.2

- Windows: rileva la chiavetta anche in «Altri dispositivi» (warning) e installa driver di funzione libusb-win32 + WinUSB
- Installazione driver silenziosa (niente finestre Terminale): solo UAC + log nella finestra dell’app
- Pannello log driver in-app; setup Inno con `runhidden`

## 1.4.1

- Universale/dinamico: Device ID default **0 (auto)**; rileva qualsiasi PowerMeter
- Driver Windows: filtri per tutti i PID ANT rilevati (PnP + seed), non solo lista fissa
- Linux udev: regola per **qualsiasi** stick VID `0fcf`
- Mostra USB PID della stick e Device ID ANT+ rilevato in sessione

## 1.4.0

- Plug-and-play ANT+: all’avvio prepara i driver in automatico (Windows libusb-win32, Linux udev, macOS libusb)
- Hotplug: rileva la chiavetta appena collegata e abilita Start quando è apribile
- Pulsante **Driver** per riparazione manuale; Setup Windows configura i driver in post-install
- Pacchetto `.deb` installa le regole udev ANT+; più PID USB supportati
- `setup-drivers` funziona anche dall’eseguibile frozen

## 1.3.5

- macOS `.pkg` installa sempre in `/Applications` (`BundleIsRelocatable=false`)

## 1.3.4

- Fix auto-update su macOS con `.pkg` (`Exec format error`)
- Zip `.app` per client vecchi; documentazione Gatekeeper

## 1.3.3

- Installer nativi: macOS `.pkg`, Windows `Setup.exe`, Linux `.deb`

## 1.3.2

- Fix `accessible`; grafici; Start senza chiavetta disabilitato

## 1.3.1

- Grafici tkinter puro; CI Node 24; UPX

## 1.3.0

- GUI desktop, driver auto, aggiornamenti, build multi-OS, RX-scan
