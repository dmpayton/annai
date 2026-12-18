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
  tts: piper:en_US-amy-medium # or espeak-ng:en-us, kokoro:af_heart, or an argv list (below)
  say: { SJVAir: S J V Air }  # how a word is spoken (below); captions on screen are unchanged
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
  # tts: kokoro:af_heart             # Kokoro, see below (also kokoro-torch:<voice>)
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
`.build/<name>/voice/` after such a swap.

**Kokoro voices: `kokoro:<voice>` and `kokoro-torch:<voice>`.** [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M)
is a small open (Apache-2.0) model that sounds more natural than piper. Two
presets run it with annai's own runner (`python -m annai.kokoro`, text on stdin,
a wav out), and both are optional installs, added as extras to the annai install.
annai is installed from a checkout, so from the checkout run
`uv tool install --reinstall '.[kokoro]' --with-executables-from playwright`
(or `'.[kokoro-torch]'`; `--python 3.12` if your installer refuses a newer Python:
both extras were tested on Python 3.12 and 3.13, and `kokoro`'s own metadata
says `<3.13`). The load error names these commands when the library is missing.
`kokoro-torch` caps `torch<2.16`: torch 2.16 removed `torch.jit.script`, which
spaCy's curated transformers (a dependency of misaki's English front end) need
at import, so every English caption would fail. Lift the cap only after that is
fixed upstream. The extra also pins spaCy's `en_core_web_sm` wheel (by sha256),
which misaki would otherwise try to download at run time:

<!-- unchecked -->
```yaml
audio:
  voice: captions
  tts: piper:en_US-amy-medium
  # tts: kokoro:af_heart        # ONNX runtime, installed with the kokoro extra
  # tts: kokoro-torch:af_heart  # official PyTorch library, kokoro-torch extra
```

`<voice>` is a Kokoro v1.0 voice name (`af_heart`, `am_adam`, `bf_emma`,
`ef_dora`, ...; there is no `@speaker`, and an unknown name lists close matches).
The first letter is the language: `a` American English, `b` British English,
`e` Spanish, `f` French, `h` Hindi, `i` Italian, `j` Japanese, `p` Brazilian
Portuguese, `z` Mandarin. `annai voices` lists every voice by language, whether
each engine is installed, and where its model files are. The engine counts as
installed when its library imports in annai's own environment; if not, the load
error gives the install command.

- `kokoro:` needs `kokoro-v1.0.onnx` (326 MB) and `voices-v1.0.bin` (28 MB) from
  the `thewh1teagle/kokoro-onnx` GitHub release, in `kokoro/` of the voices
  directory (the first search directory, as for piper). Spanish voices use Latin
  American pronunciation.
- `kokoro-torch:` needs `config.json`, `kokoro-v1_0.pth` and the voices of
  `hexgrad/Kokoro-82M` (pinned commit) from Hugging Face, in `kokoro-torch/`
  (about 0.4 GB with all 54 voices). Its install is large (PyTorch) and slow on a
  CPU. Its Spanish front end is misaki's `es` (Castilian sounds); use `kokoro:`
  for Spanish. Japanese (`j`) and Mandarin (`z`) voices need `misaki[ja]` or
  `misaki[zh]`, which the extra does not install; install them yourself
  into the tool environment, or use `kokoro:` for those languages. The extra includes spaCy's `en_core_web_sm`, which misaki would
  otherwise try to install at run time.

The files download the first time a build speaks captions with the preset, the
same way as piper voices: `annai voices --get kokoro` (or `kokoro-torch`)
fetches them up front, each file's size and sha256 are checked where annai
pins one, `annai status` says `missing voice kokoro:af_heart (downloads on
build)` and never downloads, and `ANNAI_OFFLINE=1` turns the download off (a
missing model is then a load error naming `annai voices --get kokoro`). A
Kokoro preset is hashed by its string and the sizes of its model files, never
by where they are installed. Each caption runs one process that loads the model
again (about a second for `kokoro:`, a few for `kokoro-torch:`); spoken captions
are cached, so that cost is paid once per caption text.

**Spoken spellings: `audio.say`.** Maps a word as written in captions to how it
is spoken, for any engine; the caption on screen never changes:

<!-- fragment -->
```yaml
audio:
  tts: piper:en_US-amy-medium
  say:
    SJVAir: S J V Air                 # a respelling: any engine
    PM2.5: P M two point five
    # Visalia: /vaɪˈsɛɪljə/           # exact IPA phonemes: kokoro: and kokoro-torch: only
```

Keys match case-sensitively, as whole words (`SJVAir's` and `(SJVAir)` match,
`SJVAirport` does not), longest key first, in one pass, so a replacement is never
replaced again. A value may be a per-language set like other text (section 17).
`say` is video-wide: set it in the scenario or in an `extends:` base, and bases
merge per word; scenes cannot set it. A value between slashes is IPA, passed to
the runner as `[Visalia](/vaɪˈsɛɪljə/)` and converted for each library, so one
entry works in both Kokoro presets (stress and length marks are kept; `eɪ aɪ oʊ
aʊ ɔɪ dʒ tʃ` become misaki's single symbols for `kokoro-torch:`). A phoneme entry
with any other engine (piper, hub, espeak-ng or an argv list) is a load error
naming the word. So is a phoneme entry with a `kokoro-torch:` voice that is not
English (its first letter is not `a` or `b`): misaki reads the inline phonemes
only in its English front end, so use an English `kokoro-torch:` voice or
`kokoro:`. With `kokoro:` a phoneme word may carry attached punctuation and a
possessive `'s` (spoken `z`, `s` after a voiceless sound, `ɪz` after a sibilant).
Only the `tts` of the language being built counts, so with a per-language `tts`
that mixes Kokoro and another engine (English Kokoro, Spanish piper), write the
entry per language and name every language:
`Visalia: { en-us: /vaɪˈsɛɪljə/, es-us: Visalia }`. Quote a key YAML reads as a
boolean (`"NO"`, `"ON"`, `"Y"`). A caption that already contains `[text](/x/)`
is read as phonemes; avoid that form in captions. The spoken (respelled) text is what is cached, so editing an
entry speaks again only the captions that contain it; the whole map is a
compose input, so any edit marks every scene `rebuild` (the voice cache makes it
cheap). Durations in `status` and the overrun warnings use the spoken text.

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
command's stderr. Results are cached in `.build/<scenario>/voice/` by the argv (or
the preset) and the text, and pruned after a successful build, so a rebuild with
unchanged captions runs no TTS. For an argv list only the argv is hashed, not
the engine or its model: after upgrading the engine or changing the voice model,
delete `.build/<name>/voice/` (`.build/<name>/<lang>/voice/` with languages) to re-speak everything.

See it and hear it in the [Music and voice example](../examples/showcase.md): a music bed ducked under a spoken voice, with the scenario and the voice credit.
