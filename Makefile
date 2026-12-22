# The Arachnid reads eight programs from one 4 KB EEPROM, so a flash writes
# every slot. Mode position N runs the Nth patch in PATCHES. PATCHES comes
# from the bank file banks/$(BANK).txt, or set it yourself:
#
#   make flash BANK=modulation
#   make flash PATCHES="parting shards cloud tide tempofreeze julia phaser tremolo"

BANK = glitch
PATCHES = $(shell grep -v '^\#' banks/$(BANK).txt)
IMAGE = build/bank.bin

$(IMAGE): banks/$(BANK).txt $(PATCHES:%=patches/%.asm)
	@test $(words $(PATCHES)) -eq 8 || { echo "PATCHES must name 8 patches, not $(words $(PATCHES))"; exit 1; }
	mkdir -p build
	head -c 4096 /dev/zero > $@
	slot=0; for p in $(PATCHES); do asfv1 -q -b -p $$slot patches/$$p.asm $@ || exit 1; slot=$$((slot + 1)); done

check:
	python3 tools/fv1sim.py

# The cards name their clips by a hash of the patch, so render the clips too.
docs:
	python3 tools/clips.py
	python3 tools/guide.py

gui:
	python3 tools/flasher.py

flash: check $(IMAGE)
	ch341eeprom -s 24c32 -w $(IMAGE)
	ch341eeprom -s 24c32 -V $(IMAGE)

# The image depends on BANK and PATCHES, which make cannot see change, so it is
# always rebuilt.
.PHONY: check docs flash gui $(IMAGE)
