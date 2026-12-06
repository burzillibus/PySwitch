# PySwitch — MIDI Captain Mini6 per BOSS GX-100

Questo progetto contiene il firmware CircuitPython e il profilo PySwitch per
usare una PaintAudio MIDI Captain Mini6 con una BOSS GX-100 tramite MIDI DIN.
Il profilo attivo e' `gx100` e all'avvio la pedaliera entra in **STOMP**.

## Collegamento e sincronizzazione

Collegare MIDI OUT della Mini6 a MIDI IN della GX-100 e MIDI OUT della GX-100
a MIDI IN della Mini6 (entrambi i cavi sono necessari). La Mini6 trasmette sul
canale MIDI 1. Per la sincronizzazione, la GX-100 deve trasmettere un Program
Change ogni volta che viene selezionata una memoria; il display mostra il valore
ricevuto come `GX PC n` in rosso. Le impostazioni richieste sulla GX-100 sono
descritte in [Impostazioni richieste sulla GX-100](#impostazioni-richieste-sulla-gx-100).

## Modalita' STOMP

Il testo `STOMP` e' rosso.

| Pulsante | Funzione |
| --- | --- |
| 1 | Entra in NAVI. |
| 2 | FX 1: CC 64, alterna 127/0 (effetto collegato dall'ASSIGN della patch). |
| 3 | FX 2: CC 65, alterna 127/0. |
| 4 | Resta in STOMP; LED bianco fisso. Non invia messaggi MIDI. |
| 5 | FX 3: CC 66, alterna 127/0. |
| 6 | FX 4: CC 67, alterna 127/0. |

### Impostazioni richieste sulla GX-100

- **ASSIGN in ogni patch**: per ogni CC che si vuole usare (64, 65, 66, 67)
  configurare un ASSIGN con `SW` = ON, `SOURCE` = `CC#64`…`CC#67`,
  `TARGET` = `ON/OFF` dell'effetto desiderato (FX Item scelto in quella patch) e
  `MODE` = `TOGGLE`. Ogni patch puo' collegare lo stesso CC a un effetto
  diverso, oppure non usarlo. Salvare la patch dopo aver configurato gli ASSIGN.
- **MEMORY MIDI**: trasmissione dei Program Change attiva (`PC TX` ON), canale
  MIDI 1, `MAP SELECT = FIX`.
- Facoltativo: se si desidera il feedback LED immediato quando l'effetto viene
  cambiato dalla GX-100 stessa, fare ritrasmettere alla GX-100 il CC.

### Allineamento dei LED STOMP

A ogni cambio patch (Program Change ricevuto dalla GX-100, oppure inviato dalla
Mini6 in NAVI), all'avvio e quando la GX-100 viene accesa, la Mini6 legge con
richieste SysEx RQ1 gli ASSIGN 1–20 della patch corrente. Per ogni CC 64–67
cerca il primo ASSIGN con SW ON, SOURCE uguale a quel CC e TARGET `ON/OFF`,
legge lo stato dell'effetto collegato e accende o spegne il LED del pulsante
(2/3/5/6). Un CC senza un ASSIGN di questo tipo nella patch (oppure collegato a
un parametro diverso da ON/OFF) viene mostrato spento. Questa lettura non invia
CC alla GX-100: la successiva pressione invia il valore opposto allo stato reale
dell'effetto. Se si cambia patch piu' volte di seguito, vale solo l'ultima.

Le richieste sono una alla volta (circa 20–25 domande e risposte brevi): la
lettura completa dura in genere meno di un secondo. Fuori da questi casi la
Mini6 non interroga la GX-100.

### Avvio

L'ordine di accensione non ha importanza:

- **GX-100 gia' accesa**: all'avvio la Mini6 chiede la memoria corrente, mostra
  `GX PC n` e allinea i LED.
- **Mini6 accesa per prima**: la Mini6 ripete la richiesta della memoria corrente
  ogni 3 secondi circa finche' la GX-100 risponde.
- **GX-100 spenta e riaccesa con la Mini6 in funzione**: la Mini6 riconosce la
  riaccensione dall'Active Sensing che la GX-100 trasmette continuamente
  (circa ogni 250 ms) e ripete l'allineamento. Mentre la GX-100 e' spenta la
  Mini6 non invia richieste.

## Modalita' NAVI

Premere 1 per entrare in NAVI. Il testo `NAVI` e' rosso. La navigazione parte
dalla memoria attuale della GX-100: all'ingresso, la Mini6 la legge
automaticamente con una sola richiesta SysEx RQ1 e invia il Program Change della
memoria richiesta. In seguito la posizione segue i Program Change ricevuti
dalla GX-100, senza altre richieste RQ1. Il profilo usa `MAP SELECT = FIX`: PC#1–PC#100 corrispondono
in ordine alle memorie U01-1–U25-4.

| Pulsante | Funzione | LED |
| --- | --- | --- |
| 1 | Indicatore NAVI. | Bianco |
| 2 | Banco precedente, stessa posizione patch. | Rosso |
| 3 | Banco successivo, stessa posizione patch. | Verde |
| 4 | Torna in STOMP. | Bianco |
| 5 | Patch precedente; dalla prima passa all'ultima del banco precedente. | Rosso |
| 6 | Patch successiva; dall'ultima passa alla prima del banco successivo. | Verde |

Un banco contiene quattro patch. Ai limiti del profilo, Program Change 1 e 100,
il cambio banco resta sul limite.

## File e verifica

- `content/config.py`: attiva il profilo `gx100`.
- `content/communication_gx100.py`: routing MIDI DIN bidirezionale.
- `content/inputs_gx100.py`: pulsanti, modalita' e LED Mini6.

Per eseguire i test:

```bash
PYTHONPATH=content python3 -m unittest discover -t test -s test/pyswitch
```

Per installare, copiare `content/` nella radice della Mini6 montata come disco
CircuitPython ed espellere il disco in modo sicuro.
