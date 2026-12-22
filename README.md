# Beurer Scales for Home Assistant

A Home Assistant custom integration for Beurer Bluetooth body-composition scales. Several people can share one scale: each **scale user** gets their own Home Assistant device with weight and body-composition sensors, and one person's readings never end up on another person's sensors.

After someone steps on the scale, Home Assistant connects during the scale's **wake window** (about 47 s), collects the new **readings** and sends the scale back to sleep. The values show up on that scale user's sensors seconds after they step off. You don't need the Beurer app.

> **Status: first release.** The protocol was worked out on a BF450. Some behaviour, such as pairing through an ESPHome proxy, still has to be confirmed on real hardware. Please report what works and what doesn't in the [issues](https://github.com/yannik-dittmar/ha-beurer-scales/issues).

## Supported scales

The integration supports the BF600 family of Beurer scales.

| Status | Models |
|---|---|
| Verified | BF450, BF451 |
| Hardware-tested with an ESPHome proxy | SBF77 |
| Untested | BF105, BF1000, BF405, BF500, BF600, BF720, BF722, BF850, BF880, BF915, BF950, BF980, BF990, GS435, SRBF1 |

Home Assistant discovers untested models too, and setup warns you that the model hasn't been tested. Each model only gets the sensors it actually measures (the GS435, for example, only measures weight). Known gaps: the BF990's extra body-composition frames aren't decoded yet, and the firmware workaround for the "108.8 kg" weight error of the BF720, BF722 and BF950 isn't implemented. The BF700/BF710 family isn't supported.

## Requirements

- **Home Assistant 2026.10 or newer.** The integration relies on a Bluetooth callback that fires for every advertisement, which arrived in 2026.10.
- **A Bluetooth path that can pair (bond) with the scale.** The scale drops any connection that isn't bonded.
  - Recommended: an [ESPHome Bluetooth proxy](https://esphome.io/components/bluetooth_proxy/) on an ESP32 near the scale, with `active: true` (Bluetooth scanning mode **Active** in its entry's options). The scale reports its weigh-ins only in its scan response, which a passively scanning proxy never receives; Home Assistant asks for active scanning when the scale wakes, but a proxy fixed to passive ignores that. ESPHome proxies pair with the scale automatically.
  - Home Assistant Container or Core with a host Bluetooth adapter that is pairable also works.
  - **Not supported: Home Assistant OS with only a built-in or USB Bluetooth adapter.** Home Assistant registers no pairing agent there, so the adapter can't bond, and this integration doesn't register its own. Add an ESPHome proxy instead.
  - Shelly devices can't be used as a proxy for this scale: they can't connect to it.
- **Home Assistant must be the only client for its scale users.** Don't use a scale user that Home Assistant manages with the Beurer app (or any other app) as well. Whichever client syncs first takes the readings, so your history would be split. Duplicate scale users for the same person also make the scale unsure who is standing on it. Other people can keep using the Beurer app with their own scale users on the same scale; Home Assistant ignores those slots.
- **The scale's display unit (kg, lb or st) doesn't matter.** The scale always sends weights in kg, and Home Assistant converts them to your unit system.

## Installation

1. In HACS, add `https://github.com/yannik-dittmar/ha-beurer-scales` as a custom repository of type **Integration**.
2. Install **Beurer Scales** and restart Home Assistant.

## Setting up the scale

Step on the scale once. Home Assistant discovers it and offers to set it up; confirm it. You can also add it under **Settings → Devices & services → Add integration → Beurer Scales**, which lists the Beurer scales Home Assistant has seen nearby.

Setting up the scale doesn't connect to it, so the scale doesn't need to be awake. The scale gets its own device with a **Battery** sensor and a **Last sync** sensor and a **Pending deletions** sensor (both diagnostic). Then add scale users.

### Silvercrest SBF77

The SBF77 uses the BF950-compatible profile and requires a fixed ESPHome Bluetooth proxy. Pairing and repeated weigh-ins were tested with an ESP32-C3 running ESPHome 2026.12.2; the setup flow still displays the untested-model warning. Older ESPHome firmware can request a new PIN after a successful reconnect.

1. Copy the [ESPHome gateway example](docs/examples/sbf77-bluetooth-proxy.yaml) into ESPHome Builder. Set `wifi_ssid`, `wifi_password`, `sbf77_api_encryption_key`, and `sbf77_mac_address` in ESPHome's private `secrets.yaml`. The last value is the **scale's** Bluetooth address. Install the firmware on an ESP32-C3 or adjust the board settings for your ESP32. If updating an existing gateway, follow [ESPHome's instructions for enabling OTA encryption](https://esphome.io/components/ota/esphome/#enabling-encryption-on-an-existing-device).
2. Add the ESPHome device to Home Assistant. Under the SBF77's **Configure → Scale options**, select that gateway as **Bonded ESPHome Bluetooth proxy**. Home Assistant does not fall back to another adapter for this scale.
3. Add or adopt a scale user and step on the scale when prompted. If the scale displays a **six-digit Bluetooth PIN**, enter it in the gateway's **SBF77 Passkey** entity. This is separate from the scale user's four-digit consent code. Leave the manual client disconnected during normal use and let the display go dark before the next weigh-in.

## Scale users

A scale stores up to 8 scale users (10 on the BF105 and BF1000), each in a numbered **slot**. A scale user only gives its readings to a client that knows its 4-digit **consent code**. In Home Assistant, each scale user is a config subentry of the scale with its own device. Add one from the scale's entry: **Add scale user**. A menu offers **Create new scale user** and **Adopt existing slot**.

Both ask for a **person** and a **name**. Both are optional, but you need at least one: an empty name takes the person's name. You can type a name for children or guests who have no Home Assistant person. Names must be unique on a scale.

### Create a new scale user

1. Enter the person or name, then the profile: birth date (age 10 to 100), height (100 to 220 cm), gender and activity level. The scale uses the profile to compute body composition.
2. **One step-on.** The new scale user steps on the scale when asked and **stays on until the display goes dark**. The flow waits up to 3 minutes for that. The step-on wakes the scale; Home Assistant connects and creates the scale user on the scale while they stand there. It picks the consent code itself and stores it; you never need to know it.
3. **Teaching.** The flow shows its progress (connecting, creating the scale user, measuring) and ends with the measured weight. That one reading teaches the scale the person's weight, so it recognises them later; there are no further readings. The scale takes the next weigh-in only after it has shown all results and the display has gone dark (the Bluetooth icon may stay lit), so wait for that before anyone steps on again.

If the scale is full, the flow stops and asks you to remove a scale user first. If you cancel the flow, or the scale delivers no reading in time, Home Assistant deletes the new scale user from the scale again so it doesn't confuse recognition. If the Bluetooth connection breaks before the reading, Home Assistant deletes the new scale user at the scale's next wake. A connection that breaks usually means the proxy is too far from the scale.

### Adopt an existing slot

Use this only for a slot whose consent code you know, for example a scale user Home Assistant created before you reinstalled it. Enter the slot number and the consent code, then step on the scale. Home Assistant checks the code and reads the profile from the scale. A scale user the Beurer app created can't be adopted: the app never shows its consent codes.

### Change a scale user

Use **Reconfigure** on the scale user. Changing only the name or the person takes effect at once. Changing the birth date, height, gender or activity level asks you to wake the scale, so Home Assistant can write the new profile to it.

### Remove a scale user

Delete the scale user's subentry. Its device and sensors disappear from Home Assistant right away. The scale user itself is deleted from the scale at the next wake, after the weigh-in is final, which frees the slot. If the scale refuses that deletion in the connection that synced someone's weigh-in, Home Assistant tries again at a wake where nobody it manages has new readings.

While the deletion is waiting, the **Pending deletions** sensor on the scale's device shows how many scale users are still to be deleted (the attribute `slots` lists them) and drops to 0 once the scale confirmed it; the log then says `Deleted slot N`. If it is still not done after several wakes, Home Assistant raises a repair issue. The usual causes are that Home Assistant can't connect to the scale: Bluetooth scanning is passive, the proxy is too far away, or the proxy still holds an old bond.

## Send readings to Garmin Connect

Optional, per scale user. Add a **Garmin Connect link** to the scale (**Add Garmin Connect link** next to **Add scale user**), choose the scale user and log in with the Garmin account of that person. If Garmin asks for a verification code, Home Assistant asks for it too. From then on, every new reading of that scale user is also uploaded to Garmin Connect as a weigh-in: weight and, where Garmin has a field for it, body fat, body water, bone mass, muscle mass, BMI, metabolic age, visceral fat rating and the basal and active metabolic rate.

- Home Assistant uses the password once to log in and **doesn't store it**. It keeps only the login tokens Garmin returns, in a private file in its storage folder. Anyone who can read your Home Assistant storage can use them until you revoke access in your Garmin account, so protect your backups like a password.
- Readings are kept until they are sent, so a Garmin outage, a rate limit or a restart loses none. Backlog and guessed readings are not sent (see Notifications).
- If Garmin stops accepting the login, a repair issue appears. Open the Garmin link, choose **Reconfigure** and log in again; the waiting readings are sent afterwards.
- Garmin throttles logins by client, and its login changes every few months. If logging in fails, try again later and check the integration's updates.
- Delete the link to stop sending. Home Assistant forgets the tokens; to revoke them at Garmin, change the password or remove the access in your Garmin account.

## Factory-reset the scale

Open the scale's **Configure** menu and choose **Factory reset the scale**, for example to start over when the Beurer app created the scale users and their consent codes are unknown. **This deletes every scale user on the scale, including the ones the Beurer app or other clients use.** After you confirm, step on the scale to wake it. Home Assistant resets it, removes the Bluetooth proxy's old bond so the next connection pairs afresh, and removes its own scale users and any pending deletions. Then add a scale user again with **Add scale user**.

Removing the old bond works through an ESPHome Bluetooth proxy. A host adapter can't do it without a connection; remove the scale in the host's Bluetooth settings instead.

## Everyday weighing

Just step on the scale. If it recognises you, your reading appears on your sensors within seconds:

- Weight and **Last reading** (when you last weighed)
- Body composition, depending on the model: BMI, body fat, body water, muscle, bone mass, basal and active metabolic rate, visceral fat, metabolic age, lean body mass, protein mass, total muscle mass, soft lean mass, subcutaneous fat. Some models add heart rate or per-segment fat and muscle.
- **Ideal weight** and **Impedance** exist but are disabled by default.

The sensors keep their last value across restarts and have long-term statistics. If several scale users weighed in while Home Assistant wasn't connected, it collects their readings in the same connection where it can, or at later wakes.

## Notifications

Home Assistant only records readings it can attribute with certainty. It discards the others and tells you with a persistent notification, one per scale user and sync, giving the count, the time range and the reason:

- **Backlog readings**: taken more than 5 minutes before the sync, for example while Home Assistant was down or out of range. Their time can't be shown correctly in Home Assistant's history, so they are dropped.
- **Guessed readings**: the scale wasn't sure who was standing on it (the display showed `U--`). They might belong to someone else, so they are dropped.

A reading that arrives twice is recorded only once.

**Unrecognised weigh-ins**: when someone steps on the scale and it recognises them as none of its scale users, the scale stores nothing. About 25 seconds into such a wake, Home Assistant connects briefly to check the scale's user list and, by default, notifies you so you can add that person. Turn this off in the scale's options: **Notify about unrecognised weigh-ins**.

## Repairs

Problems that need your action appear under **Settings → System → Repairs**. The scale user issues stop syncing that scale user until they are fixed, and each one offers a guided fix:

| Repair | When | Fixes offered |
|---|---|---|
| The scale rejects the consent code | The slot still has a scale user, but not with the stored code, for example because another client created a new one there. | Enter the consent code again; create the scale user again; remove the scale user from Home Assistant |
| Scale user deleted on the scale | The slot is empty, for example after deleting it in the Beurer app. | Create the scale user again; remove the scale user from Home Assistant |
| Scale factory-reset | The scale lists no scale users at all. Home Assistant renews the Bluetooth bond once by itself. | Create the scale user again; remove the scale user from Home Assistant |
| Can't pair through this Bluetooth path | The adapter or proxy that reached the scale couldn't bond with it. | Add an ESPHome proxy or make the host adapter pairable. Clears after the next successful sync. |
| Garmin Connect rejected the login | Garmin no longer accepts the stored login of a scale user's Garmin link. | **Reconfigure** the Garmin link and log in again. Readings wait until then. |
| Home Assistant sees no pending weigh-ins | Three wakes in a row passed without a scan response from the scale, so Home Assistant can't tell who stepped on. | Set the proxy's Bluetooth scanning mode to Active (ESPHome entry, **Configure**). Clears when a scan response arrives. |

**Create the scale user again** creates it on the scale with the stored profile and a new consent code, followed by the same one-step-on teaching. The scale may choose a different slot; the sensors and their history stay the same.

## Debug logs

When you report a problem, attach a debug log of one weigh-in. Turn it on with the action **Logger: Set level** (no restart needed):

```yaml
action: logger.set_level
data:
  custom_components.beurer_scales: debug
  bleak_retry_connector: debug
  bleak_esphome: debug
  habluetooth.wrappers: debug
```

The log shows the scale's advertisements, which Bluetooth path Home Assistant connected through, how long connecting and bonding took, and every frame with its time since the connection opened. Consent codes are masked. The frames do contain your readings and profile, so look through the log before you post it.

## Documentation

- Design: [`docs/design.md`](docs/design.md)
- Glossary: [`CONTEXT.md`](CONTEXT.md)
- Decisions: [`docs/adr/`](docs/adr/)
- BLE protocol (reverse engineered): [`docs/beurer-ble-protocol.md`](docs/beurer-ble-protocol.md)

## License

[MIT](LICENSE). Not affiliated with or endorsed by Beurer. The brand icon is a generic scale drawing.
