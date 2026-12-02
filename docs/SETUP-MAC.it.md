# Guida passo passo: da zero al primo benchmark (macOS, Apple Silicon)

Questa guida parte dall'ipotesi che sul Mac non sia mai stato avviato un cluster
Kubernetes. Ogni passo dice **cosa** fare, **perché** e **come capire che è andato bene**.

---

## 0. Il quadro, prima dei comandi

Ci servono quattro pezzi, tutti locali:

```
  ┌──────────────── MacBook (36 GB memoria unificata) ────────────────┐
  │                                                                    │
  │  LM Studio  ── Inkling 2 Mini (~18 GB) ── API su localhost:1234    │
  │       ▲                                                            │
  │       │ domande/risposte (OpenAI-compatible)                       │
  │  KIRA (Python) ── agente + harness del benchmark                   │
  │       │ kubectl                                                    │
  │       ▼                                                            │
  │  Colima (piccola VM Linux con Docker, 4 GB)                        │
  │     └── kind: un cluster Kubernetes fatto di container Docker      │
  └────────────────────────────────────────────────────────────────────┘
```

**Perché questi strumenti**

- **Kubernetes ha bisogno di Linux.** Sul Mac serve quindi una piccola macchina
  virtuale Linux con Docker dentro. **Colima** è l'opzione più leggera e open
  source; si gestisce da terminale.
- **kind** ("Kubernetes in Docker") crea un cluster vero, con API server e
  scheduler, dentro un container. Si crea in un minuto e si butta via con un comando.
- **kubectl** è il client Kubernetes che già conosci.
- **uv** gestisce Python e le dipendenze del progetto senza sporcare il sistema.

**Budget di memoria.** Modello in Q4 ~18 GB, più il contesto (KV cache) di qualche
GB, più Colima 4 GB, più macOS. Con 36 GB ci stai, ma **chiudi le app pesanti**
(browser con tante tab, ComfyUI, altri modelli caricati in LM Studio) mentre gira
il benchmark.

> Se hai già **Docker Desktop** o **OrbStack** installati e funzionanti, puoi
> usarli al posto di Colima: salta il passo 3. Non tenerne attivi due insieme.

---

## 1. Homebrew

Apri il Terminale e controlla:

```bash
brew --version
```

Se risponde con una versione, vai avanti. Altrimenti installalo (comando ufficiale
da https://brew.sh):

```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
```

Alla fine Homebrew stampa due righe da eseguire per aggiungerlo al PATH: eseguile.

Serve anche `make`, che arriva con gli Xcode Command Line Tools. Homebrew li
installa da solo; se `make --version` non risponde, esegui `xcode-select --install`.

---

## 2. Installare gli strumenti

```bash
brew install colima docker kind kubectl uv
```

`docker` qui è solo il **client** a riga di comando; il "motore" lo fornisce Colima.

Poi, una volta sola, rinomina il Makefile. Per sicurezza non ho potuto scrivere
un file chiamato `Makefile` sul tuo Mac da remoto, quindi l'ho salvato come
`Makefile.txt`:

```bash
cd ~/Project/kira
mv Makefile.txt Makefile
```

**Verifica:**

```bash
make tools-check
```

Devi vedere `ok` per docker, kind, kubectl e uv. Per ora è normale che il demone
docker risulti "NOT reachable": lo avviamo al passo successivo.

---

## 3. Avviare il runtime Docker (Colima)

```bash
make runtime
# equivale a: colima start --cpu 4 --memory 4 --disk 40 --vm-type vz
```

`--vm-type vz` usa il framework di virtualizzazione nativo di Apple, il più veloce
su Apple Silicon. Il primo avvio scarica l'immagine della VM e richiede un paio di minuti.

**Verifica:**

```bash
docker run --rm hello-world
```

Se vedi "Hello from Docker!", il runtime funziona.

> Se `--vm-type vz` dà errore, riprova con `colima start --cpu 4 --memory 4 --disk 40`.

---

## 4. Creare il cluster Kubernetes

```bash
make cluster
```

Cosa succede:
1. kind crea un container `kira-control-plane` con dentro un Kubernetes completo.
2. Aggiunge al tuo `~/.kube/config` il contesto **`kind-kira`**.
3. Aspetta che il nodo sia `Ready`.

**Verifica:**

```bash
kubectl --context kind-kira get nodes
kubectl --context kind-kira get pods -A
```

Devi vedere un nodo `Ready` e i pod di sistema (coredns, kindnet, local-path-provisioner...)
in `Running`.

> **Sicurezza.** KIRA parla **solo** con il contesto `kind-kira` e si rifiuta di
> partire se non lo trova, quindi non può toccare altri cluster presenti nel tuo
> kubeconfig.

---

## 5. Creare l'identità in sola lettura per l'agente

```bash
make rbac
```

Crea un ServiceAccount `kira-reader` legato al ClusterRole standard **`view`** e
scrive le sue credenziali in `.kira/reader.kubeconfig` (file ignorato da git).

**Perché:** l'agente usa *solo* questa identità. Che sia read-only lo garantisce
l'RBAC di Kubernetes, non il prompt: anche un modello confuso non può cancellare
nulla né leggere i Secret.

**Verifica**: l'output finale deve essere esattamente:

```
reader can list pods:      yes
reader can read secrets:   no
reader can delete pods:    no
```

---

## 6. Dipendenze Python

```bash
uv sync
```

uv scarica un Python adatto (se serve) e crea l'ambiente `.venv`. Poi:

```bash
make test     # test unitari, senza cluster e senza LLM: devono passare tutti
```

---

## 7. Selftest degli scenari (senza LLM)

```bash
make selftest
```

È il passo che rende il benchmark **credibile**. Per ognuno dei 12 scenari:

1. applica i manifest rotti e verifica che il workload sia **davvero** guasto;
2. applica la fix di riferimento, passando dalla stessa pipeline di validazione
   che useremo per le fix dell'agente, e verifica che il workload **guarisca**.

Gli scenari girano in parallelo; la prima volta servono ~5 minuti perché il nodo
scarica le immagini (nginx, busybox, python). Le esecuzioni successive sono più
veloci e il benchmark non misura i download.

**Risultato atteso:** `SELFTEST PASSED`. Se qualche riga è `NO`, fermati e
mandami l'output: va sistemato lo scenario, non il modello.

---

## 8. LM Studio: caricare il modello e avviare il server

1. Apri LM Studio e carica **Inkling 2 Mini**.
2. Nelle impostazioni di caricamento imposta **Context Length = 32768**. È un buon
   compromesso: le indagini più lunghe stanno in ~20-25k token e la memoria resta
   sotto controllo. A benchmark finito puoi provare 65536 e annotare l'effetto.
3. Vai nella scheda **Developer** e avvia il server (**Start server**): deve
   risultare in ascolto su `http://localhost:1234`.
4. Nella stessa scheda trovi l'**identificativo API** del modello. Il default di
   KIRA è `thinkingmachines/inkling-2-mini`; se il tuo è diverso:

   ```bash
   export KIRA_MODEL="<identificativo che vedi in LM Studio>"
   ```

5. Annota la quantizzazione e il contesto, finiranno nel report:

   ```bash
   export KIRA_MODEL_LABEL="Q4_K_M, ctx 32k"
   ```

---

## 9. Controllo di tutta la catena

```bash
make check
```

Controlla in ordine:

- che il cluster risponda;
- che l'identità dell'agente sia davvero read-only;
- che LM Studio risponda e il modello sia caricato;
- che il **tool calling** funzioni;
- che il parametro **`reasoning_effort` venga davvero rispettato**: fa la stessa
  domanda con effort `low` e `high` e confronta quanti token produce.

Se l'ultimo controllo risulta `WARN`, LM Studio o il modello stanno ignorando
l'effort. In quel caso il confronto low/medium/high non avrebbe senso: aggiorna
LM Studio, oppure fai il benchmark con un solo livello.

---

## 10. Prima prova dal vivo (un solo incidente)

```bash
make run S=s04            # facile: ConfigMap mancante
make run S=s10            # difficile: NetworkPolicy che blocca il traffico
```

Vedi l'agente ragionare passo per passo: quali tool chiama, quanto ci mette e a
quanti token/s genera. Alla fine applica la sua fix e verifica se il workload
guarisce. Per la GIF del post registra lo schermo proprio durante uno di questi run.

---

## 11. Benchmark completo

Il Mac non deve andare in stop durante il run, quindi lancialo con `caffeinate`:

```bash
# primo giro, solo effort alto (~30-60 minuti)
caffeinate -i make bench EFFORTS=high

# confronto completo low / medium / high (indicativamente 1,5-3 ore)
caffeinate -i make bench EFFORTS=low,medium,high
```

Ogni incidente viene ricreato da zero, così le esecuzioni sono indipendenti tra loro.
Alla fine trovi in `results/<data-ora>/`:

- `REPORT.md`: tabelle, matrice per scenario, elenco degli errori;
- `chart.png`: il grafico per LinkedIn;
- `runs.jsonl`: i dati grezzi;
- `traces/`: il ragionamento completo dell'agente per ogni incidente.

Per una misura più robusta aggiungi `REPEATS=3`, che però triplica il tempo.

---

## 12. Confronto con altri modelli locali

**L'idea.** I modelli vengono provati uno alla volta, perché due modelli da ~17 GB
non stanno insieme in memoria. Ognuno produce la sua cartella di risultati, e
`kira compare` le unisce in una tabella e in un grafico qualità/velocità.

**Perché le regole contano.** Il confronto regge solo se tutti i modelli ricevono
lo stesso trattamento. La regola più insidiosa sul Mac riguarda il formato: MLX
di solito è più veloce di GGUF, quindi se Inkling gira in un formato e Qwen
nell'altro stai misurando il motore di inferenza, non il modello. Le regole
complete sono in `models.example.yaml`.

**Come si fa:**

1. In LM Studio scarica i modelli **nello stesso formato** (tutti GGUF o tutti MLX)
   e con una quantizzazione simile (~4 bit, es. Q4_K_M).
2. Per ciascuno, in *My Models* imposta il contesto di default a **32768**. Per i
   modelli con il "thinking" attivabile, lascialo **acceso**.
3. Prendi gli identificativi esatti:

   ```bash
   uv run kira models
   ```

4. Scegli l'effort di ogni modello. **I livelli hanno nomi diversi da modello a
   modello**: Inkling ha `high`, Qwen3.8 ha `low`/`medium`/`xhigh` ma non `high`,
   Gemma 4 ha solo `on`/`off`. Questi ultimi due l'API di LM Studio non li accetta
   (risponde con un errore 400): per un modello così usa `default`, che non manda nulla
   e lascia il ragionamento acceso. Se chiedi un livello che il modello non ha, LM Studio
   usa in silenzio il suo default (nel log: "Falling back to reasoning setting"), e il
   report riporterebbe un'etichetta sbagliata. Usa una regola unica per tutti, ad
   esempio il default di ciascuno, e verifica ogni modello caricato da solo:

   ```bash
   uv run kira check --model <id> --effort <effort>
   ```

   Il controllo fallisce se il livello non esiste per quel modello, e `kira bench` si
   rifiuta di partire per lo stesso motivo. Se il risultato è `WARN`, il livello non
   cambia il comportamento del modello: usa `efforts: [default]`.
5. Copia `models.example.yaml` in `models.yaml`, compila id ed etichette, poi
   committa il file: fa parte della riproducibilità.

**Modo consigliato (script).** Legge id, etichette ed effort da `models.yaml`, tiene in
memoria un solo modello alla volta (scarica il precedente e carica il successivo a
32768 di contesto), esegue il benchmark di ognuno e alla fine lancia `kira compare`:

```bash
caffeinate -i scripts/compare-models.sh 2>&1 | tee ~/kira-compare.log
```

Per una prova breve: `REPEATS=1 caffeinate -i scripts/compare-models.sh`.

**Modo manuale.** Per ogni modello: scaricalo dalla memoria in LM Studio, carica il
successivo, lancia
`caffeinate -i uv run kira bench --model <id> --model-label "<etichetta>" --efforts <effort> --repeats 3 --verify-fix`.
Alla fine esegui:

```bash
uv run kira compare     # prende l'ultimo run di ogni modello
```

**Modo automatico (per lanciarlo di notte).** Va usato solo dopo aver verificato
che LM Studio, con il caricamento "just-in-time", scarichi il modello precedente
quando carica il nuovo. Senza questa garanzia ti ritroveresti con due modelli in
memoria e il Mac in swap. Fai prima una prova breve con
`--only s04 --repeats 1` e guarda in LM Studio quali modelli restano caricati.
Poi:

```bash
caffeinate -i uv run kira bench --models-file models.yaml --repeats 3 --verify-fix
```

**Tempi indicativi:** 12 scenari × 3 ripetizioni × N modelli, da 2 a 4 minuti per
incidente. Con 3 modelli conviene lanciarlo la sera. Tieni il Mac **collegato
all'alimentazione**: un rallentamento termico o un risparmio energetico a metà
run penalizzerebbe i modelli provati per ultimi.

Risultato: `results/compare-<data-ora>/COMPARE.md` e `compare.png`.

---

## 13. Registrare il video

**Cosa mostrare.** Un solo incidente, quello in cui il sintomo inganna: **s10**
(la NetworkPolicy). Pod Running, Service ed endpoint a posto, eppure il traffico
non passa. L'output di `kira run` è pensato per essere ripreso: mostra l'alert,
i comandi che l'agente lancia, un frammento del suo ragionamento, la diagnosi e
la verifica della fix. Il titolo dello scenario compare solo alla fine, così
c'è un minimo di suspense.

1. Prepara il Terminale: font grande (16-18 pt), finestra di circa 110×32,
   schermo pulito (`clear`).
2. Avvia la registrazione con **Cmd+Shift+5** → *Registra porzione selezionata*
   → seleziona la finestra del Terminale.
3. Lancia:

   ```bash
   uv run kira run s10 --verify-fix
   ```

4. Ferma la registrazione: ottieni un file `.mov` sulla Scrivania.
5. Montaggio automatico (`brew install ffmpeg` la prima volta):

   ```bash
   SPEED=4 scripts/make-video.sh ~/Desktop/<registrazione>.mov results/compare-*/compare.png media/kira-demo
   ```

   Ottieni:
   - `media/kira-demo.mp4`: 1920×1080, accelerato 4×, che si chiude con 5 secondi
     del grafico di confronto. È il file per LinkedIn.
   - `media/kira-demo.gif`: la GIF per il README di GitHub.

Il video accelerato resta onesto perché l'orologio `[mm:ss]` stampato da KIRA
mostra il **tempo reale**. Scrivi comunque "video accelerato 4×" nel post.

Per mostrare la differenza di velocità tra due modelli, registra lo stesso
scenario con entrambi e confronta gli orologi finali.

---

## 14. Spegnere e riaccendere

```bash
make cluster-down    # elimina il cluster
make runtime-stop    # ferma la VM di Colima
```

Per ripartire: `make runtime`, poi `make cluster` e infine `make rbac`. Va rifatto
anche `make rbac` perché un nuovo cluster ha un nuovo token.

---

## Problemi comuni

| Sintomo | Causa probabile | Cosa fare |
|---|---|---|
| `Cannot connect to the Docker daemon` | Colima spento | `make runtime` |
| `context 'kind-kira' not found` | Cluster non creato o eliminato | `make cluster && make rbac` |
| `reader kubeconfig missing` / errori 401 dei tool | Token di un cluster precedente | `make rbac` |
| Il selftest fallisce su s10 | La NetworkPolicy non viene applicata dal CNI | Verifica `kind version` (serve ≥ 0.24); in alternativa `--skip s10` e segnalalo nel README |
| `model ... not available` | Identificativo diverso | `export KIRA_MODEL=...` con l'id mostrato da LM Studio |
| Errori di contesto o risposte troncate | Contesto troppo piccolo | Ricarica il modello con contesto 32768 o superiore |
| Mac lento, swap | Troppa memoria occupata | Chiudi le app pesanti; non tenere caricati altri modelli |
