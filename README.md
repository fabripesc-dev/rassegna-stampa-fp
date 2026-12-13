# RASSEGNA STAMPA FP

Dashboard personale di notizie: raccoglie ogni giorno (7:00 e 15:00) i feed delle testate e delle fonti di settore, le divide in 8 categorie, evidenzia le 5 più rilevanti per area e conserva 90 giorni di storico consultabile dal calendario.

## Messa online (una tantum, circa 10 minuti)

1. Crea un account su github.com e un nuovo repository **pubblico** (es. `rassegna-stampa-fp`). Il repository pubblico serve per avere GitHub Pages gratuito; contiene solo link a notizie e le tue fonti.
2. Carica tutto il contenuto di questa cartella nel repository (pulsante *Add file → Upload files*; la cartella nascosta `.github` deve esserci).
3. **Settings → Pages**: *Source* = "Deploy from a branch", branch `main`, cartella `/ (root)`.
4. **Settings → Actions → General → Workflow permissions**: seleziona *Read and write permissions*.
5. Scheda **Actions → Aggiorna rassegna → Run workflow** per il primo aggiornamento (un minuto circa).
6. Apri `https://TUO-UTENTE.github.io/rassegna-stampa-fp/` e aggiungila alla schermata Home del telefono.

Da quel momento si aggiorna da sola alle 7:00 e alle 15:00 (ora italiana, anche con ora legale). GitHub può ritardare l'avvio di qualche minuto nelle ore di punta.

## Come funziona

- `config.json`: fonti, categorie, pesi del punteggio, parole chiave. **È l'unico file da modificare** per aggiungere o togliere fonti (`"enabled": false` disattiva senza cancellare).
- `fetch_news.py`: scarica i feed, classifica, assegna il punteggio, salva in `data/` (un file per giorno, quelli più vecchi di 90 giorni vengono eliminati).
- `index.html`: la dashboard.
- In fondo alla dashboard compare l'elenco dei feed non raggiungibili: se un URL è sbagliato o cambiato, lo vedi lì.

## Punteggio delle 5 notizie in evidenza

Ogni notizia riceve un punteggio automatico da 0 a 100 come media pesata di:

| Criterio | Come è calcolato |
|---|---|
| Novità | dimezza ogni 12 ore dalla pubblicazione |
| Impatto | posizione nel feed della testata (le prime sono quelle in evidenza) + parole di impatto (`impact_keywords`) |
| Rilevanza in rete | numero di testate diverse che trattano la stessa notizia |
| Autorevolezza fonte | valore `authority` della fonte in `config.json` |
| Rilevanza per il lavoro | solo area Professione: `pro_fit` della fonte + `job_keywords` (vuote per ora) |

I pesi sono in `weights`. Le 5 notizie non ripetono la stessa storia (se più testate la riportano compare una sola volta, con l'indicazione "Anche su altre N testate").

Il **voto da 1 a 5** lo assegni tu cliccando le stelle: non influenza la classifica, serve per filtrare lo storico ("Voto ≥ 4"). Voti, preferiti e "da leggere" sono salvati nel browser che usi: sul telefono e sul computer sono separati.

## Social

Instagram e LinkedIn non offrono feed RSS ufficiali, e il feed personale richiede il login, quindi lo script non può leggerlo. Le due voci in `config.json` sono pronte ma disattivate: genera con un servizio esterno (es. RSS.app) un feed per ogni pagina/profilo che vuoi seguire, incolla l'URL in `feeds[].url` e metti `"enabled": true`.

## Fonti in inglese

HubSpot e TechCrunch sono in inglese: i titoli vengono tradotti in italiano (il titolo originale compare al passaggio del mouse). La traduzione usa un servizio pubblico non ufficiale; se non risponde, il titolo resta in inglese. Per disattivarla: `"translate_to_italian": false`.

## Prova in locale

```
python fetch_news.py          # aggiorna data/
python -m http.server 8000    # poi apri http://localhost:8000
```
Serve Python 3.9+, nessun pacchetto da installare.
