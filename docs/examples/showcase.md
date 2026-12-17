# Music and voice

The same Taskboard tour as the main example, with the customization blocks
switched on: a quiet music bed, every caption spoken by a text-to-speech voice,
a dark browser frame, a spotlight highlight and automatic zoom. It runs about 50
seconds and is the one example with sound, so it has no `muted` attribute. Press
play and turn the volume up.

<video controls playsinline preload="metadata" width="100%" src="../../assets/video/showcase.mp4"></video>

## Music and voice

The audio comes from one block. The music is looped to the length of the video,
fades in and out, and is ducked under the voice while it speaks. The voice is
`piper:en_US-hfc_male-medium`, and `voice: captions` makes every caption spoken:
the picture waits for the voice, so the pace follows the narration.

<!-- unchecked -->
```yaml
audio:
  music: brand/bed.ogg          # Plasma Grid (SFXMint, CC0); looped, ducked under any voice
  music_volume: 0.2
  music_fade: 1.5s
  voice: captions
  tts: piper:en_US-hfc_male-medium
```

The look comes from the `style:` block, which the same scenario sets alongside
the audio:

<!-- fragment -->
```yaml
style:
  logo: brand/logo.svg
  caption: { position: top, size: 30, background: "rgba(15, 23, 42, .92)", margin: 12 }
  cursor: { style: hand, size: 1.2 }
  highlight: { color: "#f43f5e", spotlight: true, dim: 0.6, padding: 10 }
  zoom: { auto: true, scale: 1.8, linger: 1.0s }
  frame: { window: browser, theme: dark, title: Taskboard, padding: 130 }
```

The full scenario is `examples/demo/showcase.yaml`. See
[Audio and voice](../guides/audio-and-voice.md) for every audio key, and
[Customizing the video](../guides/customizing.md) for the style blocks.

## Run it

```sh
uv tool install piper-tts                    # the speech engine
annai voices --get en_US-hfc_male-medium     # the voice, from Hugging Face
python -m http.server 8765 -d examples/demo/site &
annai record examples/demo/showcase.yaml
annai build  examples/demo/showcase.yaml     # out/showcase.mp4, .webm and .gif
kill %1
```

No piper? Swap the `tts:` line for `espeak-ng:en-us`.

## Credits

* **Voice.** `en_US-hfc_male-medium` is a [Piper](https://github.com/OHF-Voice/piper1-gpl)
  voice trained on the Hi-Fi-Captain (hfc_male) speech dataset from NICT, the
  National Institute of Information and Communications Technology, Japan
  ([dataset page](https://ast-astrec.nict.go.jp/en/release/hi-fi-captain/)). The
  voice, and so the audio of this video, is licensed
  [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/deed.en):
  attribution, non-commercial use only, share alike. The voice files are not part
  of annai; they are downloaded with `annai voices --get`. Check the licence of any
  voice before using a video you make with it commercially.
* **Music.** The bed, `brand/bed.ogg`, is "Plasma Grid (Protocol)" from
  [SFXMint](https://sfxmint.com/free-music/scifi-cyberpunk), released under
  [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/) (public domain). It needs no
  credit; it is given here anyway.
