# Open MyAgent

*[English](README.md) · **Italiano***

MyAgent è un assistente AI personale che vive su un piccolo computer tuo (una
Jetson Orin, un mini PC, un Mac), non nel cloud di qualcun altro. È costruito
per un modello AI piccolo, da 4 miliardi di parametri, che gira su quello stesso
computer, quindi funziona senza connessione a internet. Con un modello più
grande, locale o nel cloud, lo stesso assistente affronta lavori più difficili.

![MyAgent — un agente AI locale in un case rugged, silenzioso e affidabile](docs/images/myagent-case.jpg)

## A chi serve

- **A casa.** Parla con i dispositivi della tua rete, fa controlli e promemoria
  e ti scrive quando succede qualcosa
  ([dispositivi](docs/AGENTS.md#local-devices--home-automation)).
- **In azienda.** Modello, documenti e conversazioni restano sulle tue macchine,
  senza bisogno di internet una volta installato. Un solo server per il modello,
  per esempio un Mac mini, può servire più persone, ognuna con la sua istanza
  ([più utenti](docs/INSTALL.md#several-users-on-one-machine)). Con un modello
  nel cloud, l'offuscamento sostituisce i dati personali che riconosce prima che
  il testo esca
  ([cosa non protegge](docs/PRIVACY.md#what-masking-does-not-protect)).
- **Da un modello 4B in su.** Agenti, tool e documenti restano gli stessi quando
  cambi modello, e ogni agente può usare il suo: uno piccolo e locale per il
  lavoro di tutti i giorni, uno grande per i compiti difficili.

MyAgent è pensato per hardware dedicato, sempre acceso. Ogni istanza appartiene
a un utente del sistema operativo, e i suoi agenti possono fare ciò che può fare
quell'utente, non di più ([perché](docs/DESIGN.md#one-instance-one-system-user)).

## Cosa fa

- **Funziona offline, su hardware modesto.** Su una Jetson Orin Nano Super con
  8 GB di memoria, o sulla GPU da 4 GB di un portatile, scrive da 18 a 20 token
  al secondo, più in fretta di quanto la maggior parte delle persone legga
  ([hardware](docs/INSTALL.md#hardware)).
- **Risponde da una biblioteca sul tuo disco.** Wikipedia completa, manuali di
  medicina, primo soccorso, riparazione e agricoltura, e i tuoi documenti,
  citati con la fonte ([la biblioteca](library/README.md)).
- **Più agenti, ognuno col suo lavoro.** Un bibliotecario, un programmatore,
  un amministratore di sistema, un illustratore e quelli che crei tu, ognuno
  con le sue istruzioni, i suoi tool e il suo modello. Possono passarsi i lavori
  lunghi in background mentre tu continui a parlare ([agenti](docs/AGENTS.md)).
- **Modelli nel cloud quando servono, con i dati personali offuscati.**
  llama.cpp, Ollama, un servizio compatibile OpenAI o Claude. Con l'offuscamento
  acceso nomi, indirizzi, telefoni, codici fiscali, IBAN e segreti salvati
  arrivano al modello come segnaposto, e la risposta torna con i valori veri.
  Vengono trovati sulla tua macchina, per l'italiano anche da
  [rizzo-pii](https://github.com/Rizzo-AI-Academy/rizzo-pii)
  ([privacy](docs/PRIVACY.md#masking-personal-data-for-a-model)).
- **Lavora mentre non ci sei.** Promemoria, lavori ricorrenti e controlli che
  ti scrivono quando succede qualcosa ([agenti autonomi](docs/AUTONOMY.md)).
- **Conosce la tua rete.** La esplora, ti dice a cosa potrebbe collegarsi e
  parla con i dispositivi di casa: Home Assistant, Shelly, Tasmota, un
  termostato, un sensore
  ([dispositivi](docs/AGENTS.md#local-devices--home-automation)).
- **Ti parla dove sei.** Nel browser, come app installata, su Telegram, per
  email, o a voce attraverso una scatoletta con microfono e altoparlante
  ([connettori](connectors/README.md),
  [satellite vocale](satellite/README.md)).
- **Mostra i suoi file.** La pagina **File** esplora il disco del server in sola
  lettura, con anteprime e download, e le cartelle si montano sul tuo PC
  ([file](docs/CONFIGURATION.md#files-page-and-mounting-a-folder)).
- **Disegna.** Con un modello di immagini sulla stessa macchina crea e
  modifica immagini nella chat
  ([generazione di immagini](docs/CONFIGURATION.md#image-generation-optional)).
- **Cresce.** Una nuova capacità è un piccolo programma in qualsiasi
  linguaggio, chiamato tool. L'assistente può scrivere tool e modificare il
  proprio codice, e ogni modifica si può annullare ([tool](docs/TOOLS.md),
  [punti di ripristino](docs/CONFIGURATION.md#restore-points)).

L'elenco completo è in [docs/FEATURES.md](docs/FEATURES.md).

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
Cosa c'è sulla mia rete che potresti usare?                      (Master, una scansione della rete)
```

![L'agente Bibliotecario risponde dalla biblioteca offline](docs/images/chat-librarian.png)

*Una risposta dalla biblioteca offline, con le fonti. Niente in questo
percorso tocca la rete.*

![L'agente Illustratore disegna un'immagine nella chat](docs/images/chat-illustrator.png)

*Un'immagine disegnata dal modello di immagini sulla stessa macchina.*

## Guardalo al lavoro

Ogni compito due volte: con un modello cloud, e con il modello 4B sulla GPU di
un portatile. La fascia in alto dice quale modello risponde e quanto è
accelerato ogni tratto.

### Nel browser

L'[estensione del browser](browser-extension/README.md) mette la chat nel
pannello laterale del browser e le presta la scheda aperta: lì l'agente cerca,
legge, scrive e clicca. Il pannello ha una chat sua.

https://github.com/user-attachments/assets/650eeb7b-5734-4ced-88ee-e16e92bfedff

*DeepSeek V4.1 Flash, nel cloud: trova la Lanterna di Genova con la casella di
ricerca di Wikipedia, poi dice quanto è alta e in che anno è stata
ricostruita.*

https://github.com/user-attachments/assets/c081f925-e39e-4e5f-9b87-0c9f2ac07a9c

*Qwen3.5 4B, sul portatile: la stessa ricerca, e l'altezza.*

### In Visual Studio Code

L'[estensione per VS Code](vscode-extension/README.md) apre le chat in schede
dell'editor, anche più d'una insieme, e ognuna parte dal progetto aperto lì. La
sua cartella deve stare sulla macchina dove gira MyAgent.

### Sullo schermo di un altro computer

Il [canale Desktop](docs/AGENTS.md#a-computers-desktop-over-vnc) dà a un
agente schermo, mouse e tastiera di un altro computer via VNC. Serve un modello
che legge le immagini, e funziona solo mentre qualcuno guarda la chat.

https://github.com/user-attachments/assets/4611fb87-c6fa-49a0-b852-48e4e0141880

*DeepSeek V4.1 Flash: apre nel Chrome del computer remoto la voce di Wikipedia
su Portofino e ne legge gli abitanti.*

https://github.com/user-attachments/assets/288e2f4a-8e3f-4644-92b8-88ed4091ae87

*Qwen3.5 4B: clicca «Economia» nell'indice della pagina già aperta.*

Sono prese scelte. Sul desktop entrambi i modelli a volte sbagliano, il 4B più
spesso: la sua ripresa qui è l'unica buona su cinque.

## Partenza rapida

Servono **Python 3.10+** e **un server di modelli AI**. Se non hai né l'uno né
l'altro, [Ollama](https://ollama.com) è la strada più breve:

```bash
ollama pull qwen3.5:4b     # 3,3 GB; va bene qualsiasi modello capace di usare i tool

curl -fsSL https://raw.githubusercontent.com/speleoalex/myagent/main/install.sh | bash
```

Quella riga scarica MyAgent in `./myagent` e lo installa. Apri l'indirizzo che
stampa (**<http://127.0.0.1:8888>** se la porta era libera), scegli un agente
e scrivi: prima non c'è niente da configurare. Non servono diritti di
amministratore: si installa nella tua home, gira con il tuo utente e parte al
login.

Poi riempi la biblioteca, che è ciò che lo rende utile offline:

```bash
library/fetch.py --list                   # il catalogo, con le dimensioni attuali
library/fetch.py --lang it --preset base  # set iniziale, ~1,6 GB con l'italiano
```

Requisiti, altri modi di installarlo (a mano, per tutta la macchina, Docker) e
risoluzione dei problemi: **[docs/INSTALL.md](docs/INSTALL.md)**.

## Privacy

Nessun account, nessuna telemetria. Conversazioni, documenti e comandi ai
dispositivi restano sulla tua macchina; qualcosa esce solo quando usi una
funzione che ha bisogno della rete, come un modello nel cloud, la ricerca web,
Telegram o l'email
([l'elenco completo](docs/SECURITY.md#what-leaves-the-machine)). Così MyAgent si
può usare dove la connessione manca o non è permessa: una barca, un rifugio in
montagna, un laboratorio isolato dalla rete, uno studio i cui documenti non
devono uscire dall'edificio.

Con un modello nel cloud, l'offuscamento può tenergli lontani i dati personali.
Una chat temporanea non lascia niente sulla tua macchina quando si chiude
([dettagli](docs/PRIVACY.md)).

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

## Accanto a progetti simili

MyAgent è un progetto piccolo, con un solo manutentore. OpenClaw, Hermes
Agent, OpenJarvis, Agent Zero, Project NOMAD e Khoj sono più grandi, e ognuno è
più forte in ciò per cui è costruito: più canali di messaggistica, app per
telefono, registri di skill già pronte, una comunità. Quello che MyAgent mette
insieme è un minimo provato (un modello 4B, su una scheda da 8 GB o una GPU da
4 GB), un percorso offline che comprende la biblioteca e le immagini, e
pochissimo da installare.

**Misurato con un 4B:** 28 semplici compiti su file in dieci serie, cinque su un
Qwen3.5-4B abliterated e cinque sull'originale, stesso campionamento per tutti.

| Harness | Abliterated | Originale |
|---|---:|---:|
| MyAgent, agente minimale | 140/140 | 140/140 |
| OpenClaw | 122/140 | 127/140 |
| OpenJarvis | 115/140 | 125/140 |

Non è una classifica: un punteggio pieno dice soprattutto che i compiti sono
facili per quell'agente. `Master`, l'agente che un'installazione porta con sé,
ha superato 48 prove su 58 con il proprio campionamento.
[Metodo e limiti](docs/BENCHMARK.md).

Progetto per progetto, con ciò che a MyAgent manca:
[docs/DESIGN.md](docs/DESIGN.md#next-to-similar-projects).

## Documentazione

> La documentazione tecnica è **in inglese**. Questa pagina è l'unica tradotta.

**Metterlo in funzione:** [installazione](docs/INSTALL.md) ·
[configurazione](docs/CONFIGURATION.md) · [sicurezza](docs/SECURITY.md) ·
[responsabilità e AI Act europeo](docs/COMPLIANCE.md)

**Usarlo:** [funzioni](docs/FEATURES.md) · [la biblioteca](library/README.md) ·
[agenti e dispositivi](docs/AGENTS.md) · [agenti autonomi](docs/AUTONOMY.md) ·
[privacy](docs/PRIVACY.md) · [server MCP](docs/MCP.md) · [pubblicare web app](docs/WEB-PUBLISHING.md) ·
[Telegram ed email](connectors/README.md) ·
[satellite vocale](satellite/README.md)

**Capirlo ed estenderlo:** [scelte di progetto](docs/DESIGN.md) ·
[benchmark](docs/BENCHMARK.md) · [tool](docs/TOOLS.md) ·
[lettori](docs/READERS.md) · [skill](docs/SKILLS.md) · [add-on](docs/ADDONS.md) ·
[plugin](docs/PLUGINS.md) · [architettura](docs/ARCHITECTURE.md)

## Contribuire

Issue e pull request sono benvenute. Un primo contributo può essere piccolo:
un tool, una skill, un provider di modelli, una lingua della UI, o il log di
un turno in cui un modello piccolo ha sbagliato. Dove va ciascuno:
[docs/CONTRIBUTING.md](docs/CONTRIBUTING.md). Cosa manca e dove serve aiuto:
[ROADMAP.md](ROADMAP.md).

## Sostenere il progetto

MyAgent è gratuito e open source. Se ti è utile, puoi sostenerne lo sviluppo con
una [donazione tramite PayPal](https://www.paypal.com/donate/?business=TKQWLKGENEP7L&no_recurring=0&item_name=MyAgent&currency_code=EUR):
segui il link, o inquadra il codice con il telefono.

<a href="https://www.paypal.com/donate/?business=TKQWLKGENEP7L&amp;no_recurring=0&amp;item_name=MyAgent&amp;currency_code=EUR"><img src="docs/images/donate-qr.png" width="200" alt="Codice QR per donare tramite PayPal"></a>

## Crediti

Ideato e realizzato da **Alessandro Vernassa**
([@speleoalex](https://github.com/speleoalex)).

Grazie a **Simone Rizzo** ([Rizzo AI Academy](https://www.rizzoaiacademy.com/))
per [rizzo-pii](https://github.com/Rizzo-AI-Academy/rizzo-pii), il modello
aperto per i dati personali in italiano che l'offuscamento può far girare sulla
CPU. MyAgent offre l'originale e una versione con un'etichetta per password e
chiavi aggiunta da noi,
[rizzo-pii-0.3B-secret](https://huggingface.co/speleoalex/rizzo-pii-0.3B-secret),
finché il modello ufficiale non ne avrà una
([dettagli](docs/PRIVACY.md#what-to-recognize)).

## Licenza

[MIT](LICENSE). La UI include [Bootstrap](https://getbootstrap.com) e Bootstrap
Icons (MIT), e i font Atkinson Hyperlegible Next e Mono e Source Sans 3 (SIL Open
Font License 1.1, licenza accanto a ogni font in `ui/vendor/fonts/`).
