# Open MyAgent

*[English](README.md) · **Italiano***

MyAgent è un sistema di agenti self-hosted per una persona, pensato per stare
su una piccola macchina dedicata: una Jetson Orin, un mini PC, un Mac. È
progettato attorno a un modello 4B che gira su quella macchina, quindi agenti,
tool, task programmati, una biblioteca offline e la generazione di immagini
funzionano senza connessione a internet. Con un modello più grande, locale o
nel cloud, gli stessi agenti affrontano lavori più difficili.

![MyAgent — un agente AI locale in un case rugged, silenzioso e affidabile](docs/images/myagent-case.jpg)

## Cosa fa

- **Fa girare agenti su un modello locale piccolo.** La configurazione di
  riferimento è una Jetson Orin Nano da 8 GB con Qwen3.5-4B su llama.cpp.
  Chiamate ai tool, delega fra agenti, task programmati e memoria sono
  costruiti per funzionare a quella taglia
  ([come](#costruito-per-un-modello-piccolo-senza-limitarne-uno-grande)).
- **Risponde da una biblioteca sul tuo disco.** Wikipedia completa offline,
  manuali (medicina, primo soccorso, riparazione, agricoltura, elettronica) e i
  tuoi PDF, documenti Office e appunti Markdown, cercati full-text e citati con
  la fonte ([la biblioteca](library/README.md)).
- **Lavora mentre non ci sei.** I task partono a orario; un controllo può
  girare senza alcun modello e svegliare l'agente solo quando c'è qualcosa da
  dire; il risultato ti arriva su Telegram, per email o da un altoparlante
  ([agenti autonomi](docs/AUTONOMY.md)).
- **Raggiunge i tuoi dispositivi e servizi.** Gli agenti chiamano le API HTTP
  della tua rete (Home Assistant, Shelly, Tasmota, ESPHome …), usano server
  MCP ed eseguono tool scritti da te: una cartella con un `tool.json` e un
  eseguibile in qualsiasi linguaggio ([tool](docs/TOOLS.md)).
- **Ti parla dove sei.** Una UI web che si installa come app, un bot
  Telegram, una casella di posta e i satelliti vocali: un PC o un Raspberry Pi
  con microfono e altoparlante, con il riconoscimento vocale sul tuo server
  ([connettori](connectors/README.md), [satellite](satellite/README.md)).
- **Disegna.** Con un tuo modello di immagini (stable-diffusion.cpp,
  AUTOMATIC1111 o un'API in formato OpenAI) genera e modifica immagini nella
  chat ([generazione di immagini](docs/CONFIGURATION.md#image-generation-optional)).
- **Modifica se stesso.** L'agente MyAgent Manager crea agenti, tool e
  automazioni e modifica il codice di MyAgent. Ogni modifica è preceduta da un
  punto di ripristino; una modifica al codice gira in prova a tempo e viene
  annullata da sola se il server non parte o se non la confermi
  ([punti di ripristino](docs/CONFIGURATION.md#restore-points)).
- **Usa il modello che scegli tu.** llama.cpp, Ollama, qualsiasi API
  compatibile OpenAI, l'API Anthropic e la CLI di Claude Code. Ogni agente ha
  il suo modello, quindi locali e cloud si possono mescolare.

Non c'è alcun account e nessuna telemetria. Cosa usa la rete è elencato in
[Cosa esce dalla macchina](#cosa-esce-dalla-macchina).

## Su cosa gira

Linux e macOS. Windows solo sotto WSL2, perché i tool sono eseguibili trovati
dal loro shebang. MyAgent in sé è leggero (Python 3.10+, quattro dipendenze a
runtime, stato in semplici file JSON): a dimensionare la macchina è il modello.

| Macchina | Modello | Misurato |
| -------- | ------- | -------- |
| Jetson Orin Nano Super 8 GB, il minimo di riferimento | Qwen3.5-4B (Q4_K_M) su llama.cpp, contesto 32k | circa 18,5 token/s in scrittura, 550 token/s nella lettura del prompt. Immagini con FLUX.2 Klein 4B, 768 px in circa 25 s, alternando i due modelli in memoria ([come](contrib/jetson-orin-8gb/README.md)) |
| Portatile con Intel Arc A370M (4 GB di VRAM) | lo stesso modello, llama.cpp su Vulkan | circa 19,5 token/s in scrittura, 250 token/s nella lettura del prompt |
| Un server senza GPU | un modello remoto o nel cloud | niente da misurare: il modello sta altrove |

Entrambi misurati a dicembre 2026. La velocità di scrittura è quella dopo un
prompt breve; dopo un prompt da 4.000 token entrambe le macchine scrivono a
circa 17,5 token/s.

Un Raspberry Pi è provato come [satellite vocale](satellite/README.md); come
server ha bisogno del modello su un'altra macchina. Su macOS `install.sh`
registra un LaunchAgent; lì non abbiamo ancora misure nostre.

## Costruito per un modello piccolo, senza limitarne uno grande

La maggior parte delle piattaforme di agenti dà per scontato un modello di
punta e non dice qual è il più piccolo che funziona. Qui il modello 4B è il
caso di prova, e ciascuna di queste cose esiste perché senza qualcosa si
rompeva:

- Le chiamate ai tool vengono lette dal testo quando il modello non ha il
  function calling nativo, e una chiamata che non si interpreta torna al
  modello per un nuovo tentativo invece di diventare la risposta.
- Gli schemi dei tool e le skill costano una riga ciascuno finché il modello
  non li chiede, così non riempiono un contesto piccolo.
- La finestra di contesto viene sondata dal backend, non scritta a mano;
  quando si riempie, i primi ad accorciarsi sono i vecchi risultati dei tool.
- Quello che deve succedere lo fa il server, non è lasciato al modello: una
  skill avviata con `/nome`, un controllo che non ha bisogno del modello, un
  file consegnato in chat per riferimento.
- I limiti su iterazioni e chiamate ai tool si impostano per agente.
  Proteggono da un ciclo fuori controllo e si possono alzare: qui niente
  mette un tetto a un modello più grande.

I motivi, caso per caso: [docs/DESIGN.md](docs/DESIGN.md).

## Prova questi per primi

Con **Auto** selezionato nella chat, ogni messaggio va all'agente adatto,
indicato qui fra parentesi:

```text
Quanto spazio libero c'è su questa macchina?                     (Amministratore di sistema)
Chi era Ada Lovelace?                                            (Bibliotecario, a biblioteca riempita)
Ogni giorno feriale alle 8:00 ricordami di controllare
la pressione della caldaia                                       (Master, un task programmato)
Scrivi ed esegui uno script che elenca i dieci file più grandi   (Coder)
Disegna un faro nella tempesta                                   (Illustratore, con un modello di immagini)
Crea un tool che legge http://192.168.1.62/sensor/temp e
un agente che mi dice la temperatura della cucina                (MyAgent Manager)
/html-page una pagina con le spese di questa settimana           (una skill, avviata per nome)
```

![L'agente Bibliotecario risponde dalla biblioteca offline](docs/images/chat-librarian.png)

*Un modello locale che risponde dalla biblioteca offline: il Bibliotecario
cerca, apre i risultati migliori e risponde da lì, mostrando le figure che
contengono. Niente in questo percorso tocca la rete.*

![L'agente Illustratore disegna un'immagine nella chat](docs/images/chat-illustrator.png)

*Generazione di immagini nella chat: l'Illustratore chiama il modello di
immagini locale e l'immagine viene consegnata nella conversazione per
riferimento, mai attraverso il modello linguistico.*

## Accanto a progetti simili

A dicembre 2026, stando al README di ciascun progetto. Sono progetti più
grandi, ognuno più forte di MyAgent in ciò per cui è costruito:

| Progetto | Punto di forza | MyAgent, a confronto |
| -------- | -------------- | -------------------- |
| [OpenClaw](https://github.com/openclaw/openclaw) | la copertura: più di venti canali di messaggistica, app per telefono e desktop, un registro pubblico di skill | solo Telegram, email e satelliti vocali, e un piccolo catalogo di add-on. Dichiara un modello minimo ed è provato su quello |
| [Hermes Agent](https://github.com/NousResearch/hermes-agent) | un ciclo di apprendimento: l'agente scrive e affina le proprie skill dall'esperienza; più ambienti di esecuzione (Docker, SSH, serverless) | una memoria più semplice e opzionale (riassunti per argomento). L'auto-modifica arriva al proprio codice, dietro punti di ripristino |
| [Agent Zero](https://github.com/agent0ai/agent-zero) | dà all'agente un intero desktop Linux in un container, con browser, documenti condivisi e ritorno indietro | gira sulla macchina senza Docker; ogni agente ha un elenco di tool invece di un container |
| [Project NOMAD](https://github.com/Crosstalk-Solutions/project-nomad) | un server di conoscenza offline: Kiwix, corsi scolastici, mappe, chat sui documenti | lo stesso tipo di biblioteca (archivi ZIM), con agenti che agiscono: tool, orari, dispositivi. Niente mappe né corsi |
| [Khoj](https://github.com/khoj-ai/khoj) | un secondo cervello sui tuoi appunti, con client per Obsidian, Emacs e WhatsApp | riguarda l'agire su una macchina e sulla sua rete più che il ritrovare appunti |

Cosa MyAgent non ha: una comunità (ha un solo manutentore), un registro di
skill, più di due canali di messaggistica, app per telefono (la UI si installa
come web app), il supporto a Windows fuori da WSL2, una UI in lingue diverse
da inglese e italiano, una sandbox accesa di default.

Cosa è raro trovare insieme: un minimo dichiarato e provato (un modello 4B su
una scheda da 8 GB), un percorso offline che comprende la biblioteca e le
immagini, tool che sono semplici cartelle in qualsiasi linguaggio, nessun
Docker, Node o database richiesto dal nucleo, e modifiche al proprio codice
che si possono annullare.

## Cosa esce dalla macchina

MyAgent non ha account, non raccoglie dati d'uso e non controlla gli
aggiornamenti finché non premi il pulsante in Impostazioni. Il traffico verso
l'esterno viene solo da:

- un modello remoto, se ne configuri uno: i prompt vanno a quel fornitore;
- i tool web dell'agente **Web Researcher** (ricerca e lettura di pagine).
  Su una macchina che deve restare offline, disattivalo o eliminalo;
- i canali Telegram ed email e i server MCP remoti, se li aggiungi;
- gli scaricamenti che avvii tu: archivi della biblioteca, add-on,
  aggiornamenti.

Conversazioni, documenti e comandi ai dispositivi restano in `~/myagent/`
sulla macchina. È questo che lo rende usabile dove la connessione manca o non
è permessa: una barca, un rifugio in montagna, un laboratorio isolato dalla
rete, uno studio i cui documenti non devono uscire dall'edificio.

## Caratteristiche

| Funzionalità | Descrizione |
| ------------ | ----------- |
| **Qualsiasi backend LLM** | llama.cpp, Ollama, qualsiasi API compatibile OpenAI, l'API Anthropic parlata nativamente e la CLI di Claude Code (un abbonamento Claude al posto di una API key); la finestra di contesto viene *sondata*, non indovinata |
| **Pensato per i modelli locali piccoli** | chiamate ai tool interpretate dal testo puro per i modelli senza function calling nativo, protezione dai loop, ritentativi sulle chiamate malformate, e schemi degli strumenti spediti solo quando il modello li chiede, così smettono di mangiarsi metà di un contesto da 16k ([perché](docs/DESIGN.md)) |
| **Biblioteca offline** | archivi ZIM di Wikipedia e i tuoi documenti in `~/myagent/library/` (PDF, Word, Excel, PowerPoint, Markdown), cercati full-text; articoli e documenti interi consegnabili in chat come file ([dettagli](library/README.md)) |
| **Ricerca semantica** | opzionale: scegli un modello di embedding locale e i tuoi documenti vengono trovati per significato oltre che per parole, anche fra lingue diverse — l'indice si costruisce in background e non lascia mai la macchina ([dettagli](docs/CONFIGURATION.md#semantic-search-optional)) |
| **Agenti atomici** | un agente è solo `modello + prompt di sistema + tool`, modificabile dalla UI e salvato come file JSON |
| **Agenti autonomi** | task programmati, esecuzioni non presidiate, controlli che non hanno bisogno del modello, agenti che si programmano il lavoro futuro e ti avvisano ([dettagli](docs/AUTONOMY.md)) |
| **Delega tra agenti** | un agente ne chiama un altro, con permessi per agente |
| **Memoria a lungo termine** | opzionale: i turni vecchi vengono archiviati e sostituiti da riassunti compatti, così un agente ricorda senza far esplodere il contesto di un modello piccolo |
| **I tool sono cartelle** | un `tool.json` più un `run` eseguibile in qualsiasi linguaggio, ricaricato a caldo, senza riavvii; l'AI può scriverne di nuovi ([dettagli](docs/TOOLS.md)) |
| **Skill** | istruzioni per un tipo di lavoro in una cartella con `SKILL.md` (lo schema di Claude Code): l'agente vede una riga per skill e legge il resto solo quando serve, oppure la avvii tu con `/nome` ([dettagli](docs/SKILLS.md)) |
| **Add-on** | tool e skill tenuti fuori dall'app in `contrib/`, installati da un catalogo nella UI ([dettagli](docs/ADDONS.md)) |
| **Si modifica, in sicurezza** | l'agente MyAgent Manager crea agenti, tool e automazioni e modifica il codice di MyAgent; ogni modifica è preceduta da un punto di ripristino, una modifica al codice gira in prova a tempo e torna indietro da sola se il server non parte o se non la confermi, e niente di tutto questo si può chiedere da un canale di messaggistica ([dettagli](docs/CONFIGURATION.md#restore-points)) |
| **Sandbox per agente** | opzionale: i tool di un singolo agente girano confinati (bubblewrap su Linux, sandbox-exec su macOS) ([dettagli](docs/SECURITY.md#sandboxed-agents)) |
| **Pubblicazione web** | gli agenti scrivono pagine web e piccole app in `public_html`, che il tuo web server espone, anche con PHP per i form ([dettagli](docs/WEB-PUBLISHING.md)) |
| **Generazione di immagini** | un tuo modello di immagini (stable-diffusion.cpp, AUTOMATIC1111 o un'API in formato OpenAI) disegna e modifica immagini nella chat; un terzo tool scontorna un soggetto dallo sfondo senza alcun modello di immagini ([dettagli](docs/CONFIGURATION.md#image-generation-optional)) |
| **File nella chat** | i tool consegnano immagini, pagine HTML e download nella conversazione per riferimento, mai attraverso il modello; gli agenti costruiscono così pagine e report autocontenuti, seguendo la skill `html-page` ([dettagli](docs/TOOLS.md#returning-files-to-the-user-resources)) |
| **Server MCP** | server via stdio o HTTP si aggiungono all'elenco dei tool; incolla una configurazione di Claude Desktop per importarli ([dettagli](docs/MCP.md)) |
| **IoT e domotica** | gli agenti chiamano le API HTTP locali dei tuoi dispositivi (Home Assistant, Shelly, Tasmota, ESPHome, Hue …) sulla LAN ([dettagli](docs/AGENTS.md#local-devices--home-automation)) |
| **Tool del dispositivo** | con il tuo consenso, un agente guarda lo schermo, legge la posizione o scatta una foto sul dispositivo da cui stai scrivendo, o su un satellite ([dettagli](docs/SECURITY.md#device-tools)) |
| **Chat dal vivo** | streaming dei token, generazione in background che puoi lasciare e riprendere, pulsante di stop, cronologia, rigenerazione, modifica del prompt, messaggi vocali dal microfono (trascritti sul tuo server; un modello che accetta audio sente anche la registrazione), risposte lette ad alta voce mentre arrivano (Piper sul tuo server, o la voce del browser) |
| **Modelli che ragionano** | il ragionamento viene separato mentre scorre e mostrato richiuso: non finisce mai nella risposta, nel prompt successivo o in un altoparlante |
| **Telegram, email e voce** | collega un agente a un bot Telegram o a una casella di posta ([connettori](connectors/README.md)) o a un satellite vocale, con il riconoscimento vocale sul tuo server ([satellite](satellite/README.md)) |
| **UI installabile** | si installa come app e viene messa in cache, quindi si apre anche senza rete; inglese e italiano inclusi |

## Partenza rapida

Servono **Python 3.10+** e **un backend LLM**. Se non hai né l'uno né l'altro,
[Ollama](https://ollama.com) è la strada più breve:

```bash
ollama pull qwen3          # va bene qualsiasi modello capace di usare i tool

curl -fsSL https://raw.githubusercontent.com/speleoalex/myagent/main/install.sh | bash
```

Quella riga clona il repository in `./myagent` e installa da lì: è la stessa
cosa che farlo a mano.

```bash
git clone https://github.com/speleoalex/myagent.git
cd myagent
./install.sh
```

Apri l'indirizzo che stampa (**<http://127.0.0.1:8888>** se la porta era
libera), scegli un agente e scrivi. Niente sudo: `install.sh` registra MyAgent
come servizio che gira *con il tuo utente*, parte al login e resta nella tua
home — più utenti sulla stessa macchina hanno ciascuno la propria istanza
([come funziona](docs/INSTALL.md#several-users-on-one-machine)). Ti
dice quale backend ha trovato e ti offre di installare le parti opzionali che
mancano, e MyAgent risponde con il modello locale che risulta raggiungibile —
quindi il primo messaggio funziona prima ancora che tu abbia configurato
qualcosa. Installazione per tutta la macchina, utente di servizio dedicato e
avvio a mano (`./install.sh --dev`) sono in [INSTALL.md](docs/INSTALL.md).
Per provarlo senza installare nulla c'è
un'[immagine Docker](docs/INSTALL.md#docker), che si costruisce con
`docker compose up -d --build`.

Poi riempi la biblioteca, che è ciò che lo rende utile offline:

```bash
library/fetch.py --list                   # il catalogo, con le dimensioni attuali
library/fetch.py --lang it --preset base  # set iniziale, ~1,7 GB con l'italiano
```

Requisiti completi, dipendenze opzionali, esecuzione come servizio e risoluzione
dei problemi: **[docs/INSTALL.md](docs/INSTALL.md)**.

## Sicurezza

> **MyAgent include tool che eseguono comandi shell come utente del server, e
> di default niente li confina** (una sandbox si può attivare sui singoli
> agenti). Di default l'API non ha autenticazione e ascolta su
> `127.0.0.1` — lascialo così, a meno che la rete non sia fidata. Prima di
> esporlo, imposta una chiave API in *Impostazioni → Chiave API* (o fissane una
> con `MYAGENT_API_KEY`); su http in chiaro, tieni il traffico dentro una VPN
> oppure lascia che MyAgent serva HTTPS da solo. Considera l'accesso all'API
> equivalente a una shell sulla macchina.

Modello di minaccia, dove stanno i segreti e come esporlo in sicurezza:
**[docs/SECURITY.md](docs/SECURITY.md)**.

## A cosa serve, e a cosa non serve

MyAgent è un **assistente personale generalista**: cerca nei documenti che
possiedi, esegue tool sulla tua macchina, parla con i dispositivi della tua rete
e risponde in linguaggio naturale. Questa è la sua destinazione d'uso, e tutto
il resto ne discende.

Risponde **a partire da materiale di riferimento, come strumento di
consultazione**. Quando la rete non c'è e consulti gli archivi di primo
soccorso, medicina, riparazione o agricoltura, MyAgent fa quello che fa uno
scaffale di libri: trova la pagina e la cita, con la sua fonte. **Non** è un
dispositivo medico e non fornisce consulenza medica, legale o finanziaria: un
modello linguistico può sbagliare con grande sicurezza, e nulla di ciò che
produce è un parere professionale né lo sostituisce.

Non è nemmeno fatto per decidere sulle persone. Selezionare candidati,
valutare il merito creditizio, classificare studenti, fare triage di pazienti,
smistare i soccorsi: tutto **fuori dalla destinazione d'uso**. Sono usi
regolamentati (nell'UE ad alto rischio secondo l'AI Act), e configurare MyAgent
per farlo rende *te* il fornitore di un sistema ad alto rischio, con gli
obblighi che ne conseguono.

Chi è responsabile di cosa, quali parti dell'AI Act si applicano e cosa è già
integrato per aiutarti: **[docs/COMPLIANCE.md](docs/COMPLIANCE.md)**.

## Non c'è ancora

- **Configurarsi da solo su una rete nuova.** Il piano è una ricetta di primo
  avvio che guarda la rete in cui MyAgent si trova e propone tool e
  integrazioni per ciò che trova (dispositivi IoT, database). Oggi i
  dispositivi si elencano nell'agente Home Automation, oppure si chiede al
  MyAgent Manager di scrivere un tool per uno di essi.
- **Fin dove arriva un modello 4B nel modificare il codice di MyAgent.** Il
  meccanismo (punto di ripristino, prova a tempo, annullamento) è lo stesso
  per ogni modello; quali modifiche un modello piccolo porti a termine da solo
  è ancora in corso di misura.

## Documentazione

> La documentazione tecnica è **in inglese**. Questa pagina è l'unica tradotta.

### Metterlo in funzione

- [Installazione](docs/INSTALL.md) — requisiti, dipendenze opzionali, servizio,
  installazione della UI come app, hosting altrove, risoluzione dei problemi
- [Configurazione](docs/CONFIGURATION.md) — variabili d'ambiente, struttura di
  `~/myagent/`, cosa salvare nei backup
- [Sicurezza](docs/SECURITY.md) — modello di minaccia, chiave API, trasporto,
  segreti
- [Responsabilità e AI Act europeo](docs/COMPLIANCE.md) — destinazione d'uso,
  chi è fornitore e chi utilizzatore, trasparenza, cosa è già integrato

### Usarlo

- [La biblioteca](library/README.md) — quale conoscenza offline vale la pena
  avere, come scaricarla, come la cercano gli agenti
- [Agenti e dispositivi](docs/AGENTS.md) — gli agenti inclusi, il form
  dell'agente, come collegare la domotica
- [Agenti autonomi](docs/AUTONOMY.md) — task programmati, agenti live,
  protezioni
- [Server MCP](docs/MCP.md) — come aggiungerli, concederli, i loro limiti
- [Pubblicare web app](docs/WEB-PUBLISHING.md) — `public_html`, nginx, un pool
  PHP facoltativo
- [Connettori](connectors/README.md) — bot Telegram, canali, rubrica
- [Satellite vocale](satellite/README.md) — il client microfono/altoparlante

### Capirlo ed estenderlo

- [Scelte di progetto](docs/DESIGN.md) — perché è fatto così, e cosa manca di
  proposito
- [Scrivere tool](docs/TOOLS.md) — anatomia di un tool, il contratto di `run`,
  un esempio completo
- [Scrivere skill](docs/SKILLS.md) — istruzioni su disco, lette quando servono
- [Add-on](docs/ADDONS.md) — tool e skill fuori dall'app, installati dal
  catalogo (`contrib/`)
- [Scrivere plugin](docs/PLUGINS.md) — il contratto dei plugin, le regole di
  isolamento
- [Architettura](docs/ARCHITECTURE.md) — flusso di una richiesta, executor,
  provider, rilevamento della finestra di contesto, storage

## Contribuire

Issue e pull request sono benvenute. I pezzi sono piccoli di proposito, quindi
per un primo contributo non serve conoscere tutto il codice:

- **Un tool**: una cartella con un `tool.json` e un eseguibile, nel linguaggio
  che preferisci ([contratto](docs/TOOLS.md)). Se richiede un account o un
  hardware particolare va in `contrib/` come [add-on](docs/ADDONS.md).
- **Un provider di modelli**: un modulo in `server/app/engine/providers/`,
  trovato senza doverlo registrare
  ([guida](docs/ARCHITECTURE.md#model-providers)).
- **Un canale di messaggistica o un plugin**:
  [il contratto dei plugin](docs/PLUGINS.md).
- **Una lingua della UI**: le stringhe stanno in `ui/js/i18n/`.
- **Un resoconto da un modello piccolo.** Con il debug acceso in Impostazioni,
  `~/myagent/logs/api.log.md` contiene ogni chiamata al modello parola per
  parola: il turno in cui un modello piccolo ha sbagliato è la cosa più utile
  da allegare a una issue.

Mantieni lo stack noioso: libreria standard Python + FastAPI sul backend,
Preact + htm e Bootstrap sul frontend, caricati come semplici file senza
alcun passaggio di build.

## Crediti

Ideato e realizzato da **Alessandro Vernassa**
([@speleoalex](https://github.com/speleoalex)).

## Licenza

[MIT](LICENSE). La UI include [Bootstrap](https://getbootstrap.com) e Bootstrap
Icons (MIT).
