# Audio and voice

<!-- unchecked -->
```yaml
audio:                        # base or scenario
  music: brand/bed.ogg        # any file ffmpeg reads
  music_volume: 0.25          # 0-1 (default 0.25)
  music_fade: 1.5s            # in at the start, out at the end (default 1s)
  music_loop: true            # repeat to the video length (default true)
  duck: 0.35                  # music level while a voice plays, 0-1; 1 = no ducking
  voice_volume: 1.0           # 0-2 (default 1)
  voice: captions             # default for scenes and cards: captions | false
  tts: piper:en_US-amy-medium # or espeak-ng:en-us, or an argv list (below)
intro: { card: "Taskboard", voice: vo/intro.wav }
scenes:
  overview:
    voice: vo/overview.wav    # this scene's voiceover file
  add_task:
    voice: captions           # speak this scene's captions with `tts`
  board:
    voice: false              # silent even if audio.voice says captions
```

One music track runs under the whole video, cards included, from 0 (looped to
the length if `music_loop`), fading in and out over `music_fade` and ducked by
`duck` (with short ramps) while any voice plays. Mono music and voice files are
upmixed to stereo at -3 dB, so a mono file is 3 dB quieter than the same level
in a stereo file. Music and voice files are read by ffmpeg, so a playlist file (HLS, concat) could fetch
URLs: use plain audio files to stay offline. A scenario cannot switch off music a base file set: `null`
does not override it, so set `music_volume: 0` instead. With any audio the mp4
has AAC 160 kb/s and the webm Opus; without audio the mp4 has no audio track.

A scene or card `voice:` is a file (must exist at load), `captions` or `false`;
`audio.voice` is the default for those that set none. A file starts just after
the scene's fade-in. `captions` speaks each caption of the scene from the later
of its start and the end of the fade-in, using `audio.tts` (see below). A card
has no captions, so `voice: captions` written on a card is an error
(`audio.voice: captions` just leaves cards silent). A file literally named
`captions` is written `./captions`.

A voice is never cut off and never overlaps the next caption. Where it would, the
picture freezes at the latest calm frame (no glide in progress, no ripple, no
fade or camera move) at or before the point it must wait for, and the cursor,
ring and captions freeze with it. Cards and stills just hold longer (at least
fade, voice, 0.3 s and fade). When a scene's freezes add up to more than 1 s the
build warns and names the fix:

```
scene 'add_task', step 3: voice overruns by 2.4 s (frozen picture); add 'hold: 2.4s' to step 3 for a live picture (needs a re-record)
```

The `hold:` makes the browser wait during recording, so the picture stays alive
while the voice plays, at the price of a re-record.

## Text to speech

annai runs nothing unless you configure `audio.tts`, and it ships no engine.
`tts` is a preset or an argv list. A preset names an engine and a voice:

<!-- unchecked -->
```yaml
audio:
  voice: captions
  tts: piper:en_US-amy-medium        # a piper voice, found by name (below)
  # tts: piper:en_US-arctic-medium@slt   # one speaker of a multi-speaker voice
  # tts: hub:glados-english-us-high-quality   # a community voice from piperhub.org
  # tts: piper:voices/amy.onnx       # or a .onnx path, relative to this file
  # tts: espeak-ng:en-us             # an espeak-ng voice (espeak-ng alone: its default)
```

`piper:<voice>` runs `piper --model <voice>.onnx --output_file <wav>` with the
text on stdin; `espeak-ng:<voice>` runs `espeak-ng -v <voice> -w <wav> --stdin`.
Any other string is a load error. When captions are spoken (`voice: captions`
in `audio` or on a scene), the scenario load checks that the engine is on PATH
and finds a piper voice by name: the first `<voice>.onnx` with its
`<voice>.onnx.json` beside it, searching each directory recursively, in this order:

1. each directory in `ANNAI_VOICES` (separated by `:`, `;` on Windows);
2. `$XDG_DATA_HOME/piper-voices` (default `~/.local/share/piper-voices`);
3. `/usr/local/share/piper-voices`;
4. `/usr/share/piper-voices`, where the AUR packages (`paru -S piper-voices-en-us`
   and the like) install them, nested as `en/en_US/<voice>/<quality>/`; they
   work as is.

A voice that is not installed is downloaded the first time a build needs it
(below). `annai voices` shows which engines are installed, every piper voice it
finds (name, language, quality, speaker count, size and directory, by search
directory), the PiperHub voices with their licences, where downloads go, and
espeak-ng's voices when espeak-ng is installed. `annai voices NAME` (`NAME`,
`piper:NAME` or `hub:SLUG`) shows one installed voice: its path, language,
quality, size, licence for a hub voice, and its speakers as `id name` (the
first 50, with the total).

```sh
uv tool install piper-tts                 # the engine
annai voices --get en_US-amy-medium       # a voice, from Hugging Face
annai voices                              # what annai can find
```

`annai voices --get NAME [NAME...]` downloads piper voices (the `.onnx` and
`.onnx.json`) from the official `rhasspy/piper-voices` repository on Hugging
Face into the first search directory: `ANNAI_VOICES`' first entry if set, else
`~/.local/share/piper-voices`. It reads the repository's `voices.json`, follows
redirects only to https, checks each file's length and md5 and moves it into
place only once complete; voices already
there are skipped, and a misspelt name lists close matches. `NAME` may also be
`piper:NAME` or `hub:SLUG` (below); an `@speaker` is ignored.

**Downloads on first use.** When a build speaks captions with a `piper:` or
`hub:` voice that is not installed, `annai build` downloads it at load, the same
way, into the same directory, printing one line per file with its progress.
`annai status` and `annai record` never download: status prints
`missing voice piper:NAME (downloads on build)` above the scenes (which show
`rebuild` until the build has spoken them). A download that fails (unknown
voice, no network, bad checksum) stops the build with exit 1 and says why. Network access
is download-on-demand only: `annai voices --get`, and a build whose voice is
missing. Set `ANNAI_OFFLINE=1` to turn it off: a missing voice is then a load
error that lists the directories searched and says
`run: annai voices --get NAME`, and `--get` refuses.

**PiperHub voices: `hub:<slug>`.** [PiperHub](https://piperhub.org) indexes
several hundred community piper voices (characters, other languages). The slug
is the last part of a voice's page URL, `https://piperhub.org/model/<slug>/`:
lowercase letters, digits and hyphens. annai reads PiperHub's own catalog,
`models.json` in its GitHub repository `fox3000foxy/piper-bank` (no HTML is
scraped), cached as `<voices dir>/hub/models.json` for a day. The files come
from the voice's Hugging Face repository only (https, huggingface.co). Every
download, catalog included, follows redirects only to https on Hugging Face
(`huggingface.co`, `hf.co` and their subdomains, where its CDN lives) or
`raw.githubusercontent.com`. PiperHub publishes no checksums, so annai asks
Hugging Face for each file's checksum first (the sha256 of a large file, the
git sha1 of a small one, and its size) and checks the download against it,
never reading past that size; a file with no checksum or no size is refused,
and so is a voice PiperHub flags unusable. If PiperHub cannot be reached, an
older cached catalog is used, with a note. A hub voice is stored as
`<voices dir>/hub/<slug>.onnx` and `<slug>.onnx.json` (whatever the source
file was called), plus `<slug>.source.json` recording the page, the file URLs,
their sha256s, the licence and the date; `hub:<slug>` is looked up only in the
`hub/` folder of each search directory, and `piper:<name>` never looks there.

Each hub voice keeps its own licence. `--get` and the first-use download print
it, and warn (without failing) when PiperHub lists none or it is
non-commercial (`NC`) or limited to research or personal use: check it before you publish a video made with that
voice. Text that comes from a catalog or a voice file is shown with control
characters removed.

**Speakers: `@<speaker>`.** A multi-speaker voice takes a speaker after `@`:
`piper:en_US-arctic-medium@slt` or `hub:<slug>@3`. A name is looked up in the
voice's `speaker_id_map` (a name wins over a number that looks the same); a
number is a speaker id below its `num_speakers`. annai passes it to piper as
`--speaker <id>`; without `@`, a multi-speaker voice speaks as speaker 0. An
unknown name or an id out of range is a load error listing the voice's
speakers (up to 20, with the total). `annai voices NAME` lists them. The
speaker is part of the preset string, so changing it means `rebuild`, never
re-record, and the captions are spoken again.

Some community voices claim several speakers in their `.onnx.json` although the
model has only one; piper then fails with `Invalid input name: sid`. annai
catches this at load: it reads the model's input names straight from the
`.onnx` file (a few KB of its protobuf header, no onnxruntime needed) and, when
the json says `num_speakers` is above 1 but the model has no `sid` input, the
load error names the json and tells you to set `"num_speakers": 1` in it. A
model it cannot read this way is not judged.

To download a whole language at once, piper's own downloader prints the full
voice list when run without a name; feed it back to fetch, say, every US
English voice (29 voices, roughly 1.5-2 GB; voices already downloaded are
skipped). The path assumes `uv tool install piper-tts`:

```fish
set P ~/.local/share/uv/tools/piper-tts/bin/python   # bash: P=~/.local/share/uv/tools/piper-tts/bin/python
$P -m piper.download_voices | grep '^en_US' | xargs $P -m piper.download_voices --download-dir ~/.local/share/piper-voices
```

Add `| grep -v -- -low` before `xargs` to skip the low-quality duplicates.

A spoken preset is hashed by its string, the bytes of the voice's
`.onnx.json` and the size of its `.onnx` (not its bytes: hashing a 60 MB model
on every `status` would be slow), never by where the voice is installed, so the
same project builds the same on another machine. Naming another voice, editing
its `.onnx.json`, or replacing its `.onnx` with one of a different size means
`rebuild`, and the spoken captions are made again. A replacement `.onnx` of
exactly the same size, with the same `.onnx.json`, is not noticed: delete
`clips/<name>/voice/` after such a swap.

**The escape hatch: an argv list.** Any other engine, or other flags, go in a
raw argv list, run directly without a shell, once per distinct caption text:

<!-- fragment -->
```yaml
audio:
  voice: captions
  tts: [piper, --model, ~/voices/en_US-amy-medium.onnx, --length_scale, "1.1", --output_file, "{out}"]
  # tts: [espeak-ng, -w, "{out}", --stdin]
  # tts: [espeak-ng, -w, "{out}", --, "{text}"]
```

`{out}` (required) is the wav the command must write. `{text}` is the caption
text; without it the text is written to the command's stdin as UTF-8, which is
the safe default: a caption that starts with `-` passed as `{text}` looks like an
option, so when you do use `{text}` put it after `--`. Other `{...}` words are
load errors. A leading `~` in an argument is expanded to your home directory
(no shell does it), and only in the argv as written, never in the caption text.
Line breaks and runs of spaces in a caption collapse to single
spaces, and that is what is spoken. A relative first element such as
`./voices/say.sh` resolves against the directory you run annai from, not the
scenario's. A caption that is only whitespace is not spoken. Each call has 120 s;
a non-zero exit or an empty file fails the build with the last lines of the
command's stderr. Results are cached in `clips/<scenario>/voice/` by the argv (or
the preset) and the text, and pruned after a successful build, so a rebuild with
unchanged captions runs no TTS. For an argv list only the argv is hashed, not
the engine or its model: after upgrading the engine or changing the voice model,
delete `clips/<name>/voice/` (`clips/<name>/<lang>/voice/` with languages) to re-speak everything.

See it and hear it in the [Music and voice example](../examples/showcase.md): a music bed ducked under a spoken voice, with the scenario and the voice credit.
