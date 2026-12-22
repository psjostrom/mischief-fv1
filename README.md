# Mischief

41 glitch and modulation patches for the Spin FV-1, and a one-page flasher that puts them on the chip from a Mac. They are made for the [PedalPCB Arachnid v2](https://www.pedalpcb.com/product/arachnid/).

**[Listen to every patch in your browser](https://psjostrom.github.io/mischief-fv1/)** · [Download the banks](https://github.com/psjostrom/mischief-fv1/releases/latest) · [Flash them](#flashing)

[![A patch card in the catalogue, with a Play button and four knobs to turn](docs/img/catalogue.png)](https://psjostrom.github.io/mischief-fv1/)

## Why

The FV-1 is a chip for reverb, delay and modulation that sits in many guitar pedals. The usual way to put your own patches on it is a Windows program that builds them, another program that flashes them, and manual steps in between. You hear a patch for the first time when the chip is back in the pedal.

Here you listen first. The site runs each patch in your browser, on a guitar clip or your own recording, and you turn the knobs while it plays. Then you drag eight patches into the slots and press Flash chip. The flasher builds the image, writes the chip and verifies it.

![The flasher, with the Glitch bank in the Mode slots](docs/img/flasher.png)

## The patches

The Arachnid's EEPROM holds eight programs, and its Mode switch picks one. Mischief has 41, in six groups:

- **Glitch and cut-up**: random catches, loops that mutate, out-of-order fragments, stutters on your beat.
- **Grain clouds**: your playing scattered into grains, forwards, backwards or an octave away, or as an arpeggio.
- **Freezes and drones**: your last note frozen into fragments or held as a pad, a looping drone, a cloud of short echoes.
- **Chorus and vibrato**: chorus and vibrato with three wave shapes, a three-voice ensemble, random drift, wow and flutter, detune.
- **Phasers and filters**: four-stage phaser, Uni-Vibe throb, slow flanger, swept resonant filter.
- **Tremolo**: tremolo and harmonic tremolo with a wave knob, and two rhythmic tremolos.

Two banks of eight are ready to flash. **Glitch** cuts up, scatters and freezes what you play. **Modulation** has chorus, phaser, vibe, tremolo and harmonic tremolo. The lists are in [`banks/`](banks). Two patches click on the pedal, and their cards say how under Known issue.

## Controls

On every patch, Control 1 is Rate, Control 2 is X and Control 3 is Amount. Rate and Amount are the two knobs a two-knob version of the patch would have. Rate is how fast: an LFO's speed, or how fast echoes, grains, slices or steps come, so shorter echoes and grains are clockwise. Amount is how much: depth, repeats, or how dense a cloud is. X is the patch's own control, such as the wave of a tremolo, the lag of a chorus or the odds of an octave grain. With X at zero the patch sounds closest to an ordinary pedal of its kind. Clockwise always means more. Mix is the Arachnid's analog dry/wet knob. Most patches output only their effect, so Mix at noon is a blend and fully wet is the effect alone. Each patch's Mix line in the catalogue says what its ends do.

## What you need

- A PedalPCB Arachnid v2. Any FV-1 pedal that loads its programs from a 24LC32A EEPROM can run the image, but the knob layout follows the Arachnid.
- A CH341A USB programmer, the common black board with a ZIF socket. The 24LC32A runs on 2.5 V to 5.5 V, so the board's 5 V logic is safe for it.
- A Mac with Apple's command line tools (`xcode-select --install`). The setup below is for macOS.

On Windows or Linux, download a bank from the [latest release](https://github.com/psjostrom/mischief-fv1/releases/latest). Each `.bin` file is a complete 4 KB image, so any program that writes a 24C32 EEPROM can flash it.

## Setup

```sh
brew install libusb pipx
pipx install asfv1

git clone https://github.com/psjostrom/mischief-fv1.git
cd mischief-fv1

mkdir -p ~/.local/bin
git clone https://github.com/command-tab/ch341eeprom.git ~/.local/src/ch341eeprom
git -C ~/.local/src/ch341eeprom apply "$PWD/tools/ch341eeprom-macos.patch"
make -C ~/.local/src/ch341eeprom CFLAGS="-Wall -O2 -I$(brew --prefix)/include -L$(brew --prefix)/lib"
ln -sf ~/.local/src/ch341eeprom/ch341eeprom ~/.local/bin/ch341eeprom
```

`~/.local/bin` must be on `PATH`. Run `pipx ensurepath` if it is not. The `CFLAGS` are needed because clang does not search the Homebrew prefix on Apple Silicon.

`tools/ch341eeprom-macos.patch` fixes three bugs in `ch341eeprom` on macOS:

- macOS leaves the CH341A unconfigured. libusb then returns an error code when asked whether a kernel driver is attached. The tool took that error code as a yes, and it failed with `Couldnt configure USB device`.
- The tool set the USB configuration to the current one, which is none, instead of the default one.
- The CH341A ignored the tool's 10 ms wait between page writes. The EEPROM was then still busy and dropped every other 32-byte page. The tool now waits 15 ms on the Mac after each page.

## Flashing

1. Unplug the pedal's power. Pull the EEPROM out of its socket, and note which way the notch faces.
2. Put the chip in the CH341A's ZIF socket at the position the board marks for 24xx chips. Pin 1, at the notch, goes where the silkscreen puts pin 1.
3. Plug the CH341A into the Mac. Check that it shows up in programmer mode with product ID `0x5512`:

   ```sh
   system_profiler SPUSBDataType | grep -B3 -A3 5512
   ```

   Product ID `0x5523` means the board is in serial mode, and its jumper is in the wrong position.
4. The first time, save what is on the chip, so you can put it back later. git ignores `original.bin`.

   ```sh
   ch341eeprom -s 24c32 -r original.bin
   ```

5. Flash eight patches with [the flasher](#the-flasher), or flash a bank from the terminal:

   ```sh
   make flash                    # the Glitch bank
   make flash BANK=modulation
   make flash PATCHES="parting shards cloud tide tempofreeze julia phaser tremolo"
   ```

   `make flash` runs every simulator check first, which takes many minutes, then writes the chip and verifies it. The flasher skips the checks and takes seconds.
6. Put the chip back in the pedal with the notch facing the same way as before.

To put the original programs back, run `ch341eeprom -s 24c32 -w original.bin`.

## The flasher

```sh
make gui
```

This opens the flasher at http://localhost:8737. Load a bank or drag patches into the eight Mode slots, and press Flash chip. The flasher builds the image, writes the chip, verifies it, and reads it back. It refuses a chip that reads as one repeated byte, because that is a missing chip or a blank one. On the chip shows what you last flashed. Stop the flasher with Ctrl-C.

Every patch card in the flasher has a 1 to 5 star rating and a notes box. They are saved to `notes.json`, which git ignores. The patch list shows the patches to rate, your picks of 3 stars or more, or all of them. A rating remembers the code it rated, so when a patch's code changes, the flasher marks the rating as changed and lists the patch to rate again. To keep your notes somewhere else, move the file and link it back. The flasher writes through the link:

```sh
mv notes.json ~/backup/mischief-notes.json
ln -s ~/backup/mischief-notes.json notes.json
```

### Listening before you flash

Each card in the flasher can play a clip through the patch in the simulator, at a preset or at knob settings you choose. Two clips are built in: a Karplus-Strong guitar phrase and a saw-synth pad. Put your own clips, such as a DI guitar recording, in `samples/`, which git ignores. Any format `afconvert` reads works, and the first 10 s play. Every clip is scaled to peak at -15 dBFS, the level a guitar through a pedalboard reaches the FV-1 at. The simulator renders about one second of audio per second.

The site plays the patches live. It runs the same machine code in `docs/fv1.js`, a JavaScript version of `tools/fv1sim.py`. `tools/check_web.py` checks that the two give the same samples, and it needs Node.

From a terminal, `python3 tools/listen.py parting guitar 0.5 0.6 0.5 1` writes `build/listen.wav`. The knobs are Rate, X, Amount and Mix, from 0 to 1.

## Writing a patch

1. Write `patches/name.asm`. Its header comment states the idea, lists the controls with their ranges, and explains the code. Each range is an `equ` at the top of the file. Set the wet level so that switching Mix between fully dry and fully wet, with Amount at zero, keeps the same loudness. Julia Sine is the reference, and other patches' `WET_GAIN` comments compare with it. Do not judge a level at Mix noon, where wet and dry cancel at some frequencies.
2. Add an entry to `patches()` in `tools/guide.py` with its group, knob rows and three presets, and add its key to `ORDER`. The catalogue and the flasher read that entry, and compute every knob value from the patch's `equ` constants. When the patch misbehaves on the pedal, give it an `issue` that says how, and the card shows it under Known issue.
3. Add a check to `CHECKS` in `tools/fv1sim.py`, and run it with `python3 tools/fv1sim.py name`. `fv1sim.py` runs the assembled machine code with the FV-1's fixed-point rules, because a wrong sign or scale is otherwise only audible after a chip swap.
4. Run `make check` for every patch, and `make docs` to rebuild the catalogue in `docs/`. When you change what an instruction does in `tools/fv1sim.py`, change `docs/fv1.js` too and run `python3 tools/check_web.py`.

A patch that passes the simulator can still fail on the chip. `AGENTS.md` names a pattern that did.

## License

Mischief is free software under the [GNU General Public License v3.0](LICENSE). Some patches are modelled on commercial pedals, and their cards name the pedal. The code is written from manuals and measurements, which the catalogue lists under Sources. Mischief is not affiliated with Spin Semiconductor, PedalPCB or the makers of those pedals.
