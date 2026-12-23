# Kramer AV for Home Assistant

Control and monitor Kramer matrix switchers, presentation scalers, digital video processors and signal generators from within Home Assistant.

This integration is forked from [krohrbaugh/kramer-homeassistant][original] by Kevin
Rohrbaugh, and it would not exist without his work. See [Credits](#credits).

Included with this integration is a newly-built, customisable dashboard card for switchers and matrices.

<img width="1800" alt="VS-812" src="https://github.com/user-attachments/assets/bf5bd08c-208e-443d-acc4-4c3a5d2bc133" />

<img width="2654" alt="kramer-integration-device-view" src="https://github.com/user-attachments/assets/9ca684f6-f2e3-4c06-bc18-2db16ec647c7" />

## What you get

Depending on the features your device supports, the integration creates one device with one, some or all of:

| Entity | Type | What it does |
| -- | -- | -- |
| Device name (for example "Studio 1 - VS-812") | `media_player` | Choose one input for **all** outputs. Shows **Mixed** when the outputs are not all set to the same input, and **Off** when all are disconnected. |
| Route: all outputs | `select` | The same as the media player, exposed as a simple input list drop-down that sends to all outputs at once. |
| Route: Out 001 Video, Route: Out 001 Audio ... | `select` | One per audio and one per video output. Choose which input feeds that output, or **Off** to turn the output off. Devices without separate audio, and Protocol 3000 devices, show **Route: Out 001**. A name you set yourself shows as **Route: <your name>**. |
| Route: mode | `select` | **Audio follows video** or **Breakaway**. |
| Front panel lock | `switch` | Locks or unlocks the buttons on the unit. |
| Status | `sensor` | One diagnostic sensor per unit that holds the whole picture of the unit (see [The Status sensor](#the-status-sensor)). |
| Refresh: custom | `switch` | Turns on a refresh interval of your own (see below). Found in the device's **Configuration**. |
| Refresh: interval | `number` | How often, in seconds (5 to 1800), the integration re-reads the unit's full state. Only available while **Refresh: custom** is on. |
| Guarded: 0. Unguard for 10 seconds? | `switch` | Makes guarded buttons available for 10 seconds (see [Guarded buttons](#guarded-buttons)). Found in the device's **Configuration**. |
| Route: Out 001 in step | `binary_sensor` | One per output, on models with separate audio. On while that output's audio and video come from the same input. |
| Read only sensors | `sensor`, `binary_sensor` | Numerous sensors are exposed. Depending on what can be read from the unit, these can include firmware version, **Routing: summary**, **Routing: outs connected**, **Routing: outs disconnected**, **Preset: stored (filled only)**, connection status, the last reply and last error, and the device's IP address and port. |
| Output 001 audio level ... | `select` | Sets an output's audio level in dB, on models that support it. |
| Preset: read contents | `switch` | Reads what each filled preset holds (see the Status sensor's `presets`). |
| Preset: contents refresh time | `number` | How often those contents are re-read, in minutes (1 to 240). |
| EDID: In 001, EDID: Out 001 display, EDID: In 001 profile | `sensor`, `select` | On Protocol 3000 devices, show the EDID on each input and on each display and choose a saved profile for each input. |

Scalers, processors and signal generators have their own controls (picture, audio, input, output and so on), grouped by the start of each entity's name.

## How it connects

Depending on the device, the integration uses Kramer's [Protocol 2000][p2000], [Protocol 3000][p3000], 2-byte, ASCII, video processor and signal generator protocols, over a single TCP connection. It was built to work via either serial (RS-232) or ethernet.

```
Home Assistant > network > optional ethernet to serial bridge > Kramer device
```

<img width="900" alt="kramer-integration-add-device-1" src="https://github.com/user-attachments/assets/eb85bd78-3dd1-4ae8-8ee6-be826250a06b" />

The integration:

- keeps a connection open for each device and reconnects by itself if a bridge or the switcher loses power or the network drops;
- asks the device for its full state when it connects, acts on messages the unit sends as it changes and re-reads its full state once per minute.

## The Status sensor

Each connected device has a **Status** sensor (a diagnostic entity, with an entity ID ending `_status`) that holds the whole state of the unit in one place. It enables use with the matching dashboard card and contains the following information:

| Attribute | Meaning |
| -- | -- |
| `schema_version` | Version of this attribute layout (see below). |
| `name`, `model` | The name you gave the device and the model name. |
| `type` | The kind of device (`matrix` for these devices). |
| `protocol` | The protocol the device uses. |
| `inputs`, `outputs` | Number of inputs and outputs. |
| `features` | What the model supports: `modes`, `audio`, `off`, `lock` (each true or false), `volume` and `presets` (the number of presets, 0 if none). |
| `mode` | `afv` or `breakaway`, or empty on models without modes. |
| `input_names`, `audio_input_names` | Video (or only) and audio input names, in order. The audio list is empty on models without separate audio. |
| `output_names`, `audio_output_names` | Video (or only) and audio output names, in order. The audio list is empty on models without separate audio. |
| `video_routes`, `audio_routes` | For each output in order, the number of the input feeding it (0 means off). |
| `presets` | `slots` (how many), `filled` (the preset numbers in use) and `descriptions` (your HASS descriptions), `contents` (what each filled preset routes, per output, only while **Preset: read contents** is on) and `contents_read` (when that was last read). |
| `firmware` | Firmware version, where the unit reports it. |
| `last_error` | The latest error message and the time it happened. |
| `locked` | Whether the front panel is locked, where the model supports it. |
| `audio_levels` | `available` (the output levels the model allows, in dB) and `outputs` (each output's present level). |

These attributes are not stored in Home Assistant's history, so routing changes do not make the database grow. Only the sensor's state is recorded.

## Requirements

Home Assistant 2025.1 or later.

## Before you install

1. Connect your device either directly via ethernet or using an ethernet-to-serial bridge (if required).
2. If using a bridge, use matching serial settings, set it to raw TCP server mode and check whether a null-modem adaptor is required.
3. Check the DIP switches on your device to ensure they match the needed configuration. Depending on the model, these may be on the rear, underside or inside of the device. On the VS-162AV, for instance, a DIP switch on the rear defines whether a null-modem adaptor is required or a straight-through cable will work. On other models this cannot be defined and you must either use a null-modem cable or a null-modem adaptor with a straight-through cable.
4. Check and set the device's **machine number** using the DIP switch configuration set out in the manual. The factory default will be machine 1. Daisy-chained units each require a different machine number (see limitations, below).
5. Assign the device a unique, fixed IP address in the same range as your Home Assistant computer and note the TCP port it listens on.
6. If Home Assistant or a computer on your network cannot see your bridge or device, try keeping HASS/your computer and the bridge/device on a network path that does not block or isolate them from one another. This could be limited by a software configuration on your router or something else. During testing I found TP-Link routers blocked Brainboxes bridges and direct ethernet connections to Kramer devices. Using a physical network path that used unmanaged switches and avoided the routers resolved this.
7. This integration is designed to keep its connection with a connected device open at all times. If you need to change your connection settings you should first disable the integration entry in HASS.

## Installation (choose either the HACS or manual method, then proceed to the setup stage)

### HACS

1. Search for the integration in HACS and choose **Download**.
2. Restart Home Assistant.
3. Go to **Settings > Devices & services > Add integration**, search for and add Kramer.

### Manual

Copy the `custom_components/kramer` folder from this repository into the
`custom_components` folder of your Home Assistant configuration, then restart.

## Adding a device

1. Go to **Settings > Devices & services > Integrations > Kramer**
2. Click **Add device** at the top of the page.
3. Select from the list of existing device definitions or **Other**.
4. For matrix/switchers, if your model is not listed, choosing **Other** will enable you to define your device's configuration manually (Protocol 3000 matrices have their own **Other Protocol 3000 switcher** option), including model name, connections, AV breakout support and presets. You can set any size of switcher or matrix, up to 127x127 (the maximum supported by Protocol 2000). There is no "other" option for other device types. Although untested, pairing an unlisted model with one of the same type as a listed model, should still expose most features, so long as they use the same communication protocol.
5. Follow the setup wizard as required for your device type.
6. When you go to save your new device, Home Assistant will test the connection. If it fails, you will be told whether it couldn't connect or connected but got no answer from your device. You can then update the configuration and try again.

### Changing settings later

- **Reconfigure** (three-dot menu by your device in the integration): change available options relevant to your device, including name, address, port, machine number, model and number of supported presets. You cannot use reconfigure to switch between different device types (eg a Matrix switcher for a Presentation scaler) or those that use different protocols.
- To change the default 60 second refresh, switch on **Refresh: custom** under the device's **Configuration**, then set **Refresh: interval**. Shorter intervals mean more network traffic.
  
- **Configuration** (on the integration):

<img width="894" alt="kramer-vs162-configuration-main" src="https://github.com/user-attachments/assets/e2e414ac-66c9-42bf-b7a6-eea2ea7cb4b8" />

You can rename audio and video inputs and outputs, one name per line. Leave a line blank to keep the default. The names "Off" and "Mixed" are reserved and each name must be unique.

<img width="920" alt="kramer-vs162-configuration-input-output-renaming" src="https://github.com/user-attachments/assets/0a344d89-1f32-49e7-8192-646a084015c5" />

Set up, store and recall presets (for models that support this). You cannot delete presets but you can rename and overwrite them. The integration identifies and displays preset slots that are occupied or empty.

<img width="904" alt="kramer-vs162-configuration-presets1" src="https://github.com/user-attachments/assets/8cc6f3b9-ff7f-4997-9b9a-61c45f45de52" />

On Protocol 3000 devices, **EDID profiles** lets you save, load, back up, restore, delete, copy and reset EDIDs.

Every Configure screen has a tick-box to go back. Going back to the menu without saving keeps none of the changes made. Use Submit to save. The top menu has Finish.

## Actions (dependent on model)

Actions can be called from scripts, automations, dashboard buttons or in Tools → Actions. Each one targets a Kramer device (choose the switcher as the target).

Inputs and outputs can be given by number or by name (names are the ones you set under Configure → Input and output names, and are not case sensitive). An input can be given by its video or audio name. An output can be given by its video name, its audio name or its shared name (for example "Output 001", which covers "Output 001 Video" and "Output 001 Audio").

### `kramer.set_route`

Sends one input to one or more outputs.

| Field | Required | Meaning |
| --- | --- | --- |
| `input` | yes | Input number or name. `Off` (or `0`) disconnects the output, on models that can. |
| `outputs` | yes | One or more output numbers or names, or `all`. |
| `layer` | no | `both` (the default), `video` or `audio`. On models with separate audio, `video` or `audio` changes only that layer. Changing `audio` on its own needs the unit to be in Breakaway mode. |

```yaml
action: kramer.set_route
target:
  device_id: <your Kramer device>
data:
  input: "Input 003"
  outputs:
    - "Output 001"
    - "2"
```

All names and numbers are checked before anything is sent. If a command fails part-way, the error lists the outputs already switched.

### `kramer.set_routing_mode`

Sets the unit's routing mode, as the **Route: mode** select does.

| Field | Required | Meaning |
| --- | --- | --- |
| `mode` | yes | `afv` (audio follow video) or `breakaway` (audio and video routed separately). |

```yaml
action: kramer.set_routing_mode
target:
  device_id: <your Kramer device>
data:
  mode: breakaway
```

### `kramer.set_audio_level`

Sets the audio level of one or more outputs, on models that have an audio level setting. Only levels the model allows are accepted.

| Field | Required | Meaning |
| --- | --- | --- |
| `outputs` | yes | Output numbers or names, or `all`. |
| `level` | yes | The level in dB (for example 0, 2, 4 or 6, depending on the model). |

### `kramer.store_preset`

Stores the current setup (video routing, audio routing and mode) in a preset on the device (where available).

| Field | Required | Meaning |
| --- | --- | --- |
| `preset` | yes | Preset number, or its HASS description. |
| `audio_only` | no | `true` stores only the audio routes (models with separate audio). Default `false`. |
| `confirm_overwrite` | no | Must be `true` to overwrite a filled preset. Default `false`. |

A filled preset is refused unless `confirm_overwrite: true` is set. Presets on the device can be overwritten but cannot be deleted.

### `kramer.recall_preset`

Recalls a stored setup. A full recall also sets the mode that was stored with it. An empty preset is refused.

| Field | Required | Meaning |
| --- | --- | --- |
| `preset` | yes | Preset number, or its HASS description. |
| `audio_only` | no | `true` recalls only the audio routes (models with separate audio). Default `false`. |

### `kramer.store_sp11d_preset`

Stores the SP-11D's current settings in a preset.

| Field | Required | Meaning |
| --- | --- | --- |
| `preset` | yes | Preset number, 1 to 16. |
| `confirm_overwrite` | no | Must be `true` to go ahead, because this always overwrites the preset. Default `false`. |

### `kramer.save_vp729_profile`

Stores the VP-729's current settings in a profile.

| Field | Required | Meaning |
| --- | --- | --- |
| `profile` | yes | Profile number, 1 to 8. |
| `confirm_overwrite` | no | Must be `true` to go ahead, because this always overwrites the profile. Default `false`. |

### `kramer.restart_device`

Restarts a Protocol 3000 device. Routes, presets, the front panel lock and EDIDs are kept. The connection drops for a few seconds.

| Field | Required | Meaning |
| --- | --- | --- |
| `confirm` | no | Must be `true` to go ahead. Default `false`. |

Without its confirm option, each of these three actions changes nothing.

### EDID actions

EDID actions are available on Protocol 3000 devices.

#### `kramer.save_edid_profile`

Saves an EDID under a name. Give exactly one of `input`, `output`, `text` or `file`.

| Field | Required | Meaning |
| --- | --- | --- |
| `name` | yes | A new name of up to 40 characters. |
| `input` | one of | Saves the EDID this input holds now. Target the device too. |
| `output` | one of | Saves the EDID of the display on this output. Target the device too. |
| `text` | one of | A 256-byte EDID as hex text. |
| `file` | one of | Path of a file of 256 raw bytes or hex text, in a folder Home Assistant may read. |

#### `kramer.load_edid_profile`

Loads a saved EDID profile onto an input.

| Field | Required | Meaning |
| --- | --- | --- |
| `name` | yes | The saved profile. |
| `input` | yes | Input number. |

#### `kramer.delete_edid_profile`

Removes a saved profile from Home Assistant. The device is not changed.

| Field | Required | Meaning |
| --- | --- | --- |
| `name` | yes | The saved profile. |

#### `kramer.backup_edid_inputs`

Saves the EDIDs currently on all inputs under a name.

| Field | Required | Meaning |
| --- | --- | --- |
| `name` | yes | A new name of up to 40 characters. |

#### `kramer.restore_edid_backup`

Puts a saved set of input EDIDs back on the device.

| Field | Required | Meaning |
| --- | --- | --- |
| `name` | yes | The saved backup. |

#### `kramer.copy_display_edid`

Copies the EDID of the display on an output to an input.

| Field | Required | Meaning |
| --- | --- | --- |
| `output` | yes | Output number. |
| `input` | yes | Input number. |

#### `kramer.reset_input_edid`

Puts the device's default EDID on an input. Needs an output with no display connected.

| Field | Required | Meaning |
| --- | --- | --- |
| `input` | yes | Input number. |

### Notes

- Names and descriptions set under Configure → Presets are held in Home Assistant. They are not stored on the device.
- Preset numbers match those called via the device's front panel.

## Guarded buttons

Some buttons do something that cannot easily be undone, such as restarting or resetting the device or overwriting stored settings. These are **guarded**, and their names start with **Guarded:**. They are unavailable until you switch on **Guarded: 0. Unguard for 10 seconds?** The switch turns itself off after 10 seconds, or as soon as one guarded button has been used, so a stray press does nothing. Devices with no guarded buttons have no "Guarded" switch.

In a script or automation, turn the guard switch on, then press the button. Some guarded functions also have an action (see [Actions](#actions-dependent-on-model)). Actions skip the guard, so their confirm option must be set to go ahead. Resetting the whole device and factory resets have no action and can only be done with the guarded button.

## Tested models

Each of these has been physically tested and is defined within the integration to expose the most features, to the greatest possible extent:

| Model | Notes |
| -- | -- |
| SG-6005 | Signal generator |
| SIS-4x4 | Matrix switcher |
| SP-11D | Digital Video Processor |
| VP-436 | Presentation scaler |
| VP-729 | multi-format input switching, scaling, format conversion, aspect ratio control, image correction, Picture-In-Picture, panel lock |
| VS-1202YC | 12 x 2 S-video matrix |
| VS-162AV / VS-162AVRCA | 16 x 16 matrix switching, audio-follow-video and breakaway, presets, panel lock (see limitations) (RCA variant tested) |
| VS-44HN | 4 x 4 HDMI matrix |
| VS-5x4 | Protocol 2000 and 2-byte protocol |
| VS-808XL | Matrix switcher |
| VS-808YC | 8 x 8 matrix switching, AFV, breakaway, 16 presets, panel lock |
| VS-812 | 8 x 1 input switching. |
 
## Limitations

- The integration adds no features or functions that aren't already on the device. It follows a connected device's own limitations, as well as its own.
- **One unit per entry.** Add the integration once per device. Daisy-chained units on one serial connection are not tested and so are not explicitly supported by this integration. It might work and the required "machine number" to enable this is available in the configuration, if you want to try.
- **Presets.** It is not possible to blank a preset, once added. This appears to be a limit in the design of all the firmwares I've tested. You *can* overwrite them.
- **Unannounced configuration changes.** Some settings changed through a unit's on-screen menu - rather than via a dedicated panel button - are not announced. This appears to vary from model to model. Eg changing the front panel lock on the VS-162AV/RCA via its menu driven control is not announced, but changing the front panel lock on the VS-808YC - via its dedicated "panel lock" button - *is* announced. This integration refreshes all units' states every 60 seconds, regardless, so an unannounced change will still appear in Home Assistant. (Changes made via the integration in Home Assistant are not affected by this limitation and the unit responds to such changes immediately).

## Possible features for the future

- Supporting multiple daisy-chained units on a single connection.
- More flexible ways to configure unknown models for use in the integration.
- A model-definition wizard so users can contribute model profiles to the project through GitHub.
- More models predefined - I need physical access to a device to do this, so nothing is guaranteed.

## Troubleshooting

**Only one application should be connected to a bridge or device's TCP port at a time.**
Some set-ups will pass serial data to every connected client. Connecting another application to a device at the same time as this integration is enabled for it, may lead to dropped connections, the integration losing sync and other errors.

**Kramer units normally use 9600 baud, 8 data bits, no parity, 1 stop bit.**
If these settings don't work, check the manual for your device to see if it is different.

| Symptom | Likely cause |
| -- | -- |
| "Could not connect" during setup | Wrong IP or port, route between your Home Assistant hardware and the device is blocked or the bridge (if used) is not in raw TCP server mode. |
| "Connected, but the switcher did not answer" when using a bridge | Check serial settings, cable or null-modem setting or adaptor, or wrong machine number. Check configuration options in the product manual and that dip switches on the unit match your required configuration. On some models the up/down and switch numbers aren't clear. eg VS-812 has switches on the underside with 1 to 4 running from right to left of the unit, as viewed from the front and with "on" being towards the back panel.<img width="1200" alt="Kramer vs-812 underside" src="https://github.com/user-attachments/assets/1a19251d-acca-45bc-bcf6-f86c340d9d69" />Image shows underside of Kramer VS-812 with switch 1 in the "on" position. |
| Entities unavailable | After adding a device, if a bridge or switcher is powered off, or the network is down or disconnected, this is the default status. The integration is built to recover by itself after the connection or power is restored. |
| Connection resets when two or more applications are communicating with the bridge | In testing with a Brainboxes ES-246, reliable operation was confirmed with one application (eg this integration) using the bridge's port - and became unreliable with two (eg this integration and ssh). |
| Serial link not working | It's worth testing the link between your HASS host and the unit, bypassing the integration, to narrow down the cause. If enabled, first disable the Kramer entry for that unit, then run the command: `(printf '\x05\x80\x81\x81'; sleep 3) \| nc -w 5 IPADDRESS PORT \| od -An -tx1` from a terminal application in Home Assistant, replacing IPADDRESS and PORT as applicable. A working link prints one line of four numbers starting 45. No output means the bridge is reachable but the unit isn't answering: check the serial cable (a null-modem adapter is needed on most models), the bridge's serial settings match the device's requirements (9600, 8 data bits, no parity, 1 stop bit, no flow control applies to most) and the machine number dip switches on the unit. If it outputs an error such as "Connection refused" or "Timed out", instead of numbers, Home Assistant can't reach the bridge at all. In which case, check the bridge is powered and on the network, its IP address and port are correctly configured, that it is set to Raw TCP, and that nothing else is connected to it. Also try removing any routers in the physical route between your Home Assistant computer and the device (unmanaged network switches are fine). |

To see everything the integration sends and receives, run this in **Tools (previously Developer tools) > Actions** (YAML mode):

```yaml
action: logger.set_level
data:
  custom_components.kramer: debug
```

Use `warning` in place of `debug` to turn it off. The setting lasts until Home
Assistant restarts. The log shows each connected unit's four-byte messages in hex.

## Credits

This project is a fork of **[kramer-homeassistant][original] by Kevin Rohrbaugh ([@krohrbaugh][author])**, released under the MIT licence. Kevin wrote the
original integration, including the Home Assistant setup, the release and checking workflows and the HACS packaging that this fork still uses. He kindly agreed to this fork being developed.

Compared to the original, this fork replaces the way the integration talks to the switcher with new connection layers and adds more communication protocols, an extensive selection of entities and device testing and the advanced setup and reconfiguration options described above. The original relied on the `kessler-av` library; this version does not.

All this fork's code was written with Claude and tested extensively against physical units.

This integration was not written by, or with the endorsement or support of, Kramer AV. It exists to extend the life of devices that are no longer supported by the manufacturer and might otherwise go to landfill.

## Licence

MIT, as the original. The original copyright notice is kept in [LICENSE](LICENSE).

[original]: https://github.com/krohrbaugh/kramer-homeassistant
[p2000]: https://kramerav.com/downloads/protocols/protocol_2000_rev0_51.pdf
[p3000]: https://k.kramerav.com/downloads/protocols/protocol_3000_3.0_master_user.pdf

# KramerAV Matrix Panel Card

<img width="1800" alt="The card displaying a Kramer VS-812 8 way switcher" src="https://github.com/user-attachments/assets/2898fd2f-47b4-4507-918a-464c645ef93d" />

Included with this integration is a Home Assistant dashboard card that shows a Kramer switcher as a customisable, virtual front panel, with numerous customisations and enhancements.

The card reads the integration's **Status** sensor and calls the integration's actions.

<img width="1818" alt="The card displaying a Kramer VS-162AV matrix switcher" src="https://github.com/user-attachments/assets/985882ba-6103-433d-b8a5-7d986eb5d41e" />

## What it does (subject to device support).

- Routing: works for input>output/s or output>input.
- **OFF** disconnects a chosen output. A disconnected output shows `--`.
- **VIDEO**, **AUDIO** and **AFV** show and enable independent control of audio and video layers.
- **STO** and **RCL** store and recall presets. On a unit with more presets than input buttons (for example 60 presets and 16 input buttons), the input buttons act as digits, with button "10" as "0". Press two digits for a two-digit preset (**10** then **3** gives preset 3 straight away). If you press a single digit and stop, it is used as it stands after four seconds. A store needs **TAKE** and a filled preset needs **TAKE** to overwrite it. A recall needs no **TAKE**. Where every preset has its own input button, one press chooses it.
- A three-line virtual LCD status window shows what is happening and shows prompts that guide you in use.
- Seven segment displays show which input feeds each output.
- A straight (single-output) switch gets a simpler panel automatically: there is no OUTPUT section, no ALL button and no INPUT heading, and pressing an input routes it at once (`INPUT 05 > OUTPUT`). The lit input button shows the current route.
- **Six optional custom buttons** run any Home Assistant action (a script, a scene or any action call). Each can be set to need **TAKE** first, if wanted. To switch a device, choose **Perform action** and pick the action (for example `light.toggle`) and its target. **Toggle** and **More info** act on an optional **Entity** set for that button.
- **LOCK** locks the virtual panel of the specific display on which it is pressed. This status is held in that browser and survives a reload. This means that a wall panel can be protected from accidental button presses. It does not alter the unit's own front panel lock or other instances of the dashboard card. Hold the button for three seconds to lock or unlock. A normal tap only shows `HOLD FOR 3 SECONDS TO LOCK`, so an accidental touch cannot un/lock the panel. The window then shows `PANEL LOCKED` or `PANEL UNLOCKED`.
- Press and hold any button on a touch screen to see its long name in the status window.
- **Powered off.** When the device is powered off or not reachable by the integration, the card's lights and seven segment displays go dark and the window shows `OFFLINE`. The panel will light back up and show the latest routing once power and/or the connection is restored.

<img width="407" alt="Mini Card" src="https://github.com/user-attachments/assets/b64f0e39-3c1d-4285-95da-1b2dff19340f" />

- **Mini card.** Choose **Mini** under **Card type** for a card with a single drop-down that switches every output to the chosen input. It has a type-to-filter entry box and optional LCD and name rows.
<img width="1010" alt="Define up to six of your own custom buttons" src="https://github.com/user-attachments/assets/d875dd4d-0fab-478b-b283-6bfb9c39120f" />

## Setting it up

In the card editor, choose the unit's **Status** sensor (for example `sensor.dining_room_status`). Only the Status sensors of your Kramer switchers are listed. Everything else is optional. The editor remembers the layout your browser last saw, so it still shows the right options when the device is off. With the **Full** card the editor has four tabs:

| Tab | What it does |
| --- | --- |
| Configuration | The unit; buttons per row (2, 4, 8, 16 or 32); display/hide: rack-mount ears, the status window, the seven segment displays (and their colour), the function buttons panel (STO, RCL, LOCK, ALL, OFF and TAKE), the LOCK button (and its hold time), the custom buttons panel, the volume buttons (VOL -, VOL +, which step the chosen output, or every output after ALL, through the levels the model allows), the mode control, the model number row and an option to show the input row above the output row. You can invert the Input and Output rows and change the colour of the virtual panel; adjust the hold time before a button's long name is shown. For a unit with a single output the seven segment options are not shown. |
| Button styles | Customisable button colours for video, audio and audio follows video statuses, with colour-blind-safe defaults and a "Return to default" button. |
| Custom buttons | Customisable panel heading, then six expandable rows. Each button has a label (up to four characters), a long name, an action, an optional entity (for Toggle and More info), and "Enforce PRESS "TAKE" before running". Every button's row has a "Show" switch (a hidden button is greyed out in the editor and the remaining buttons close up on the card to fill the gap it leaves), handles to change button order and a delete option. |
| Button names | Short (four-character) and long names for video and audio inputs and outputs (the output lists are hidden for a single-output unit). Short labels can be blank. Each list has a paste box (one name per line) and the option to "Use the integration's names". |

<img width="2054" alt="Kramer matrix card editor view" src="https://github.com/user-attachments/assets/fb86f771-866f-45b7-b167-f05381fa8f0c" />

<img width="2050" alt="Define the card's button colours" src="https://github.com/user-attachments/assets/85948c74-4f2a-4579-ae49-1fc09ad2fc90" />

Names default to those defined in the integration but can be renamed in each card. A short label for a button whose integration name is still at default (eg "Input 001 Video") is left blank and the button shows only its panel number.

<img width="676" alt="kramer-matrix-card-custom-buttons" src="https://github.com/user-attachments/assets/7c71917e-d4c6-4337-98fb-43301f162aeb" />

### YAML

```yaml
type: custom:kramerav-matrix-panel-card
entity: sensor.dining_room_status
card_type: full             # full or mini
buttons_per_row: 8          # 2, 4, 8, 16 or 32 (automatic if left out)
rack_ears: true
lock_button: true
show_function: true         # false hides STO, RCL, LOCK, ALL, OFF and TAKE
show_custom_buttons: true   # false hides the custom buttons (their settings are kept)
show_window: true
show_segments: true
segment_color: "#ff2a24"
hold_time: 0.8              # press-and-hold for long names, seconds, 0.3 to 3
lock_hold_time: 3           # hold time for LOCK only, seconds, 1 to 10
cancel_after: 10            # seconds (3 to 60) before an unfinished STO, RCL or TAKE cancels
show_volume: true           # VOL - and VOL + buttons
show_mode: true             # the mode control
inputs_first: false         # true puts the input row above the output row
unit_color: "#343a44"       # colour of the device's body
model_text: ""              # blank shows the model name
show_model_text: true       # false hides the model text and the line above it
mini_show_lcd: true         # Mini card: show the LCD row
mini_show_name: true        # Mini card: show the name row
mini_name: ""               # Mini card: blank shows the device's name
colors:
  video: "#56b4e9"
  audio: "#e69f00"
  together: "#009e73"
user_heading: USER
user_buttons:
  - label: FILM
    name: Film mode
    hidden: false             # true hides this button on the card
    enforce_take: true
    entity: light.hall        # optional: for Toggle and More info
    action:
      action: perform-action
      perform_action: script.film_mode
names:
  video_inputs:
    - short: PC
      long: Office PC
  video_outputs:
    - short: LNGE
      long: Lounge
```

## Messages when the sensor cannot be used

| Message | What it means |
| --- | --- |
| Selected sensor is incorrect. A Kramer Status sensor must be selected. | The sensor is missing, is not a Kramer Status sensor, or has never reported a layout. |

## Limits

- The offline panel needs integration 0.14.3 or later. With an older integration a powered-off unit shows the first message above.
- The card supports single and matrix switchers but not other device types supported by the integration.
- One unit per card - several daisy-chained units are not supported on a single card.
- The card does not show the unit's own front panel lock state, it shows a specific dashboard panel's lock state.
- For custom buttons that call an action (`perform-action`), the card reports success or failure. Other action types (navigate, URL, more info, toggle) are handed to Home Assistant, which does not report back, so they always show as done.

## Accessibility

- Every button can be reached with Tab and pressed with Enter or Space, and the focused button has a clear outline. To lock or unlock from the keyboard, hold Enter or Space on LOCK for the lock hold time.
- Each button announces its long name and state, for example "Output 3, Kitchen, selected". The status window is announced when its message changes.
- Nothing depends on colour alone, and all colours can be changed.
- With reduced motion requested, flashing becomes a steady light and scrolling stops. Nothing flashes more than three times a second.

## Possible future enhancements

- Expand card compatibility to include layouts for presentation scalers, digital video processors and signal generators.

## Licences

The card is released under the MIT licence (see `LICENSE`). The embedded fonts (Orbitron, Share Tech Mono and Barlow Semi Condensed) are under the SIL Open Font Licence 1.1 (see `FONT-LICENCES.md`).

This dashboard card was not written by, or with the endorsement or support of, Kramer AV. It exists to extend the life of devices that are no longer supported by the manufacturer and might otherwise go to landfill.
