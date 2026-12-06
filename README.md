# PySwitch — MIDI Captain Mini6 per BOSS GX-100

Questo progetto contiene il firmware CircuitPython e il profilo PySwitch per
usare una PaintAudio MIDI Captain Mini6 con una BOSS GX-100 tramite MIDI DIN.
Il profilo attivo e' `gx100` e all'avvio la pedaliera entra in **STOMP**.

## Collegamento e sincronizzazione

Collegare MIDI OUT della Mini6 a MIDI IN della GX-100 e MIDI OUT della GX-100
a MIDI IN della Mini6. La Mini6 trasmette sul canale MIDI 1. Per la
sincronizzazione, la GX-100 deve trasmettere un Program Change ogni volta che
viene selezionata una memoria; il display mostra il valore ricevuto come
`GX PC n` in rosso.

## Modalita' STOMP

Il testo `STOMP` e' rosso.

| Pulsante | Funzione |
| --- | --- |
| 1 | Entra in NAVI. |
| 2 | FX 1: CC 64, alterna 127/0. |
| 3 | FX 2: CC 65, alterna 127/0. |
| 4 | Resta in STOMP; LED bianco fisso. Non invia messaggi MIDI. |
| 5 | FX 3: CC 66, alterna 127/0. |
| 6 | FX 4: CC 67, alterna 127/0. |

Configurare nella GX-100 gli ASSIGN che ricevono questi CC: ogni CC deve
comandare il parametro ON/OFF dell'FX Item corrispondente (CC 64 = FX Item 1,
CC 65 = FX Item 2, CC 66 = FX Item 3, CC 67 = FX Item 4). Se si desidera il
feedback LED immediato, fare ritrasmettere alla GX-100 lo stesso CC quando
cambia lo stato dell'effetto.

Dopo ogni cambio memoria (Program Change ricevuto dalla GX-100, oppure inviato
dalla Mini6 in NAVI) la Mini6 legge con richieste SysEx RQ1 lo stato ON/OFF
degli FX Item 1–4 della nuova memoria e aggiorna i LED 2/3/5/6. Questa lettura
non invia CC alla GX-100: la successiva pressione invia il valore opposto allo
stato reale dell'effetto. Fuori dai cambi memoria la Mini6 non interroga la
GX-100.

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
