# EID cutter

A small desktop app for an ALD Systems EID. It sets a countdown, sets a pressure altitude, and checks the battery and the saved program. It does not speak the rest of the official Mission Control feature set.

```text
py -3.14 -m pip install -r requirements.txt
py -3.14 -m eid
```

The window also has a practice device, so the buttons can be tried with no cutter attached. Tests are unittest:

```text
py -3.14 -m unittest discover -s tests -v
```

On this bench the cutter is an FTDI USB serial cable, vendor `0403`, product `6015`. Bluetooth serial ports are not the cutter. Opening one can stall for a long time.

## What a program does

A send stores a program in EEPROM. It does not start the countdown. The unit fires on the way down, when absolute pressure rises to the stored setpoint. Feet in this app are added to the live pressure altitude, so on the ground that is feet above the ground.

Precharge is only sent with a countdown. A pressure-altitude program leaves it off. This app will not send a program that has both the countdown and the pressure trigger on. That combination was not captured.

A live sample overwrites the record a later receive will read. It does not change the program that will fire. Read the program before any live sample if you need the saved settings.

If you are only testing the link, do not leave a short countdown stored. A safe end state used here is the pressure trigger on, time delay off, precharge off, and a pressure well above the room (the captured restore point was 1100 mbar).

## Line

1200 baud, 8 data bits, no parity, one stop bit. Those are the Options values from EID Mission Control.

Write each byte, then flush. The official app wrote the program one byte at a time. Read until the reply is exactly `Set`, or until the buffer ends with `===`. After the first byte arrives, allow about half a second of silence before deciding the reply is finished.

Opening the port can reset the unit, because a typical serial driver asserts DTR. The first identify after open sometimes gets no answer. Close the port, open it again, and identify once more. Do not invent a new command to recover.

## Commands

Every command starts with `FF`. Only these four were captured. Anything else is untested and this app does not send it.

| Command | Bytes | Reply | What it does |
| --- | --- | --- | --- |
| Identify | `FF 02` | `---SERIALV<digits>N<digits>===` | Serial number. Join the digits on both sides of `N`. `---SERIALV21618N848===` is serial `21618848`. |
| Receive | `FF 01` | one `---EEPROM...===` record | The stored review. A program image if no live sample has replaced it. |
| Live sample | `FF 08` | `Set` | Takes a sample and stores it. The sample is already stored when `Set` returns. Receive it with `FF 01`. |
| Send | `FF 04` plus 17 bytes | `---Set===` | Writes the program to EEPROM. |

Identify, receive, and live sample may be sent once more if the unit stays silent. A send may not. A second `FF 04` while the first copy is still being stored leaves the unit silent. Wait for `---Set===`, then wait another half second before the next command.

`Set` itself arrives about one second after `FF 08`. The next command has to wait. On the captured link the official app waited about 1.2 seconds after `Set` before receive. Sending sooner is when the unit stops answering. This app waits 1.25 seconds.

A program reply is given up to 12 seconds for its first byte, and it is not retried. Other commands use 6 seconds and one retry after clearing the input buffer and waiting 0.25 seconds.

## Send body

Seventeen bytes, little-endian, after `FF 04`. The pressure and differential fields are present even when those triggers are off. Turning a trigger off is a bit in the tail, not a zero in the field.

| Offset | Type | Countdown, 10.000 s, precharge off | Pressure, 1050 mbar |
| --- | --- | --- | --- |
| 0 | `uint32` ms | `10 27 00 00` = 10000 | `80 EE 36 00` = 3600000, timer off |
| 4 | `uint16` | `D8 D6` = 55000 = 1100 mbar filler | `14 CD` = 52500 = 1050.0 mbar |
| 6 | `uint16` | `CC 03` = 972 | `CC 03` = 972 |
| 8 | three `uint16` | `FF 1F FF 1F FF 1F` = 8191, 8191, 8191 | same |
| 14 | `uint8` O | `55` | `55` |
| 15 | `uint8` P | `0C` | `0C` |
| 16 | `uint8` I | `02` time on, pressure off | `04` pressure on, time off |

Full frames:

```text
FF 04 10 27 00 00 D8 D6 CC 03 FF 1F FF 1F FF 1F 55 0C 02
FF 04 80 EE 36 00 14 CD CC 03 FF 1F FF 1F FF 1F 55 0C 04
```

The same 10 second countdown with precharge on changes only P, from `0C` to `0D`:

```text
FF 04 10 27 00 00 D8 D6 CC 03 FF 1F FF 1F FF 1F 55 0D 02
```

1100 mbar, timer off, precharge off, was the frame restored at the end of the capture:

```text
FF 04 80 EE 36 00 D8 D6 CC 03 FF 1F FF 1F FF 1F 55 0C 04
```

Field rules that matched those frames:

- Time on: milliseconds from 1 through 3,599,999. Time off: send 3,600,000.
- Pressure counts are `round(millibar × 50)`, from 1 through 65535. 1100 mbar is 55000. A countdown still sends 55000 in this field. That filler is not the air, and it is not the firing pressure.
- Differential on a program is 972. Do not send 65535. 65535 appears on a live sample when differential is off.
- The three axis words on a program are 8191 (`0x1FFF`). A live sample's axis words are raw counts. Do not write a live sample back as a program.
- O was `0x55` on every captured send. Copy it.
- P is `0x0C` with precharge off. Precharge is bit 0, so on is `0x0D`. The other bits of P were not changed and should be copied, not reinterpreted. Precharge is only meaningful with a countdown.
- I bit 1 (`0x02`) is the time-delay trigger. I bit 2 (`0x04`) is the absolute-pressure trigger. Both bits set together was not captured.

## EEPROM record

Receive returns one ASCII record:

```text
---EEPROMF255C0T3600000O85P12I4X8191Y8191Z8191D972A52500B846T0===
```

The letters are field tags. `F` is hexadecimal. Every other value is decimal. `T` occurs twice: delay in milliseconds, then the thermistor count.

| Tag | Meaning |
| --- | --- |
| F | Flags. Present on a record, absent from a send. Do not invent flag bits and put them in a send. |
| T | Time delay, milliseconds. 3600000 means the timer is off. The second T is the thermistor. |
| O | Output code. Captured program reads were 85, which is `0x55`. |
| P | Same byte as the send. 12 is `0x0C` (precharge off). 13 is `0x0D` (precharge on). |
| I | Same trigger byte. 2 is countdown. 4 is absolute pressure. |
| X Y Z | 8191, 8191, 8191 marks the program image. Any other values mark a live sample. |
| D | Differential. 972 on a program image. 65535 on a live sample when that trigger is off. |
| A | Absolute pressure, millibars times 50. |
| B | Battery. Volts are the count divided by 204.8. |

Examples that were checked against the official dialog:

- Live sample `A47540` was 950.8 mbar (`47540 / 50`).
- Stored event `A43121` was 862.42 mbar.
- Live sample taken while a 10.000 s countdown was still the program, `A47613` and `I2`, was still millibars times 50 (952.26 mbar). The countdown program's own `A55000` is the 1100 mbar filler, not the air. Use `A` from a live sample, not from a countdown program image.
- `B1037 / 204.8` was about 5.06 V, and the dialog said 5.07 V. On the USB cable this is bus voltage, around 5 V, not the flight pack. A flight pack is about 3.0 V empty and 3.6 V full. A reading at or above 4.0 V is the cable.

`F255C0` was the program image. Live samples used other `F` values (`F8C0`, `F8C1`, `F4C774`). The text "Initiation Caused By: Live Sample" in the official dialog is not the `I` field. `I` is the trigger bits.

## A small session

Identify, read the program, take a sample, read that sample, then write a pressure program and read it back:

```text
→ FF 02
← ---SERIALV21618N845===

→ FF 01
← ---EEPROM...===          program image, X Y Z are 8191

→ FF 08
← Set
   wait 1.2 s
→ FF 01
← ---EEPROM...===          live sample, A / 50 is the air

→ FF 04 80 EE 36 00 14 CD CC 03 FF 1F FF 1F FF 1F 55 0C 04
← ---Set===
   wait 0.5 s
→ FF 01
← ---EEPROM...===          program image, A52500 is 1050.0 mbar
```

The firing pressure for "feet above the air right now" is the standard-atmosphere pressure at the live pressure altitude plus those feet. The unit compares absolute pressure. It fires when the air pressure is at or above that setpoint.
