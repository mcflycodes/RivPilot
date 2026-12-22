# Parked 12 V monitor

The parked 12 V monitor is off by default. To turn it on, open **Settings → Device** while offroad and enable **parked 12V monitor** (on the larger display, **Parked 12 V Monitor**). Sunnylink accepts the change only while the car is parked. The monitor only watches and alerts: it reads the harness voltage that the panda already reports, sends nothing on CAN, and leaves panda safety and firmware alone.

## Staying on

With the monitor on, the device stays on while the car is off. **Max Time Offroad** is ignored, and so is the stock estimate of the car battery's energy. The stock rule shuts down as soon as the filtered voltage drops below 11.8 V. The monitor replaces it with a filtered floor:

- It shuts down if the filtered voltage (about a 45-second average) stays below **11.4 V for 10 continuous minutes**. Any filtered reading back above 11.4 V restarts the 10 minutes.
- It shuts down within seconds if the voltage collapses: **every reading below 11.0 V for 5 seconds**, over at least 5 readings in a row.

Only fresh, plausible readings count, and each panda report counts once. A reading from a panda that has stopped reporting, or one outside 6–18 V (a 0 V blip, say), is ignored. A gap of more than 2 seconds without a valid reading restarts the filter and every timer.

The stock shutdown rules, including Max Time Offroad, stay in charge until readings have arrived without a gap for 30 seconds. If the readings then stop, the stock rules take over again 2 minutes after the last good one. Odd readings in between do not extend that. The stock rules also apply on any tick where the monitor's check fails.

All other stock gates still apply. It never shuts down with ignition on, without a harness, during the first 5 minutes offroad, in the first hour after a boot that saw no drive, or with DisablePowerDown set. ForcePowerDown still works. With the monitor off, power management is exactly the stock behaviour.

The device draws a small current from the 12 V battery the whole time it stays on. A car that tops up its own 12 V while parked replaces that charge. On a car that does not, leave the monitor off.

All voltages are as the device reads them at the harness. That reading can be a few tenths of a volt below the battery terminals, so check it against a meter before you rely on the thresholds.

## Log

While the car is off, the monitor writes CSV files to `/data/media/0/rivpilot/12v/` (`12v-000000.csv`, `12v-000001.csv` and so on). Each file is at most 1 MB, and together they stay under 10 MB: the oldest files are deleted first. Files are numbered rather than dated, so a wrong clock cannot delete the wrong file. Timestamps are UTC from the device clock.

| kind | Meaning |
| --- | --- |
| `minute` | Minimum, mean and maximum raw voltage over one minute. `ignition` is 1 for the final partial minute before the car turned on. |
| `start` / `stop` | Logging started (car off) or stopped (ignition on, or the setting turned off). |
| `topup_start` / `topup_end` | The filtered voltage held at charging level (13.0 V or more) for 2 minutes, then held below 12.7 V for 2 minutes. Each event is stamped when the voltage crossed the threshold. `topup_end` gives the top-up's length. |
| `low_voltage` | The filtered voltage stayed below 11.8 V for 10 minutes. This is logged once per low stretch and logged again after the next top-up. |
| `low_voltage_shutdown` | The device shut down because of the floor above. |

## Alert

A `low_voltage` or `low_voltage_shutdown` event raises the offroad alert **"12 V battery ran low while parked"**, with the time and what happened. The alert stays through reboots and the next drive, so you see it when the car is next offroad. To clear it, tap it on comma four, or press **Clear 12 V** on the larger display. Repeated alerts usually mean a weak 12 V battery or a car that is not topping it up. Have the battery tested.
